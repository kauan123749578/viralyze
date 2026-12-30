"""Sincroniza views e curtidas dos posts publicados + seguidores das contas Meta."""
from __future__ import annotations

import datetime as dt
import logging
import time
from io import BytesIO

import requests
from sqlalchemy import and_, case, func, or_, select

from app.security import decrypt_secret
from celery_app.config import celery_app
from core.database import session_scope
from app.utils.proxy import check_proxy
from core.meta_instagram import (
    MetaInstagramError,
    fetch_ig_user_metrics,
    fetch_media_permalink,
    fetch_media_stats,
    fetch_user_media_stats,
)
from core.storage import get_storage
from models.models import InstagramAccount, PublishLog

log = logging.getLogger(__name__)


def _account_uses_unified_login(account: InstagramAccount) -> bool:
    """Login Unificado = app com config_id (BISUAT só no graph.facebook.com)."""
    app = getattr(account, "meta_app", None)
    if app is None:
        return False
    return bool((getattr(app, "config_id", None) or "").strip())

# Views/curtidas: por conta em lotes de 50 posts (1 chamada) e, pro resto, 1
# chamada por post. A Meta pode atrasar os números em até 48h, então posts
# novos são relidos mais vezes.
STATS_DAYS = 14
FRESH_HOURS = 48
FRESH_REFRESH_HOURS = 3
OLD_REFRESH_HOURS = 12
LOCK_SECONDS = 900
ROUND_BUDGET_SECONDS = 600
MAX_LOGS_PER_RUN = 120
MAX_BATCH_ACCOUNTS_PER_RUN = 400
BATCH_MAX_PAGES = 6
BATCH_PAUSE_SECONDS = 0.2
SKIP_STATUSES = ("banned", "paused", "proxy_down", "needs_login", "expired", "deleted")
MAX_META_ACCOUNTS_PER_RUN = 40
MAX_PROFILE_PIC_PER_RUN = 60


def _cache_profile_picture(account_id: int, remote_url: str) -> str | None:
    """Baixa a foto da Meta e salva no R2/local → URL /media/... (estável no painel)."""
    url = (remote_url or "").strip()
    if not url.startswith("http"):
        return None
    try:
        resp = requests.get(
            url,
            timeout=25,
            headers={"User-Agent": "instablack-profile-sync/1.0"},
        )
        if resp.status_code != 200 or len(resp.content) < 80:
            log.warning(
                "profile pic download falhou account=%s http=%s bytes=%s",
                account_id,
                resp.status_code,
                len(resp.content or b""),
            )
            return url[:1024]
        ctype = (resp.headers.get("Content-Type") or "").lower()
        ext = ".jpg"
        if "png" in ctype:
            ext = ".png"
        elif "webp" in ctype:
            ext = ".webp"
        key = f"avatars/ig/{int(account_id)}{ext}"
        storage = get_storage()
        storage.save_at_key(
            key,
            BytesIO(resp.content),
            content_type=ctype.split(";")[0].strip() or None,
        )
        return f"/media/{key}"
    except Exception as exc:
        log.warning("cache profile pic account=%s: %s", account_id, exc)
        return url[:1024]


def _needs_stats(now: dt.datetime):
    """Posts Meta publicados nos últimos STATS_DAYS que estão sem números ou velhos."""
    fresh_after = now - dt.timedelta(hours=FRESH_HOURS)
    return (
        InstagramAccount.provider == "meta",
        InstagramAccount.status.notin_(SKIP_STATUSES),
        PublishLog.status == "success",
        PublishLog.media_id.is_not(None),
        PublishLog.media_id != "",
        PublishLog.created_at >= now - dt.timedelta(days=STATS_DAYS),
        or_(
            PublishLog.insights_fetched_at.is_(None),
            and_(
                PublishLog.created_at >= fresh_after,
                PublishLog.insights_fetched_at < now - dt.timedelta(hours=FRESH_REFRESH_HOURS),
            ),
            PublishLog.insights_fetched_at < now - dt.timedelta(hours=OLD_REFRESH_HOURS),
        ),
    )


