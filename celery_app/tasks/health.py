"""Verificação periódica de saúde das contas Instagram."""
from __future__ import annotations

import datetime as dt
import logging

import requests
from sqlalchemy import and_, case, exists, or_, select, text

from app.security import decrypt_secret, encrypt_secret
from app.utils.auth_failures import (
    META_ACCESS_PENDING_PREFIX,
    META_DEAD_TOKEN_CODES,
    expire_meta_accounts_from_logs,
    meta_access_denied,
)
from app.utils.error_messages import friendly_error
from celery_app.config import celery_app
from core.database import session_scope
from app.utils.proxy import check_proxy
from core.meta_instagram import (
    MetaInstagramError,
    fetch_ig_user_metrics,
    refresh_access_token as refresh_meta_token,
    validate_token as validate_meta_token,
)
from core.notifications import create_notification
from models.models import Automation, InstagramAccount, PublishLog, automation_accounts

log = logging.getLogger(__name__)

UNSUPPORTED_PROVIDER_MSG = "Conexão antiga desativada. Reconecte a conta pela API oficial (Meta)."

OFFLINE_STATUSES = frozenset({"needs_login", "expired", "proxy_down", "banned"})

# Publicou ou reconectou há pouco: a conta está viva, não precisa gastar chamada da Meta.
META_ALIVE_HOURS = 3
META_CONFIRM_DELAY_SEC = 120
META_RATE_LIMIT_CODES = frozenset({4, 17, 32, 613})
META_RATE_LIMIT_RETRY_SEC = 600
META_RATE_LIMIT_MAX_RETRIES = 6
# Um pouco menor que o ciclo de 15 min do beat.
HEALTH_ROUND_LOCK_SEC = 840

# Recovery one-shot após bug health+Phantom / insights host errado (needs_login à toa).
RECOVER_REDIS_KEY = "recover:post_phantom_publish_v2"
RECOVER_REDIS_TTL = 30 * 24 * 3600

# Senha do cofre no máximo 1× a cada 6h por conta (Redis). Evita martelar login.
VAULT_REVIVE_COOLDOWN_SEC = 6 * 60 * 60


def _looks_like_native_challenge(msg: str | None) -> bool:
    low = (msg or "").lower()
    return any(
        x in low
        for x in (
            "challenge",
            "checkpoint",
            "manual verification",
            "challenge_code_handler",
            "select_contact",
            "submit_phone",
        )
    )


def _claim_health_round() -> bool:
    """O beat roda em dois serviços: só um deles enfileira cada rodada."""
    try:
        from redis import Redis

        from app.config import settings

        r = Redis.from_url(
            settings.redis_url, socket_connect_timeout=2, socket_timeout=2
        )
        return bool(r.set("health:round_lock", "1", nx=True, ex=HEALTH_ROUND_LOCK_SEC))
    except Exception as exc:
        log.warning("health round lock Redis falhou: %s", exc)
        return True


def _recheck_later(account_id: int, countdown: int, attempt: int) -> None:
    check_account_health.apply_async(
        args=[account_id], kwargs={"attempt": attempt}, countdown=countdown
    )


def _notify_offline_if_changed(
    *,
    new_status: str,
    reason: str,
    prev_status: str | None,
    user_id: int | None,
    username: str | None,
) -> None:
    if not user_id or not username:
        return
    if prev_status == new_status or (prev_status == "expired" and new_status == "needs_login"):
        return
    if new_status not in OFFLINE_STATUSES:
        return
    create_notification(
        user_id,
        f"Conta @{username} fora do ar",
        friendly_error(reason, fallback=reason[:200]).text,
        kind="offline",
        link="/accounts",
    )


def _account_uses_unified_login(account: InstagramAccount) -> bool:
    """Login Unificado = app com config_id (token BISUAT no graph.facebook.com)."""
    app = getattr(account, "meta_app", None)
    if app is None:
        return False
    return bool((getattr(app, "config_id", None) or "").strip())


