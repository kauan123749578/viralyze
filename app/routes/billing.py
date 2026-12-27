"""Checkout PIX de planos via WiinPay (fallback TichuPay legado)."""
from __future__ import annotations

import base64
import datetime as dt
import hmac
import logging
import json
import secrets
import threading
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import desc, func, select, update
from sqlalchemy.orm import Session

from app.billing import syncpay, tichupay, wiinpay
from app.billing.plans import (
    charge_amount,
    extra_account_unit_price,
    get_plan,
    normalize_cycle,
    paid_days,
)
from app.config import settings
from app.deps import get_auth_user, get_current_user, maybe_auth_user, maybe_effective_user
from app.rate_limit import check_auth_rate_limit
from app.security_http import ensure_csrf_token
from app.templating import templates
from app.utils.login_sessions import client_ip
from app.utils.pix_qr import pix_qr_data_uri
from core.database import get_db
from models.models import PlanPayment, User

router = APIRouter(tags=["billing"])
log = logging.getLogger(__name__)
_sqlite_payment_lock = threading.Lock()

_POST_LOGIN_NEXT = "post_login_next"


_GATEWAY_ERRORS = (syncpay.SyncPayError, wiinpay.WiinPayError, tichupay.TichuPayError)


def _pix_configured() -> bool:
    return syncpay.configured() or wiinpay.configured() or tichupay.configured()


def _whatsapp_checkout(text: str) -> RedirectResponse | None:
    if not settings.checkout_via_whatsapp or syncpay.configured():
        return None
    phone = "".join(ch for ch in settings.support_whatsapp if ch.isdigit())
    return RedirectResponse(f"https://wa.me/{phone}?text={quote(text, safe='')}", status_code=303)


def _whatsapp_plan_text(plan_obj, cycle: str, amount: float) -> str:
    ciclo = "anual" if cycle == "a" else "mensal"
    valor = f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"Oi! Quero assinar o plano {plan_obj.name} ({ciclo}) do ZayonFlow - R$ {valor}. Como faço o pagamento?"


def _active_gateway() -> str:
    if syncpay.configured():
        return "syncpay"
    if wiinpay.configured():
        return "wiinpay"
    if tichupay.configured():
        return "tichupay"
    return ""


@dataclass
class _DemoPayment:
    """Pagamento fake só para prévia visual do checkout (sem gateway)."""

    external_id: str
    pix_copia_cola: str
    qr_code_base64: str
    paid: bool = False
    status: str = "pending"


def _demo_qr_data_uri(label: str) -> str:
    """SVG estilizado de QR para a prévia — não é um PIX real."""
    cells = [
        "1111111010101111111",
        "1000001011101000001",
        "1011101010101011101",
        "1011101001001011101",
        "1011101010101011101",
        "1000001010001000001",
        "1111111010101111111",
        "0000000101000000000",
        "1101011110111010111",
        "0010100010001010100",
        "1110111101110111011",
        "0001000010101000100",
        "1011111011101111101",
        "0000000110100010000",
        "1111111010101011101",
        "1000001011101001001",
        "1011101010001010101",
        "1011101001110011101",
        "1011101010101110101",
        "1000001010001001001",
        "1111111011101010111",
    ]
    n = len(cells[0])
    scale = 10
    pad = 12
    w = n * scale + pad * 2
    rects = []
    for y, row in enumerate(cells):
        for x, ch in enumerate(row):
            if ch == "1":
                rects.append(
                    f'<rect x="{pad + x * scale}" y="{pad + y * scale}" '
                    f'width="{scale}" height="{scale}" fill="#111"/>'
                )
    cx = pad + (n // 2) * scale
    cy = pad + (len(cells) // 2) * scale
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{w}" viewBox="0 0 {w} {w}">'
        f'<rect width="100%" height="100%" fill="#fff"/>'
        f'{"".join(rects)}'
        f'<rect x="{cx - 38}" y="{cy - 14}" width="76" height="28" rx="4" fill="#fff"/>'
        f'<text x="{cx}" y="{cy + 5}" text-anchor="middle" '
        f'font-family="Arial,sans-serif" font-size="11" font-weight="700" fill="#111">{label}</text>'
        f"</svg>"
    )
    b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def _demo_payment(plan_id: str, cycle: str, amount: float) -> _DemoPayment:
    amt = f"{amount:.2f}"
    pix = (
        "00020126580014BR.GOV.BCB.PIX0136zf-demo-nao-pague-preview"
        f"52040000530398654{len(amt):02d}{amt}"
        "5802BR5913ZayonFlow Demo6009SAO PAULO62070503***6304ABCD"
    )
    return _DemoPayment(
        external_id=f"demo-{plan_id}-{cycle}",
        pix_copia_cola=pix,
        qr_code_base64=_demo_qr_data_uri("DEMO"),
    )


def _public_base(request: Request) -> str:
    base = (settings.public_base_url or "").rstrip("/")
    if base:
        return base
    return str(request.base_url).rstrip("/")


def _webhook_url(request: Request, *, webhook_secret: str | None = None) -> str:
    base = _public_base(request)
    if _active_gateway() == "wiinpay":
        url = f"{base}/webhooks/wiinpay"
        params: list[str] = []
        secret = (webhook_secret or "").strip()
        if secret:
            params.append(f"wh={quote(secret, safe='')}")
        token = (settings.wiinpay_webhook_token or "").strip()
        if token:
            params.append(f"token={quote(token, safe='')}")
        if params:
            url = f"{url}?{'&'.join(params)}"
        return url
    return f"{base}/webhooks/tichupay"


def _reject_webhook(request: Request, *, gateway: str, reason: str, status: int) -> JSONResponse:
    log.warning(
        "%s webhook rejected ip=%s reason=%s",
        gateway,
        client_ip(request) or "-",
        reason,
    )
    return JSONResponse({"ok": False}, status_code=status)


def _as_money(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value).strip().replace(",", ".")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, ArithmeticError):
        return None


def _secrets_match(got: str, expected: str) -> bool:
    if not got or not expected or len(got) != len(expected):
        return False
    return hmac.compare_digest(got, expected)


def _legacy_wiinpay_allowed(payment: PlanPayment) -> bool:
    hours = int(getattr(settings, "wiinpay_legacy_webhook_hours", 0) or 0)
    if hours <= 0 or (payment.webhook_secret or "").strip():
        return False
    created = payment.created_at
    if created is None:
        return False
    if created.tzinfo is None:
        created = created.replace(tzinfo=dt.timezone.utc)
    age = dt.datetime.now(dt.timezone.utc) - created
    return age <= dt.timedelta(hours=hours)


def _wiinpay_secret_ok(payment: PlanPayment, got: str) -> bool:
    expected = (payment.webhook_secret or "").strip()
    if expected:
        return _secrets_match((got or "").strip(), expected)
    return _legacy_wiinpay_allowed(payment)


def _locked_payment(db: Session, payment_id: int) -> PlanPayment | None:
    stmt = select(PlanPayment).where(PlanPayment.id == payment_id)
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def _order_matches(payment: PlanPayment, *, external_id: str, currency: str, product: str) -> bool:
    if external_id and external_id != payment.external_id:
        return False
    cur = (currency or "").strip().upper()
    if cur and cur not in ("BRL", "986"):
        return False
    prod = (product or "").strip()
    if prod and prod not in (payment.plan_id, f"plan-{payment.plan_id}-{payment.cycle}"):
        return False
    return True


def _parse_expires(raw: object) -> Optional[dt.datetime]:
    if not raw:
        return None
    if isinstance(raw, dt.datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=dt.timezone.utc)
    s = str(raw).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return dt.datetime.fromisoformat(s)
    except ValueError:
        return None


def _apply_plan(db: Session, user: User, plan_id: str, cycle: str) -> None:
    plan = get_plan(plan_id)
    if not plan:
        return
    now = dt.datetime.now(dt.timezone.utc)
    until = now + dt.timedelta(days=paid_days(cycle))
    user.plan_id = plan.id
    user.plan_paid_until = until
    user.account_limit = plan.account_limit
    user.billing_blocked = False

    from app.utils.automation_billing import resume_billing_paused_automations

    resume_billing_paused_automations(db, user)


