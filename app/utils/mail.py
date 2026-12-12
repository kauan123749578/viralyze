"""Envio de e-mail transacional (SMTP)."""
from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from app.config import settings

log = logging.getLogger(__name__)


def smtp_configured() -> bool:
    return bool(
        settings.smtp_host.strip()
        and settings.smtp_from.strip()
        and settings.smtp_user.strip()
        and settings.smtp_password.strip()
    )


def send_email(*, to: str, subject: str, body_text: str, body_html: str | None = None) -> bool:
    to_addr = (to or "").strip()
    if not to_addr:
        return False
    if not smtp_configured():
        log.warning("SMTP não configurado — e-mail não enviado para %s", to_addr)
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_from.strip()
    msg["To"] = to_addr
    msg.set_content(body_text)
    if body_html:
        msg.add_alternative(body_html, subtype="html")

    host = settings.smtp_host.strip()
    port = int(settings.smtp_port or 587)
    user = settings.smtp_user.strip()
    password = settings.smtp_password

    try:
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            if settings.smtp_use_tls:
                smtp.starttls()
            if user:
                smtp.login(user, password)
            smtp.send_message(msg)
        return True
    except Exception as exc:
        log.warning("Falha ao enviar e-mail para %s: %s", to_addr, exc)
        return False


def send_signup_approved_email(*, to: str, username: str, login_url: str) -> bool:
    subject = "Sua conta zayonflow foi aprovada"
    body = (
        f"Olá!\n\n"
        f"Seu pedido de acesso ao zayonflow foi aprovado.\n"
        f"Usuário: {username}\n\n"
        f"Entre em: {login_url}\n\n"
        f"Ative o 2FA no perfil após o primeiro login para proteger sua conta.\n"
    )
    html = (
        f"<p>Olá!</p>"
        f"<p>Seu pedido de acesso ao <strong>zayonflow</strong> foi <strong>aprovado</strong>.</p>"
        f"<p>Usuário: <code>{username}</code></p>"
        f'<p><a href="{login_url}">Entrar no painel</a></p>'
        f"<p>Recomendamos ativar o 2FA em Minha conta após o primeiro login.</p>"
    )
    return send_email(to=to, subject=subject, body_text=body, body_html=html)