def _validate_meta_access(
    access_token: str, *, proxy: str | None, unified: bool, ig_user_id: str | None
) -> None:
    try:
        if ig_user_id:
            # Testa o mesmo ID usado para publicar: /me pode responder com a conta já
            # caída, e a listagem do Login Unificado perde o código do erro.
            fetch_ig_user_metrics(access_token, ig_user_id, proxy=proxy, unified=unified)
        else:
            validate_meta_token(access_token, proxy=proxy, unified=unified)
    except requests.RequestException as exc:
        # Só o tipo: a mensagem do requests inclui a URL com o access_token.
        raise MetaInstagramError(f"Meta connection error: {type(exc).__name__}") from None


def _validate_meta_token_resilient(
    access_token: str,
    proxy: str | None,
    *,
    account_id: int | None = None,
    unified: bool = False,
    ig_user_id: str | None = None,
) -> None:
    """Valida token Meta — se a proxy estiver fora, tenta pelo IP do servidor."""
    meta_proxy = (proxy or "").strip() or None
    if meta_proxy and not check_proxy(meta_proxy):
        log.warning(
            "META validate skip proxy account=%s — proxy ipify falhou, tenta direto",
            account_id,
        )
        meta_proxy = None
    try:
        _validate_meta_access(
            access_token, proxy=meta_proxy, unified=unified, ig_user_id=ig_user_id
        )
        return
    except MetaInstagramError as exc:
        if not meta_proxy:
            raise
        low = str(exc).lower()
        if any(
            x in low
            for x in ("proxy", "timeout", "connect", "connection", "timed out")
        ):
            log.warning(
                "META validate proxy falhou account=%s — retry sem proxy: %s",
                account_id,
                exc,
            )
            _validate_meta_access(
                access_token, proxy=None, unified=unified, ig_user_id=ig_user_id
            )
            return
        raise


def _clear_meta_publish_locks(account_id: int) -> None:
    """Libera cooldown/inflight Meta que possa ter ficado preso sem publish."""
    try:
        from redis import Redis

        from app.config import settings

        r = Redis.from_url(
            settings.redis_url, socket_connect_timeout=2, socket_timeout=2
        )
        for prefix in (
            "meta:cooldown:",
            "meta:inflight:",
        ):
            try:
                r.delete(f"{prefix}{account_id}")
            except Exception:
                pass
    except Exception as exc:
        log.warning("clear meta locks account=%s: %s", account_id, exc)


