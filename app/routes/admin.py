"""Painel administrativo — lista de usuários com privacidade do owner."""
from __future__ import annotations

import datetime as dt
import random
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.deps import get_admin_user, get_owner_user, get_auth_user
from app.utils.account_limits import resolve_account_limit
from app.utils.account_health import VISIBLE_ACCOUNT_STATUSES
from app.templating import templates
from app.config import settings
from app.utils.invite_codes import (
    create_invite,
    deactivate_invite,
    delete_invites,
    invite_is_exhausted,
    invite_public_url,
    list_invites,
)
from app.utils.creator_keys import MAX_BATCH, MAX_DAYS, creator_keys_configured, generate_creator_key
from app.utils.mail import email_configured, send_signup_approved_email
from app.utils.signup_requests import approve_signup_request, list_pending_signup_requests, reject_signup_request
from app.utils.timezone import BRT, to_brt
from app.utils.trial import trial_or_plan_expired
from core.database import get_db
from models.models import (
    Automation,
    CreatorAccessKey,
    EmailDeliveryLog,
    InstagramAccount,
    InviteCode,
    PlanPayment,
    SignupRequest,
    User,
    UserMetaApp,
    automation_accounts,
)
from app.utils.demo_users import (
    MAX_DEMO_POSTS_TODAY,
    boost_demo_posts,
    clear_rank_cache,
    delete_all_demo_users,
    delete_demo_user,
    list_demo_users_with_posts,
    make_demo_user,
    set_demo_avatar,
    set_demo_posts_today,
    update_demo_profile,
)

router = APIRouter(prefix="/admin", tags=["admin"])


def _is_owner(user: User) -> bool:
    return bool(getattr(user, "is_owner", False))


def _is_owner_private(user: User) -> bool:
    return bool(getattr(user, "owner_private", False))


def _admin_can_see(viewer: User, target: User) -> bool:
    """Owner vê todos; outros admins não veem Owner nem usuários Meu (owner_private)."""
    if _is_owner(viewer):
        return True
    if _is_owner(target):
        return False
    return not _is_owner_private(target)


def _admin_can_moderate(viewer: User, target: User) -> bool:
    """Ban/excluir: visível para o admin, mas nunca owner, self ou usuários Meu (para não-owner)."""
    if target.id == viewer.id:
        return False
    if _is_owner(target):
        return False
    if not _admin_can_see(viewer, target):
        return False
    if _is_owner_private(target) and not _is_owner(viewer):
        return False
    return True


def _require_visible(viewer: User, target: User | None) -> User:
    if not target:
        raise HTTPException(status_code=404, detail="Usuário não encontrado")
    if not _admin_can_see(viewer, target):
        raise HTTPException(status_code=404, detail="Usuário não encontrado")
    return target


ADMIN_PAGE_SIZES = (10, 25, 50, 100)
ADMIN_TABS = ("todos", "pagantes", "free", "banidos")
PAID_PLAN_IDS = ("pro", "master", "creator")


def _admin_tab_match(tab: str, u: User) -> bool:
    if tab == "banidos":
        return not u.is_active
    if tab == "pagantes":
        return u.is_active and (u.plan_id or "free") in PAID_PLAN_IDS
    if tab == "free":
        return u.is_active and (u.plan_id or "free") not in PAID_PLAN_IDS
    return True


def _count_by_user(db: Session, column, user_col, *where) -> dict[int, int]:
    stmt = select(user_col, func.count(column)).group_by(user_col)
    if where:
        stmt = stmt.where(*where)
    return {int(uid): int(n) for uid, n in db.execute(stmt).all() if uid is not None}


def _last_admin_payments(db: Session, user_ids: list[int]) -> dict[int, PlanPayment]:
    """Última cobrança de plano por usuário; uma paga vale mais que um PIX novo em aberto."""
    if not user_ids:
        return {}
    ranked = (
        select(
            PlanPayment.id,
            func.row_number().over(
                partition_by=PlanPayment.user_id,
                order_by=(
                    PlanPayment.paid.desc(),
                    func.coalesce(PlanPayment.paid_at, PlanPayment.created_at).desc(),
                    PlanPayment.id.desc(),
                ),
            ).label("position"),
        )
        .where(
            PlanPayment.user_id.in_(user_ids),
            ~PlanPayment.external_id.startswith("admin-"),
            ~PlanPayment.plan_id.startswith("extra-"),
        )
        .subquery()
    )
    return {
        payment.user_id: payment
        for payment in db.scalars(
            select(PlanPayment).join(ranked, ranked.c.id == PlanPayment.id).where(ranked.c.position == 1)
        )
    }


def _payment_view(u: User, payment: PlanPayment | None) -> dict[str, str]:
    """Situação de pagamento exibida no painel. state alimenta o filtro: paid, unpaid ou none."""

    def view(state: str, label: str, tone: str = "", detail: str = "", title: str = "") -> dict[str, str]:
        return {"state": state, "label": label, "tone": tone, "detail": detail, "title": title}

    if _is_owner(u) or u.is_admin:
        return view("none", "—")

    amount = f"R$ {payment.amount.replace('.', ',')}" if payment and payment.amount else ""
    expired = trial_or_plan_expired(u)
    plan_id = u.plan_id or "free"
    if plan_id in PAID_PLAN_IDS:
        if expired:
            return view("unpaid", "Vencido", "red", "renovação pendente")
        if payment and payment.paid and payment.plan_id == plan_id:
            paid_at = to_brt(payment.paid_at or payment.created_at, "%d/%m/%Y")
            return view("paid", "Pago", "green", f"{amount} · {paid_at}" if amount else paid_at)
        return view("paid", "Pago", "green", "via admin", "Plano liberado pelo painel, sem cobrança registrada no checkout")

    if payment and not payment.paid:
        expires_at = payment.expires_at
        if expires_at and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=dt.timezone.utc)
        waiting = payment.status in ("pending", "card_pending") and (
            expires_at is None or expires_at > dt.datetime.now(dt.timezone.utc)
        )
        return view("unpaid", "Pendente" if waiting else "Não pago", "amber" if waiting else "", amount)
    return view("none", "Teste vencido" if expired else "Grátis")


