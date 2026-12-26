import datetime as dt
import re

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.main import app
from app.routes.admin import _last_admin_payments, _payment_view
from app.routes.dashboard import _top_platform_players, _viewer_rank_entry
from app.security import hash_password
from core.database import SessionLocal, init_db
from models.models import InstagramAccount, PlanPayment, PublishLog, SignupRequest, User


def test_admin_filters_and_demo_isolation():
    init_db()
    with SessionLocal() as db:
        owner = User(username="test_admin_panel", password_hash=hash_password("pytest-pass"), is_owner=True)
        paid = User(username="dashboard_paid", password_hash="unused", plan_id="pro", email="dash-admin@example.test")
        free = User(username="dashboard_free", password_hash="unused", plan_id="free")
        demo = User(username="dashboard_demo_profile", password_hash="unused", is_demo=True)
        db.add_all([owner, paid, free, demo])
        db.flush()
        db.add(PlanPayment(
            user_id=paid.id, external_id="checkout-dashboard-paid", plan_id="pro", cycle="m",
            amount="99.90", status="paid", paid=True,
        ))
        db.add(PlanPayment(
            user_id=paid.id, external_id="admin-historical-grant", plan_id="pro", cycle="a",
            amount="999.99", status="paid", paid=True,
        ))
        db.add(SignupRequest(username="dashboard_pending", email="pending@gmail.com", password_hash="unused"))
        demo_account = InstagramAccount(user_id=demo.id, username="dashboard_demo_ig")
        real_account = InstagramAccount(user_id=paid.id, username="dashboard_real_ig")
        db.add_all([demo_account, real_account])
        db.flush()
        db.add_all([
            PublishLog(account_id=demo_account.id, status="success"),
            PublishLog(account_id=demo_account.id, status="success"),
            PublishLog(account_id=real_account.id, status="success"),
        ])
        owner_id, paid_id, demo_id = owner.id, paid.id, demo.id
        db.commit()
        now = dt.datetime.now(dt.timezone.utc)
        start, end = now - dt.timedelta(days=1), now + dt.timedelta(days=1)
        rank = _top_platform_players(db, start, end, db.get(User, owner_id))
        assert paid_id in {row["user_id"] for row in rank}
        demo_entry = next(row for row in rank if row["user_id"] == demo_id)
        assert demo_entry["is_demo"] is True
        assert demo_entry["tier"] == next(row for row in rank if row["user_id"] == paid_id)["tier"]
        assert _viewer_rank_entry(db, start, end, db.get(User, paid_id))["rank"] == 1

    with TestClient(app) as client:
        assert client.get("/admin", follow_redirects=False).status_code != 200
        login = client.get("/login").text
        token = re.search(r'name="csrf_token" value="([^"]+)"', login).group(1)
        response = client.post(
            "/login",
            data={"username": "test_admin_panel", "password": "pytest-pass", "csrf_token": token},
            follow_redirects=False,
        )
        assert response.status_code == 303
        dashboard = client.get("/admin")
        assert dashboard.status_code == 200
        assert "Configurar demos" in dashboard.text and "Ver solicitações" in dashboard.text
        assert "dashboard_demo_profile" not in dashboard.text
        assert "dashboard_pending" not in dashboard.text

        filtered = client.get("/admin", params={
            "q": "@dashboard", "tab": "pagantes", "plan": "pro", "payment": "paid", "per_page": 25,
        })
        assert "@dashboard_paid" in filtered.text
        assert "@dashboard_free" not in filtered.text
        assert "Mostrando 1–1 de 1 usuários" in filtered.text
        assert "per_page=25&amp;page=1&amp;plan=pro&amp;payment=paid" in filtered.text

        sections = client.get("/admin", params={"pedidos": 1, "demos": 1, "demo_edit": demo_id})
        assert "@dashboard_pending" in sections.text
        assert "Gerenciar @dashboard_demo_profile" in sections.text
        assert f"/admin/demo/{demo_id}/set-posts" in sections.text
        assert f"/admin/users/{demo_id}/toggle-ban" not in sections.text

        manage_url = f"/admin/users/{paid_id}/manage"
        modal = client.get(manage_url)
        assert modal.status_code == 200
        assert "Plano e Limites" in modal.text and "Permissões" in modal.text
        assert "R$ 99,90" in modal.text
        assert "999,99" not in modal.text
        assert f"/admin/users/{paid_id}/toggle-admin" in modal.text
        assert client.get(f"/admin/users/{owner_id}/manage").status_code == 404
        assert client.get(f"/admin/users/{demo_id}/manage").status_code == 404
        accounts = client.get(manage_url, params={"section": "accounts"})
        assert "@dashboard_real_ig" in accounts.text
        assert "token" not in accounts.text

        admin_csrf = re.search(r'name="csrf-token" content="([^"]+)"', dashboard.text).group(1)
        plan_url = f"/admin/users/{paid_id}/plan"
        assert client.post(plan_url, data={"plan_id": "creator", "cycle": "a"}, follow_redirects=False).status_code == 403
        response = client.post(
            plan_url,
            data={"plan_id": "creator", "cycle": "a", "csrf_token": admin_csrf},
            follow_redirects=False,
        )
        assert response.status_code == 303
        with SessionLocal() as db:
            paid_user = db.get(User, paid_id)
            assert paid_user.plan_id == "creator" and paid_user.account_limit == 150
            assert db.scalar(select(func.count()).select_from(PlanPayment).where(PlanPayment.user_id == paid_id)) == 2

        for _ in range(2):
            response = client.post(
                f"/admin/users/{paid_id}/toggle-ban",
                data={"active": "false", "csrf_token": admin_csrf},
                follow_redirects=False,
            )
            assert response.headers["location"] == "/admin?ok=ban"
        with SessionLocal() as db:
            assert not db.get(User, paid_id).is_active