@celery_app.task(name="celery_app.tasks.health.recover_publish_after_phantom")
def recover_publish_after_phantom(*, force: bool = False) -> dict:
    """Reativa Meta em needs_login (token/sessão ainda válidos) e dispara automações.

    Roda 1× após deploy (Redis NX). Sem isso o rank fica vazio: automações active
    mas contas needs_login → execute_automation pula tudo.
    """
    from app.config import settings

    try:
        from redis import Redis

        r = Redis.from_url(
            settings.redis_url, socket_connect_timeout=2, socket_timeout=2
        )
        if not force and not r.set(RECOVER_REDIS_KEY, "1", nx=True, ex=RECOVER_REDIS_TTL):
            log.info("recover_publish_after_phantom skipped (already_ran)")
            return {"skipped": True, "reason": "already_ran"}
    except Exception as exc:
        log.warning("recover Redis gate falhou — seguindo: %s", exc)

    now = dt.datetime.utcnow()
    revived_meta: list[int] = []
    failed: list[dict] = []
    nudged_autos: list[int] = []

    with session_scope() as db:
        from sqlalchemy.orm import selectinload

        stuck = db.scalars(
            select(InstagramAccount)
            .options(selectinload(InstagramAccount.meta_app))
            .where(
                InstagramAccount.status == "needs_login",
                InstagramAccount.provider == "meta",
            )
        ).all()
        candidates = [
            {
                "id": a.id,
                "provider": (a.provider or "").lower(),
                "proxy": a.proxy,
                "username": a.username,
                "meta_token": decrypt_secret(a.encrypted_meta_access_token),
                "meta_app": a.user_meta_app_id,
                "unified": _account_uses_unified_login(a),
                "last_error": a.last_error,
            }
            for a in stuck
        ]

    for row in candidates:
        aid = row["id"]
        provider = row["provider"]
        try:
            if provider == "meta":
                if not row["meta_token"] or not row["meta_app"]:
                    failed.append({"id": aid, "reason": "meta_token_or_app_missing"})
                    continue
                if _looks_like_native_challenge(row["last_error"]):
                    # Meta OAuth inválido de verdade — não forçar.
                    failed.append({"id": aid, "reason": "challenge_or_oauth"})
                    continue
                meta_proxy = (row["proxy"] or "").strip() or None
                _validate_meta_token_resilient(
                    row["meta_token"],
                    meta_proxy,
                    account_id=aid,
                    unified=bool(row.get("unified")),
                )
                with session_scope() as db:
                    acc = db.get(InstagramAccount, aid)
                    if acc and acc.status == "needs_login":
                        acc.status = "active"
                        acc.last_error = None
                        acc.last_health_check_at = now
                _clear_meta_publish_locks(aid)
                revived_meta.append(aid)
                log.info("recover Meta OK account=%s @%s", aid, row["username"])
        except Exception as exc:
            failed.append({"id": aid, "reason": str(exc)[:200]})
            log.warning("recover falhou account=%s: %s", aid, exc)

    # Automações active → next_run_at agora (intervalo/recurring; calendário: só se null).
    with session_scope() as db:
        autos = db.scalars(
            select(Automation).where(Automation.status == "active")
        ).all()
        for auto in autos:
            mode = (auto.schedule_type or "").strip().lower()
            if mode == "calendar":
                if auto.next_run_at is None and auto.calendar_days and auto.calendar_time:
                    from app.utils.calendar_schedule import next_calendar_run, parse_calendar_days

                    nxt = next_calendar_run(
                        parse_calendar_days(auto.calendar_days),
                        auto.calendar_time,
                        now,
                    ) or (now + dt.timedelta(minutes=5))
                    db.execute(
                        text("UPDATE automations SET next_run_at = :nxt WHERE id = :id"),
                        {"nxt": nxt, "id": auto.id},
                    )
                    nudged_autos.append(auto.id)
                continue
            # Intervalo / postar agora: dispara no próximo tick
            db.execute(
                text("UPDATE automations SET next_run_at = :nxt WHERE id = :id"),
                {"nxt": now, "id": auto.id},
            )
            nudged_autos.append(auto.id)

    # Prioriza health nas contas Meta ainda needs_login
    with session_scope() as db:
        leftover = list(
            db.scalars(
                select(InstagramAccount.id)
                .where(
                    InstagramAccount.status == "needs_login",
                    InstagramAccount.provider == "meta",
                )
                .order_by(InstagramAccount.id.asc())
                .limit(80)
            ).all()
        )
    for idx, account_id in enumerate(leftover):
        check_account_health.apply_async(args=[account_id], countdown=idx * 5)

    result = {
        "ok": True,
        "revived_meta": revived_meta,
        "nudged_automations": len(nudged_autos),
        "failed": len(failed),
        "health_queued": len(leftover),
    }
    log.warning(
        "recover_publish_after_phantom: meta=%s autos=%s failed=%s health_q=%s",
        len(revived_meta),
        len(nudged_autos),
        len(failed),
        len(leftover),
    )
    return result