EXTRA_CYCLE = "x"
EXTRA_QTY_MAX = 100


def extra_qty_from_plan_id(plan_id: str | None) -> int | None:
    raw = (plan_id or "").strip().lower()
    if not raw.startswith("extra-"):
        return None
    try:
        qty = int(raw.split("-", 1)[1])
    except (IndexError, ValueError):
        return None
    if 1 <= qty <= EXTRA_QTY_MAX:
        return qty
    return None


def _extra_plan(qty: int):
    label = "conta extra" if qty == 1 else "contas extras"
    return type("ExtraPlan", (), {
        "id": f"extra-{qty}",
        "name": f"{qty} {label}",
        "tagline": "Liberação automática depois do PIX",
    })()


def _activate_payment(db: Session, payment: PlanPayment) -> None:
    if payment.paid:
        return
    payment.paid = True
    payment.status = "paid"
    payment.paid_at = dt.datetime.now(dt.timezone.utc)
    qty = extra_qty_from_plan_id(payment.plan_id)
    if qty is not None and payment.cycle == EXTRA_CYCLE:
        db.execute(
            update(User)
            .where(User.id == payment.user_id)
            .values(extra_accounts=func.coalesce(User.extra_accounts, 0) + qty)
        )
    else:
        user = db.get(User, payment.user_id)
        if user:
            _apply_plan(db, user, payment.plan_id, payment.cycle)
            db.add(user)
    db.add(payment)


def _checkout_ctx(
    request: Request,
    *,
    plan_obj,
    cycle: str,
    amount: float,
    payment=None,
    error: str | None = None,
    gateway_ok: bool = True,
    demo_mode: bool = False,
    need_login: bool = False,
    login_url: str = "/login",
    guest_mode: bool = False,
    guest_name: str = "",
    guest_email: str = "",
    await_activation: bool = False,
    plans_url: str = "/#planos",
) -> dict:
    card_embed = ""
    ext = str(getattr(payment, "external_id", "") or "")
    if (
        payment is not None
        and not demo_mode
        and ext
        and not ext.startswith("demo-")
        and syncpay.card_configured()
        and float(payment.amount or 0) >= 1
    ):
        origin = "https://zayonflow.com" if settings.is_production else _public_base(request)
        card_embed = syncpay.card_embed_url(float(payment.amount), origin)
    return {
        "request": request,
        "csrf_token": request.session.get("csrf_token", ""),
        "card_embed": card_embed,
        "card_origin": syncpay.EMBED_ORIGIN,
        "plan": plan_obj,
        "cycle": cycle,
        "amount": amount,
        "payment": payment,
        "error": error,
        "gateway_ok": gateway_ok,
        "demo_mode": demo_mode,
        "need_login": need_login,
        "login_url": login_url,
        "guest_mode": guest_mode,
        "guest_name": guest_name,
        "guest_email": guest_email,
        "await_activation": await_activation,
        "plans_url": plans_url,
    }


@router.get("/planos")
def plans_page(
    request: Request,
    user: Optional[User] = Depends(maybe_effective_user),
):
    """Página de planos. Logado vê Pro, Master e Creator aqui; a home logada continua no painel."""
    plan_id = ""
    if user is not None:
        plan_id = (getattr(user, "plan_id", None) or "free").strip().lower() or "free"
    return templates.TemplateResponse(
        "landing.html",
        {
            "request": request,
            "logged_in": user is not None,
            "plans_page": True,
            "current_plan_id": plan_id,
        },
        headers={"Cache-Control": "no-store, max-age=0, must-revalidate"},
    )


def _remember_guest_payment(request: Request, external_id: str) -> None:
    ids = request.session.get("billing_guest_external_ids")
    if not isinstance(ids, list):
        ids = []
    if external_id not in ids:
        ids = ([external_id] + ids)[:20]
    request.session["billing_guest_external_ids"] = ids


def _guest_owns_payment(request: Request, external_id: str) -> bool:
    ids = request.session.get("billing_guest_external_ids")
    return isinstance(ids, list) and external_id in ids


def _guest_session_payment(request: Request, db: Session) -> PlanPayment | None:
    ids = request.session.get("billing_guest_external_ids")
    if not isinstance(ids, list):
        return None
    for raw in ids:
        ext = str(raw or "").strip()
        if not ext or ext.startswith("demo-"):
            continue
        payment = db.scalar(select(PlanPayment).where(PlanPayment.external_id == ext))
        if payment is not None and (payment.paid or payment.pix_copia_cola):
            return payment
    return None


def guest_checkout_destination(request: Request) -> str | None:
    """Depois do login, não abrir um PIX novo se esta sessão já gerou o checkout."""
    ids = request.session.get("billing_guest_external_ids")
    if not isinstance(ids, list) or not ids:
        return None
    ext = str(ids[0] or "").strip()
    if not ext or ext.startswith("demo-"):
        return None
    return f"/billing/paid?ext={quote(ext, safe='')}"


def _payment_age_sec(payment: PlanPayment) -> float:
    created = payment.created_at
    if created is None:
        return 0.0
    if created.tzinfo is None:
        created = created.replace(tzinfo=dt.timezone.utc)
    return (dt.datetime.now(dt.timezone.utc) - created).total_seconds()


def _maybe_consult_gateway(request: Request, db: Session, payment: PlanPayment) -> None:
    """Contingência quando o webhook atrasa. SyncPay: até 3 consultas espaçadas por PIX."""
    if payment.paid or not (payment.provider_tx_id or "").strip():
        return
    if _active_gateway() == "syncpay":
        if _payment_age_sec(payment) < 90:
            return
        if not syncpay.consult_allowed(payment.id, bucket="poll", limit=3, gap_sec=120):
            return
        _confirm_syncpay_payment(request, db, payment)
    elif wiinpay.configured():
        _confirm_wiinpay_payment(request, db, payment)


def _confirm_pending_payment(request: Request, db: Session, payment: PlanPayment) -> PlanPayment:
    if payment.paid or not (payment.provider_tx_id or "").strip():
        return payment
    try:
        _maybe_consult_gateway(request, db, payment)
        db.refresh(payment)
    except Exception:
        log.exception("checkout confirm failed payment=%s", payment.id)
        try:
            db.rollback()
        except Exception:
            pass
    return payment


def _latest_unpaid_plan_payment(
    db: Session, user: User, plan_id: str, cycle: str, amount: float | None = None
) -> PlanPayment | None:
    """Último PIX ainda não confirmado deste plano, mesmo fora da janela de reuso."""
    payment = db.scalar(
        select(PlanPayment)
        .where(
            PlanPayment.user_id == user.id,
            PlanPayment.plan_id == plan_id,
            PlanPayment.cycle == cycle,
            PlanPayment.paid.is_(False),
            PlanPayment.pix_copia_cola.is_not(None),
        )
        .order_by(desc(PlanPayment.created_at))
        .limit(1)
    )
    if payment is None or amount is None:
        return payment
    if _as_money(payment.amount) != _as_money(amount):
        return None
    return payment


def _reuse_pending_payment(
    db: Session, user: User, plan_id: str, cycle: str, amount: float | None = None
) -> PlanPayment | None:
    """Reaproveita PIX pendente recente do mesmo plano (evita cobrança a cada refresh)."""
    payment = _latest_unpaid_plan_payment(db, user, plan_id, cycle, amount)
    if payment is None:
        return None
    created = payment.created_at
    if created is None:
        return None
    if created.tzinfo is None:
        created = created.replace(tzinfo=dt.timezone.utc)
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=40)
    if created < cutoff:
        return None
    return payment


def _paid_checkout_redirect(payment: PlanPayment) -> RedirectResponse:
    return RedirectResponse(
        f"/billing/paid?ext={quote(payment.external_id, safe='')}",
        status_code=303,
    )


