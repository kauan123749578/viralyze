"""Sessões de login do painel (lista no /perfil + encerrar individual)."""
from __future__ import annotations

import datetime as dt
import hashlib
import secrets
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.utils.session_ttl import SESSION_REMEMBER_SEC
from models.models import User, UserLoginSession

SESSION_COOKIE_KEY = "login_sid"
BROWSER_COOKIE = "zf_login_browser"


def device_type(user_agent: str) -> str:
    ua = user_agent.lower()
    return "mobile" if any(marker in ua for marker in ("mobile", "android", "iphone", "ipad")) else "desktop"


def _browser_token(request: Request) -> str:
    browser = request.cookies.get(BROWSER_COOKIE, "")
    return browser if len(browser) == 43 else secrets.token_urlsafe(32)


def _utc(value: dt.datetime) -> dt.datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=dt.timezone.utc)


def _cookie_expiry(request: Request) -> dt.datetime | None:
    try:
        return dt.datetime.fromtimestamp(float(request.session["auth_expires_at"]), dt.timezone.utc)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def _hash_token(raw: str) -> str:
    return hashlib.sha256((raw or "").encode("utf-8")).hexdigest()


def parse_ua_label(user_agent: str) -> str:
    ua = user_agent or ""
    browser = "Navegador"
    if "Edg/" in ua or "Edge/" in ua:
        browser = "Edge"
    elif "OPR/" in ua or "Opera" in ua:
        browser = "Opera"
    elif "Chrome/" in ua and "Chromium" not in ua:
        browser = "Chrome"
    elif "Firefox/" in ua:
        browser = "Firefox"
    elif "Safari/" in ua and "Chrome" not in ua:
        browser = "Safari"

    os_name = "Dispositivo"
    if "Windows" in ua:
        os_name = "Windows"
    elif "Android" in ua:
        os_name = "Android"
    elif "iPhone" in ua or "iPad" in ua:
        os_name = "iOS"
    elif "Mac OS" in ua or "Macintosh" in ua:
        os_name = "macOS"
    elif "Linux" in ua:
        os_name = "Linux"
    return f"{os_name} · {browser}"


def client_ip(request: Request) -> str:
    """IP do cliente. Com proxy confiável, usa o último salto de X-Forwarded-For.

    O primeiro valor pode ser escrito pelo próprio cliente. O proxy acrescenta
    o endereço que ele viu no fim da lista.
    """
    from app.config import settings

    if bool(getattr(settings, "trust_proxy", False)):
        forwarded = (request.headers.get("x-forwarded-for") or "").strip()
        if forwarded:
            hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
            if hops:
                return hops[-1][:64]
        real_ip = (request.headers.get("x-real-ip") or "").strip()
        if real_ip:
            return real_ip[:64]
    if getattr(request, "client", None) and request.client.host:
        return str(request.client.host)[:64]
    return ""


def revoke_all_sessions(db: Session, user_id: int, *, except_id: int | None = None) -> None:
    now = dt.datetime.now(dt.timezone.utc)
    rows = db.scalars(
        select(UserLoginSession).where(
            UserLoginSession.user_id == user_id,
            UserLoginSession.revoked_at.is_(None),
        )
    ).all()
    for row in rows:
        if except_id is not None and row.id == except_id:
            continue
        row.revoked_at = now
        db.add(row)