def test_admin_payment_states():
    init_db()
    now = dt.datetime.now(dt.timezone.utc)
    future, past = now + dt.timedelta(days=20), now - dt.timedelta(days=1)

    def pay(name, plan="creator", paid=False, **extra):
        return PlanPayment(
            external_id=f"paystate-{name}", plan_id=plan, amount="199.90",
            status="paid" if paid else "pending", paid=paid, **extra,
        )

    cases = {
        # plano liberado pelo painel, sem checkout
        "manual": ("creator", future, [], ("paid", "Pago", "via admin")),
        # PIX novo em aberto não esconde o pagamento feito
        "renewing": ("creator", future, [
            pay("r1", paid=True, paid_at=dt.datetime(2026, 12, 20, 15, tzinfo=dt.timezone.utc),
                created_at=now - dt.timedelta(days=6)),
            pay("r2", created_at=now),
        ], ("paid", "Pago", "R$ 199,90 · 20/12/2026")),
        # contas extras não contam como pagamento do plano
        "extra": ("creator", future, [pay("e1", plan="extra-2", paid=True)], ("paid", "Pago", "via admin")),
        "late": ("creator", past, [pay("l1", paid=True)], ("unpaid", "Vencido", "renovação pendente")),
        "waiting": ("free", future, [pay("w1", expires_at=future)], ("unpaid", "Pendente", "R$ 199,90")),
        "abandoned": ("free", future, [pay("a1", expires_at=past)], ("unpaid", "Não pago", "R$ 199,90")),
        "trial": ("free", future, [], ("none", "Grátis", "")),
        "trial_over": ("free", past, [], ("none", "Teste vencido", "")),
    }
    with SessionLocal() as db:
        for name, (plan, until, payments, expected) in cases.items():
            user = User(username=f"paystate_{name}", password_hash="unused", plan_id=plan, plan_paid_until=until)
            user.plan_payments = payments
            db.add(user)
            db.flush()
            view = _payment_view(user, _last_admin_payments(db, [user.id]).get(user.id))
            assert (view["state"], view["label"], view["detail"]) == expected, name
        db.rollback()
