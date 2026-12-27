"""Helpers para reconhecer sessão expirada a partir dos logs do Instagram."""
from __future__ import annotations

import datetime as dt
import re

from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session

from models.models import EXPIRED_ACCOUNT_STATUSES, InstagramAccount, PublishLog

AUTH_REQUIRED_MARKERS = (
    "login_required",
    "challenge_required",
    "checkpoint_required",
    "session expired",
    "sessão expirada",
)

# Marca a 1ª recusa de acesso da Meta; a conta só expira se houver outra sem sucesso no meio.
META_ACCESS_PENDING_PREFIX = "Acesso recusado pela Meta (confirmando na próxima checagem): "
META_DEAD_TOKEN_CODES = frozenset({102, 190})


def meta_access_denied(code: int | None, subcode: int | None = None) -> bool:
    """Conta bloqueada, removida ou sem permissão (não inclui limite/instabilidade da Meta)."""
    if code is None:
        return False
    return code == 10 or 200 <= code <= 299 or (code == 100 and subcode == 33)


def expire_meta_accounts_from_logs(
    db: Session, *, user_id: int | None = None, max_age_hours: int = 24
) -> list[InstagramAccount]:
    """Expira contas Meta cujas publicações vêm sendo recusadas desde o último sucesso/login.

    Um token morto basta; recusa de acesso precisa aparecer 2 vezes.
    """
    stmt = (
        select(InstagramAccount, PublishLog.error)
        .join(PublishLog, PublishLog.account_id == InstagramAccount.id)
        .where(
            InstagramAccount.provider == "meta",
            InstagramAccount.status == "active",
            PublishLog.status == "failed",
            PublishLog.error.contains("code="),
            PublishLog.created_at >= dt.datetime.utcnow() - dt.timedelta(hours=max_age_hours),
            or_(
                InstagramAccount.last_login_at.is_(None),
                PublishLog.created_at > InstagramAccount.last_login_at,
            ),
        )
        .order_by(PublishLog.created_at)
    )
    if user_id is not None:
        stmt = stmt.where(InstagramAccount.user_id == user_id)
    denials: dict[int, int] = {}
    expired: dict[int, InstagramAccount] = {}
    for account, error in db.execute(stmt):
        code_match = re.search(r"\bcode=(\d+)", error)
        if not code_match:
            continue
        code = int(code_match.group(1))
        sub_match = re.search(r"\bsubcode=(\d+)", error)
        subcode = int(sub_match.group(1)) if sub_match else None
        # Ao consultar o vídeo, 100/33 fala do container vencido, não da conta.
        about_container = error.startswith(("poll status", "finalize")) and code == 100
        if code not in META_DEAD_TOKEN_CODES:
            if about_container or not meta_access_denied(code, subcode):
                continue
            denials[account.id] = denials.get(account.id, 0) + 1
            if denials[account.id] < 2:
                continue
        account.last_error = error[:1000]
        expired[account.id] = account
    for account in expired.values():
        account.status = "needs_login"
    return list(expired.values())


def looks_auth_required(value: object) -> bool:
    text = " ".join(
        part
        for part in (str(value), repr(value), repr(getattr(value, "args", "")))
        if part
    ).lower()
    return any(marker in text for marker in AUTH_REQUIRED_MARKERS)


def auth_status_reason(reason: str) -> str:
    if reason.lower().startswith("sess"):
        return reason[:1000]
    return f"Sessão expirada no upload: {reason}"[:1000]


def latest_auth_failure_reason(
    db: Session,
    account_id: int,
    *,
    max_age_hours: int = 24,
) -> str | None:
    since = dt.datetime.utcnow() - dt.timedelta(hours=max_age_hours)
    account = db.get(InstagramAccount, account_id)
    if account and account.last_login_at:
        last_login = account.last_login_at
        if last_login.tzinfo is not None:
            last_login = last_login.astimezone(dt.timezone.utc).replace(tzinfo=None)
        if last_login > since:
            since = last_login
    latest = db.scalar(
        select(PublishLog)
        .where(
            PublishLog.account_id == account_id,
            PublishLog.created_at >= since,
        )
        .order_by(desc(PublishLog.created_at))
        .limit(1)
    )
    if not latest or latest.status != "failed" or not latest.error:
        return None
    if not looks_auth_required(latest.error):
        return None
    return latest.error[:1000]


def mark_account_from_latest_auth_failure(db: Session, account: InstagramAccount) -> bool:
    if account.status in ("deleted", "paused", "banned", *EXPIRED_ACCOUNT_STATUSES):
        return False
    if (getattr(account, "provider", "instagrapi") or "instagrapi") == "meta":
        return False
    reason = latest_auth_failure_reason(db, account.id)
    if not reason:
        return False
    account.status = "needs_login"
    account.last_error = auth_status_reason(reason)
    return True


def mark_accounts_from_latest_auth_failures(
    db: Session,
    accounts: list[InstagramAccount],
) -> bool:
    dirty = False
    for account in accounts:
        dirty = mark_account_from_latest_auth_failure(db, account) or dirty
    return dirty
