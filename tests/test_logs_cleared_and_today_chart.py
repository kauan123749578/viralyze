import datetime as dt
import re

from fastapi.testclient import TestClient

import app.routes.dashboard as dash
from app.main import app
from app.security import hash_password
from core.database import SessionLocal, init_db
from models.models import InstagramAccount, PublishLog, User


def _login(client, username):
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/login").text).group(1)
    response = client.post(
        "/login",
        data={"username": username, "password": "pytest-pass", "csrf_token": csrf},
        follow_redirects=False,
    )
    assert response.status_code == 303
    return csrf


def test_cleared_logs_can_be_shown_again_and_support_sees_everything():
    init_db()
    now = dt.datetime.utcnow()
    with SessionLocal() as db:
        user = User(username="cleared_client", password_hash=hash_password("pytest-pass"), plan_id="pro", logs_cleared_at=now)
        admin = User(username="cleared_admin", password_hash=hash_password("pytest-pass"), plan_id="pro", is_admin=True, is_owner=True)
        db.add_all((user, admin))
        db.flush()
        account = InstagramAccount(user_id=user.id, username="conta_limpa")
        db.add(account)
        db.flush()
        db.add_all(
            PublishLog(account_id=account.id, status="success", created_at=now - dt.timedelta(hours=1))
            for _ in range(7)
        )
        db.commit()
        user_id = user.id

    with TestClient(app) as client:
        _login(client, "cleared_client")
        hidden = client.get("/logs").text
        assert "Nenhum log encontrado" in hidden
        assert "7 registros antigos estão escondidos" in hidden
        shown = client.get("/logs?all=1").text
        assert "Mostrando 1-5 de 7 resultados" in shown
        assert "all=1&amp;page=2" in shown

    with TestClient(app) as client:
        _login(client, "cleared_admin")
        page = client.get("/logs").text
        token = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)
        response = client.post(f"/admin/users/{user_id}/impersonate", data={"csrf_token": token}, follow_redirects=False)
        assert response.status_code == 303
        seen = client.get("/logs").text
        assert "Vendo como" in seen
        assert "O cliente limpou esta aba" in seen
        assert "Mostrando 1-5 de 7 resultados" in seen


def test_today_line_stops_at_current_hour(monkeypatch):
    def overview(hour, days=1):
        monkeypatch.setattr(dash, "brt_now", lambda: dt.datetime(2026, 12, 27, hour, 24, tzinfo=dash.BRT))
        return dash._build_reels_overview(
            None, None, chart_days=days, account_ids=[], active_automations=0,
            comment_replies_total=0, total_followers=None,
        )

    midnight = overview(0)
    assert "C" not in midnight["chart_line_path"]
    assert midnight["chart_mark"]["x"] == 0
    assert [bool(pt.get("future")) for pt in midnight["chart"]] == [False] + [True] * 7
    assert overview(10)["chart_line_path"].count("C") == 3
    assert overview(23)["chart_line_path"].count("C") == 7
    yesterday = overview(0, days=0)
    assert yesterday["chart_line_path"].count("C") == 7
    assert yesterday["chart_mark"] is None