@router.get("")
def admin_dashboard(
    request: Request,
    q: str = "",
    tab: str = "todos",
    page: int = 1,
    demos: int = 0,
    demo_edit: int = 0,
    pedidos: int = 0,
    chaves: int = 0,
    per_page: int = 10,
    plan: str = "",
    account_status: str = "",
    payment: str = "",
    registered: str = "",
    sort: str = "",
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    is_owner = _is_owner(admin)
    q = q.strip()
    query = q.lower().removeprefix("@")
    tab = tab if tab in ADMIN_TABS else "todos"
    per_page = per_page if per_page in ADMIN_PAGE_SIZES else ADMIN_PAGE_SIZES[0]
    plan = plan if plan in ("free", *PAID_PLAN_IDS) else ""
    account_status = account_status if account_status in ("active", "inactive") else ""
    payment = payment if payment in ("paid", "unpaid", "none") else ""
    sort = sort if sort in ("oldest", "username") else ""
    try:
        registered_date = dt.date.fromisoformat(registered) if registered else None
    except ValueError:
        registered_date = None
        registered = ""

    users = [
        u
        for u in db.scalars(
            select(User).where(User.is_demo.is_not(True)).order_by(User.created_at.desc(), User.id.desc())
        ).all()
        if _admin_can_see(admin, u)
    ]

    # Uma consulta por métrica para todos os usuários (antes eram 4 por usuário).
    ig_counts = _count_by_user(
        db,
        InstagramAccount.id,
        InstagramAccount.user_id,
        InstagramAccount.status.in_(VISIBLE_ACCOUNT_STATUSES),
    )
    auto_counts = _count_by_user(db, Automation.id, Automation.user_id)

    if sort == "oldest":
        users.reverse()
    elif sort == "username":
        users.sort(key=lambda u: u.username.casefold())
    tab_counts = {t: 0 for t in ADMIN_TABS}
    global_counts = {t: 0 for t in ADMIN_TABS}
    users_active = 0
    users_banned = 0
    ig_total = 0
    auto_total = 0
    candidates: list[User] = []
    for u in users:
        if u.is_active:
            users_active += 1
        else:
            users_banned += 1
        ig_total += ig_counts.get(u.id, 0)
        auto_total += auto_counts.get(u.id, 0)
        for t in ADMIN_TABS:
            global_counts[t] += _admin_tab_match(t, u)
        if query:
            hay = " ".join(p for p in (u.username or "", u.email or "", u.display_name or "") if p).lower()
            if query not in hay:
                continue
        if plan and (u.plan_id or "free") != plan:
            continue
        if account_status and bool(u.is_active) != (account_status == "active"):
            continue
        if registered_date:
            created_at = u.created_at
            if not created_at:
                continue
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=dt.timezone.utc)
            if created_at.astimezone(BRT).date() != registered_date:
                continue
        candidates.append(u)

    last_pay_by_user = _last_admin_payments(db, [u.id for u in candidates]) if payment else {}
    filtered = []
    for u in candidates:
        if payment and payment != _payment_view(u, last_pay_by_user.get(u.id))["state"]:
            continue
        for t in ADMIN_TABS:
            if _admin_tab_match(t, u):
                tab_counts[t] += 1
        if _admin_tab_match(tab, u):
            filtered.append(u)

    pages = max(1, (len(filtered) + per_page - 1) // per_page)
    page = min(max(1, int(page or 1)), pages)
    offset = (page - 1) * per_page
    page_users = filtered[offset : offset + per_page]
    page_ids = [u.id for u in page_users]

    email_fail_by_user: dict[int, int] = {}
    if page_ids:
        if not payment:
            last_pay_by_user = _last_admin_payments(db, page_ids)
        email_fail_by_user = _count_by_user(
            db,
            EmailDeliveryLog.id,
            EmailDeliveryLog.user_id,
            EmailDeliveryLog.user_id.in_(page_ids),
            EmailDeliveryLog.status == "failed",
        )

    rows = [
        {
            "user": u,
            "ig_count": ig_counts.get(u.id, 0),
            "auto_count": auto_counts.get(u.id, 0),
            "limit": resolve_account_limit(u),
            "payment": _payment_view(u, last_pay_by_user.get(u.id)),
            "email_fail_count": email_fail_by_user.get(u.id, 0),
        }
        for u in page_users
    ]

    ok_param = request.query_params.get("ok") or ""
    err_param = request.query_params.get("error") or ""
    show_demos = bool(demos or demo_edit) or ok_param.startswith("demo") or err_param.startswith("demo")
    demo_rows = list_demo_users_with_posts(db) if show_demos else []
    demo_count = int(db.scalar(select(func.count(User.id)).where(User.is_demo.is_(True), User.is_active.is_(True))) or 0)
    signup_count = int(db.scalar(select(func.count(SignupRequest.id)).where(SignupRequest.status == "pending")) or 0)
    show_signups = bool(pedidos) or ok_param.startswith("signup") or err_param.startswith("signup")
    show_creator_keys = (bool(chaves) or ok_param.startswith("creator_key") or err_param.startswith("creator_key"))
    creator_keys = (
        list(db.scalars(select(CreatorAccessKey).order_by(CreatorAccessKey.id.desc()).limit(100)).all())
        if show_creator_keys else []
    )
    new_key_ids: set[int] = set()
    if show_creator_keys and ok_param == "creator_keys":
        try:
            first = int(request.query_params.get("from") or 0)
            new_key_ids = {k.id for k in creator_keys if k.id >= first} if first else set()
        except ValueError:
            new_key_ids = set()
    awaiting_activation = sum(1 for u in users if bool(getattr(u, "must_set_password", False)))
    filters = {"plan": plan, "account_status": account_status, "payment": payment, "registered": registered, "sort": sort}
    base_params = {"q": q, "tab": tab, "per_page": per_page, "page": page, **filters,
                   "demos": int(show_demos), "pedidos": int(show_signups), "chaves": int(show_creator_keys)}

    def admin_url(**changes) -> str:
        params = {**base_params, **changes}
        query_string = urlencode({key: value for key, value in params.items() if value})
        return "/admin" + (f"?{query_string}" if query_string else "")

    pager = sorted({1, pages, *range(max(1, page - 2), min(pages, page + 2) + 1)})

    return templates.TemplateResponse(
        "admin.html",
        {
            "request": request,
            "user": admin,
            "is_owner": is_owner,
            "rows": rows,
            "q": q,
            "tab": tab,
            "tab_counts": tab_counts,
            "global_counts": global_counts,
            "admin_url": admin_url,
            "filters": filters,
            "per_page": per_page,
            "page_sizes": ADMIN_PAGE_SIZES,
            "offset": offset,
            "pager": pager,
            "page": page,
            "pages": pages,
            "filtered_total": len(filtered),
            "show_demos": show_demos,
            "demo_count": demo_count,
            "demo_rows": demo_rows,
            "demo_edit_row": next((row for row in demo_rows if row["user"].id == demo_edit), None),
            "demo_posts_max": MAX_DEMO_POSTS_TODAY,
            "users_total": len(users),
            "users_active": users_active,
            "users_banned": users_banned,
            "awaiting_activation": awaiting_activation,
            "ig_total": ig_total,
            "auto_total": auto_total,
            "ok": request.query_params.get("ok"),
            "error": request.query_params.get("error"),
            "invites": list_invites(db),
            "invite_base": str(request.base_url).rstrip("/"),
            "new_invite_url": request.query_params.get("link") or "",
            "signup_count": signup_count,
            "show_signups": show_signups,
            "signup_requests": list_pending_signup_requests(db) if show_signups else [],
            "smtp_ready": email_configured(),
            "show_creator_keys": show_creator_keys,
            "creator_keys": creator_keys,
            "new_key_ids": new_key_ids,
            "creator_keys_ready": creator_keys_configured(),
            "creator_key_users": users if show_creator_keys else [],
            "creator_key_user_names": {u.id: u.username for u in users} if show_creator_keys else {},
            "creator_key_plan_until": {
                u.username.lower(): (u.plan_paid_until.replace(tzinfo=dt.timezone.utc) if u.plan_paid_until.tzinfo is None else u.plan_paid_until)
                for u in users
                if show_creator_keys and (u.plan_id or "free") in PAID_PLAN_IDS and u.plan_paid_until and not trial_or_plan_expired(u)
            },
            "now_utc": dt.datetime.now(dt.timezone.utc),
            "creator_key_max_days": MAX_DAYS,
            "creator_key_max_batch": MAX_BATCH,
        },
    )


@router.post("/creator-keys")
def admin_create_creator_keys(
    days: int = Form(30),
    count: int = Form(1),
    note: str = Form(""),
    assigned_user: str = Form(""),
    follow_plan: str = Form(""),
    db: Session = Depends(get_db),
    owner: User = Depends(get_admin_user),
):
    """Gera chaves IGC- do Zayon Creator (dono e admins/sócio)."""
    if not creator_keys_configured():
        return RedirectResponse("/admin?chaves=1&error=creator_key_secret", status_code=status.HTTP_303_SEE_OTHER)
    count = max(1, min(MAX_BATCH, int(count or 1)))
    note = (note or "").strip()[:255] or None
    assigned_id: int | None = None
    who = (assigned_user or "").strip().lstrip("@").lower()
    if who:
        target = db.scalar(select(User).where(func.lower(User.username) == who))
        if target is None:
            return RedirectResponse("/admin?chaves=1&error=creator_key_user", status_code=status.HTTP_303_SEE_OTHER)
        assigned_id = target.id
    expires_at: dt.datetime | None = None
    if follow_plan and assigned_id:
        until = target.plan_paid_until
        if until is not None and until.tzinfo is None:
            until = until.replace(tzinfo=dt.timezone.utc)
        now = dt.datetime.now(dt.timezone.utc)
        if (target.plan_id or "free") not in PAID_PLAN_IDS or until is None or until <= now:
            return RedirectResponse("/admin?chaves=1&error=creator_key_noplan", status_code=status.HTTP_303_SEE_OTHER)
        expires_at = until
        days = max(1, min(MAX_DAYS, int(-(-(until - now).total_seconds() // 86400))))
    rows: list[CreatorAccessKey] = []
    for _ in range(count):
        key, kid, valid_days = generate_creator_key(days, expires_at.timestamp() if expires_at else None)
        row = CreatorAccessKey(
            key_id=kid, access_key=key, days=valid_days, note=note,
            created_by_id=owner.id, assigned_user_id=assigned_id, expires_at=expires_at,
        )
        db.add(row)
        rows.append(row)
    db.commit()
    first = min(r.id for r in rows)
    return RedirectResponse(
        f"/admin?chaves=1&ok=creator_keys&from={first}#admin-creator-keys",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/creator-keys/{key_row_id}/delete")
def admin_delete_creator_key(
    key_row_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    """Remove a chave do histórico do painel (não bloqueia no PC do cliente: validação é offline)."""
    row = db.get(CreatorAccessKey, key_row_id)
    if row is not None:
        db.delete(row)
        db.commit()
    return RedirectResponse("/admin?chaves=1&ok=creator_key_deleted#admin-creator-keys", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/users/{user_id}/impersonate")
def impersonate_user(
    request: Request,
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    """Admin/owner entra em visão read-only da conta do usuário."""
    target = db.get(User, user_id)
    target = _require_visible(admin, target)
    if target.id == admin.id:
        return RedirectResponse("/admin?error=view_as_self", status_code=status.HTTP_303_SEE_OTHER)
    if _is_owner(target) and not _is_owner(admin):
        return RedirectResponse("/admin?error=view_as_forbidden", status_code=status.HTTP_303_SEE_OTHER)
    if not target.is_active:
        return RedirectResponse("/admin?error=view_as_inactive", status_code=status.HTTP_303_SEE_OTHER)
    request.session["view_as_user_id"] = target.id
    return RedirectResponse("/dashboard", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/users/{user_id}/manage")
def manage_user_fragment(
    user_id: int,
    request: Request,
    section: str = "",
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    from app.billing.plans import PLANS

    target = _require_visible(admin, db.get(User, user_id))
    if target.is_demo or not _admin_can_moderate(admin, target):
        raise HTTPException(status_code=404, detail="Usuário não encontrado")
    accounts_query = select(InstagramAccount).where(
        InstagramAccount.user_id == target.id,
        InstagramAccount.status.in_(VISIBLE_ACCOUNT_STATUSES),
    )
    values = {"request": request, "target": target, "limit": resolve_account_limit(target)}
    if section == "accounts":
        accounts = db.scalars(accounts_query.order_by(InstagramAccount.username, InstagramAccount.id)).all()
        values.update(accounts=accounts, ig_count=len(accounts))
        template = "partials/admin_manage_accounts.html"
    else:
        payment = _last_admin_payments(db, [target.id]).get(target.id)
        values.update(
            admin=admin,
            plans=PLANS,
            ig_count=db.scalar(select(func.count()).select_from(accounts_query.subquery())) or 0,
            payment=payment,
            payment_view=_payment_view(target, payment),
            subscription_status="Expirada" if trial_or_plan_expired(target) else "Vigente" if target.plan_paid_until else "Sem vencimento registrado",
        )
        template = "partials/admin_manage_content.html"
    return templates.TemplateResponse(template, values, headers={"Cache-Control": "private, no-store"})


@router.post("/stop-view-as")
def stop_view_as(
    request: Request,
    user: User = Depends(get_auth_user),
):
    request.session.pop("view_as_user_id", None)
    if getattr(user, "is_admin", False):
        return RedirectResponse("/admin", status_code=status.HTTP_303_SEE_OTHER)
    return RedirectResponse("/dashboard", status_code=status.HTTP_303_SEE_OTHER)


def _public_login_url(request: Request) -> str:
    base = (settings.public_base_url or str(request.base_url)).rstrip("/")
    return f"{base}/login"


@router.post("/signup-requests/{req_id}/approve")
def admin_approve_signup(
    request: Request,
    req_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    row = db.get(SignupRequest, req_id)
    if not row or row.status != "pending":
        return RedirectResponse("/admin?error=signup_missing", status_code=status.HTTP_303_SEE_OTHER)
    try:
        user = approve_signup_request(db, row, reviewer=admin)
    except ValueError as exc:
        q = "signup_username" if "nome" in str(exc) else "signup_email"
        return RedirectResponse(f"/admin?error={q}", status_code=status.HTTP_303_SEE_OTHER)

    mailed = send_signup_approved_email(
        to=row.email,
        username=user.username,
        login_url=_public_login_url(request),
    )
    ok = "signup_approved" if mailed else "signup_approved_nomail"
    return RedirectResponse(f"/admin?ok={ok}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/signup-requests/{req_id}/reject")
def admin_reject_signup(
    req_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    row = db.get(SignupRequest, req_id)
    if not row or row.status != "pending":
        return RedirectResponse("/admin?error=signup_missing", status_code=status.HTTP_303_SEE_OTHER)
    try:
        reject_signup_request(db, row, reviewer=admin)
    except ValueError:
        return RedirectResponse("/admin?error=signup_missing", status_code=status.HTTP_303_SEE_OTHER)
    return RedirectResponse("/admin?ok=signup_rejected", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/invites/create")
def admin_create_invite(
    request: Request,
    max_uses: int = Form(1),
    note: str = Form(""),
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    invite = create_invite(db, created_by=admin, max_uses=max_uses, note=note)
    link = invite_public_url(str(request.base_url), invite.code)
    from urllib.parse import quote

    return RedirectResponse(
        f"/admin?ok=invite&link={quote(link, safe='')}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/invites/{invite_id}/deactivate")
def admin_deactivate_invite(
    invite_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    deactivate_invite(db, invite_id)
    return RedirectResponse(
        "/admin?ok=invite_off",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/invites/delete")
async def admin_delete_invites(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    form = await request.form()
    ids: list[int] = []
    for raw in form.getlist("invite_ids"):
        try:
            ids.append(int(str(raw)))
        except (TypeError, ValueError):
            continue
    # Só apaga esgotados/inativos
    rows = list(db.scalars(select(InviteCode).where(InviteCode.id.in_(ids))).all()) if ids else []
    to_delete = [r.id for r in rows if invite_is_exhausted(r)]
    n = delete_invites(db, to_delete)
    return RedirectResponse(
        f"/admin?ok=invite_deleted&n={n}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/db-health")
def db_health_locks(
    db: Session = Depends(get_db),
    admin: User = Depends(get_owner_user),
):
    """Diagnóstico: quem segura lock / query longa (owner only).

    Equivalente ao pg_stat_activity + pg_locks que o ChatGPT pediu.
    """
    from fastapi.responses import JSONResponse
    from sqlalchemy import text

    _ = admin
    if db.bind and db.bind.dialect.name == "sqlite":
        return JSONResponse({"ok": True, "engine": "sqlite", "note": "sem locks PG"})

    activity = db.execute(
        text(
            """
            SELECT pid, usename, state, wait_event_type, wait_event,
                   application_name,
                   LEFT(query, 180) AS query,
                   EXTRACT(EPOCH FROM (now() - query_start))::int AS secs,
                   EXTRACT(EPOCH FROM (now() - xact_start))::int AS xact_secs
            FROM pg_stat_activity
            WHERE datname = current_database()
              AND pid <> pg_backend_pid()
              AND state IS NOT NULL
            ORDER BY query_start NULLS LAST
            LIMIT 40
            """
        )
    ).mappings().all()
    locks = db.execute(
        text(
            """
            SELECT l.locktype, l.mode, l.granted, l.pid,
                   c.relname AS relation,
                   LEFT(a.query, 120) AS query,
                   a.state,
                   a.application_name
            FROM pg_locks l
            LEFT JOIN pg_class c ON c.oid = l.relation
            LEFT JOIN pg_stat_activity a ON a.pid = l.pid
            WHERE l.database = (SELECT oid FROM pg_database WHERE datname = current_database())
              AND NOT l.granted
            LIMIT 40
            """
        )
    ).mappings().all()
    long_tx = [
        dict(r)
        for r in activity
        if (r.get("secs") or 0) >= 5
        or (r.get("xact_secs") or 0) >= 5
        or (r.get("state") or "") == "idle in transaction"
    ]
    return JSONResponse(
        {
            "ok": True,
            "activity": [dict(r) for r in activity],
            "waiting_locks": [dict(r) for r in locks],
            "suspicious": long_tx,
        }
    )


@router.get("/metrics")
def capacity_metrics(
    db: Session = Depends(get_db),
    admin: User = Depends(get_owner_user),
):
    """Métricas de capacidade: filas, schedule_lag, duração publish (owner only)."""
    from fastapi.responses import JSONResponse
    from sqlalchemy import text

    from core.capacity_metrics import collect_capacity_metrics

    _ = admin
    payload = collect_capacity_metrics()

    # Amostras recentes do Postgres (complementa Redis)
    db_lag: dict = {"count": 0}
    try:
        if db.bind and db.bind.dialect.name != "sqlite":
            rows = db.execute(
                text(
                    """
                    SELECT schedule_lag_seconds, duration_seconds, status
                    FROM publish_logs
                    WHERE created_at > now() - interval '24 hours'
                      AND schedule_lag_seconds IS NOT NULL
                    ORDER BY id DESC
                    LIMIT 500
                    """
                )
            ).mappings().all()
        else:
            rows = db.execute(
                text(
                    """
                    SELECT schedule_lag_seconds, duration_seconds, status
                    FROM publish_logs
                    WHERE schedule_lag_seconds IS NOT NULL
                    ORDER BY id DESC
                    LIMIT 500
                    """
                )
            ).mappings().all()
        lags = [float(r["schedule_lag_seconds"]) for r in rows if r.get("schedule_lag_seconds") is not None]
        durs = [float(r["duration_seconds"]) for r in rows if r.get("duration_seconds") is not None]
        from core.capacity_metrics import _summarize

        db_lag = {
            "schedule_lag_seconds_24h": _summarize(lags),
            "publish_duration_seconds_24h": _summarize(durs),
            "sample_rows": len(rows),
        }
    except Exception as exc:
        db_lag = {"error": str(exc)[:160]}

    payload["db_samples"] = db_lag
    return JSONResponse(payload)


@router.post("/db-health/unlock")
def db_health_unlock(
    db: Session = Depends(get_db),
    admin: User = Depends(get_owner_user),
    min_secs: int = 30,
):
    """Mata backends travados: idle in transaction e ALTER/DDL esperando lock.

    Use uma vez se /db-health mostrar fila de AccessExclusiveLock. Owner only.
    """
    from fastapi.responses import JSONResponse
    from sqlalchemy import text

    _ = admin
    if db.bind and db.bind.dialect.name == "sqlite":
        return JSONResponse({"ok": True, "killed": [], "note": "sqlite"})

    secs = max(10, min(int(min_secs or 30), 600))
    rows = db.execute(
        text(
            """
            SELECT pid, state, LEFT(query, 120) AS query,
                   EXTRACT(EPOCH FROM (now() - query_start))::int AS secs
            FROM pg_stat_activity
            WHERE datname = current_database()
              AND pid <> pg_backend_pid()
              AND (
                    (state = 'idle in transaction'
                     AND EXTRACT(EPOCH FROM (now() - xact_start)) > :secs)
                 OR (state = 'active'
                     AND wait_event_type = 'Lock'
                     AND EXTRACT(EPOCH FROM (now() - query_start)) > :secs
                     AND query ILIKE 'ALTER TABLE%')
              )
            """
        ),
        {"secs": secs},
    ).mappings().all()

    killed = []
    for r in rows:
        pid = int(r["pid"])
        ok = db.execute(
            text("SELECT pg_terminate_backend(:pid)"),
            {"pid": pid},
        ).scalar()
        killed.append(
            {
                "pid": pid,
                "terminated": bool(ok),
                "state": r["state"],
                "secs": r["secs"],
                "query": r["query"],
            }
        )
    db.commit()
    return JSONResponse({"ok": True, "killed": killed, "min_secs": secs})


@router.post("/broadcast")
def broadcast_notification(
    title: str = Form(""),
    message: str = Form(...),
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    """Envia uma notificação (sino + push) para todos os usuários ativos (owner e admin)."""
    from core.notifications import create_notification

    body = message.strip()
    if not body:
        return RedirectResponse(
            "/admin?error=broadcast_empty",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    heading = title.strip() or "Aviso da plataforma"

    user_ids = db.scalars(
        select(User.id).where(User.is_active.is_(True), User.is_demo.is_not(True))
    ).all()
    sent = 0
    for uid in user_ids:
        if create_notification(
            uid,
            heading[:255],
            body[:1000],
            kind="announce",
            force=True,
            send_push=True,
        ):
            sent += 1

    return RedirectResponse(
        f"/admin?ok=broadcast&n={sent}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/users/{user_id}/limit")
def set_account_limit(
    user_id: int,
    account_limit: str = Form("0"),
    unlimited: str = Form(""),
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    if not admin.is_admin and not getattr(admin, "is_owner", False):
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)

    target = _require_visible(admin, db.get(User, user_id))

    if unlimited == "1":
        target.account_limit = None
    else:
        try:
            n = int(account_limit.strip())
        except ValueError:
            return RedirectResponse(
                "/admin?error=limit_invalid",
                status_code=status.HTTP_303_SEE_OTHER,
            )
        if n < 0:
            n = 0
        target.account_limit = n

    db.commit()
    return RedirectResponse(
        "/admin?ok=limit",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/users/{user_id}/plan")
def grant_user_plan(
    user_id: int,
    plan_id: str = Form("free"),
    cycle: str = Form("m"),
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    """Concede acesso ao plano sem registrar uma cobrança."""
    if not admin.is_admin and not getattr(admin, "is_owner", False):
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)

    target = _require_visible(admin, db.get(User, user_id))
    if _is_owner(target):
        return RedirectResponse(
            "/admin?error=plan_owner",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    from app.billing.plans import get_plan, normalize_cycle, paid_days
    from app.utils.trial import start_free_trial

    key = (plan_id or "").strip().lower()
    cycle_n = normalize_cycle(cycle)
    now = dt.datetime.now(dt.timezone.utc)

    from app.utils.automation_billing import resume_billing_paused_automations

    if key in ("", "free"):
        start_free_trial(target)
        resume_billing_paused_automations(db, target)
        db.commit()
        return RedirectResponse("/admin?ok=plan", status_code=status.HTTP_303_SEE_OTHER)

    plan = get_plan(key)
    if plan is None:
        return RedirectResponse(
            "/admin?error=plan_invalid",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    target.plan_id = plan.id
    target.plan_paid_until = now + dt.timedelta(days=paid_days(cycle_n))
    target.account_limit = plan.account_limit
    target.billing_blocked = False
    resume_billing_paused_automations(db, target)
    db.commit()
    return RedirectResponse("/admin?ok=plan", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/users/{user_id}/toggle-private")
def toggle_user_private(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_owner_user),
):
    """Marca/desmarca usuário como 'Meu' — outros admins não veem na lista."""
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Usuário não encontrado")
    if target.id == admin.id or _is_owner(target):
        return RedirectResponse(
            "/admin?error=private_self",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    target.owner_private = not _is_owner_private(target)
    db.commit()
    return RedirectResponse(
        "/admin?ok=private",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/users/{user_id}/toggle-multi-session")
def toggle_user_multi_session(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_owner_user),
):
    """Libera/revoga sessão simultânea em múltiplos dispositivos. Só o dono."""
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Usuário não encontrado")
    if target.id == admin.id or _is_owner(target):
        return RedirectResponse(
            "/admin?error=multisession_self",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if not _admin_can_see(admin, target):
        raise HTTPException(status_code=404, detail="Usuário não encontrado")
    target.allow_multi_session = not bool(getattr(target, "allow_multi_session", False))
    db.commit()
    return RedirectResponse(
        "/admin?ok=multisession",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/demo/create")
async def admin_demo_create(
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
    display_name: str = Form(""),
    username: str = Form(""),
    posts_today: int = Form(18),
    count: int = Form(1),
    avatar: UploadFile | None = File(None),
):
    """Cria 1..N usuários demo com publicações no Top do Dia (hoje BRT)."""
    n = max(1, min(int(count or 1), 30))
    posts = max(0, min(int(posts_today or 0), MAX_DEMO_POSTS_TODAY))
    created = 0
    first_user = None
    for i in range(n):
        # Só aplica nome/username custom no primeiro; demais aleatórios
        user = make_demo_user(
            db,
            display_name=(display_name if i == 0 else "") or None,
            username=(username if i == 0 else "") or None,
            posts_today=posts,
        )
        if i == 0:
            first_user = user
        created += 1
    if first_user and avatar and avatar.filename:
        try:
            set_demo_avatar(db, first_user.id, avatar.file, filename=avatar.filename)
        except ValueError:
            db.commit()
            clear_rank_cache()
            return RedirectResponse(
                f"/admin?ok=demo_created&n={created}&error=demo_avatar",
                status_code=status.HTTP_303_SEE_OTHER,
            )
    db.commit()
    clear_rank_cache()
    return RedirectResponse(
        f"/admin?ok=demo_created&n={created}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/demo/{user_id}/avatar")
async def admin_demo_avatar(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
    avatar: UploadFile | None = File(None),
):
    if not avatar or not avatar.filename:
        return RedirectResponse(
            "/admin?error=demo_avatar",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    try:
        set_demo_avatar(db, user_id, avatar.file, filename=avatar.filename)
        db.commit()
        clear_rank_cache()
    except ValueError:
        return RedirectResponse(
            "/admin?error=demo_avatar",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        "/admin?ok=demo_avatar",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/demo/{user_id}/profile")
def admin_demo_profile(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
    username: str = Form(""),
    display_name: str = Form(""),
):
    try:
        update_demo_profile(db, user_id, username=username, display_name=display_name)
        db.commit()
        clear_rank_cache()
    except LookupError:
        return RedirectResponse(
            "/admin?error=demo_missing",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    except ValueError:
        db.rollback()
        return RedirectResponse(
            "/admin?error=demo_username",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        "/admin?ok=demo_profile",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/demo/{user_id}/boost")
def admin_demo_boost(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
    add_posts: int = Form(10),
    add_min: int | None = Form(None),
    add_max: int | None = Form(None),
):
    if add_min is not None or add_max is not None:
        lo = max(1, int(add_min or 1))
        hi = max(1, int(add_max or lo))
        if lo > hi:
            lo, hi = hi, lo
        add_posts = random.randint(lo, hi)
    try:
        boost_demo_posts(db, user_id, add_posts)
        db.commit()
        clear_rank_cache()
    except ValueError:
        return RedirectResponse(
            "/admin?error=demo_missing",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        f"/admin?ok=demo_boost&n={add_posts}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/demo/{user_id}/set-posts")
def admin_demo_set_posts(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
    posts_today: int = Form(25),
):
    try:
        set_demo_posts_today(db, user_id, posts_today)
        db.commit()
        clear_rank_cache()
    except ValueError:
        return RedirectResponse(
            "/admin?error=demo_missing",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        "/admin?ok=demo_set",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/demo/{user_id}/delete")
def admin_demo_delete(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    if not delete_demo_user(db, user_id):
        return RedirectResponse(
            "/admin?error=demo_missing",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    db.commit()
    clear_rank_cache()
    return RedirectResponse(
        "/admin?ok=demo_deleted",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/demo/wipe")
def admin_demo_wipe(
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    n = delete_all_demo_users(db)
    db.commit()
    clear_rank_cache()
    return RedirectResponse(
        f"/admin?ok=demo_wipe&n={n}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/users/{user_id}/toggle-billing")
def toggle_user_billing(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_owner_user),
):
    """Trava/libera o painel para cobrança de mensalidade. Só o dono."""
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Usuário não encontrado")
    if target.id == admin.id or _is_owner(target):
        return RedirectResponse(
            "/admin?error=billing_self",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if not _admin_can_see(admin, target):
        raise HTTPException(status_code=404, detail="Usuário não encontrado")
    target.billing_blocked = not bool(getattr(target, "billing_blocked", False))
    if not target.billing_blocked:
        from app.utils.automation_billing import resume_billing_paused_automations
        from app.utils.billing import is_panel_blocked

        if not is_panel_blocked(target):
            resume_billing_paused_automations(db, target)
    db.commit()
    return RedirectResponse(
        "/admin?ok=billing_on" if target.billing_blocked else "/admin?ok=billing_off",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/users/{user_id}/resend-activation")
def resend_activation_email(
    request: Request,
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    """Reenvia e-mail de criar senha (contas must_set_password com pagamento pago)."""
    target = _require_visible(admin, db.get(User, user_id))
    if not bool(getattr(target, "must_set_password", False)):
        return RedirectResponse("/admin?error=activation_not_pending", status_code=303)
    if not (target.email or "").strip():
        return RedirectResponse("/admin?error=activation_no_email", status_code=303)
    if not email_configured():
        return RedirectResponse("/admin?error=email_not_configured", status_code=303)

    payment = db.scalar(
        select(PlanPayment)
        .where(PlanPayment.user_id == target.id, PlanPayment.paid.is_(True))
        .order_by(PlanPayment.created_at.desc())
        .limit(1)
    )
    from app.utils.account_activation import send_activation_for_payment
    from app.config import settings as app_settings

    base = (app_settings.app_base_url or app_settings.public_base_url or str(request.base_url)).rstrip("/")
    if payment is None:
        # Sem payment pago: emite token avulso via payment fake path — cria log só com user
        from app.utils.account_activation import issue_activation_token
        from app.utils.mail import send_welcome_activation_email
        from app.billing.plans import get_plan

        raw = issue_activation_token(db, target)
        plan = get_plan(target.plan_id or "master")
        ok, _, _ = send_welcome_activation_email(
            to=target.email.strip(),
            customer_name=target.display_name or target.username,
            plan_name=plan.name if plan else (target.plan_id or "ZayonFlow"),
            activate_url=f"{base}/activate-password?token={raw}",
        )
        db.commit()
        return RedirectResponse(
            "/admin?ok=activation_resent" if ok else "/admin?error=activation_send_failed",
            status_code=303,
        )

    ok = send_activation_for_payment(db, payment, public_base=base, force=True)
    db.commit()
    return RedirectResponse(
        "/admin?ok=activation_resent" if ok else "/admin?error=activation_send_failed",
        status_code=303,
    )


@router.post("/users/{user_id}/toggle-admin")
def toggle_user_admin(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_owner_user),
):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Usuário não encontrado")

    if user_id == admin.id and target.is_admin:
        return RedirectResponse(
            "/admin?error=self_admin",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    if _is_owner(target):
        return RedirectResponse(
            "/admin?error=owner_admin",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    if target.is_admin:
        other_admins = db.scalar(
            select(func.count(User.id)).where(
                User.is_admin.is_(True),
                User.id != target.id,
            )
        ) or 0
        if other_admins < 1:
            return RedirectResponse(
                "/admin?error=last_admin",
                status_code=status.HTTP_303_SEE_OTHER,
            )
        target.is_admin = False
    else:
        target.is_admin = True

    db.commit()
    return RedirectResponse(
        "/admin?ok=admin",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/users/{user_id}/accounts")
def admin_user_accounts(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    target = _require_visible(admin, db.get(User, user_id))
    # Só API oficial ativa — esta tela é só para repasse Meta
    accounts = db.scalars(
        select(InstagramAccount)
        .where(
            InstagramAccount.user_id == target.id,
            InstagramAccount.provider == "meta",
            InstagramAccount.status != "deleted",
        )
        .order_by(InstagramAccount.username.asc())
    ).all()
    return templates.TemplateResponse(
        "admin_user_accounts.html",
        {
            "request": request,
            "user": admin,
            "target": target,
            "accounts": accounts,
            "ok": request.query_params.get("ok"),
            "error": request.query_params.get("error"),
            "moved": request.query_params.get("n"),
            "skipped": request.query_params.get("skip"),
        },
    )


def _ensure_dest_meta_app(
    db: Session,
    *,
    dest_user_id: int,
    source_app: UserMetaApp | None,
) -> UserMetaApp | None:
    """Garante que o destino tem o mesmo app Meta (reusa ou clona)."""
    if source_app is None:
        return None
    existing = db.scalar(
        select(UserMetaApp).where(
            UserMetaApp.user_id == dest_user_id,
            UserMetaApp.ig_app_id == source_app.ig_app_id,
        )
    )
    if existing:
        return existing
    clone = UserMetaApp(
        user_id=dest_user_id,
        name=source_app.name or f"App {source_app.ig_app_id}",
        ig_app_id=source_app.ig_app_id,
        encrypted_ig_app_secret=source_app.encrypted_ig_app_secret,
        config_id=(getattr(source_app, "config_id", None) or None),
    )
    db.add(clone)
    db.flush()
    return clone


@router.post("/users/{user_id}/transfer-meta")
def transfer_meta_accounts(
    user_id: int,
    account_ids: list[int] = Form(default=[]),
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    """Repassa contas Meta selecionadas do usuário origem para o admin logado."""
    target = _require_visible(admin, db.get(User, user_id))
    if target.id == admin.id:
        return RedirectResponse(
            f"/admin/users/{user_id}/accounts?error=self",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    ids = [int(x) for x in (account_ids or []) if str(x).isdigit() or isinstance(x, int)]
    if not ids:
        return RedirectResponse(
            f"/admin/users/{user_id}/accounts?error=none",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    accounts = list(
        db.scalars(
            select(InstagramAccount).where(
                InstagramAccount.user_id == target.id,
                InstagramAccount.id.in_(ids),
                InstagramAccount.provider == "meta",
            )
        ).all()
    )
    if not accounts:
        return RedirectResponse(
            f"/admin/users/{user_id}/accounts?error=none",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    moved = 0
    skipped = 0
    for acc in accounts:
        conflict = db.scalar(
            select(InstagramAccount.id).where(
                InstagramAccount.user_id == admin.id,
                InstagramAccount.username == acc.username,
            )
        )
        if conflict:
            skipped += 1
            continue

        source_app = None
        if acc.user_meta_app_id:
            source_app = db.get(UserMetaApp, acc.user_meta_app_id)
        dest_app = _ensure_dest_meta_app(db, dest_user_id=admin.id, source_app=source_app)

        db.execute(
            delete(automation_accounts).where(
                automation_accounts.c.account_id == acc.id
            )
        )
        acc.user_id = admin.id
        acc.user_meta_app_id = dest_app.id if dest_app else None
        moved += 1

    db.commit()
    return RedirectResponse(
        f"/admin/users/{user_id}/accounts?ok=transferred&n={moved}&skip={skipped}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/users/{user_id}/toggle-ban")
def toggle_user_ban(
    user_id: int,
    active: bool | None = Form(None),
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    target = db.get(User, user_id)
    if not target or not _admin_can_moderate(admin, target):
        raise HTTPException(status_code=404, detail="Usuário não encontrado")

    target.is_active = not target.is_active if active is None else active
    db.commit()
    return RedirectResponse(
        "/admin?ok=ban" if not target.is_active else "/admin?ok=unban",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/users/{user_id}/delete")
def delete_user(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    target = db.get(User, user_id)
    if not target or not _admin_can_moderate(admin, target):
        return RedirectResponse(
            "/admin?error=protected",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    db.delete(target)
    db.commit()
    return RedirectResponse(
        "/admin?ok=deleted",
        status_code=status.HTTP_303_SEE_OTHER,
    )