def _recent_paid_plan_payment(
    db: Session, user: User, plan_id: str, cycle: str, amount: float | None = None
) -> PlanPayment | None:
    """PIX deste plano já confirmado há pouco. Evita cobrar de novo o mesmo checkout."""
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=48)
    payment = db.scalar(
        select(PlanPayment)
        .where(
            PlanPayment.user_id == user.id,
            PlanPayment.plan_id == plan_id,
            PlanPayment.cycle == cycle,
            PlanPayment.paid.is_(True),
            PlanPayment.created_at >= cutoff,
        )
        .order_by(desc(PlanPayment.created_at))
        .limit(1)
    )
    if payment is None or amount is None:
        return payment
    if _as_money(payment.amount) != _as_money(amount):
        return None
    return payment


def _create_plan_pix(
    *,
    request: Request,
    db: Session,
    user: User,
    plan_obj,
    cycle: str,
    amount: float,
    guest_email: str | None = None,
    guest_name: str | None = None,
) -> PlanPayment:
    external_id = f"zf-{user.id}-{plan_obj.id}-{cycle}-{secrets.token_hex(4)}"
    if cycle == EXTRA_CYCLE:
        desc = f"ZayonFlow {plan_obj.name}"
    else:
        desc = f"ZayonFlow {plan_obj.name} ({'anual' if cycle == 'a' else 'mensal'})"
    webhook_secret = secrets.token_urlsafe(32) if _active_gateway() == "wiinpay" else ""
    hook = _webhook_url(request, webhook_secret=webhook_secret or None)
    cust_name = (guest_name or user.display_name or user.username or "Cliente").strip()
    cust_email = (guest_email or user.email or "").strip() or f"user{user.id}@zayonflow.local"
    gw = _active_gateway()

    if gw == "syncpay":
        tx = syncpay.create_pix(
            amount=amount,
            external_id=external_id,
            description=desc,
            customer_name=cust_name,
            customer_email=cust_email,
        )
        dump = syncpay.dumps_safe(tx)
    elif gw == "wiinpay":
        tx = wiinpay.create_pix(
            amount=amount,
            external_id=external_id,
            description=desc,
            webhook_url=hook,
            customer_name=cust_name,
            customer_email=cust_email,
        )
        dump = wiinpay.dumps_safe(tx)
    else:
        tx = tichupay.create_pix(
            amount=amount,
            external_id=external_id,
            description=desc,
            webhook_url=hook,
            customer_id=str(user.id),
            customer_name=cust_name,
            product_id=f"plan-{plan_obj.id}-{cycle}",
            product_name=f"Plano {plan_obj.name}",
        )
        dump = tichupay.dumps_safe(tx)

    pix_code = (tx.get("pix_copia_cola") or "").strip()
    qr_img = (tx.get("qr_code_base64") or "").strip() or None
    if pix_code and (not qr_img or not str(qr_img).startswith(("data:", "http"))):
        qr_img = pix_qr_data_uri(pix_code)

    payment = PlanPayment(
        user_id=user.id,
        external_id=str(tx.get("external_id") or external_id),
        provider_tx_id=str(tx.get("id") or "") or None,
        plan_id=plan_obj.id,
        cycle=cycle,
        amount=f"{amount:.2f}",
        status=str(tx.get("status") or "pending"),
        paid=False,
        pix_copia_cola=pix_code or None,
        qr_code_base64=qr_img,
        expires_at=_parse_expires(tx.get("expires_at")),
        response_json=dump,
        guest_email=(guest_email or user.email or None),
        guest_name=(guest_name or user.display_name or None),
        webhook_secret=webhook_secret or None,
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)
    return payment


def _ensure_payment_qr(db: Session, payment: PlanPayment | None) -> PlanPayment | None:
    """Garante QR no pagamento (PIX antigo sem imagem / WiinPay sem base64)."""
    if payment is None:
        return None
    pix = (payment.pix_copia_cola or "").strip()
    qr = (payment.qr_code_base64 or "").strip()
    if pix and (not qr or not qr.startswith(("data:", "http"))):
        generated = pix_qr_data_uri(pix)
        if generated:
            payment.qr_code_base64 = generated
            db.add(payment)
            try:
                db.commit()
                db.refresh(payment)
            except Exception:
                db.rollback()
    return payment


def _render_extra_checkout(
    request: Request,
    db: Session,
    user: User,
    payment: PlanPayment,
    *,
    demo_mode: bool = False,
):
    qty = extra_qty_from_plan_id(payment.plan_id) or 1
    plan_obj = _extra_plan(qty)
    try:
        amount = float(payment.amount)
    except (TypeError, ValueError):
        unit = extra_account_unit_price(user.plan_id) or 0
        amount = round(unit * qty, 2)
    payment = _ensure_payment_qr(db, payment)
    return templates.TemplateResponse(
        "billing_checkout.html",
        _checkout_ctx(
            request,
            plan_obj=plan_obj,
            cycle=EXTRA_CYCLE,
            amount=amount,
            payment=payment,
            gateway_ok=not demo_mode,
            demo_mode=demo_mode,
        ),
    )


