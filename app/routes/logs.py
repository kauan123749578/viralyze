"""Logs globais de publicação."""
from __future__ import annotations

import datetime as dt
import re
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.deps import get_current_user, get_effective_user
from app.templating import templates
from core.database import get_db
from models.models import Automation, InstagramAccount, PublishLog, User

router = APIRouter(prefix="/logs", tags=["logs"])
VISIBLE_ACCOUNT_STATUSES = ("active", "paused", "needs_login", "expired", "proxy_down", "banned")
PAGE_SIZE_DEFAULT = 5
PAGE_SIZE_MAX = 100


def _logs_visible_after(user: User) -> dt.datetime | None:
    """Cutoff da aba Logs — rank/insights ignoram este filtro."""
    return getattr(user, "logs_cleared_at", None)


@router.get("")
def user_logs(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_effective_user),
):
    status_filter = request.query_params.get("status", "").strip()
    account_param = request.query_params.get("account_id", "").strip()
    account_filter = None
    if len(account_param) <= 10 and account_param.isascii() and account_param.isdecimal():
        account_id = int(account_param)
        if 0 < account_id <= 2_147_483_647:
            account_filter = account_id
    q_raw = (request.query_params.get("q") or "").strip()
    q_search = q_raw[:120]
    try:
        page = max(1, int(request.query_params.get("page") or 1))
    except ValueError:
        page = 1
    try:
        per_page = int(request.query_params.get("per_page") or PAGE_SIZE_DEFAULT)
    except ValueError:
        per_page = PAGE_SIZE_DEFAULT
    per_page = max(PAGE_SIZE_DEFAULT, min(PAGE_SIZE_MAX, per_page))

    # "Limpar" só esconde. No "Ver como" o suporte sempre vê tudo.
    hidden_before = _logs_visible_after(user)
    view_as = bool(request.state.view_as_active)
    show_all = view_as or request.query_params.get("all") == "1"
    cleared_at = None if show_all else hidden_before
    watch = request.query_params.get("watch") == "1" and not view_as

    def _visible_logs(stmt):
        stmt = stmt.join(PublishLog.account).where(InstagramAccount.user_id == user.id)
        if cleared_at is not None:
            stmt = stmt.where(PublishLog.created_at > cleared_at)
        return stmt

    def _apply_filters(stmt):
        stmt = _visible_logs(stmt)
        if status_filter in ("success", "failed", "skipped"):
            stmt = stmt.where(PublishLog.status == status_filter)
        if account_filter is not None:
            stmt = stmt.where(PublishLog.account_id == account_filter)
        if q_search:
            term = q_search.lower()
            stmt = stmt.outerjoin(PublishLog.automation).where(
                or_(
                    func.lower(InstagramAccount.username).contains(term.removeprefix("@") or term, autoescape=True),
                    func.lower(Automation.name).contains(term, autoescape=True),
                    func.lower(PublishLog.error).contains(term, autoescape=True),
                    func.lower(PublishLog.content_type).contains(term, autoescape=True),
                )
            )
        return stmt

    # Capture the watch cursor before querying the page to catch new events during rendering.
    latest_id = db.scalar(_visible_logs(select(func.max(PublishLog.id)))) if watch else None
    total = int(db.scalar(_apply_filters(select(func.count(PublishLog.id)))) or 0)
    pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, pages)
    offset = (page - 1) * per_page

    newest_first = (PublishLog.created_at.desc(), PublishLog.id.desc())
    q = (
        _apply_filters(select(PublishLog))
        .options(selectinload(PublishLog.account), selectinload(PublishLog.automation))
        .order_by(*newest_first)
        .offset(offset)
        .limit(per_page)
    )

    logs = list(db.scalars(q).all())
    accounts = db.scalars(
        select(InstagramAccount)
        .where(
            InstagramAccount.user_id == user.id,
            or_(
                InstagramAccount.status.in_(VISIBLE_ACCOUNT_STATUSES),
                InstagramAccount.id == account_filter,
            ),
        )
        .order_by(InstagramAccount.username.asc())
    ).all()

    counts_q = _visible_logs(select(PublishLog.status, func.count(PublishLog.id))).group_by(PublishLog.status)
    counts = dict(db.execute(counts_q).all())
    total_events = sum(counts.values())
    hidden_events = 0
    if hidden_before is not None:
        hidden_events = int(
            db.scalar(
                select(func.count(PublishLog.id))
                .join(PublishLog.account)
                .where(InstagramAccount.user_id == user.id, PublishLog.created_at <= hidden_before)
            )
            or 0
        )
    latest_error = None
    if counts.get("failed"):
        latest_error = db.scalar(
            _visible_logs(select(PublishLog.error))
            .where(PublishLog.status == "failed")
            .order_by(*newest_first)
            .limit(1)
        )
    rate_limit = bool(re.search(r"(?:\(#4\)|\bcode\s*[:=]\s*4\b)", latest_error or "", re.I))

    pager = []
    previous = 0
    for number in sorted({1, pages, *range(max(1, page - 2), min(pages, page + 2) + 1)}):
        if number > previous + 1:
            pager.append(None)
        pager.append(number)
        previous = number
    filters = {
        "q": q_search,
        "status": status_filter,
        "account_id": account_filter,
        "per_page": per_page if per_page != PAGE_SIZE_DEFAULT else None,
        "watch": 1 if watch else None,
        "all": 1 if show_all and not view_as else None,
    }
    query = urlencode({key: value for key, value in filters.items() if value})

    return templates.TemplateResponse(
        "logs.html",
        {
            "request": request,
            "user": user,
            "logs": logs,
            "accounts": accounts,
            "status_filter": status_filter,
            "account_filter": account_filter,
            "q": q_search,
            "counts": counts,
            "total_events": total_events,
            "success_rate": counts.get("success", 0) * 100 / total_events if total_events else 0,
            "rate_limit": rate_limit,
            "logs_cleared_at": hidden_before,
            "hidden_events": hidden_events,
            "show_all": show_all,
            "offset": offset,
            "pager": pager,
            "page_url": "/logs?" + (query + "&" if query else "") + "page=",
            "watch": watch,
            "latest_id": latest_id or 0,
            "page": page,
            "per_page": per_page,
            "total": total,
            "pages": pages,
            "ok": request.query_params.get("ok"),
        },
    )


@router.post("/clear")
def clear_user_logs(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Limpa só a aba Logs — NÃO apaga PublishLog (rank e views permanecem)."""
    db_user = db.get(User, user.id)
    if db_user is not None:
        db_user.logs_cleared_at = dt.datetime.utcnow()
        db.commit()
    wants_json = "application/json" in (request.headers.get("accept") or "").lower()
    if wants_json or request.headers.get("x-requested-with") == "XMLHttpRequest":
        from fastapi.responses import JSONResponse

        return JSONResponse({"ok": True, "redirect": "/logs?ok=cleared"})
    return RedirectResponse(
        "/logs?ok=cleared",
        status_code=status.HTTP_303_SEE_OTHER,
    )
