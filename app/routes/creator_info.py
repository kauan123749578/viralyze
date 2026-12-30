"""Zayon Creator — página que apresenta o criador de contas (exclusivo do plano Creator)."""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, Request

from app.config import settings
from app.deps import get_current_user
from app.templating import templates
from app.utils.trial import trial_or_plan_expired
from models.models import User

router = APIRouter(tags=["creator"])


@router.get("/creator")
def creator_page(request: Request, user: User = Depends(get_current_user)):
    plan = (getattr(user, "plan_id", None) or "free").strip().lower()
    staff = bool(getattr(user, "is_owner", False)) or bool(getattr(user, "is_admin", False))
    has_creator = staff or (plan == "creator" and not trial_or_plan_expired(user))
    phone = "".join(c for c in settings.support_whatsapp if c.isascii() and c.isdigit())
    msg = (
        "Oi! Tenho o plano Creator e quero receber o Zayon Creator."
        if has_creator
        else "Oi! Quero saber mais sobre o Zayon Creator (plano Creator)."
    )
    return templates.TemplateResponse(
        "creator.html",
        {
            "request": request,
            "user": user,
            "has_creator": has_creator,
            "creator_support_url": f"https://wa.me/{phone}?text={quote(msg)}" if phone else "",
        },
        headers={"Cache-Control": "private, no-store"},
    )