@celery_app.task(name="celery_app.tasks.health.check_all_accounts")
def check_all_accounts() -> dict:
    """Enfileira verificação de um lote de contas (round-robin), sem engolir publish."""
    # 1× pós-deploy: reativa Meta e dispara automações active.
    try:
        recover_publish_after_phantom.delay()
    except Exception as exc:
        log.warning("enqueue recover_publish_after_phantom: %s", exc)

    # Publicações recusadas já provam a queda: não espera a vez da conta na fila.
    try:
        with session_scope() as db:
            expired = [
                (acc.user_id, acc.username, acc.last_error or "")
                for acc in expire_meta_accounts_from_logs(db)
            ]
        for uid, uname, reason in expired:
            _notify_offline_if_changed(
                new_status="needs_login",
                reason=reason,
                prev_status="active",
                user_id=uid,
                username=uname,
            )
        if expired:
            log.warning("health: %s conta(s) Meta expiradas pelos logs", len(expired))
    except Exception:
        log.exception("expire_meta_accounts_from_logs falhou")

    if not _claim_health_round():
        return {"skipped": True, "reason": "round_lock"}

    limit = 100
    now = dt.datetime.utcnow()
    with session_scope() as db:
        # Ordem: aguardando confirmação; em automação ativa mas sem publicar; demais.
        in_active_automation = exists().where(
            automation_accounts.c.account_id == InstagramAccount.id,
            Automation.id == automation_accounts.c.automation_id,
            Automation.status == "active",
        )
        not_checked_recently = or_(
            InstagramAccount.last_health_check_at.is_(None),
            InstagramAccount.last_health_check_at < now - dt.timedelta(hours=2),
        )
        # Token perto de vencer entra sempre: é esta checagem que o renova.
        needs_check = or_(
            InstagramAccount.last_login_at.is_(None),
            InstagramAccount.last_login_at < now - dt.timedelta(hours=META_ALIVE_HOURS),
            InstagramAccount.meta_token_expires_at <= now + dt.timedelta(days=7),
        )
        account_ids = list(
            db.scalars(
                select(InstagramAccount.id)
                .where(
                    InstagramAccount.status.notin_(("paused", "expired", "deleted")),
                    InstagramAccount.provider == "meta",
                    needs_check,
                )
                .order_by(
                    case(
                        (InstagramAccount.last_error.startswith(META_ACCESS_PENDING_PREFIX), 0),
                        (and_(in_active_automation, not_checked_recently), 1),
                        else_=2,
                    ),
                    InstagramAccount.last_health_check_at.asc().nullsfirst(),
                    InstagramAccount.id.asc(),
                )
                .limit(limit)
            ).all()
        )
    # 8s entre checks → ~13 min para o lote (cabe no ciclo de 15); não compete com publish na fila default.
    for idx, account_id in enumerate(account_ids):
        check_account_health.apply_async(args=[account_id], countdown=idx * 8)
    return {"queued": len(account_ids), "limit": limit}


