"""Controle da rodada de uma automação: quem ainda falta publicar (Redis).

Cada conta despachada vira um membro do ZSET, com score = quando a próxima tentativa
é esperada. A rodada seguinte só começa quando não falta ninguém. Se o Redis falhar,
tudo segue como antes (falha aberta).
"""
from __future__ import annotations

import logging
import time
from collections.abc import Mapping

log = logging.getLogger(__name__)

CYCLE_TTL_SEC = 48 * 3600
# Sem notícia por esse tempo além do previsto = tarefa perdida; não segura a automação.
CYCLE_GRACE_SEC = 45 * 60


def _pending_key(automation_id: int) -> str:
    return f"auto:cycle:{int(automation_id)}:pending"


def _tracked_key(automation_id: int) -> str:
    return f"auto:cycle:{int(automation_id)}:tracked"


def _member(cycle_id: str, account_id: int) -> str:
    return f"{cycle_id}:{int(account_id)}"


def start_cycle(client, automation_id: int, cycle_id: str, countdowns: Mapping[int, int]) -> bool:
    """Registra a rodada. Retorna False se não deu para acompanhar."""
    if client is None or not countdowns:
        return False
    now = time.time()
    try:
        pipe = client.pipeline()
        pipe.zadd(
            _pending_key(automation_id),
            {_member(cycle_id, acc): now + wait for acc, wait in countdowns.items()},
        )
        pipe.expire(_pending_key(automation_id), CYCLE_TTL_SEC)
        pipe.set(_tracked_key(automation_id), "1", ex=CYCLE_TTL_SEC)
        pipe.execute()
        return True
    except Exception as exc:
        log.warning("start_cycle falhou automation=%s: %s", automation_id, exc)
        return False


def is_waiting(client, automation_id: int, cycle_id: str | None, account_id: int) -> bool:
    """False se a conta já encerrou esta rodada (tarefa entregue em dobro pelo broker)."""
    if client is None or not cycle_id:
        return True
    try:
        if client.zscore(_pending_key(automation_id), _member(cycle_id, account_id)) is not None:
            return True
        return not client.exists(_tracked_key(automation_id))
    except Exception:
        return True


def postpone_account(
    client, automation_id: int | None, cycle_id: str | None, account_id: int, wait: float
) -> None:
    if client is None or not cycle_id or not automation_id:
        return
    try:
        client.zadd(
            _pending_key(automation_id),
            {_member(cycle_id, account_id): time.time() + max(0, wait)},
            xx=True,
        )
    except Exception as exc:
        log.warning("postpone_account falhou automation=%s: %s", automation_id, exc)


def finish_account(client, automation_id: int | None, cycle_id: str | None, account_id: int) -> None:
    if client is None or not cycle_id or not automation_id:
        return
    try:
        client.zrem(_pending_key(automation_id), _member(cycle_id, account_id))
    except Exception as exc:
        log.warning("finish_account falhou automation=%s: %s", automation_id, exc)


def remaining_accounts(client, automation_id: int) -> int:
    """Contas que ainda vão publicar na rodada atual."""
    if client is None:
        return 0
    key = _pending_key(automation_id)
    try:
        lost = client.zremrangebyscore(key, "-inf", time.time() - CYCLE_GRACE_SEC)
        if lost:
            log.warning("rodada automation=%s: %s conta(s) sem retorno, seguindo", automation_id, lost)
        return int(client.zcard(key) or 0)
    except Exception as exc:
        log.warning("remaining_accounts falhou automation=%s: %s", automation_id, exc)
        return 0
