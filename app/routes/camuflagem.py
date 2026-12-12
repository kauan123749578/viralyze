"""Camuflagem — ferramenta para usuários autenticados (processamento no browser)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse

from app.deps import get_current_user
from models.models import User

router = APIRouter(prefix="/camuflagem", tags=["camuflagem"])


@router.get("")
def camuflagem_page(user: User = Depends(get_current_user)):  # noqa: ARG001
    return RedirectResponse(url="/automations", status_code=302)
