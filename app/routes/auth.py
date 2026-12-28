"""Login / Registro / Logout / Esqueci a senha."""
from __future__ import annotations

import datetime as dt
import logging
import secrets
import time

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.rate_limit import check_auth_rate_limit, clear_login_rate_limit
from app.security import decrypt_secret, hash_password, verify_password
from app.security_http import ensure_csrf_token
from app.templating import templates
from app.utils.account_activation import (
    PURPOSE_ACTIVATION,
    PURPOSE_RESET,
    complete_password_set,
    get_valid_token,
    hash_token,
    invalidate_unused_tokens,
    is_reserved_username,
    send_ready_email,
)
from app.utils.mail import email_configured, send_password_reset_email
from app.utils.session_ttl import (
    apply_session_ttl,
    pop_pending_remember,
    set_pending_remember,
)
from app.utils.signup_requests import (
    find_pending_signup,
    is_gmail_address,
    normalize_email,
)
from app.utils.totp import verify_totp_code
from app.utils.trial import (
    client_ip,
    start_free_trial,
)
from core.database import get_db
from models.models import PasswordResetToken, User, UserLoginSession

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


def _issue_login_session(
    request: Request, db: Session, user: User, *, remember: bool = False
) -> None:
    """Abre uma sessão sem desconectar o outro tipo de dispositivo."""
    # Preserva destino pós-login (checkout) — session.clear() apagava e 2FA ia pro dashboard.
    keep_next = request.session.get("post_login_next")
    keep_guest = request.session.get("billing_guest_external_ids")
    request.session.clear()
    if isinstance(keep_next, str) and keep_next.startswith("/billing/"):
        request.session["post_login_next"] = keep_next
    if isinstance(keep_guest, list):
        guest_ids = []
        for raw in keep_guest:
            ext = str(raw or "").strip()
            if ext and ext not in guest_ids:
                guest_ids.append(ext)
            if len(guest_ids) >= 20:
                break
        if guest_ids:
            request.session["billing_guest_external_ids"] = guest_ids
    request.session["user_id"] = user.id
    request.session["session_version"] = int(getattr(user, "session_version", 0) or 0)
    apply_session_ttl(request, remember=remember)
    ensure_csrf_token(request)
    try:
        from app.utils.login_sessions import register_login_session

        register_login_session(
            request,
            db,
            user,
            limit_device_type=not _allows_multi_session(user),
        )
    except Exception:
        db.rollback()
        log.exception("Falha ao registrar a sessão de login")


def _billing_next_from_request(request: Request, *, form_next: str = "") -> str | None:
    """Destino seguro pós-login (só /billing/...)."""
    from app.routes.billing import consume_post_login_next, guest_checkout_destination

    guest_dest = guest_checkout_destination(request)
    candidates = (
        guest_dest or "",
        consume_post_login_next(request),
        (form_next or "").strip(),
        (request.query_params.get("next") or "").strip(),
        (request.session.get("post_login_next") or ""),
    )
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.startswith("/billing/"):
            request.session.pop("post_login_next", None)
            return candidate
    return None


def _public_base(request: Request) -> str:
    base = (settings.public_base_url or "").rstrip("/")
    if base:
        return base
    return str(request.base_url).rstrip("/")