@router.get("/billing/checkout")
def checkout_page(
    request: Request,
    plan: str | None = None,
    cycle: str = "m",
    ext: str = "",
    db: Session = Depends(get_db),
    user: Optional[User] = Depends(maybe_auth_user),
):
    ensure_csrf_token(request)
    external_id = (ext or "").strip()
    if external_id:
        if user is None:
            next_url = f"/billing/checkout?ext={quote(external_id, safe='')}"
            request.session[_POST_LOGIN_NEXT] = next_url
            return RedirectResponse(f"/login?next={quote(next_url, safe='')}", status_code=303)
        if external_id.startswith("demo-extra-"):
            qty = extra_qty_from_plan_id(external_id.replace("demo-", "", 1)) or 1
            unit = extra_account_unit_price(user.plan_id) or 0
            demo = _demo_payment(f"extra-{qty}", EXTRA_CYCLE, round(unit * qty, 2))
            demo.external_id = external_id
            return _render_extra_checkout(request, db, user, demo, demo_mode=True)
        payment = db.scalar(select(PlanPayment).where(PlanPayment.external_id == external_id))
        if (
            payment is None
            or payment.user_id != user.id
            or extra_qty_from_plan_id(payment.plan_id) is None
            or (payment.cycle or "") != EXTRA_CYCLE
        ):
            return RedirectResponse("/billing/contas-extras", status_code=303)
        if payment.paid:
            return RedirectResponse(
                f"/billing/paid?ext={quote(payment.external_id, safe='')}",
                status_code=303,
            )
        return _render_extra_checkout(request, db, user, payment)

    requested_plan = (plan or "").strip().lower()
    if not requested_plan:
        return RedirectResponse("/planos" if user is not None else "/#planos", status_code=303)

    wa_plan = get_plan(requested_plan)
    if wa_plan is not None:
        wa_cycle = normalize_cycle(cycle)
        wa_amount = charge_amount(wa_plan, wa_cycle)
        if wa_amount > 0:
            wa = _whatsapp_checkout(_whatsapp_plan_text(wa_plan, wa_cycle, wa_amount))
            if wa is not None:
                return wa

    guest_payment = _guest_session_payment(request, db)
    if guest_payment is not None and extra_qty_from_plan_id(guest_payment.plan_id) is None:
        guest_payment = _confirm_pending_payment(request, db, guest_payment)
        if guest_payment.paid:
            return RedirectResponse(
                f"/billing/paid?ext={quote(guest_payment.external_id, safe='')}",
                status_code=303,
            )
        plan_guest = get_plan(guest_payment.plan_id) or get_plan("pro")
        assert plan_guest is not None
        try:
            guest_amount = float(guest_payment.amount)
        except (TypeError, ValueError):
            guest_amount = charge_amount(plan_guest, guest_payment.cycle)
        guest_payment = _ensure_payment_qr(db, guest_payment)
        pay_user = db.get(User, guest_payment.user_id)
        return templates.TemplateResponse(
            "billing_checkout.html",
            _checkout_ctx(
                request,
                plan_obj=plan_guest,
                cycle=guest_payment.cycle,
                amount=guest_amount,
                payment=guest_payment,
                gateway_ok=True,
                await_activation=bool(pay_user and getattr(pay_user, "must_set_password", False)),
                plans_url="/planos" if user is not None else "/#planos",
            ),
        )

    plan_obj = get_plan(requested_plan) or get_plan("master")
    assert plan_obj is not None
    cycle_n = normalize_cycle(cycle)
    amount = charge_amount(plan_obj, cycle_n)
    next_url = f"/billing/checkout?plan={plan_obj.id}&cycle={cycle_n}"

    # Sem gateway: prévia visual com QR + copia e cola fake.
    if not _pix_configured():
        return templates.TemplateResponse(
            "billing_checkout.html",
            _checkout_ctx(
                request,
                plan_obj=plan_obj,
                cycle=cycle_n,
                amount=amount,
                payment=_demo_payment(plan_obj.id, cycle_n, amount),
                gateway_ok=False,
                demo_mode=True,
                plans_url="/planos" if user is not None else "/#planos",
            ),
        )

    # Logado: gera/reusa PIX automaticamente.
    if user is not None:
        payment = _latest_unpaid_plan_payment(db, user, plan_obj.id, cycle_n, amount)
        if payment is not None:
            payment = _confirm_pending_payment(request, db, payment)
            if payment.paid:
                return _paid_checkout_redirect(payment)
        paid_payment = _recent_paid_plan_payment(db, user, plan_obj.id, cycle_n, amount)
        if paid_payment is not None:
            return _paid_checkout_redirect(paid_payment)
        payment = _reuse_pending_payment(db, user, plan_obj.id, cycle_n, amount)
        if payment is None:
            pending = _latest_unpaid_plan_payment(db, user, plan_obj.id, cycle_n, amount)
            created = pending.created_at if pending is not None else None
            if created is not None and created.tzinfo is None:
                created = created.replace(tzinfo=dt.timezone.utc)
            if pending is not None and created is not None and created >= dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=48):
                payment = pending
        error = None
        if payment is None:
            try:
                payment = _create_plan_pix(
                    request=request,
                    db=db,
                    user=user,
                    plan_obj=plan_obj,
                    cycle=cycle_n,
                    amount=amount,
                )
            except _GATEWAY_ERRORS as exc:
                log.warning("checkout GET create failed user=%s: %s", user.id, exc)
                error = f"Não foi possível gerar o PIX: {exc}"
        payment = _ensure_payment_qr(db, payment)
        return templates.TemplateResponse(
            "billing_checkout.html",
            _checkout_ctx(
                request,
                plan_obj=plan_obj,
                cycle=cycle_n,
                amount=amount,
                payment=payment,
                error=error,
                gateway_ok=True,
                await_activation=bool(getattr(user, "must_set_password", False)),
                plans_url="/planos",
            ),
            status_code=502 if error else 200,
        )

    # Guest: formulário nome + e-mail → PIX (sem login prévio).
    request.session[_POST_LOGIN_NEXT] = next_url
    login_url = f"/login?next={quote(next_url, safe='')}"
    return templates.TemplateResponse(
        "billing_checkout.html",
        _checkout_ctx(
            request,
            plan_obj=plan_obj,
            cycle=cycle_n,
            amount=amount,
            gateway_ok=True,
            guest_mode=True,
            login_url=login_url,
            plans_url="/#planos",
        ),
    )


@router.post("/billing/checkout")
async def checkout_create(
    request: Request,
    db: Session = Depends(get_db),
    user: Optional[User] = Depends(maybe_auth_user),
):
    ensure_csrf_token(request)
    form = await request.form()
    plan_id = str(form.get("plan") or "pro")
    cycle = normalize_cycle(str(form.get("cycle") or "m"))
    plan_obj = get_plan(plan_id)
    if not plan_obj:
        return RedirectResponse("/billing/checkout?plan=master&cycle=m", status_code=303)

    amount = charge_amount(plan_obj, cycle)
    if amount > 0:
        wa = _whatsapp_checkout(_whatsapp_plan_text(plan_obj, cycle, amount))
        if wa is not None:
            return wa
    guest_name = str(form.get("guest_name") or "").strip()[:120]
    guest_email = str(form.get("guest_email") or "").strip()

    if not _pix_configured():
        return templates.TemplateResponse(
            "billing_checkout.html",
            _checkout_ctx(
                request,
                plan_obj=plan_obj,
                cycle=cycle,
                amount=amount,
                payment=_demo_payment(plan_obj.id, cycle, amount),
                gateway_ok=False,
                demo_mode=True,
            ),
        )

    # Guest checkout (nome + e-mail) quando anônimo.
    if user is None:
        from app.utils.account_activation import find_user_by_email, resolve_checkout_user
        from app.utils.signup_requests import is_gmail_address, normalize_email

        allowed, retry_after = check_auth_rate_limit(request, action="checkout")
        if not allowed:
            return templates.TemplateResponse(
                "billing_checkout.html",
                _checkout_ctx(
                    request,
                    plan_obj=plan_obj,
                    cycle=cycle,
                    amount=amount,
                    gateway_ok=True,
                    guest_mode=True,
                    guest_name=guest_name,
                    guest_email=guest_email,
                    error=f"Muitas tentativas. Aguarde {retry_after}s.",
                ),
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )

        email_norm = normalize_email(guest_email)
        if len(guest_name) < 2:
            return templates.TemplateResponse(
                "billing_checkout.html",
                _checkout_ctx(
                    request,
                    plan_obj=plan_obj,
                    cycle=cycle,
                    amount=amount,
                    gateway_ok=True,
                    guest_mode=True,
                    guest_name=guest_name,
                    guest_email=guest_email,
                    error="Informe seu nome completo.",
                ),
                status_code=400,
            )
        if not is_gmail_address(email_norm):
            return templates.TemplateResponse(
                "billing_checkout.html",
                _checkout_ctx(
                    request,
                    plan_obj=plan_obj,
                    cycle=cycle,
                    amount=amount,
                    gateway_ok=True,
                    guest_mode=True,
                    guest_name=guest_name,
                    guest_email=guest_email,
                    error="Use um Gmail válido (@gmail.com). Outros e-mails não são aceitos.",
                ),
                status_code=400,
            )
        existing = find_user_by_email(db, email_norm)
        if existing is not None and not bool(getattr(existing, "must_set_password", False)):
            return templates.TemplateResponse(
                "billing_checkout.html",
                _checkout_ctx(
                    request,
                    plan_obj=plan_obj,
                    cycle=cycle,
                    amount=amount,
                    gateway_ok=True,
                    guest_mode=True,
                    guest_name=guest_name,
                    guest_email=guest_email,
                    error="Este Gmail já tem conta. Entre para gerar o PIX.",
                ),
                status_code=400,
            )
        try:
            user, _created = resolve_checkout_user(
                db, email=email_norm, name=guest_name
            )
            db.commit()
        except ValueError as exc:
            return templates.TemplateResponse(
                "billing_checkout.html",
                _checkout_ctx(
                    request,
                    plan_obj=plan_obj,
                    cycle=cycle,
                    amount=amount,
                    gateway_ok=True,
                    guest_mode=True,
                    guest_name=guest_name,
                    guest_email=guest_email,
                    error=str(exc),
                ),
                status_code=400,
            )
        except Exception as exc:
            log.exception("checkout guest user resolve failed: %s", exc)
            try:
                db.rollback()
            except Exception:
                pass
            # Schema novo (must_set_password etc.) pode ter falhado no boot — migra 1x.
            try:
                from core.database import init_db

                init_db()
                user, _created = resolve_checkout_user(
                    db, email=email_norm, name=guest_name
                )
                db.commit()
            except Exception as exc2:
                log.exception("checkout guest retry after migrate failed: %s", exc2)
                try:
                    db.rollback()
                except Exception:
                    pass
                return templates.TemplateResponse(
                    "billing_checkout.html",
                    _checkout_ctx(
                        request,
                        plan_obj=plan_obj,
                        cycle=cycle,
                        amount=amount,
                        gateway_ok=True,
                        guest_mode=True,
                        guest_name=guest_name,
                        guest_email=guest_email,
                        error="Atualizando banco… espere 15s, recarregue e tente de novo.",
                    ),
                    status_code=503,
                )

    assert user is not None
    payment = _latest_unpaid_plan_payment(db, user, plan_obj.id, cycle, amount)
    if payment is not None:
        payment = _confirm_pending_payment(request, db, payment)
        if payment.paid:
            if payment.external_id:
                _remember_guest_payment(request, payment.external_id)
            return _paid_checkout_redirect(payment)
    paid_payment = _recent_paid_plan_payment(db, user, plan_obj.id, cycle, amount)
    if paid_payment is not None:
        if paid_payment.external_id:
            _remember_guest_payment(request, paid_payment.external_id)
        return _paid_checkout_redirect(paid_payment)
    payment = _reuse_pending_payment(db, user, plan_obj.id, cycle, amount)
    if payment is None:
        pending = _latest_unpaid_plan_payment(db, user, plan_obj.id, cycle, amount)
        created = pending.created_at if pending is not None else None
        if created is not None and created.tzinfo is None:
            created = created.replace(tzinfo=dt.timezone.utc)
        if pending is not None and created is not None and created >= dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=48):
            payment = pending
    error = None
    if payment is None:
        try:
            payment = _create_plan_pix(
                request=request,
                db=db,
                user=user,
                plan_obj=plan_obj,
                cycle=cycle,
                amount=amount,
                guest_email=guest_email or user.email,
                guest_name=guest_name or user.display_name,
            )
        except _GATEWAY_ERRORS as exc:
            log.warning("checkout create failed user=%s: %s", user.id, exc)
            error = f"Não foi possível gerar o PIX: {exc}"

    if payment and payment.external_id:
        _remember_guest_payment(request, payment.external_id)
        if not payment.paid:
            payment = _confirm_pending_payment(request, db, payment)
        if payment.paid:
            return _paid_checkout_redirect(payment)
    payment = _ensure_payment_qr(db, payment)

    return templates.TemplateResponse(
        "billing_checkout.html",
        _checkout_ctx(
            request,
            plan_obj=plan_obj,
            cycle=cycle,
            amount=amount,
            payment=payment,
            error=error,
            gateway_ok=True,
            await_activation=bool(getattr(user, "must_set_password", False)),
            guest_name=guest_name or (user.display_name or ""),
            guest_email=guest_email or (user.email or ""),
        ),
        status_code=502 if error else 200,
    )