@celery_app.task(name="celery_app.tasks.insights.sync_all_views", expires=600)
def sync_all_views() -> dict:
    """Views, curtidas e link dos posts recentes + seguidores.

    1) Por conta: lista os posts em lotes de 50 (views+curtidas+link na mesma
       chamada) — 1 chamada cobre dezenas de posts.
    2) Por post: só o que sobrou (stories, conta cujo lote falhou).
    Uma execução por vez (lock Redis) e com orçamento de tempo, pra não ocupar
    o worker e atrasar o disparo das automações.
    """
    client = None
    try:
        from redis import Redis

        from app.config import settings

        client = Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
        if not client.set("insights:sync_lock", "1", nx=True, ex=LOCK_SECONDS):
            return {"skipped": True, "reason": "sync_lock"}
    except Exception as exc:
        log.warning("insights lock Redis falhou — pulando rodada: %s", exc)
        return {"skipped": True, "reason": "no_redis"}

    try:
        started = time.monotonic()
        now = dt.datetime.utcnow()
        over_budget = lambda: time.monotonic() - started > ROUND_BUDGET_SECONDS  # noqa: E731

        # 1) lotes por conta (mais posts nunca lidos primeiro)
        never = func.sum(case((PublishLog.insights_fetched_at.is_(None), 1), else_=0))
        with session_scope() as db:
            account_rows = db.execute(
                select(PublishLog.account_id, func.min(PublishLog.created_at))
                .join(InstagramAccount, PublishLog.account_id == InstagramAccount.id)
                .where(*_needs_stats(now), PublishLog.content_type != "story")
                .group_by(PublishLog.account_id)
                .order_by(never.desc(), func.count(PublishLog.id).desc())
                .limit(MAX_BATCH_ACCOUNTS_PER_RUN)
            ).all()

        batch_updated = 0
        batch_accounts = 0
        failed_accounts: set[int] = set()
        for account_id, oldest in account_rows:
            if over_budget():
                break
            try:
                count = _sync_account_batch(int(account_id), oldest, now)
            except Exception as exc:
                log.warning("stats lote conta %s: %s", account_id, exc)
                count = None
            if count is None:
                failed_accounts.add(int(account_id))
            else:
                batch_updated += count
                batch_accounts += 1
            time.sleep(BATCH_PAUSE_SECONDS)

        # 2) post a post: stories e o que os lotes não cobriram
        updated = 0
        errors = 0
        if not over_budget():
            with session_scope() as db:
                logs = db.execute(
                    select(PublishLog.id, PublishLog.account_id, PublishLog.media_id, PublishLog.content_type)
                    .join(InstagramAccount, PublishLog.account_id == InstagramAccount.id)
                    .where(*_needs_stats(now))
                    .order_by(PublishLog.insights_fetched_at.asc().nullsfirst(), PublishLog.id.desc())
                    .limit(MAX_LOGS_PER_RUN)
                ).all()
            for log_id, account_id, media_id, content_type in logs:
                if over_budget():
                    break
                try:
                    if _sync_one_log(log_id, account_id, media_id, content_type):
                        updated += 1
                    else:
                        errors += 1
                except Exception as exc:
                    log.warning("stats log %s: %s", log_id, exc)
                    errors += 1
                time.sleep(0.3)

        followers_updated = 0 if over_budget() else _sync_meta_followers()

        log.info(
            "views/curtidas: lote %d posts em %d contas (%d falharam), post a post %d ok %d falhas, %d contas followers, %.0fs",
            batch_updated,
            batch_accounts,
            len(failed_accounts),
            updated,
            errors,
            followers_updated,
            time.monotonic() - started,
        )
        return {
            "batch_updated": batch_updated,
            "batch_accounts": batch_accounts,
            "batch_failed": len(failed_accounts),
            "updated": updated,
            "errors": errors,
            "followers_updated": followers_updated,
        }
    finally:
        if client is not None:
            try:
                client.delete("insights:sync_lock")
            except Exception:
                pass


