"""TTL da sessão de login: 7 dias contados do último uso (para todos)."""
from __future__ import annotations

import time

from starlette.requests import Request

SESSION_REMEMBER_SEC = 60 * 60 * 24 * 7  # 7 dias
SESSION_SHORT_SEC = SESSION_REMEMBER_SEC  # sem a caixa também: 7 dias (12h derrubava demais)
_PENDING_REMEMBER_KEY = "pending_remember"
# Renova o prazo no máx. a cada 10 min (evita reescrever o registro em todo request).
_REFRESH_EVERY_SEC = 10 * 60


def set_pending_remember(request: Request, remember: bool) -> None:
    request.session[_PENDING_REMEMBER_KEY] = bool(remember)


def pop_pending_remember(request: Request) -> bool:
    return bool(request.session.pop(_PENDING_REMEMBER_KEY, False))


def apply_session_ttl(request: Request, *, remember: bool) -> None:
    ttl = SESSION_REMEMBER_SEC if remember else SESSION_SHORT_SEC
    request.session["auth_expires_at"] = time.time() + ttl
    request.session["remember_me"] = bool(remember)


def session_ttl_ok(request: Request) -> bool:
    """False se o prazo da sessão acabou (limpa e pede login de novo)."""
    raw = request.session.get("auth_expires_at")
    if raw is None:
        # Sessões antigas sem TTL: ainda válidas até o cookie do middleware.
        return True
    try:
        return float(raw) > time.time()
    except (TypeError, ValueError):
        return False


def refresh_session_ttl(request: Request) -> None:
    """Prazo deslizante: enquanto a pessoa usa o painel, a sessão não acaba."""
    raw = request.session.get("auth_expires_at")
    if raw is None:
        return
    try:
        current = float(raw)
    except (TypeError, ValueError):
        return
    ttl = SESSION_REMEMBER_SEC if request.session.get("remember_me") else SESSION_SHORT_SEC
    new_exp = time.time() + ttl
    if new_exp - current >= _REFRESH_EVERY_SEC:
        request.session["auth_expires_at"] = new_exp
