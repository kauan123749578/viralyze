"""Login / Registro / Logout."""
from __future__ import annotations

import logging
import time

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.rate_limit import check_auth_rate_limit, clear_login_rate_limit
from app.security import decrypt_secret, verify_password
from app.security_http import ensure_csrf_token
from app.templating import templates
from app.utils.signup_requests import (
    create_signup_request,
    find_pending_signup,
    is_valid_email,
    normalize_email,
)
from app.utils.totp import verify_totp_code
from core.database import get_db
from models.models import User

router = APIRouter(tags=["auth"])
log = logging.getLogger(__name__)

_PENDING_USER_KEY = "pending_login_user_id"
_PENDING_EXPIRES_KEY = "pending_login_expires"
_PENDING_TTL_SEC = 300


def _auth_page_ctx(request: Request, **extra):
    ensure_csrf_token(request)
    ctx = {
        "request": request,
        "csrf_token": request.session.get("csrf_token", ""),
        "allow_registration": settings.allow_registration,
    }
    ctx.update(extra)
    return ctx


def _allows_multi_session(user: User) -> bool:
    """Owner sempre; demais só com flag allow_multi_session."""
    return bool(getattr(user, "is_owner", False)) or bool(
        getattr(user, "allow_multi_session", False)
    )


def _issue_exclusive_session(request: Request, db: Session, user: User) -> None:
    """Novo login: por padrão invalida sessões anteriores (anti-compartilhamento)."""
    if not _allows_multi_session(user):
        user.session_version = int(getattr(user, "session_version", 0) or 0) + 1
        db.add(user)
        db.commit()
        db.refresh(user)
    request.session.clear()
    request.session["user_id"] = user.id
    request.session["session_version"] = int(getattr(user, "session_version", 0) or 0)
    ensure_csrf_token(request)


def _clear_pending_login(request: Request) -> None:
    request.session.pop(_PENDING_USER_KEY, None)
    request.session.pop(_PENDING_EXPIRES_KEY, None)


def _set_pending_login(request: Request, user_id: int) -> None:
    request.session[_PENDING_USER_KEY] = int(user_id)
    request.session[_PENDING_EXPIRES_KEY] = time.time() + _PENDING_TTL_SEC


def _pending_login_user_id(request: Request) -> int | None:
    uid = request.session.get(_PENDING_USER_KEY)
    exp = request.session.get(_PENDING_EXPIRES_KEY)
    if uid is None or exp is None:
        return None
    try:
        if float(exp) < time.time():
            _clear_pending_login(request)
            return None
        return int(uid)
    except (TypeError, ValueError):
        _clear_pending_login(request)
        return None


SESSION_KICKED_MSG = (
    "Sua sessão foi encerrada porque alguém entrou nesta conta em outro dispositivo. "
    "Se não foi você, troque a senha no perfil."
)


async def _form_str(request: Request, key: str, default: str = "") -> str:
    """Lê campo do form. Preferência: request.form(); fallback: body urlencoded."""
    try:
        form = await request.form()
        raw = form.get(key)
        if raw is not None and not hasattr(raw, "filename"):
            val = str(raw)
            if val != "" or key in form:
                return val
    except Exception:
        pass
    try:
        from urllib.parse import parse_qs

        body = await request.body()
        if not body:
            return default
        parsed = parse_qs(body.decode("utf-8", errors="ignore"), keep_blank_values=True)
        vals = parsed.get(key) or []
        return str(vals[0]) if vals else default
    except Exception:
        return default


def _login_2fa_ctx(request: Request, db: Session, *, error: str | None = None) -> dict:
    uid = _pending_login_user_id(request)
    username = ""
    if uid:
        user = db.get(User, uid)
        if user:
            username = user.username
    return _auth_page_ctx(
        request,
        error=error,
        login_2fa=True,
        pending_username=username,
    )


@router.get("/login")
def login_page(request: Request, db: Session = Depends(get_db)):
    """Mostra login. Nunca redireciona pra / só por cookie — isso + DB down = loop."""
    uid = request.session.get("user_id")
    if uid and not _pending_login_user_id(request):
        try:
            user = db.get(User, int(uid))
            if user is not None and user.is_active:
                cookie_ver = request.session.get("session_version")
                db_ver = int(getattr(user, "session_version", 0) or 0)
                try:
                    ok_ver = int(cookie_ver) if cookie_ver is not None else 0
                except (TypeError, ValueError):
                    ok_ver = -1
                if ok_ver == db_ver or _allows_multi_session(user):
                    return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
        except Exception as exc:
            log.warning("login_page: sessão presente mas DB falhou — limpando cookie: %s", exc)
            try:
                db.rollback()
            except Exception:
                pass
        request.session.clear()

    if _pending_login_user_id(request):
        return templates.TemplateResponse(
            "login.html",
            _login_2fa_ctx(request, db),
        )

    error = None
    if (request.query_params.get("reason") or "").strip().lower() == "session":
        error = SESSION_KICKED_MSG
    return templates.TemplateResponse(
        "login.html",
        _auth_page_ctx(request, error=error),
    )