def _sync_account_batch(account_id: int, oldest: dt.datetime | None, now: dt.datetime) -> int | None:
    """Atualiza os posts da conta com 1 chamada a cada 50. None = lote falhou."""
    from sqlalchemy.orm import selectinload

    with session_scope() as db:
        account = db.scalars(
            select(InstagramAccount)
            .options(selectinload(InstagramAccount.meta_app))
            .where(InstagramAccount.id == account_id)
        ).first()
        if not account or account.provider != "meta" or account.status in SKIP_STATUSES:
            return 0
        token = decrypt_secret(account.encrypted_meta_access_token)
        ig_user_id = (account.meta_ig_user_id or "").strip()
        proxy = (account.proxy or "").strip() or None
        unified = _account_uses_unified_login(account)
    if not token or not ig_user_id:
        return None

    if proxy and not check_proxy(proxy):
        proxy = None

    try:
        stats = fetch_user_media_stats(
            token,
            ig_user_id,
            since=(oldest - dt.timedelta(hours=1)) if oldest else None,
            proxy=proxy,
            unified=unified,
            max_pages=BATCH_MAX_PAGES,
        )
    except MetaInstagramError as exc:
        log.info("stats lote conta=%s code=%s: %s", account_id, exc.code, exc)
        return None

    if not stats:
        return 0
    stamp = dt.datetime.utcnow()
    updated = 0
    with session_scope() as db:
        rows = db.scalars(
            select(PublishLog)
            .join(InstagramAccount, PublishLog.account_id == InstagramAccount.id)
            .where(*_needs_stats(now), PublishLog.account_id == account_id)
        ).all()
        for row in rows:
            item = stats.get(str(row.media_id))
            if item is None:
                continue
            if item.get("views") is not None:
                row.play_count = item["views"]
            if item.get("likes") is not None:
                row.like_count = item["likes"]
            if item.get("permalink") and not row.media_url:
                row.media_url = item["permalink"][:512]
            row.insights_fetched_at = stamp
            updated += 1
    return updated


def _sync_meta_followers() -> int:
    stale_before = dt.datetime.utcnow() - dt.timedelta(hours=6)
    updated = 0
    with session_scope() as db:
        account_ids = list(
            db.scalars(
                select(InstagramAccount.id)
                .where(
                    InstagramAccount.provider == "meta",
                    InstagramAccount.status.notin_(("paused", "deleted", "banned")),
                    or_(
                        InstagramAccount.followers_updated_at.is_(None),
                        InstagramAccount.followers_updated_at < stale_before,
                        InstagramAccount.profile_pic_url.is_(None),
                        InstagramAccount.profile_pic_url == "",
                        ~InstagramAccount.profile_pic_url.startswith("/media/"),
                    ),
                )
                .limit(MAX_META_ACCOUNTS_PER_RUN)
            ).all()
        )

    for account_id in account_ids:
        try:
            if _sync_one_meta_followers(account_id):
                updated += 1
        except Exception as exc:
            log.warning("followers account %s: %s", account_id, exc)
        time.sleep(1)
    return updated


def _sync_one_meta_followers(account_id: int) -> bool:
    from sqlalchemy.orm import selectinload

    with session_scope() as db:
        account = db.scalars(
            select(InstagramAccount)
            .options(selectinload(InstagramAccount.meta_app))
            .where(InstagramAccount.id == account_id)
        ).first()
        if not account or account.provider != "meta":
            return False
        token = decrypt_secret(account.encrypted_meta_access_token)
        ig_user_id = account.meta_ig_user_id
        proxy = (account.proxy or "").strip() or None
        unified = _account_uses_unified_login(account)
        if not token or not ig_user_id:
            return False

    # check_proxy FORA do session — não segura conexão no PgBouncer.
    if proxy and not check_proxy(proxy):
        proxy = None

    try:
        metrics = fetch_ig_user_metrics(
            token, ig_user_id, proxy=proxy, unified=unified
        )
    except MetaInstagramError as exc:
        log.warning("meta followers %s unified=%s: %s", account_id, unified, exc)
        # Com host certo (facebook se Unificado), 102/190 = token morto de verdade.
        if getattr(exc, "code", None) in (102, 190):
            with session_scope() as db:
                acc = db.get(InstagramAccount, account_id)
                if acc and acc.status not in ("paused", "deleted", "banned"):
                    acc.status = "needs_login"
                    acc.last_error = str(exc)[:500]
        return False

    # Download da foto FORA do session — não segura conexão no PgBouncer.
    cached_pic: str | None = None
    pic = metrics.get("profile_picture_url")
    if pic:
        cached_pic = _cache_profile_picture(account_id, str(pic))
    else:
        log.info(
            "meta followers account=%s sem profile_picture_url na Graph",
            account_id,
        )

    with session_scope() as db:
        acc = db.get(InstagramAccount, account_id)
        if not acc:
            return False
        if metrics.get("followers_count") is not None:
            acc.followers_count = metrics["followers_count"]
        if cached_pic:
            acc.profile_pic_url = cached_pic[:1024]
        acc.followers_updated_at = dt.datetime.utcnow()
        # Métricas OK no host certo = token vivo → tira needs_login fantasma.
        if acc.status == "needs_login":
            prev_err = (acc.last_error or "").lower()
            if (
                "cannot parse" in prev_err
                or "invalid oauth" in prev_err
                or "falha ao consultar métricas" in prev_err
            ):
                acc.status = "active"
                acc.last_error = None
                log.info(
                    "meta followers revived account=%s (métricas OK unified=%s)",
                    account_id,
                    unified,
                )
    return True


