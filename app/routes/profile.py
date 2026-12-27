"""Perfil do usuário do painel (SaaS)."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.deps import get_auth_user, get_current_user
from app.security import decrypt_secret, encrypt_secret, hash_password, verify_password
from app.utils.account_activation import _USER_RE
from app.utils.account_health import VISIBLE_ACCOUNT_STATUSES
from app.utils.account_limits import account_limit_label, resolve_account_limit
from app.utils.signup_requests import find_pending_signup
from app.utils.login_sessions import (
    register_login_session,
    revoke_all_sessions,
    revoke_session_by_id,
    session_dicts_for_profile,
)
from app.utils.totp import (
    TotpError,
    generate_totp_secret,
    totp_provisioning_uri,
    verify_totp_code,
)
from app.templating import templates
from core.database import get_db
from core.notification_prefs import get_notification_prefs, prefs_from_form, save_notification_prefs
from core.storage import get_storage
from core.webpush import vapid_configured
from models.models import InstagramAccount, PushSubscription, User, UserLoginSession

router = APIRouter(prefix="/perfil", tags=["perfil"])

_AVATAR_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def _profile_context(
    request: Request,
    user: User,
    db: Session,
    *,
    error: str | None = None,
    ok: str | None = None,
) -> dict:
    push_subscribed = (
        db.scalar(
            select(func.count())
            .select_from(PushSubscription)
            .where(PushSubscription.user_id == user.id)
        )
        or 0
    ) > 0
    setup_secret = request.session.get("totp_setup_secret") if request else None
    setup_uri = ""
    if setup_secret:
        try:
            setup_uri = totp_provisioning_uri(
                setup_secret, account_name=user.username, issuer="zayonflow"
            )
        except TotpError:
            setup_secret = None

    ig_count = (
        db.scalar(
            select(func.count())
            .select_from(InstagramAccount)
            .where(
                InstagramAccount.user_id == user.id,
                InstagramAccount.status.in_(VISIBLE_ACCOUNT_STATUSES),
            )
        )
        or 0
    )
    limit = resolve_account_limit(user)

    return {
        "request": request,
        "user": user,
        "error": error,
        "ok": ok,
        "vapid_ready": vapid_configured(),
        "push_subscribed": push_subscribed,
        "notification_prefs": get_notification_prefs(user),
        "totp_enabled": bool(getattr(user, "totp_enabled", False)),
        "totp_setup_secret": setup_secret,
        "totp_setup_uri": setup_uri,
        "login_sessions": session_dicts_for_profile(request, db, user),
        "ig_count": int(ig_count),
        "account_limit": limit,
        "account_limit_label": account_limit_label(limit),
        "has_avatar": bool(getattr(user, "avatar_key", None)),
    }


@router.get("")
def profile_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    ok_key = request.query_params.get("ok")
    ok_msg = {
        "notificacoes": "Preferências de notificação salvas!",
        "perfil": "Perfil atualizado com sucesso!",
        "senha": "Senha alterada. Outras sessões foram desconectadas.",
        "2fa_on": "2FA ativado — todo login pedirá o código do autenticador.",
        "2fa_off": "2FA desativado.",
        "avatar_removido": "Foto de perfil removida.",
        "avatar": "Foto de perfil atualizada.",
        "usuario": "Usuário atualizado. O ranking e o login passam a usar este @.",
        "sessao": "Sessão encerrada.",
        "sessoes": "Outras sessões foram encerradas.",
    }.get(ok_key or "")
    return templates.TemplateResponse(
        "profile.html",
        _profile_context(request, user, db, ok=ok_msg or None),
    )


@router.post("")
async def profile_update(
    request: Request,
    display_name: str = Form(""),
    avatar: UploadFile | None = File(None),
    current_password: str = Form(""),
    new_password: str = Form(""),
    new_password_confirm: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    error: str | None = None
    password_changed = False
    if new_password or new_password_confirm:
        if not current_password:
            error = "Informe a senha atual para definir uma nova senha."
        elif not verify_password(current_password, user.password_hash):
            error = "Senha atual incorreta."
        elif len(new_password) < 8:
            error = "A nova senha precisa ter pelo menos 8 caracteres."
        elif new_password != new_password_confirm:
            error = "As senhas não conferem."

    avatar_error: str | None = None
    new_avatar_key: str | None = None
    if not error and avatar and avatar.filename:
        new_avatar_key, avatar_error = _store_user_avatar(user, avatar)

    if error or avatar_error:
        return templates.TemplateResponse(
            "profile.html",
            _profile_context(request, user, db, error=error or avatar_error),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    user.display_name = display_name.strip() or None

    if new_password:
        user.password_hash = hash_password(new_password)
        user.session_version = int(getattr(user, "session_version", 0) or 0) + 1
        password_changed = True

    if new_avatar_key:
        old_key = user.avatar_key
        user.avatar_key = new_avatar_key
        if old_key and old_key != new_avatar_key:
            try:
                get_storage().delete(old_key)
            except Exception:
                pass

    db.commit()
    db.refresh(user)

    if password_changed:
        request.session["session_version"] = int(user.session_version or 0)
        request.session["user_id"] = user.id
        try:
            revoke_all_sessions(db, user.id)
            db.commit()
            register_login_session(request, db, user, revoke_others=False)
        except Exception:
            pass
        return RedirectResponse("/perfil?ok=senha", status_code=303)

    return RedirectResponse("/perfil?ok=perfil", status_code=303)


def normalize_panel_username(raw: str) -> str:
    return (raw or "").strip().lstrip("@").lower()


@router.post("/usuario")
def profile_username(
    request: Request,
    username: str = Form(""),
    current_password: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    username_norm = normalize_panel_username(username)
    error: str | None = None
    if not current_password or not verify_password(current_password, user.password_hash):
        error = "Informe a senha atual para trocar o usuário."
    elif not _USER_RE.fullmatch(username_norm):
        error = "Use de 3 a 30 caracteres: letras minúsculas, números ou _."
    elif username_norm != user.username:
        taken = db.scalar(select(User.id).where(User.username == username_norm, User.id != user.id))
        if taken is not None:
            error = "Já existe um usuário com esse nome."
        elif find_pending_signup(db, username=username_norm, email=""):
            error = "Esse usuário está reservado em um cadastro pendente."
    if error:
        return templates.TemplateResponse(
            "profile.html",
            _profile_context(request, user, db, error=error),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    if username_norm != user.username:
        user.username = username_norm
        db.commit()
    return RedirectResponse("/perfil?ok=usuario", status_code=303)


def _store_user_avatar(user: User, avatar: UploadFile) -> tuple[str | None, str | None]:
    ext = Path(avatar.filename or "").suffix.lower() or ".jpg"
    if ext not in _AVATAR_EXTS:
        return None, "Use foto .jpg, .png ou .webp."
    try:
        try:
            avatar.file.seek(0)
        except Exception:
            pass
        storage = get_storage()
        key = f"avatars/user/{user.id}{ext}"
        if hasattr(storage, "save_at_key"):
            saved = storage.save_at_key(
                key,
                avatar.file,
                content_type={
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".png": "image/png",
                    ".webp": "image/webp",
                }.get(ext, "image/jpeg"),
            )
        else:
            saved = storage.save(avatar.file, suggested_ext=ext)
        return saved, None
    except Exception:
        return None, "Não deu para salvar a foto. Tente outra imagem."


def _apply_user_avatar(db: Session, user: User, new_avatar_key: str) -> None:
    old_key = user.avatar_key
    user.avatar_key = new_avatar_key
    db.commit()
    if old_key and old_key != new_avatar_key:
        try:
            get_storage().delete(old_key)
        except Exception:
            pass


@router.post("/avatar")
async def profile_avatar_upload(
    request: Request,
    avatar: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if not avatar or not avatar.filename:
        return templates.TemplateResponse(
            "profile.html",
            _profile_context(request, user, db, error="Escolha uma foto .jpg, .png ou .webp."),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    new_avatar_key, avatar_error = _store_user_avatar(user, avatar)
    if avatar_error or not new_avatar_key:
        return templates.TemplateResponse(
            "profile.html",
            _profile_context(request, user, db, error=avatar_error or "Não deu para salvar a foto."),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    _apply_user_avatar(db, user, new_avatar_key)
    return RedirectResponse("/perfil?ok=avatar#perfil-hero", status_code=303)


@router.post("/avatar/remover")
def profile_avatar_remove(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    old_key = getattr(user, "avatar_key", None)
    if old_key:
        user.avatar_key = None
        db.add(user)
        db.commit()
        try:
            get_storage().delete(old_key)
        except Exception:
            pass
    return RedirectResponse("/perfil?ok=avatar_removido#perfil-hero", status_code=303)


@router.post("/sessoes/{session_id}/encerrar")
def profile_session_revoke(
    session_id: int,
    request: Request,
    db: Session = Depends(get_db),
    auth_user: User = Depends(get_auth_user),
):
    """Encerra uma sessão. Se for a atual, faz logout."""
    from app.utils.login_sessions import current_session_row

    current = current_session_row(request, db, auth_user)
    if session_id <= 0:
        return RedirectResponse("/perfil#sessoes", status_code=303)

    row = db.get(UserLoginSession, session_id)
    if row is None or row.user_id != auth_user.id:
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")

    is_current = current is not None and current.id == row.id
    ok, _ = revoke_session_by_id(db, auth_user, session_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")

    if is_current:
        request.session.clear()
        return RedirectResponse("/login?reason=session", status_code=303)
    return RedirectResponse("/perfil?ok=sessao#sessoes", status_code=303)


@router.post("/sessoes/encerrar-outras")
def profile_sessions_revoke_others(
    request: Request,
    db: Session = Depends(get_db),
    auth_user: User = Depends(get_auth_user),
):
    from app.utils.login_sessions import current_session_row

    current = current_session_row(request, db, auth_user)
    except_id = current.id if current else None
    revoke_all_sessions(db, auth_user.id, except_id=except_id)
    # Também sobe session_version se não for multi — invalida cookies legados
    allow_multi = bool(getattr(auth_user, "is_owner", False)) or bool(
        getattr(auth_user, "allow_multi_session", False)
    )
    if not allow_multi:
        auth_user.session_version = int(getattr(auth_user, "session_version", 0) or 0) + 1
        db.add(auth_user)
        request.session["session_version"] = int(auth_user.session_version or 0)
    db.commit()
    return RedirectResponse("/perfil?ok=sessoes#sessoes", status_code=303)


@router.post("/notificacoes")
def profile_notifications_save(
    request: Request,
    enabled: str = Form(""),
    publish: str = Form(""),
    account_offline: str = Form(""),
    errors: str = Form(""),
    desktop: str = Form(""),
    publish_title: str = Form("{label} publicado"),
    publish_body: str = Form(""),
    publish_show_username: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    save_notification_prefs(
        db,
        user,
        prefs_from_form(
            enabled=enabled,
            publish=publish,
            account_offline=account_offline,
            errors=errors,
            desktop=desktop,
            publish_show_username=publish_show_username,
            publish_title=publish_title,
            publish_body=publish_body,
        ),
    )
    return RedirectResponse("/perfil?ok=notificacoes", status_code=303)


@router.post("/2fa/start")
def profile_2fa_start(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if bool(getattr(user, "totp_enabled", False)):
        raise HTTPException(status_code=400, detail="2FA já está ativo.")
    request.session["totp_setup_secret"] = generate_totp_secret()
    return RedirectResponse("/perfil#seguranca-2fa", status_code=303)


@router.post("/2fa/enable")
def profile_2fa_enable(
    request: Request,
    totp_code: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    secret = str(request.session.pop("totp_setup_secret", "") or "")
    if not secret:
        return templates.TemplateResponse(
            "profile.html",
            _profile_context(
                request,
                user,
                db,
                error="Sessão de configuração expirou. Clique em Gerar chave 2FA de novo.",
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    if not verify_totp_code(secret, totp_code):
        request.session["totp_setup_secret"] = secret
        return templates.TemplateResponse(
            "profile.html",
            _profile_context(request, user, db, error="Código inválido. Tente o código atual do app."),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    user.encrypted_totp_secret = encrypt_secret(secret)
    user.totp_enabled = True
    db.commit()
    return RedirectResponse("/perfil?ok=2fa_on#seguranca-2fa", status_code=303)


@router.post("/2fa/disable")
def profile_2fa_disable(
    request: Request,
    current_password: str = Form(""),
    totp_code: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if not verify_password(current_password, user.password_hash):
        return templates.TemplateResponse(
            "profile.html",
            _profile_context(request, user, db, error="Senha atual incorreta."),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    secret = decrypt_secret(user.encrypted_totp_secret or "")
    if not secret or not verify_totp_code(secret, totp_code):
        return templates.TemplateResponse(
            "profile.html",
            _profile_context(request, user, db, error="Código 2FA inválido."),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    user.totp_enabled = False
    user.encrypted_totp_secret = None
    db.commit()
    return RedirectResponse("/perfil?ok=2fa_off#seguranca-2fa", status_code=303)
