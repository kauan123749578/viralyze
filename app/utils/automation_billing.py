"""Pausa automações quando o plano/trial do dono vence; retoma ao renovar."""
from __future__ import annotations

import datetime as dt
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.utils.calendar_schedule import next_calendar_run, parse_calendar_days
from models.models import Automation, User

log = logging.getLogger(__name__)


def pause_automations_for_billing(db: Session, user: User) -> int:
    """Pausa toda automação ativa do usuário. Marca billing_paused p/ retomar sozinha depois."""
    rows = db.scalars(
        select(Automation).where(Automation.user_id == user.id, Automation.status == "active")
    ).all()
    for a in rows:
        a.status = "paused"
        a.billing_paused = True
    if rows:
        log.info("billing: %d automação(ões) pausada(s) por plano vencido user=%s", len(rows), user.id)
    return len(rows)


def _next_run_for_resume(automation: Automation) -> dt.datetime:
    if automation.schedule_type == "calendar":
        days = parse_calendar_days(automation.calendar_days or "[]")
        nxt = next_calendar_run(days, automation.calendar_time or "")
        return nxt or dt.datetime.utcnow()
    return dt.datetime.utcnow()


def resume_billing_paused_automations(db: Session, user: User) -> int:
    """Reativa automações que foram pausadas por vencimento, ao renovar o plano."""
    rows = db.scalars(
        select(Automation).where(
            Automation.user_id == user.id,
            Automation.status == "paused",
            Automation.billing_paused.is_(True),
        )
    ).all()
    for a in rows:
        a.status = "active"
        a.billing_paused = False
        a.next_run_at = _next_run_for_resume(a)
    if rows:
        log.info("billing: %d automação(ões) retomada(s) após renovar plano user=%s", len(rows), user.id)
    return len(rows)