@celery_app.task(name="celery_app.tasks.insights.refresh_missing_profile_pics")
def refresh_missing_profile_pics(account_ids: list[int] | None = None) -> dict:
    """Backfill rápido de fotos de perfil Meta (dashboard dispara quando faltam)."""
    ids: list[int]
    if account_ids:
        ids = [int(x) for x in account_ids][:MAX_PROFILE_PIC_PER_RUN]
    else:
        with session_scope() as db:
            ids = list(
                db.scalars(
                    select(InstagramAccount.id)
                    .where(
                        InstagramAccount.provider == "meta",
                        InstagramAccount.status.notin_(("paused", "deleted", "banned")),
                        or_(
                            InstagramAccount.profile_pic_url.is_(None),
                            InstagramAccount.profile_pic_url == "",
                            ~InstagramAccount.profile_pic_url.startswith("/media/"),
                        ),
                    )
                    .order_by(InstagramAccount.id.asc())
                    .limit(MAX_PROFILE_PIC_PER_RUN)
                ).all()
            )
    updated = 0
    for aid in ids:
        try:
            if _sync_one_meta_followers(aid):
                updated += 1
        except Exception as exc:
            log.warning("refresh profile pic %s: %s", aid, exc)
        time.sleep(0.4)
    return {"requested": len(ids), "updated": updated}


def _sync_one_log(log_id: int, account_id: int, media_id: str, content_type: str | None = None) -> bool:
    with session_scope() as db:
        account = db.get(InstagramAccount, account_id)
        log_row = db.get(PublishLog, log_id)
        if not account or not log_row:
            return False
        if account.status in ("banned", "paused", "proxy_down", "needs_login", "expired"):
            return False
        provider = account.provider or ""

    if provider != "meta":
        return False
    return _sync_one_log_meta(log_id, account_id, media_id, content_type)


def _sync_one_log_meta(
    log_id: int, account_id: int, media_id: str, content_type: str | None = None
) -> bool:
    from sqlalchemy.orm import selectinload

    with session_scope() as db:
        account = db.scalars(
            select(InstagramAccount)
            .options(selectinload(InstagramAccount.meta_app))
            .where(InstagramAccount.id == account_id)
        ).first()
        if not account:
            return False
        token = decrypt_secret(account.encrypted_meta_access_token)
        proxy = (account.proxy or "").strip() or None
        unified = _account_uses_unified_login(account)
        if not token:
            return False

    # check_proxy FORA do session — evita idle in transaction.
    if proxy and not check_proxy(proxy):
        proxy = None

    with session_scope() as db:
        log_row = db.get(PublishLog, log_id)
        need_permalink = bool(log_row) and not log_row.media_url

    permalink: str | None = None
    if need_permalink:
        try:
            permalink = fetch_media_permalink(
                token, media_id, proxy=proxy, unified=unified
            )
        except MetaInstagramError:
            permalink = None

    try:
        stats = fetch_media_stats(
            token, media_id, content_type=content_type, proxy=proxy, unified=unified
        )
    except MetaInstagramError as exc:
        log.info("stats media=%s code=%s: %s", media_id, exc.code, exc)
        stats = {"views": None, "likes": None}
    views, likes = stats.get("views"), stats.get("likes")

    with session_scope() as db:
        log_row = db.get(PublishLog, log_id)
        if not log_row:
            return False
        if views is not None:
            log_row.play_count = views
        if likes is not None:
            log_row.like_count = likes
        if permalink and not log_row.media_url:
            log_row.media_url = permalink[:512]
        # Marca mesmo sem resposta: post recusado pela Meta não volta a cada rodada.
        log_row.insights_fetched_at = dt.datetime.utcnow()
    return views is not None or likes is not None
