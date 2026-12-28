"""Chaves de acesso do Zayon Creator (IGC-...) geradas pelo painel admin.

Mesmo formato e assinatura do creator_core/access.py do Zayon Creator: a chave é
validada offline no PC do cliente (HMAC-SHA256), por isso o segredo daqui precisa
ser IDÊNTICO ao do exe (variável CREATOR_ACCESS_SECRET no servidor).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

from app.config import settings

KEY_PREFIX = "IGC"
MAX_DAYS = 365
MAX_BATCH = 50


def _secret() -> str:
    return (settings.creator_access_secret or "").strip()


def creator_keys_configured() -> bool:
    return bool(_secret())


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(payload_b64: str) -> str:
    sig = hmac.new(_secret().encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return _b64url_encode(sig)


def generate_creator_key(days: int, expires_at: float | None = None) -> tuple[str, str, int]:
    """Retorna (chave, key_id, dias). Dias contam a partir do 1º login do cliente.

    expires_at (timestamp UTC): data final fixa (ex.: fim do plano pago). O Creator
    novo para na data que vier primeiro; o antigo ignora e usa só os dias.
    """
    if not creator_keys_configured():
        raise RuntimeError("CREATOR_ACCESS_SECRET não configurado")
    days = max(1, min(MAX_DAYS, int(days)))
    kid = secrets.token_hex(4)
    payload: dict = {"kid": kid, "days": days, "iat": int(time.time()), "v": 1}
    if expires_at:
        payload["exp"] = int(expires_at)
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    return f"{KEY_PREFIX}-{payload_b64}.{_sign(payload_b64)}", kid, days


def verify_creator_key(raw: str) -> dict | None:
    """Confere assinatura (uso em testes/diagnóstico). None se inválida."""
    s = (raw or "").strip()
    if s.upper().startswith(f"{KEY_PREFIX}-"):
        s = s[len(KEY_PREFIX) + 1:]
    if "." not in s or not creator_keys_configured():
        return None
    payload_b64, sig = s.rsplit(".", 1)
    if not hmac.compare_digest(_sign(payload_b64), sig):
        return None
    try:
        return json.loads(_b64url_decode(payload_b64))
    except Exception:
        return None