@router.get("/login/cancel-2fa")
def login_cancel_2fa(request: Request):
    _clear_pending_login(request)
    return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/login")
async def login(
    request: Request,
    db: Session = Depends(get_db),
):
    if _pending_login_user_id(request):
        return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)

    username = await _form_str(request, "username")
    password = await _form_str(request, "password")
    username_norm = username.strip().lower()
    allowed, retry_after = check_auth_rate_limit(
        request, action="login", username=username_norm
    )
    if not allowed:
        return templates.TemplateResponse(
            "login.html",
            _auth_page_ctx(
                request,
                error=(
                    f"Muitas tentativas. Aguarde {max(1, retry_after // 60)} min "
                    f"({retry_after}s) e tente de novo."
                ),
            ),
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
        )

    try:
        user = db.scalar(select(User).where(User.username == username_norm))
    except Exception as exc:
        log.warning("login DB erro: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        return templates.TemplateResponse(
            "login.html",
            _auth_page_ctx(
                request,
                error="Banco temporariamente indisponível. Tente de novo em alguns segundos.",
            ),
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if not user or not verify_password(password, user.password_hash) or not user.is_active:
        return templates.TemplateResponse(
            "login.html",
            _auth_page_ctx(request, error="Usuário ou senha inválidos."),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    if getattr(user, "is_demo", False):
        return templates.TemplateResponse(
            "login.html",
            _auth_page_ctx(request, error="Conta demo — só aparece no ranking (marketing)."),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    clear_login_rate_limit(request, username_norm)

    if bool(getattr(user, "totp_enabled", False)) and getattr(user, "encrypted_totp_secret", None):
        _set_pending_login(request, user.id)
        return templates.TemplateResponse(
            "login.html",
            _login_2fa_ctx(request, db),
            status_code=status.HTTP_200_OK,
        )

    _issue_exclusive_session(request, db, user)
    return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/login/2fa")
async def login_2fa(
    request: Request,
    db: Session = Depends(get_db),
):
    pending_id = _pending_login_user_id(request)
    if not pending_id:
        return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)

    totp_code = await _form_str(request, "totp_code")
    user = db.get(User, pending_id)
    if not user or not user.is_active or not getattr(user, "totp_enabled", False):
        _clear_pending_login(request)
        return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)

    secret = decrypt_secret(user.encrypted_totp_secret or "")
    if not secret or not verify_totp_code(secret, totp_code):
        return templates.TemplateResponse(
            "login.html",
            _login_2fa_ctx(request, db, error="Código 2FA inválido ou expirado."),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    clear_login_rate_limit(request, user.username)
    _clear_pending_login(request)
    _issue_exclusive_session(request, db, user)
    return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/register")
def register_page(request: Request):
    if not settings.allow_registration:
        return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        "register.html",
        _auth_page_ctx(request, error=None),
    )


@router.post("/register")
async def register(
    request: Request,
    db: Session = Depends(get_db),
):
    if not settings.allow_registration:
        return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)

    username = await _form_str(request, "username")
    email = await _form_str(request, "email")
    password = await _form_str(request, "password")
    password_confirm = await _form_str(request, "password_confirm")

    allowed, retry_after = check_auth_rate_limit(request, action="register")
    if not allowed:
        return templates.TemplateResponse(
            "register.html",
            _auth_page_ctx(
                request,
                error=f"Muitas tentativas de cadastro. Aguarde {retry_after}s.",
            ),
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
        )

    username_norm = username.strip().lower()
    email_norm = normalize_email(email)
    error: str | None = None

    if not username_norm or len(username_norm) < 3:
        error = "Informe um usuário com pelo menos 3 caracteres."
    elif not is_valid_email(email_norm):
        error = "Informe um e-mail válido (Gmail ou outro)."
    elif len(password) < 8:
        error = "A senha precisa ter pelo menos 8 caracteres."
    elif password != password_confirm:
        error = "As senhas não conferem."
    elif db.scalar(select(User).where(User.username == username_norm)) is not None:
        error = "Já existe um usuário com esse nome."
    elif db.scalar(select(User).where(User.email == email_norm)) is not None:
        error = "Este e-mail já está em uso."
    elif find_pending_signup(db, username=username_norm, email=email_norm):
        error = "Já há um pedido pendente com esse usuário ou e-mail. Aguarde a aprovação."

    if error:
        return templates.TemplateResponse(
            "register.html",
            _auth_page_ctx(request, error=error),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    create_signup_request(db, username=username_norm, email=email_norm, password=password)
    return templates.TemplateResponse(
        "register.html",
        _auth_page_ctx(
            request,
            signup_submitted=True,
            submitted_username=username_norm,
            submitted_email=email_norm,
        ),
    )


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/auth/google")
def google_oauth_removed(request: Request):
    return templates.TemplateResponse(
        "login.html",
        _auth_page_ctx(
            request,
            error="Login com Google foi desativado. Use usuário e senha.",
        ),
        status_code=status.HTTP_410_GONE,
    )


@router.get("/auth/google/callback")
def google_oauth_callback_removed(request: Request):
    return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)