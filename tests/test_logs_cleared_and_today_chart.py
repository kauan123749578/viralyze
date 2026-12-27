import datetime as dt
import re

import pytest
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


def test_today_chart_covers_last_24_hours(monkeypatch):
    init_db()
    now = dt.datetime(2026, 12, 27, 0, 37, tzinfo=dash.BRT)
    monkeypatch.setattr(dash, "brt_now", lambda: now)
    with SessionLocal() as db:
        user = User(username="chart_24h", password_hash="unused", plan_id="pro")
        db.add(user)
        db.flush()
        account = InstagramAccount(user_id=user.id, username="conta_24h")
        db.add(account)
        db.flush()
        for minutes in (10, 60, 200, 1430, 1450, 3000):
            created = (now - dt.timedelta(minutes=minutes)).astimezone(dt.timezone.utc).replace(tzinfo=None)
            db.add(PublishLog(account_id=account.id, status="success", content_type="reel", created_at=created))
        db.flush()
        result = dash._build_reels_overview(
            db, user, chart_days=1, account_ids=[account.id], active_automations=0,
            comment_replies_total=0, total_followers=None,
        )
    reels = [pt["reels"] for pt in result["chart"]]
    assert len(reels) == 24
    assert (reels[0], reels[20], reels[22], reels[23], sum(reels)) == (1, 1, 0, 2, 4)
    assert result["chart"][-1]["label"] == "00h"
    assert result["chart"][-1]["tip"] == "23:37 às 00:37"
    assert result["chart_line_path"].count("C") == 23


@pytest.mark.parametrize("every", [1, 2, 3, 4])
def test_steady_rounds_draw_a_calm_line(every):
    counts = [120 if hour % every == 0 else 0 for hour in range(24 + dash._PACE_LEAD_HOURS)]
    pace = dash._smooth_hourly(counts)
    assert len(pace) == 24
    assert max(pace) - min(pace) < 0.2
    assert abs(pace[0] - 120 / every) < 0.2
    assert abs(pace[-1] - pace[0]) <= pace[0] * 0.2
    low, top = dash._chart_range(pace)
    assert low < min(pace) and top >= max(pace)


def test_empty_pace_starts_at_zero():
    assert dash._chart_range(dash._smooth_hourly([0] * (24 + dash._PACE_LEAD_HOURS))) == (0, 4)


def test_reels_chart_uses_observed_values_and_keeps_vertical_headroom():
    counts = [60] * 29 + [84]
    pace = dash._smooth_hourly(counts)
    assert pace[-2:] == [60.0, 61.0]
    low, top = dash._chart_range([54.5, 60, 64.5])
    assert low < 54.5 < 64.5 < top
    assert top - low <= 20