@router.get("/billing/paid")
def billing_paid_page(
    request: Request,
    ext: str = "",
    db: Session = Depends(get_db),
    user: Optional[User] = Depends(maybe_auth_user),
):
    """Pós-pagamento: instruções de e-mail de ativação (guest) ou dashboard."""
    ensure_csrf_token(request)
    external_id = (ext or "").strip()
    payment = None
    if external_id:
        payment = db.scalar(select(PlanPayment).where(PlanPayment.external_id == external_id))
    if payment is not None and not payment.paid:
        payment = _confirm_pending_payment(request, db, payment)
    allowed = False
    if payment and user is not None and payment.user_id == user.id:
        allowed = True
    elif payment and _guest_owns_payment(request, external_id):
        allowed = True
    pay_user = db.get(User, payment.user_id) if payment else None
    await_act = bool(pay_user and getattr(pay_user, "must_set_password", False))
    email_hint = ""
    if pay_user and (pay_user.email or ""):
        em = pay_user.email
        parts = em.split("@", 1)
        email_hint = (parts[0][:2] + "***@" + parts[1]) if len(parts) == 2 else "***"
    return templates.TemplateResponse(
        "billing_paid.html",
        {
            "request": request,
            "csrf_token": request.session.get("csrf_token", ""),
            "allowed": allowed,
            "paid": bool(payment and payment.paid),
            "await_activation": await_act,
            "email_hint": email_hint,
            "plan_id": payment.plan_id if payment else "",
            "extra_purchase": bool(payment and extra_qty_from_plan_id(payment.plan_id)),
            "extra_receipt": payment if allowed and payment and payment.paid and payment.cycle == EXTRA_CYCLE else None,
            "external_id": external_id,
        },
    )


@router.get("/billing/contas-extras")
def extras_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.utils.account_health import VISIBLE_ACCOUNT_STATUSES
    from app.utils.account_limits import account_limit_label, resolve_account_limit
    from models.models import InstagramAccount

    ensure_csrf_token(request)
    ig_count = (
        db.scalar(
            select(func.count(InstagramAccount.id)).where(
                InstagramAccount.user_id == user.id,
                InstagramAccount.status.in_(VISIBLE_ACCOUNT_STATUSES),
            )
        )
        or 0
    )
    limit = resolve_account_limit(user)
    unit = extra_account_unit_price(getattr(user, "plan_id", None))
    unlimited = bool(getattr(user, "is_owner", False) or getattr(user, "is_admin", False))
    gateway_ok = _pix_configured()
    recargas = db.scalars(
        select(PlanPayment)
        .where(
            PlanPayment.user_id == user.id,
            PlanPayment.cycle == EXTRA_CYCLE,
            PlanPayment.paid.is_(True),
        )
        .order_by(PlanPayment.paid_at.desc().nulls_last(), PlanPayment.id.desc())
        .limit(10)
    ).all()
    return templates.TemplateResponse(
        "billing_extras.html",
        {
            "request": request,
            "user": user,
            "csrf_token": request.session.get("csrf_token", ""),
            "ig_count": int(ig_count),
            "account_limit_label": account_limit_label(limit),
            "remaining": max(0, limit - ig_count) if limit is not None else None,
            "recargas": [(payment, extra_qty_from_plan_id(payment.plan_id)) for payment in recargas],
            "extra_accounts": int(getattr(user, "extra_accounts", 0) or 0),
            "unit_price": unit,
            "unlimited": unlimited,
            "can_buy": (not unlimited) and unit is not None,
            "qty_max": EXTRA_QTY_MAX,
            "error": request.query_params.get("error") or "",
            "gateway_ok": gateway_ok,
            "whatsapp_checkout": not gateway_ok and settings.checkout_via_whatsapp,
        },
    )


@router.post("/billing/contas-extras")
async def extras_create(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_auth_user),
):
    ensure_csrf_token(request)
    form = await request.form()
    try:
        qty = int(str(form.get("qty") or "0"))
    except ValueError:
        qty = 0
    if qty < 1 or qty > EXTRA_QTY_MAX:
        return RedirectResponse("/billing/contas-extras?error=qty", status_code=303)
    if bool(getattr(user, "is_owner", False) or getattr(user, "is_admin", False)):
        return RedirectResponse("/billing/contas-extras?error=unlimited", status_code=303)
    unit = extra_account_unit_price(getattr(user, "plan_id", None))
    if unit is None:
        return RedirectResponse("/billing/contas-extras?error=plan", status_code=303)
    amount = round(float(unit) * qty, 2)
    plan_id = f"extra-{qty}"
    if not _pix_configured():
        valor = f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        wa = _whatsapp_checkout(
            f"Oi! Quero comprar {qty} conta(s) extra(s) no ZayonFlow - R$ {valor}. Como faço o pagamento?"
        )
        if wa is not None:
            return wa
        return RedirectResponse(
            f"/billing/checkout?ext=demo-extra-{qty}",
            status_code=303,
        )
    payment = _reuse_pending_payment(db, user, plan_id, EXTRA_CYCLE, amount)
    if payment is None:
        try:
            payment = _create_plan_pix(
                request=request,
                db=db,
                user=user,
                plan_obj=_extra_plan(qty),
                cycle=EXTRA_CYCLE,
                amount=amount,
            )
        except _GATEWAY_ERRORS as exc:
            log.warning("extras PIX failed user=%s: %s", user.id, exc)
            return RedirectResponse("/billing/contas-extras?error=pix", status_code=303)
    if payment and payment.external_id:
        _remember_guest_payment(request, payment.external_id)
    return RedirectResponse(
        f"/billing/checkout?ext={quote(payment.external_id, safe='')}",
        status_code=303,
    )


