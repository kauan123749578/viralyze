import base64
import datetime as dt
import re

import pytest
from fastapi.testclient import TestClient

import app.routes.dashboard as dash
from app.main import app
from app.security import hash_password
from core.database import SessionLocal, init_db
from core import storage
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


def test_today_chart_is_hourly_over_last_24_hours(monkeypatch):
    init_db()
    now = dt.datetime(2026, 12, 27, 6, 37, tzinfo=dash.BRT)
    monkeypatch.setattr(dash, "brt_now", lambda: now)
    with SessionLocal() as db:
        user = User(username="chart_hourly", password_hash="unused", plan_id="pro")
        db.add(user)
        db.flush()
        account = InstagramAccount(user_id=user.id, username="conta_hourly")
        db.add(account)
        db.flush()
        # 06:27, 05:37, 05:30, 00:07 hoje, 22:17 de ontem e uma fora da janela.
        for minutes in (10, 60, 67, 390, 500, 1500):
            created = (now - dt.timedelta(minutes=minutes)).astimezone(dt.timezone.utc).replace(tzinfo=None)
            db.add(PublishLog(account_id=account.id, status="success", content_type="reel", created_at=created))
        db.flush()
        result = dash._build_reels_overview(
            db, user, chart_days=1, account_ids=[account.id], active_automations=0,
            comment_replies_total=0, total_followers=None,
        )
    chart = result["chart"]
    reels = [pt["reels"] for pt in chart]
    assert len(reels) == 24
    assert chart[0]["label"] == "07:00" and chart[-1]["label"] == "06:00"
    assert reels[-7:] == [1, 0, 0, 0, 0, 2, 1]
    assert reels[15] == 1 and sum(reels) == 5
    assert chart[-1]["tip"] == "06:00 às 07:00"