def register_login_session(
    request: Request,
    db: Session,
    user: User,
    *,
    limit_device_type: bool = False,
) -> UserLoginSession:
    """Cria sessão rastreável e grava token no cookie de sessão Starlette."""
    raw = secrets.token_urlsafe(32)
    ua = (request.headers.get("user-agent") or "")[:512]
    now = dt.datetime.now(dt.timezone.utc)
    browser = _browser_token(request)
    browser_id = _hash_token(browser)
    # Serialize replacements for the same user on Postgres.
    db.execute(select(User.id).where(User.id == user.id).with_for_update())
    current = current_session_row(request, db, user)
    for old in list_active_sessions(db, user.id):
        if (
            old.browser_id == browser_id
            or (current is not None and old.id == current.id)
            or (limit_device_type and device_type(old.user_agent or "") == device_type(ua))
        ):
            old.revoked_at = now

    row = UserLoginSession(
        user_id=user.id,
        token_hash=_hash_token(raw),
        browser_id=browser_id,
        expires_at=_cookie_expiry(request) or now + dt.timedelta(seconds=SESSION_REMEMBER_SEC),
        user_agent=ua or None,
        ip_address=client_ip(request) or None,
        label=parse_ua_label(ua),
        last_seen_at=now,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    request.session[SESSION_COOKIE_KEY] = raw
    request.state.login_browser_cookie = browser
    return row


def current_session_row(request: Request, db: Session, user: User) -> UserLoginSession | None:
    raw = request.session.get(SESSION_COOKIE_KEY)
    if not isinstance(raw, str) or not raw:
        return None
    row = db.scalar(
        select(UserLoginSession).where(
            UserLoginSession.user_id == user.id,
            UserLoginSession.token_hash == _hash_token(raw),
        )
    )
    return row


def session_still_valid(request: Request, db: Session, user: User) -> bool:
    """False se o login_sid foi encerrado. Cookies legados (sem sid) seguem válidos."""
    raw = request.session.get(SESSION_COOKIE_KEY)
    if not isinstance(raw, str) or not raw:
        return True
    row = db.scalar(
        select(UserLoginSession).where(
            UserLoginSession.user_id == user.id,
            UserLoginSession.token_hash == _hash_token(raw),
        )
    )
    if row is None:
        return True
    # Atualiza last_seen no máx. a cada ~2 min (evita write em todo request)
    now = dt.datetime.now(dt.timezone.utc)
    if row.revoked_at is not None or (row.expires_at and _utc(row.expires_at) <= now):
        return False
    last = row.last_seen_at
    # Acompanha o prazo deslizante do cookie (renovado em refresh_session_ttl).
    cookie_exp = _cookie_expiry(request)
    expires_at = None
    if cookie_exp is not None and (
        row.expires_at is None or cookie_exp > _utc(row.expires_at) + dt.timedelta(seconds=60)
    ):
        expires_at = cookie_exp
    if expires_at is not None:
        row.expires_at = expires_at
    browser = _browser_token(request) if row.browser_id is None else None
    if browser is not None:
        row.browser_id = _hash_token(browser)
    if browser is not None or expires_at is not None or last is None or (now - _utc(last)).total_seconds() > 120:
        row.last_seen_at = now
        db.add(row)
        try:
            db.commit()
            if browser is not None:
                request.state.login_browser_cookie = browser
        except Exception:
            db.rollback()
    return True


def list_active_sessions(db: Session, user_id: int) -> list[UserLoginSession]:
    now = dt.datetime.now(dt.timezone.utc)
    return list(
        db.scalars(
            select(UserLoginSession)
            .where(
                UserLoginSession.user_id == user_id,
                UserLoginSession.revoked_at.is_(None),
                or_(
                    UserLoginSession.expires_at > now,
                    and_(
                        UserLoginSession.expires_at.is_(None),
                        UserLoginSession.created_at > now - dt.timedelta(seconds=SESSION_REMEMBER_SEC),
                    ),
                ),
            )
            .order_by(UserLoginSession.last_seen_at.desc().nulls_last(), UserLoginSession.id.desc())
        ).all()
    )


def revoke_session_by_id(
    db: Session, user: User, session_id: int
) -> tuple[bool, bool]:
    """(ok, was_current). was_current precisa logout do cookie."""
    row = db.get(UserLoginSession, session_id)
    if row is None or row.user_id != user.id:
        return False, False
    if row.revoked_at is None:
        row.revoked_at = dt.datetime.now(dt.timezone.utc)
        db.add(row)
        db.commit()
    return True, False


def session_dicts_for_profile(
    request: Request, db: Session, user: User
) -> list[dict[str, Any]]:
    current = current_session_row(request, db, user)
    current_id = current.id if current else None
    rows = list_active_sessions(db, user.id)
    out: list[dict[str, Any]] = []
    for row in rows:
        out.append(
            {
                "id": row.id,
                "label": row.label or parse_ua_label(row.user_agent or ""),
                "device_type": device_type(row.user_agent or ""),
                "ip": row.ip_address or "—",
                "last_seen": row.last_seen_at or row.created_at,
                "is_current": current_id is not None and row.id == current_id,
            }
        )
    if not any(s["is_current"] for s in out) and not getattr(request.state, "view_as_active", False):
        # Cookie legado sem registro — mostra sessão atual sintética
        ua = request.headers.get("user-agent") or ""
        out.insert(
            0,
            {
                "id": 0,
                "label": parse_ua_label(ua),
                "device_type": device_type(ua),
                "ip": client_ip(request) or "—",
                "last_seen": dt.datetime.now(dt.timezone.utc),
                "is_current": True,
            }
        )
    return sorted(out, key=lambda session: not session["is_current"])