@router.get("/billing/test-pix")
def billing_test_pix(
    request: Request,
    amount: float = 200.0,
    db: Session = Depends(get_db),
    user: User = Depends(get_auth_user),
):
    """Owner-only: gera PIX avulso (teste de API, não libera plano)."""
    if not bool(getattr(user, "is_owner", False)):
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    if not _pix_configured():
        return JSONResponse({"ok": False, "error": "pix_not_configured"}, status_code=503)
    amt = round(float(amount), 2)
    if amt < 3 or amt > 5000:
        return JSONResponse({"ok": False, "error": "amount_out_of_range"}, status_code=400)
    external_id = f"zf-test-{user.id}-{secrets.token_hex(4)}"
    gw = _active_gateway()
    try:
        if gw == "syncpay":
            tx = syncpay.create_pix(
                amount=amt,
                external_id=external_id,
                description=f"ZayonFlow teste PIX R${amt:.2f}",
                customer_name=user.display_name or user.username or "Owner",
                customer_email=(user.email or "owner@zayonflow.com"),
            )
        elif gw == "wiinpay":
            tx = wiinpay.create_pix(
                amount=amt,
                external_id=external_id,
                description=f"ZayonFlow teste PIX R${amt:.2f}",
                webhook_url=_webhook_url(request),
                customer_name=user.display_name or user.username or "Owner",
                customer_email=(user.email or "owner@zayonflow.com"),
            )
        else:
            tx = tichupay.create_pix(
                amount=amt,
                external_id=external_id,
                description=f"ZayonFlow teste PIX R${amt:.2f}",
                webhook_url=_webhook_url(request),
                customer_id=str(user.id),
                customer_name=user.display_name or user.username,
                product_id="test-pix",
                product_name="Teste API",
            )
    except _GATEWAY_ERRORS as exc:
        return JSONResponse(
            {"ok": False, "error": str(exc), "code": getattr(exc, "code", None), "gateway": gw},
            status_code=502,
        )
    return JSONResponse(
        {
            "ok": True,
            "gateway": gw,
            "external_id": tx.get("external_id") or external_id,
            "amount": amt,
            "status": tx.get("status"),
            "pix_copia_cola": tx.get("pix_copia_cola"),
            "qr_code_base64": tx.get("qr_code_base64"),
            "expires_at": tx.get("expires_at"),
            "note": "PIX de teste — pagamento NÃO libera plano automaticamente",
        }
    )


@router.post("/billing/card")
async def checkout_card(
    request: Request,
    db: Session = Depends(get_db),
    user: Optional[User] = Depends(maybe_auth_user),
):
    """Cobra no cartão com o token do iFrame SyncPay. Valor sempre do PIX salvo, nunca do navegador."""
    if not syncpay.card_configured():
        return JSONResponse({"ok": False, "error": "Cartão indisponível."}, status_code=503)
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "Pedido inválido."}, status_code=400)

    external_id = str(body.get("ext") or "").strip()
    base = db.scalar(select(PlanPayment).where(PlanPayment.external_id == external_id)) if external_id else None
    if base is None:
        return JSONResponse({"ok": False, "error": "Pagamento não encontrado."}, status_code=404)
    owns = (user is not None and base.user_id == user.id) or _guest_owns_payment(request, external_id)
    if not owns:
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    if base.paid:
        return JSONResponse({"ok": True, "ext": base.external_id, "paid": True})

    cpf = syncpay.valid_cpf(str(body.get("cpf") or ""))
    if not cpf:
        return JSONResponse({"ok": False, "error": "CPF inválido."}, status_code=400)
    try:
        installments = int(body.get("installments") or 1)
    except (TypeError, ValueError):
        installments = 1

    allowed, retry_after = check_auth_rate_limit(request, action="card")
    if not allowed:
        return JSONResponse(
            {"ok": False, "error": f"Muitas tentativas no cartão. Aguarde {retry_after}s ou pague no PIX."},
            status_code=429,
        )

    try:
        amount = float(base.amount)
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "Valor inválido."}, status_code=400)

    pay_user = db.get(User, base.user_id)
    name = (base.guest_name or (pay_user.display_name if pay_user else "") or (pay_user.username if pay_user else "") or "").strip()
    email = (base.guest_email or (pay_user.email if pay_user else "") or "").strip()
    page_url = f"{_public_base(request)}/billing/checkout"
    if not page_url.startswith("https://"):
        page_url = "https://zayonflow.com/billing/checkout"
    try:
        token = str(body.get("token") or "").strip()
        installments = syncpay.card_installments(token, installments)
        tx_id = syncpay.charge_card(
            amount=amount,
            installments=installments,
            card_token=token,
            customer_name=name,
            customer_email=email or f"user{base.user_id}@zayonflow.local",
            cpf=cpf,
            ip=client_ip(request) or "0.0.0.0",
            user_agent=request.headers.get("user-agent") or "",
            page_url=page_url,
            metadata={
                "customer_id": str(base.user_id),
                "order": base.external_id,
                "product": base.plan_id,
                "logged_in": user is not None,
            },
        )
    except syncpay.SyncPayError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=402)

    card_payment = PlanPayment(
        user_id=base.user_id,
        external_id=f"{base.external_id}-card-{secrets.token_hex(3)}",
        provider_tx_id=tx_id,
        plan_id=base.plan_id,
        cycle=base.cycle,
        amount=base.amount,
        status="card_pending",
        paid=False,
        response_json=syncpay.dumps_safe({"method": "card", "installments": installments, "transaction_id": tx_id}),
        guest_email=base.guest_email,
        guest_name=base.guest_name,
    )
    db.add(card_payment)
    db.commit()
    if not tx_id:
        log.warning("syncpay card without transaction_id payment=%s", card_payment.id)
    _remember_guest_payment(request, card_payment.external_id)
    return JSONResponse({"ok": True, "ext": card_payment.external_id})


@router.get("/billing/status/{external_id}")
def checkout_status(
    request: Request,
    external_id: str,
    db: Session = Depends(get_db),
    user: Optional[User] = Depends(maybe_auth_user),
):
    payment = db.scalar(select(PlanPayment).where(PlanPayment.external_id == external_id))
    if not payment:
        return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)
    allowed = False
    if user is not None and payment.user_id == user.id:
        allowed = True
    elif _guest_owns_payment(request, external_id):
        allowed = True
    if not allowed:
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)

    if not payment.paid and (payment.provider_tx_id or "").strip():
        try:
            _maybe_consult_gateway(request, db, payment)
            db.refresh(payment)
        except Exception:
            log.exception("status confirm failed payment=%s", payment.id)
            try:
                db.rollback()
            except Exception:
                pass

    pay_user = db.get(User, payment.user_id)
    await_activation = bool(pay_user and getattr(pay_user, "must_set_password", False))
    return JSONResponse(
        {
            "ok": True,
            "paid": bool(payment.paid),
            "status": payment.status,
            "plan_id": payment.plan_id,
            "await_activation": await_activation,
            "activation_email_sent": bool(payment.activation_email_sent_at),
        }
    )