@celery_app.task(name="celery_app.tasks.health.check_account_health", max_retries=0)
def check_account_health(account_id: int, attempt: int = 0) -> dict:
    with session_scope() as db:
        from sqlalchemy.orm import selectinload

        account = db.scalars(
            select(InstagramAccount)
            .options(selectinload(InstagramAccount.meta_app))
            .where(InstagramAccount.id == account_id)
        ).first()
        if account is None or account.status in ("paused", "expired", "deleted"):
            return {"skipped": True}

        proxy = account.proxy
        provider = account.provider or ""
        meta_token = decrypt_secret(account.encrypted_meta_access_token)
        meta_token_expires_at = account.meta_token_expires_at
        meta_ig_user_id = (account.meta_ig_user_id or "").strip() or None
        meta_unified = _account_uses_unified_login(account)
        last_error = account.last_error

    now = dt.datetime.utcnow()

    if provider == "meta":
        try:
            if not meta_token:
                raise MetaInstagramError("Token oficial ausente", code=190)
            with session_scope() as db:
                acc_chk = db.get(InstagramAccount, account_id)
                if acc_chk and not acc_chk.user_meta_app_id:
                    raise MetaInstagramError(
                        "Conta sem app Meta. Cadastre em Meus Apps e reconecte.", code=190
                    )
            meta_proxy = (proxy or "").strip() or None
            _validate_meta_token_resilient(
                meta_token,
                meta_proxy,
                account_id=account_id,
                unified=meta_unified,
                ig_user_id=meta_ig_user_id,
            )
            refreshed_token = None
            refreshed_expires_at = meta_token_expires_at
            expires_cmp = meta_token_expires_at
            if expires_cmp is not None and expires_cmp.tzinfo is not None:
                expires_cmp = expires_cmp.astimezone(dt.timezone.utc).replace(tzinfo=None)
            # IG Login: renova perto do vencimento. Unificado (BISUAT): não usa ig_refresh.
            if (
                not meta_unified
                and expires_cmp is not None
                and expires_cmp <= now + dt.timedelta(days=7)
            ):
                try:
                    refreshed_token, refreshed_expires_at = refresh_meta_token(
                        meta_token, proxy=meta_proxy, unified=False
                    )
                except (MetaInstagramError, requests.RequestException) as exc:
                    if getattr(exc, "code", None) in META_DEAD_TOKEN_CODES:
                        raise
                    # O token acabou de ser validado: tenta renovar no próximo ciclo.
                    log.warning(
                        "Meta refresh adiado account=%s erro=%s code=%s",
                        account_id,
                        type(exc).__name__,
                        getattr(exc, "code", None),
                    )
            with session_scope() as db:
                acc = db.get(InstagramAccount, account_id)
                if acc and acc.status not in ("paused", "expired", "deleted"):
                    if refreshed_token:
                        acc.encrypted_meta_access_token = encrypt_secret(refreshed_token)
                        acc.meta_token_expires_at = refreshed_expires_at
                    acc.status = "active"
                    acc.last_error = None
                    acc.last_health_check_at = now
            return {
                "account_id": account_id,
                "status": "active",
                "provider": "meta",
                "unified": meta_unified,
            }
        except MetaInstagramError as exc:
            denied = meta_access_denied(exc.code, exc.subcode)
            confirmed = denied and (last_error or "").startswith(META_ACCESS_PENDING_PREFIX)
            if exc.code not in META_DEAD_TOKEN_CODES and not confirmed:
                log.warning(
                    "Meta health sem confirmação account=%s code=%s subcode=%s denied=%s",
                    account_id,
                    exc.code,
                    exc.subcode,
                    denied,
                )
                with session_scope() as db:
                    acc = db.get(InstagramAccount, account_id)
                    if acc:
                        acc.last_health_check_at = now
                        if denied and acc.status == "active":
                            acc.last_error = f"{META_ACCESS_PENDING_PREFIX}{exc}"[:1000]
                if denied:
                    _recheck_later(account_id, META_CONFIRM_DELAY_SEC, attempt)
                elif exc.code in META_RATE_LIMIT_CODES and attempt < META_RATE_LIMIT_MAX_RETRIES:
                    _recheck_later(account_id, META_RATE_LIMIT_RETRY_SEC, attempt + 1)
                return {"account_id": account_id, "status": "deferred", "provider": "meta"}
            with session_scope() as db:
                acc = db.get(InstagramAccount, account_id)
                if not acc or acc.status in ("paused", "deleted"):
                    return {"account_id": account_id, "status": "needs_login"}
                prev = acc.status
                acc.status = "needs_login"
                acc.last_error = str(exc)[:1000]
                acc.last_health_check_at = now
                uid, uname = acc.user_id, acc.username
            _notify_offline_if_changed(
                new_status="needs_login",
                reason=str(exc),
                prev_status=prev,
                user_id=uid,
                username=uname,
            )
            return {"account_id": account_id, "status": "needs_login", "provider": "meta"}

    # Só API oficial (Meta): conexão antiga não é mais verificada nem revivida.
    with session_scope() as db:
        acc = db.get(InstagramAccount, account_id)
        if acc and acc.status not in ("paused", "deleted", "needs_login"):
            acc.status = "needs_login"
            acc.last_error = UNSUPPORTED_PROVIDER_MSG
            acc.last_health_check_at = now
    return {"account_id": account_id, "status": "needs_login", "provider": provider}


@celery_app.task(name="celery_app.tasks.health.purge_old_publish_logs")
def purge_old_publish_logs() -> dict:
    """Remove publish_logs antigos (retenção configurável). Roda na fila health."""
    from sqlalchemy import delete

    from app.config import settings

    days = int(getattr(settings, "publish_logs_retention_days", 0) or 0)
    if days <= 0:
        return {"skipped": True, "reason": "retention_disabled"}

    cutoff = dt.datetime.utcnow() - dt.timedelta(days=days)
    with session_scope() as db:
        result = db.execute(delete(PublishLog).where(PublishLog.created_at < cutoff))
        deleted = int(result.rowcount or 0)
    log.info("purge_old_publish_logs: deleted=%s older_than_days=%s", deleted, days)
    return {"deleted": deleted, "retention_days": days}
