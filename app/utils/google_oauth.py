"""Google OAuth (Authorization Code) para login / criar conta."""
from __future__ import annotations

import logging
import re
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.security import hash_password
from models.models import User

log = logging.getLogger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"


def google_redirect_uri(request: Request) -> str:
    explicit = (settings.google_redirect_uri or "").strip()
    if explicit:
        return explicit
    base = (settings.public_base_url or "").strip().rstrip("/")
    if base:
        return f"{base}/auth/google/callback"
    return str(request.base_url).rstrip("/") + "/auth/google/callback"


def build_authorize_url(request: Request, *, state: str) -> str:
    params = {
        "client_id": settings.google_client_id.strip(),
        "redirect_uri": google_redirect_uri(request),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "access_type": "online",
        "prompt": "select_account",
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def exchange_code(request: Request, code: str) -> dict[str, Any]:
    data = {
        "code": code,
        "client_id": settings.google_client_id.strip(),
        "client_secret": settings.google_client_secret.strip(),
        "redirect_uri": google_redirect_uri(request),
        "grant_type": "authorization_code",
    }
    with httpx.Client(timeout=20.0) as client:
        token_res = client.post(GOOGLE_TOKEN_URL, data=data)
        token_res.raise_for_status()
        tokens = token_res.json()
        access = tokens.get("access_token")
        if not access:
            raise RuntimeError("Google não retornou access_token")
        info_res = client.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access}"},
        )
        info_res.raise_for_status()
        return info_res.json()


def _username_from_email(db: Session, email: str) -> str:
    local = (email or "").split("@", 1)[0].lower()
    base = re.sub(r"[^a-z0-9._]", "", local)[:20] or "user"
    if len(base) < 3:
        base = (base + "usr")[:3]
    candidate = base
    n = 0
    while db.scalar(select(User).where(User.username == candidate)) is not None:
        n += 1
        candidate = f"{base}{n}"[:255]
    return candidate


def find_or_prepare_google_user(
    db: Session,
    *,
    sub: str,
    email: str | None,
    name: str | None,
    allow_create: bool,
) -> tuple[User | None, str | None, bool]:
    """Retorna (user, error, created). Cria só se allow_create."""
    sub = (sub or "").strip()
    if not sub:
        return None, "Conta Google inválida (sem id).", False

    user = db.scalar(select(User).where(User.google_sub == sub))
    email_norm = (email or "").strip().lower() or None

    if user is None and email_norm:
        by_email = db.scalar(select(User).where(User.email == email_norm))
        if by_email is not None:
            by_email.google_sub = sub
            if name and not by_email.display_name:
                by_email.display_name = name.strip()[:255]
            db.add(by_email)
            db.commit()
            db.refresh(by_email)
            user = by_email

    if user is not None:
        if not user.is_active:
            return None, "Esta conta está desativada.", False
        if getattr(user, "is_demo", False):
            return None, "Conta demo — só aparece no ranking (marketing).", False
        return user, None, False

    if not allow_create:
        return None, "Conta Google não encontrada. Crie sua conta com um convite.", False

    if not email_norm:
        return None, "O Google não enviou e-mail. Libere o e-mail na conta Google.", False

    username = _username_from_email(db, email_norm)
    user = User(
        username=username,
        password_hash=hash_password(secrets.token_urlsafe(48)),
        email=email_norm,
        google_sub=sub,
        display_name=(name or "").strip()[:255] or None,
        account_limit=settings.default_account_limit,
        session_version=0,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    log.info("google oauth: criada conta @%s (sub=%s…)", username, sub[:8])
    return user, None, True