def _finalize_paid_payment(
    request: Request,
    db: Session,
    payment: PlanPayment,
    *,
    tx_id: str | None,
    source: str,
) -> str:
    """Trava a linha, ativa uma vez e grava paid=True no mesmo commit."""
    bind = db.get_bind()
    sqlite = bind is not None and bind.dialect.name == "sqlite"
    if sqlite:
        _sqlite_payment_lock.acquire()
    try:
        locked = _locked_payment(db, payment.id)
        if locked is None:
            db.rollback()
            return "missing"
        if locked.paid:
            db.rollback()
            return "already"
        if tx_id and not locked.provider_tx_id:
            locked.provider_tx_id = tx_id
        already_paid = bool(locked.paid)
        _activate_payment(db, locked)
        try:
            from app.utils.account_activation import send_activation_for_payment

            if not already_paid or not locked.activation_email_sent_at:
                send_activation_for_payment(
                    db,
                    locked,
                    public_base=_public_base(request),
                    force=False,
                )
        except Exception as exc:
            log.warning(
                "activation email after webhook failed payment=%s source=%s: %s",
                locked.id,
                source,
                exc,
            )
        db.commit()
        log.info(
            "%s payment confirmed user=%s plan=%s external_id=%s",
            source,
            locked.user_id,
            locked.plan_id,
            locked.external_id,
        )
        return "activated"
    except Exception:
        db.rollback()
        raise
    finally:
        if sqlite:
            _sqlite_payment_lock.release()


def _mark_payment_status(db: Session, payment: PlanPayment, status: str) -> None:
    bind = db.get_bind()
    sqlite = bind is not None and bind.dialect.name == "sqlite"
    if sqlite:
        _sqlite_payment_lock.acquire()
    try:
        locked = _locked_payment(db, payment.id)
        if locked is None or locked.paid:
            db.rollback()
            return
        locked.status = status
        db.add(locked)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        if sqlite:
            _sqlite_payment_lock.release()


def _wiinpay_consult_ids(payment: PlanPayment, tx_id: str | None = None) -> list[str]:
    """Ids que a consulta GET /payment/list/{paymentId} aceita. O id do webhook pode ser outro."""
    found: list[str] = []

    def _add(value: object) -> None:
        text = str(value or "").strip()
        if text and text not in found:
            found.append(text)

    _add(payment.provider_tx_id)
    _add(tx_id)
    raw_text = payment.response_json or ""
    if raw_text:
        try:
            stored = json.loads(raw_text)
        except Exception:
            stored = None
        if isinstance(stored, dict):
            _add(stored.get("paymentId"))
            _add(stored.get("id"))
            raw = stored.get("raw") if isinstance(stored.get("raw"), dict) else stored
            data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
            if isinstance(data, dict):
                _add(data.get("paymentId"))
                payment_obj = data.get("payment") if isinstance(data.get("payment"), dict) else None
                if payment_obj:
                    _add(payment_obj.get("paymentId"))
    return found


def _confirm_wiinpay_payment(
    request: Request,
    db: Session,
    payment: PlanPayment,
    *,
    tx_id: str | None = None,
) -> str:
    """Reconsulta a WiinPay e só então ativa. Não confia no JSON do webhook."""
    if payment.paid:
        return "already"
    consult_ids = _wiinpay_consult_ids(payment, tx_id)
    if not consult_ids:
        return "unavailable"
    consulted = None
    consult_id = ""
    for candidate in consult_ids:
        try:
            consulted = wiinpay.fetch_payment(candidate)
            consult_id = candidate
            break
        except wiinpay.WiinPayError as exc:
            log.warning(
                "wiinpay consult failed payment=%s http=%s",
                payment.id,
                getattr(exc, "status", None),
            )
    if not isinstance(consulted, dict) or not consult_id:
        return "unavailable"

    snap = wiinpay.consult_snapshot(consulted)
    consulted_id = str(snap.get("payment_id") or "").strip()
    snap_ext = str(snap.get("external_id") or "").strip()
    known_ids = {consult_id, (payment.provider_tx_id or "").strip()}
    if consulted_id and consulted_id not in known_ids:
        if snap_ext and snap_ext == payment.external_id:
            payment.provider_tx_id = consulted_id
            db.add(payment)
        else:
            return "unavailable"
    if not wiinpay.snapshot_is_paid(snap):
        return "unpaid"

    confirmed = _as_money(snap.get("value"))
    expected = _as_money(payment.amount)
    if confirmed is None or expected is None:
        return "amount_missing"
    if not _order_matches(
        payment,
        external_id=str(snap.get("external_id") or ""),
        currency=str(snap.get("currency") or ""),
        product="",
    ):
        _mark_payment_status(db, payment, "order_mismatch")
        log.warning("wiinpay order mismatch payment=%s", payment.id)
        return "mismatch"
    if confirmed < expected:
        _mark_payment_status(db, payment, "amount_mismatch")
        log.warning("wiinpay amount mismatch payment=%s", payment.id)
        return "mismatch"
    _finalize_paid_payment(request, db, payment, tx_id=consult_id, source="wiinpay")
    return "activated"


def _find_plan_payment(db: Session, *, external_id: str | None, tx_id: str | None) -> PlanPayment | None:
    by_ext = None
    by_tx = None
    if external_id:
        by_ext = db.scalar(select(PlanPayment).where(PlanPayment.external_id == external_id))
    if tx_id:
        by_tx = db.scalar(select(PlanPayment).where(PlanPayment.provider_tx_id == tx_id))
    if by_ext is not None and by_tx is not None and by_ext.id != by_tx.id:
        return None
    return by_ext or by_tx


@router.post("/webhooks/wiinpay")
async def wiinpay_webhook(request: Request, db: Session = Depends(get_db)):
    token = (request.query_params.get("token") or "").strip()
    secret = (request.query_params.get("wh") or "").strip()
    expected_token = (settings.wiinpay_webhook_token or "").strip()
    if expected_token and not wiinpay.verify_webhook_token(token or None):
        return _reject_webhook(request, gateway="wiinpay", reason="bad_global_token", status=401)

    raw = await request.body()
    try:
        body = json.loads(raw.decode("utf-8") or "{}")
    except Exception:
        return _reject_webhook(request, gateway="wiinpay", reason="bad_json", status=400)

    if not isinstance(body, dict):
        return _reject_webhook(request, gateway="wiinpay", reason="bad_payload", status=400)

    _ignored_paid, external_id, tx_id = wiinpay.parse_payment_event(body)
    payment = _find_plan_payment(db, external_id=external_id, tx_id=tx_id)
    if payment is None:
        log.info("wiinpay webhook ignored ip=%s reason=unknown_payment", client_ip(request) or "-")
        return JSONResponse({"ok": True})

    if not _wiinpay_secret_ok(payment, secret):
        reason = "missing_secret" if not secret else "bad_secret"
        if not (payment.webhook_secret or "").strip() and not _legacy_wiinpay_allowed(payment):
            reason = "legacy_window_closed"
        return _reject_webhook(request, gateway="wiinpay", reason=reason, status=401)

    if not (payment.webhook_secret or "").strip():
        log.warning(
            "wiinpay webhook legacy without secret ip=%s payment=%s",
            client_ip(request) or "-",
            payment.id,
        )

    if payment.paid:
        return JSONResponse({"ok": True})

    result = _confirm_wiinpay_payment(request, db, payment, tx_id=tx_id)
    if result == "unavailable":
        return _reject_webhook(request, gateway="wiinpay", reason="consult_unavailable", status=503)
    if result == "unpaid":
        log.info(
            "wiinpay webhook not paid on consult ip=%s payment=%s",
            client_ip(request) or "-",
            payment.id,
        )
        return JSONResponse({"ok": False}, status_code=503)
    if result == "amount_missing":
        return _reject_webhook(request, gateway="wiinpay", reason="consult_amount_missing", status=503)
    return JSONResponse({"ok": True})


_SYNCPAY_DEAD_STATUSES = frozenset({"failed", "refused", "med", "refunded"})


def _confirm_syncpay_payment(request: Request, db: Session, payment: PlanPayment) -> str:
    """Consulta GET /transaction e ativa só com status completed e valor cheio."""
    if payment.paid:
        return "already"
    ident = (payment.provider_tx_id or "").strip()
    if not ident:
        return "unavailable"
    try:
        snap = syncpay.fetch_transaction(ident)
    except syncpay.SyncPayError as exc:
        log.warning("syncpay consult failed payment=%s http=%s", payment.id, getattr(exc, "status", None))
        return "unavailable"
    return _apply_syncpay_status(
        request, db, payment, status=snap["status"], amount=snap["amount"], currency=snap["currency"]
    )