def test_dashboard_panel_uses_real_reels_and_keeps_other_users_out(monkeypatch, tmp_path):
    init_db()
    with SessionLocal() as db:
        user = User(username="dash_redesign", display_name="private@example.test",
                    password_hash=hash_password("pytest-pass"), plan_id="pro")
        other = User(username="dash_redesign_other", password_hash="unused", plan_id="pro", is_demo=True)
        db.add_all((user, other))
        db.flush()
        own = InstagramAccount(user_id=user.id, username="dash_owned", status="expired", provider="meta",
                               profile_pic_url="https://example.test/rank-avatar.jpg")
        removed = InstagramAccount(user_id=user.id, username="dash_removed", status="deleted")
        demo_account = InstagramAccount(user_id=user.id, username="dash_demo_account", provider="demo")
        foreign = InstagramAccount(user_id=other.id, username="dash_foreign")
        db.add_all((own, removed, demo_account, foreign))
        db.flush()
        created = dash._utc_naive(dash._brt_day_bounds(dash.brt_now().date())[0])
        db.add_all([
            PublishLog(account_id=own.id, status="success", content_type="reel",
                       created_at=created, media_id="18000000000000421", like_count=17, play_count=123),
            PublishLog(account_id=own.id, status="success", content_type="story",
                       created_at=created, like_count=1000, play_count=1000),
            PublishLog(account_id=foreign.id, status="success", content_type="reel",
                       created_at=created, like_count=999, play_count=999),
            PublishLog(account_id=demo_account.id, status="success", content_type="reel",
                       created_at=created, like_count=777, play_count=777),
            PublishLog(account_id=own.id, status="success", content_type="reel",
                       created_at=created, media_id="demo_legacy", like_count=888, play_count=888),
        ])
        db.commit()
        own_id, other_id, user_id = own.id, foreign.id, user.id

    class PendingMeta:
        def mget(self, keys):
            assert keys == [f"meta:pending:{own_id}"]
            assert f"meta:pending:{other_id}" not in keys
            return [f'{{"owner_user_id":{user_id},"account_id":{own_id},"content_type":"reel"}}']

    monkeypatch.setattr(dash, "_dashboard_publish_redis", PendingMeta)
    with TestClient(app) as client:
        _login(client, "dash_redesign")
        shell = client.get("/dashboard?days=7")
        assert shell.status_code == 200
        assert 'id="dash-reel-status-mount"' in shell.text
        panel = client.get("/api/dashboard/panel?days=7")
        assert panel.status_code == 200
        # Gráfico só de Reels publicados (sem seletor de métrica).
        assert 'data-chart-series="reels"' in panel.text
        assert 'data-chart-series="views"' not in panel.text
        assert 'data-value="999"' not in panel.text
        assert 'dash_foreign' not in panel.text
        assert 'dash_removed' not in panel.text
        assert 'dash_demo_account' not in panel.text
        assert 'data-value="888"' not in panel.text
        assert re.search(r'Contas conectadas</span>.*?<strong[^>]*>0</strong>', panel.text, re.S)
        assert "Total de 1 conta" in panel.text
        assert '<circle' not in panel.text
        assert re.search(r'data-dash-mount="kpi".*?>17</strong>', panel.text, re.S)
        assert re.search(r'dash-fill-processing"[^>]*></span></span>\s*<strong[^>]*>1</strong>', panel.text)
        with SessionLocal() as db:
            db.add_all(
                PublishLog(account_id=own_id, status="success", content_type="reel",
                           created_at=created, media_id=media_id)
                for media_id in ("18000000000000421", None, "fixture-unmarked")
            )
            db.commit()
        rank_result = client.get("/api/dashboard/rank").json()
        ranking = rank_result["top_players"]
        entry = next(row for row in ranking if row["username"] == "dash_redesign")
        assert entry["posts_today"] == rank_result["my_rank"]["post_count"] == 1
        # Sem foto na ZayonFlow: usa a do Instagram conectado.
        assert entry["avatar_url"] == "https://example.test/rank-avatar.jpg"
        monkeypatch.setattr(dash.settings, "storage_backend", "local")
        monkeypatch.setattr(dash.settings, "local_storage_path", str(tmp_path))
        monkeypatch.setattr(storage, "_storage_singleton", storage.LocalStorage(str(tmp_path)))
        photo = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRioAAAAASUVORK5CYII=")
        csrf = re.search(r'<meta name="csrf-token" content="([^"]+)"', shell.text).group(1)
        upload = client.post(
            "/perfil/avatar", data={"csrf_token": csrf}, headers={"X-CSRF-Token": csrf},
            files={"avatar": ("profile.png", photo, "image/png")}, follow_redirects=False,
        )
        assert upload.status_code == 303
        updated_entry = next(row for row in client.get("/api/dashboard/rank").json()["top_players"]
                             if row["username"] == "dash_redesign")
        assert updated_entry["avatar_url"].startswith(f"/media/avatars/user/{user_id}.png?")
        # The signed avatar must load even for viewers who do not own the file.
        image = TestClient(app).get(updated_entry["avatar_url"])
        assert image.status_code == 200 and image.content == photo
        # Demo do admin (conta antiga, provider padrão) entra no rank.
        assert any(row["is_demo"] and row["username"] == "dash_redesign_other" for row in ranking)
        assert not any("@" in row["display_name"] for row in ranking)


def test_old_demo_users_show_in_rank():
    """Demos criados antes da conta 'demo' ficaram com provider 'instagrapi' e sem media_id."""
    init_db()
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) - dt.timedelta(minutes=2)
    with SessionLocal() as db:
        demo = User(username="demo_antigo_rank", password_hash="unused", plan_id="pro", is_demo=True)
        db.add(demo)
        db.flush()
        acc = InstagramAccount(user_id=demo.id, username="demo_antigo_ig", provider="instagrapi", status="active")
        db.add(acc)
        db.flush()
        for _ in range(3):
            db.add(PublishLog(account_id=acc.id, status="success", content_type="reel", media_id=None, created_at=now))
        db.flush()
        start, end = dash._brt_day_bounds(dash.brt_now().date())
        players = dash._top_platform_players(db, start, end, limit=100)
        db.rollback()
    entry = next(p for p in players if p["username"] == "demo_antigo_rank")
    assert entry["post_count"] == 3 and entry["is_demo"]