def _hash_reset_token(raw: str) -> str:
    return hash_token(raw)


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
                from app.utils.login_sessions import session_still_valid
                from app.utils.session_ttl import session_ttl_ok

                if (
                    (ok_ver == db_ver or _allows_multi_session(user))
                    and session_ttl_ok(request)
                    and session_still_valid(request, db, user)
                ):
                    qnext = (request.query_params.get("next") or "").strip()
                    dest = qnext if qnext.startswith("/billing/") else "/dashboard"
                    return RedirectResponse(dest, status_code=status.HTTP_303_SEE_OTHER)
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

    qnext = (request.query_params.get("next") or "").strip()
    if qnext.startswith("/billing/"):
        request.session["post_login_next"] = qnext

    error = None
    reason = (request.query_params.get("reason") or "").strip().lower()
    if reason == "session":
        error = SESSION_KICKED_MSG
    elif reason == "expired":
        error = "Sua sessão expirou. Entre de novo para continuar."
    elif reason == "reset_ok":
        error = None
    ok_msg = None
    if reason == "reset_ok":
        ok_msg = "Senha atualizada. Entre com a nova senha."
    return templates.TemplateResponse(
        "login.html",
        _auth_page_ctx(request, error=error, ok_msg=ok_msg),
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
    remember = (await _form_str(request, "remember")).strip().lower() in (
        "1",
        "on",
        "true",
        "yes",
    )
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
    if bool(getattr(user, "must_set_password", False)):
        return templates.TemplateResponse(
            "login.html",
            _auth_page_ctx(
                request,
                error=(
                    "Sua conta ainda não tem senha. Abra o e-mail de ativação "
                    "(Bem-vindo à ZayonFlow) ou peça o reenvio no suporte/admin."
                ),
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    clear_login_rate_limit(request, username_norm)

    if bool(getattr(user, "totp_enabled", False)) and getattr(user, "encrypted_totp_secret", None):
        _set_pending_login(request, user.id)
        set_pending_remember(request, remember)
        return templates.TemplateResponse(
            "login.html",
            _login_2fa_ctx(request, db),
            status_code=status.HTTP_200_OK,
        )

    form_next = (await _form_str(request, "next")).strip()
    _issue_login_session(request, db, user, remember=remember)
    request.session["promo_zayonotp"] = 1
    nxt = _billing_next_from_request(request, form_next=form_next)
    return RedirectResponse(nxt or "/dashboard", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/login/2fa")
async def login_2fa(
    request: Request,
    db: Session = Depends(get_db),
):
    pending_id = _pending_login_user_id(request)
    if not pending_id:
        return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)

    totp_code = await _form_str(request, "totp_code")
    form_next = (await _form_str(request, "next")).strip()
    user = db.get(User, pending_id)
    if not user or not user.is_active or not getattr(user, "totp_enabled", False):
        _clear_pending_login(request)
        return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)

    allowed, retry_after = check_auth_rate_limit(
        request, action="2fa", username=str(user.id)
    )
    if not allowed:
        _clear_pending_login(request)
        return templates.TemplateResponse(
            "login.html",
            _auth_page_ctx(
                request,
                error=f"Muitas tentativas. Aguarde {retry_after}s e entre de novo.",
            ),
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
        )

    secret = decrypt_secret(user.encrypted_totp_secret or "")
    if not secret or not verify_totp_code(secret, totp_code):
        return templates.TemplateResponse(
            "login.html",
            _login_2fa_ctx(request, db, error="Código 2FA inválido ou expirado."),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    clear_login_rate_limit(request, user.username)
    remember = pop_pending_remember(request)
    _clear_pending_login(request)
    _issue_login_session(request, db, user, remember=remember)
    request.session["promo_zayonotp"] = 1
    nxt = _billing_next_from_request(request, form_next=form_next)
    return RedirectResponse(nxt or "/dashboard", status_code=status.HTTP_303_SEE_OTHER)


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
    fingerprint = (await _form_str(request, "fp")).strip()[:128]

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
    ip = client_ip(request)
    error: str | None = None

    taken = (
        "Não foi possível criar a conta. Confira os dados ou entre se já tiver cadastro."
    )
    if not username_norm or len(username_norm) < 3:
        error = "Informe um usuário com pelo menos 3 caracteres."
    elif is_reserved_username(username_norm):
        error = taken
    elif not is_gmail_address(email_norm):
        error = "Use um Gmail válido (@gmail.com). Outros e-mails não são aceitos."
    elif len(password) < 8:
        error = "A senha precisa ter pelo menos 8 caracteres."
    elif password != password_confirm:
        error = "As senhas não conferem."
    elif db.scalar(select(User).where(User.username == username_norm)) is not None:
        error = taken
    elif db.scalar(select(User).where(User.email == email_norm)) is not None:
        error = taken
    elif find_pending_signup(db, username=username_norm, email=email_norm):
        error = taken

    if error:
        return templates.TemplateResponse(
            "register.html",
            _auth_page_ctx(request, error=error),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    user = User(
        username=username_norm,
        email=email_norm,
        password_hash=hash_password(password),
        session_version=0,
        signup_ip=ip or None,
        signup_fp_hash=fingerprint or None,
    )
    start_free_trial(user)
    db.add(user)
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        log.warning("register falhou: %s", exc)
        return templates.TemplateResponse(
            "register.html",
            _auth_page_ctx(
                request,
                error="Esse usuário ou Gmail já está em uso. Tente outro.",
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    db.refresh(user)

    _issue_login_session(request, db, user, remember=False)
    return RedirectResponse("/dashboard", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/forgot-password")
def forgot_password_page(request: Request):
    ensure_csrf_token(request)
    return templates.TemplateResponse(
        "forgot_password.html",
        _auth_page_ctx(request, error=None, ok_msg=None, smtp_ok=email_configured()),
    )


@router.post("/forgot-password")
async def forgot_password(request: Request, db: Session = Depends(get_db)):
    ensure_csrf_token(request)
    identifier = (await _form_str(request, "identifier")).strip()
    allowed, retry_after = check_auth_rate_limit(request, action="forgot")
    if not allowed:
        return templates.TemplateResponse(
            "forgot_password.html",
            _auth_page_ctx(
                request,
                error=f"Muitas tentativas. Aguarde {retry_after}s.",
                smtp_ok=email_configured(),
            ),
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
        )

    # Sempre a mesma resposta (não vaza se usuário/e-mail existe).
    ok_msg = (
        "Se encontrarmos uma conta com esse usuário ou e-mail, "
        "enviamos um link para redefinir a senha."
    )

    if not email_configured():
        return templates.TemplateResponse(
            "forgot_password.html",
            _auth_page_ctx(
                request,
                error="Recuperação de senha indisponível no momento. Fale com o suporte.",
                smtp_ok=False,
            ),
            status_code=503,
        )

    if len(identifier) < 3:
        return templates.TemplateResponse(
            "forgot_password.html",
            _auth_page_ctx(request, ok_msg=ok_msg, smtp_ok=True),
        )

    ident_lower = identifier.lower()
    email_norm = normalize_email(identifier) if "@" in identifier else ""
    user = db.scalar(
        select(User).where(
            or_(
                User.username == ident_lower,
                User.email == (email_norm or ident_lower),
            )
        )
    )
    if (
        user
        and user.is_active
        and not getattr(user, "is_demo", False)
        and (user.email or "").strip()
        and not bool(getattr(user, "must_set_password", False))
    ):
        raw = secrets.token_urlsafe(32)
        invalidate_unused_tokens(db, user.id, PURPOSE_RESET)
        token = PasswordResetToken(
            user_id=user.id,
            token_hash=_hash_reset_token(raw),
            purpose=PURPOSE_RESET,
            expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1),
        )
        db.add(token)
        db.commit()
        reset_url = f"{_public_base(request)}/reset-password?token={raw}"
        send_password_reset_email(
            to=user.email.strip(),
            username=user.username,
            reset_url=reset_url,
        )
    elif user and not (user.email or "").strip():
        log.info("forgot-password: user=%s sem e-mail cadastrado", user.id)

    return templates.TemplateResponse(
        "forgot_password.html",
        _auth_page_ctx(request, ok_msg=ok_msg, smtp_ok=True),
    )


@router.get("/reset-password")
def reset_password_page(request: Request, token: str = "", db: Session = Depends(get_db)):
    ensure_csrf_token(request)
    raw = (token or "").strip()
    if not raw:
        return RedirectResponse("/forgot-password", status_code=303)
    row = get_valid_token(db, raw, purpose=PURPOSE_RESET)
    if not row:
        return templates.TemplateResponse(
            "forgot_password.html",
            _auth_page_ctx(
                request,
                error="Link inválido ou expirado. Peça um novo.",
                smtp_ok=email_configured(),
            ),
            status_code=400,
        )
    return templates.TemplateResponse(
        "reset_password.html",
        _auth_page_ctx(request, error=None, token=raw),
    )


@router.post("/reset-password")
async def reset_password(request: Request, db: Session = Depends(get_db)):
    ensure_csrf_token(request)
    raw = (await _form_str(request, "token")).strip()
    password = await _form_str(request, "password")
    password_confirm = await _form_str(request, "password_confirm")

    row = get_valid_token(db, raw, purpose=PURPOSE_RESET)
    if not row:
        return templates.TemplateResponse(
            "forgot_password.html",
            _auth_page_ctx(
                request,
                error="Link inválido ou expirado. Peça um novo.",
                smtp_ok=email_configured(),
            ),
            status_code=400,
        )

    error = None
    if len(password) < 8:
        error = "A senha precisa ter pelo menos 8 caracteres."
    elif password != password_confirm:
        error = "As senhas não conferem."

    if error:
        return templates.TemplateResponse(
            "reset_password.html",
            _auth_page_ctx(request, error=error, token=raw),
            status_code=400,
        )

    user = db.get(User, row.user_id)
    if not user or not user.is_active:
        return templates.TemplateResponse(
            "forgot_password.html",
            _auth_page_ctx(
                request,
                error="Conta indisponível. Fale com o suporte.",
                smtp_ok=email_configured(),
            ),
            status_code=400,
        )

    complete_password_set(db, row, user, password)
    invalidate_unused_tokens(db, user.id, PURPOSE_RESET, except_id=row.id)
    db.commit()
    request.session.clear()
    return RedirectResponse("/login?reason=reset_ok", status_code=303)


@router.get("/activate-password")
def activate_password_page(request: Request, token: str = "", db: Session = Depends(get_db)):
    ensure_csrf_token(request)
    raw = (token or "").strip()
    if not raw:
        return RedirectResponse("/login", status_code=303)
    row = get_valid_token(db, raw, purpose=PURPOSE_ACTIVATION)
    if not row:
        return templates.TemplateResponse(
            "activate_password.html",
            _auth_page_ctx(
                request,
                error="Link de ativação inválido ou expirado. Peça um novo no suporte.",
                token="",
            ),
            status_code=400,
        )
    return templates.TemplateResponse(
        "activate_password.html",
        _auth_page_ctx(request, error=None, token=raw),
    )


@router.post("/activate-password")
async def activate_password(request: Request, db: Session = Depends(get_db)):
    ensure_csrf_token(request)
    raw = (await _form_str(request, "token")).strip()
    password = await _form_str(request, "password")
    password_confirm = await _form_str(request, "password_confirm")

    row = get_valid_token(db, raw, purpose=PURPOSE_ACTIVATION)
    if not row:
        return templates.TemplateResponse(
            "activate_password.html",
            _auth_page_ctx(
                request,
                error="Link de ativação inválido ou expirado.",
                token="",
            ),
            status_code=400,
        )

    error = None
    if len(password) < 8:
        error = "A senha precisa ter pelo menos 8 caracteres."
    elif password != password_confirm:
        error = "As senhas não conferem."
    if error:
        return templates.TemplateResponse(
            "activate_password.html",
            _auth_page_ctx(request, error=error, token=raw),
            status_code=400,
        )

    user = db.get(User, row.user_id)
    if not user or not user.is_active:
        return templates.TemplateResponse(
            "activate_password.html",
            _auth_page_ctx(request, error="Conta indisponível. Fale com o suporte.", token=""),
            status_code=400,
        )

    complete_password_set(db, row, user, password)
    try:
        send_ready_email(db, user, public_base=_public_base(request))
    except Exception as exc:
        log.warning("account ready email failed user=%s: %s", user.id, exc)
    db.commit()
    request.session.clear()
    return templates.TemplateResponse(
        "account_ready.html",
        _auth_page_ctx(request, username=user.username),
    )


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    user_id = request.session.get("user_id")
    raw_sid = request.session.get("login_sid")
    if user_id and isinstance(raw_sid, str) and raw_sid:
        from app.utils.login_sessions import _hash_token

        row = db.scalar(
            select(UserLoginSession).where(
                UserLoginSession.user_id == int(user_id),
                UserLoginSession.token_hash == _hash_token(raw_sid),
                UserLoginSession.revoked_at.is_(None),
            )
        )
        if row is not None:
            row.revoked_at = dt.datetime.now(dt.timezone.utc)
            db.add(row)
            db.commit()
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