def _apply_syncpay_status(
    request: Request,
    db: Session,
    payment: PlanPayment,
    *,
    status: str,
    amount: object,
    currency: str,
) -> str:
    if payment.paid:
        return "already"
    if status in _SYNCPAY_DEAD_STATUSES:
        _mark_payment_status(db, payment, status)
        return "unpaid"
    if not syncpay.is_paid(status):
        return "unpaid"
    confirmed = _as_money(amount)
    expected = _as_money(payment.amount)
    if confirmed is None or expected is None:
        return "amount_missing"
    if not _order_matches(payment, external_id="", currency=currency, product=""):
        _mark_payment_status(db, payment, "order_mismatch")
        log.warning("syncpay order mismatch payment=%s", payment.id)
        return "mismatch"
    if confirmed < expected:
        _mark_payment_status(db, payment, "amount_mismatch")
        log.warning("syncpay amount mismatch payment=%s", payment.id)
        return "mismatch"
    _finalize_paid_payment(request, db, payment, tx_id=payment.provider_tx_id, source="syncpay")
    return "activated"


def _syncpay_event_seen(event_id: str) -> bool:
    client = syncpay._redis()
    if client is None or not event_id:
        return False
    try:
        return bool(client.exists(f"syncpay:evt:{event_id}"))
    except Exception:
        return False


def _syncpay_event_done(event_id: str) -> None:
    client = syncpay._redis()
    if client is None or not event_id:
        return
    try:
        client.set(f"syncpay:evt:{event_id}", "1", ex=3 * 86400)
    except Exception:
        pass


@router.post("/webhooks/syncpay")
async def syncpay_webhook(request: Request, db: Session = Depends(get_db)):
    raw = await request.body()
    secret = (settings.syncpay_webhook_secret or "").strip()
    if not secret:
        return _reject_webhook(request, gateway="syncpay", reason="missing_secret", status=503)
    if not syncpay.verify_signature(raw, request.headers.get("x-syncpay-signature"), secret):
        return _reject_webhook(request, gateway="syncpay", reason="bad_signature", status=401)

    try:
        body = json.loads(raw.decode("utf-8") or "{}")
    except Exception:
        return _reject_webhook(request, gateway="syncpay", reason="bad_json", status=400)
    if not isinstance(body, dict):
        return _reject_webhook(request, gateway="syncpay", reason="bad_payload", status=400)

    evt = syncpay.parse_transaction_event(body)
    if evt["event"] not in {"transaction", "transaction.updated", "transaction.created"}:
        return JSONResponse({"ok": True})
    if evt["event_id"] and _syncpay_event_seen(evt["event_id"]):
        return JSONResponse({"ok": True})
    if not evt["reference_id"]:
        return JSONResponse({"ok": True})

    payment = db.scalar(select(PlanPayment).where(PlanPayment.provider_tx_id == evt["reference_id"]))
    if payment is None:
        log.info("syncpay webhook ignored ip=%s reason=unknown_payment", client_ip(request) or "-")
        _syncpay_event_done(evt["event_id"])
        return JSONResponse({"ok": True})
    if payment.paid:
        _syncpay_event_done(evt["event_id"])
        return JSONResponse({"ok": True})

    result = _apply_syncpay_status(
        request, db, payment, status=evt["status"], amount=evt["amount"], currency=evt["currency"]
    )

    if result in ("unavailable", "amount_missing"):
        return _reject_webhook(request, gateway="syncpay", reason=result, status=503)
    _syncpay_event_done(evt["event_id"])
    return JSONResponse({"ok": True})


@router.post("/billing/syncpay/webhook-setup")
def syncpay_webhook_setup(
    request: Request,
    user: User = Depends(get_auth_user),
):
    """Owner: cadastra o webhook `transaction` na SyncPay e devolve o segredo (só aparece agora)."""
    if not bool(getattr(user, "is_owner", False)):
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    if not syncpay.configured():
        return JSONResponse({"ok": False, "error": "syncpay_not_configured"}, status_code=503)
    url = f"{_public_base(request)}/webhooks/syncpay"
    try:
        data = syncpay.create_webhook(url)
    except syncpay.SyncPayError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=502)
    return JSONResponse(
        {
            "ok": True,
            "url": url,
            "token": data.get("token"),
            "note": "Coloque o token na variável SYNCPAY_WEBHOOK_SECRET do Railway.",
        },
        headers={"Cache-Control": "no-store"},
    )


def _tichu_signed_amount(body: dict) -> object:
    tx = body.get("transaction") if isinstance(body.get("transaction"), dict) else {}
    for src in (body, tx):
        for key in ("amount", "value"):
            if src.get(key) is not None:
                return src.get(key)
    return None


def _tichu_signed_currency(body: dict) -> str:
    tx = body.get("transaction") if isinstance(body.get("transaction"), dict) else {}
    for src in (body, tx):
        raw = src.get("currency")
        if raw:
            return str(raw)
    return ""


def _tichu_signed_product(body: dict) -> str:
    tx = body.get("transaction") if isinstance(body.get("transaction"), dict) else {}
    for src in (body, tx):
        prod = src.get("product")
        if isinstance(prod, dict) and prod.get("id"):
            return str(prod.get("id"))
        if isinstance(prod, str) and prod.strip():
            return prod.strip()
    return ""


@router.post("/webhooks/tichupay")
async def tichupay_webhook(request: Request, db: Session = Depends(get_db)):
    """Legado. Desligado por padrão via TICHUPAY_WEBHOOK_ENABLED."""
    if not bool(getattr(settings, "tichupay_webhook_enabled", False)):
        return _reject_webhook(request, gateway="tichupay", reason="disabled", status=404)

    raw = await request.body()
    sig = request.headers.get("x-webhook-signature")
    if not tichupay.verify_webhook_signature(raw, sig):
        return _reject_webhook(request, gateway="tichupay", reason="bad_signature", status=401)

    try:
        body = json.loads(raw.decode("utf-8") or "{}")
    except Exception:
        return _reject_webhook(request, gateway="tichupay", reason="bad_json", status=400)

    if not isinstance(body, dict):
        return _reject_webhook(request, gateway="tichupay", reason="bad_payload", status=400)

    # O cabeçalho x-webhook-event fica fora da assinatura. Só o corpo vale.
    event, external_id, tx_id = tichupay.parse_payment_event(body)

    if event != "payment.confirmed":
        return JSONResponse({"ok": True})

    payment = _find_plan_payment(db, external_id=external_id, tx_id=tx_id)
    if payment is None:
        log.info("tichupay webhook ignored ip=%s reason=unknown_payment", client_ip(request) or "-")
        return JSONResponse({"ok": True})

    if payment.paid:
        return JSONResponse({"ok": True})

    confirmed = _as_money(_tichu_signed_amount(body))
    expected = _as_money(payment.amount)
    if confirmed is None or expected is None:
        return _reject_webhook(request, gateway="tichupay", reason="amount_missing", status=503)

    if not _order_matches(
        payment,
        external_id=external_id or "",
        currency=_tichu_signed_currency(body),
        product=_tichu_signed_product(body),
    ):
        _mark_payment_status(db, payment, "order_mismatch")
        log.warning(
            "tichupay webhook order mismatch ip=%s payment=%s",
            client_ip(request) or "-",
            payment.id,
        )
        return JSONResponse({"ok": True})

    if confirmed < expected:
        _mark_payment_status(db, payment, "amount_mismatch")
        log.warning(
            "tichupay webhook amount mismatch ip=%s payment=%s",
            client_ip(request) or "-",
            payment.id,
        )
        return JSONResponse({"ok": True})

    _finalize_paid_payment(request, db, payment, tx_id=tx_id, source="tichupay")
    return JSONResponse({"ok": True})


def consume_post_login_next(request: Request) -> Optional[str]:
    """Usado pelo login para redirecionar ao checkout."""
    nxt = request.session.pop(_POST_LOGIN_NEXT, None)
    if not nxt or not isinstance(nxt, str):
        return None
    if not nxt.startswith("/billing/"):
        return None
    return nxt
