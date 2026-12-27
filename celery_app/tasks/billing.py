"""Pausa periodicamente automações de usuários com plano/trial vencido."""
from __future__ import annotations

import logging

from sqlalchemy import distinct, select

from app.utils.automation_billing import pause_automations_for_billing
from app.utils.billing import is_panel_blocked
from celery_app.config import celery_app
from core.database import session_scope
from models.models import Automation, User

log = logging.getLogger(__name__)


@celery_app.task(name="celery_app.tasks.billing.pause_expired_plan_automations")
def pause_expired_plan_automations() -> dict:
    paused_users = 0
    paused_automations = 0
    with session_scope() as db:
        user_ids = db.scalars(
            select(distinct(Automation.user_id)).where(Automation.status == "active")
        ).all()
        if not user_ids:
            return {"paused_users": 0, "paused_automations": 0}
        users = db.scalars(select(User).where(User.id.in_(user_ids))).all()
        for user in users:
            if not is_panel_blocked(user):
                continue
            n = pause_automations_for_billing(db, user)
            if n:
                paused_users += 1
                paused_automations += n
                try:
                    from core.notifications import create_notification

                    create_notification(
                        user.id,
                        "Automações pausadas — plano vencido",
                        f"{n} automação(ões) foram pausadas porque seu plano venceu. Renove para voltar a publicar.",
                        kind="warning",
                    )
                except Exception:
                    log.exception("billing: falha ao notificar pausa user=%s", user.id)
    log.info(
        "pause_expired_plan_automations: %d usuário(s), %d automação(ões) pausada(s)",
        paused_users,
        paused_automations,
    )
    return {"paused_users": paused_users, "paused_automations": paused_automations}
