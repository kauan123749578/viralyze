"""Upload paralelo de Reels não pode apagar vídeos gravados por outro request."""
from __future__ import annotations

import secrets
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from kombu.exceptions import OperationalError
from PIL import Image

from app.main import app
from app.routes import automations as automations_routes
from app.security import hash_password
from app.utils.automation_videos import parse_videos_json, videos_to_json
from core.database import SessionLocal, init_db
from core.storage import LocalStorage
from models.models import Automation, InstagramAccount, User


def _csrf(client) -> str:
    html = client.get("/login").text
    marker = 'name="csrf_token" value="'
    start = html.find(marker) + len(marker)
    return html[start:html.find('"', start)]


def test_parallel_upload_keeps_video_saved_by_other_request(monkeypatch):
    init_db()
    db = SessionLocal()
    try:
        user = User(username=f"race_{secrets.token_hex(3)}", password_hash=hash_password("x"), plan_id="pro", is_active=True)
        db.add(user)
        db.commit()
        auto = Automation(
            user_id=user.id,
            name="race",
            content_type="reel",
            video_key="",
            video_original_name="0 vídeos",
            videos_json=videos_to_json([]),
            status="paused",
        )
        db.add(auto)
        db.commit()
        auto_id = auto.id
        db.expunge(user)
    finally:
        db.close()

    def _save(storage, files, **kw):
        other = SessionLocal()
        try:
            row = other.get(Automation, auto_id)
            row.videos_json = videos_to_json([{"video_key": "videos/outro.mp4", "video_original_name": "outro.mp4"}])
            other.commit()
        finally:
            other.close()
        return [{"video_key": "videos/este.mp4", "video_original_name": "este.mp4"}], []

    monkeypatch.setattr(automations_routes, "_save_uploaded_videos", _save)
    app.dependency_overrides[automations_routes.get_current_user] = lambda: user
    try:
        with TestClient(app) as client:
            r = client.post(
                f"/automations/{auto_id}/upload-batch",
                files={"videos": ("este.mp4", b"x" * 10, "video/mp4")},
                headers={"X-CSRF-Token": _csrf(client)},
            )
    finally:
        app.dependency_overrides.pop(automations_routes.get_current_user, None)
    assert r.status_code == 200, r.text

    db = SessionLocal()
    try:
        keys = [e["video_key"] for e in parse_videos_json(db.get(Automation, auto_id).videos_json)]
    finally:
        db.close()
    assert keys == ["videos/outro.mp4", "videos/este.mp4"]


def test_reel_creation_reports_invalid_cover_and_preserves_upload_if_queue_fails(monkeypatch, tmp_path):
    init_db()
    with SessionLocal() as db:
        user = User(username=f"draft_{secrets.token_hex(3)}", password_hash="unused", plan_id="pro", is_active=True)
        db.add(user)
        db.flush()
        account = InstagramAccount(user_id=user.id, username="reel_draft_test")
        db.add(account)
        db.commit()
        account_id = account.id
        db.refresh(user)
        db.expunge(user)

    def queue_unavailable(*args, **kwargs):
        raise OperationalError("test broker unavailable")

    storage = LocalStorage(str(tmp_path))
    monkeypatch.setattr(automations_routes, "get_storage", lambda: storage)
    monkeypatch.setattr(automations_routes.publish_to_account, "apply_async", queue_unavailable)
    monkeypatch.setitem(app.dependency_overrides, automations_routes.get_current_user, lambda: user)

    cover = BytesIO()
    Image.new("RGB", (90, 160)).save(cover, "PNG")
    data = {"name": "Teste Reel", "schedule_mode": "now", "account_ids": str(account_id)}
    with TestClient(app) as client:
        headers = {"X-CSRF-Token": _csrf(client), "Accept": "application/json"}
        invalid = client.post(
            "/automations/new/reel-draft",
            data=data,
            files={"thumb": ("capa.png", b"corrupt", "image/png")},
            headers=headers,
        )
        assert invalid.status_code == 400
        assert "capa enviada não é uma imagem válida" in invalid.json()["detail"]

        draft = client.post(
            "/automations/new/reel-draft",
            data=data,
            files={"thumb": ("capa.png", cover.getvalue(), "image/png")},
            headers=headers,
        )
        assert draft.status_code == 200, draft.text
        auto_id = draft.json()["automation_id"]
        upload = client.post(
            f"/automations/{auto_id}/upload-batch",
            files={"videos": ("video.mp4", b"test-media", "video/mp4")},
            headers=headers,
        )
        assert upload.json()["saved"] == 1

        finish = client.post(f"/automations/{auto_id}/upload-finish", headers=headers)
        assert finish.status_code == 503
        assert "fila de publicação" in finish.json()["error"]

    with SessionLocal() as db:
        automation = db.get(Automation, auto_id)
        assert len(parse_videos_json(automation.videos_json)) == 1
        assert automation.thumb_key


@pytest.mark.parametrize("role", ["is_owner", "is_admin"])
def test_unlimited_user_can_create_and_finish_reel_draft_without_instagram_account(monkeypatch, tmp_path, role):
    init_db()
    with SessionLocal() as db:
        user = User(username=f"unlimited_{secrets.token_hex(3)}", password_hash="unused", is_active=True)
        setattr(user, role, True)
        db.add(user)
        db.commit()
        db.refresh(user)
        db.expunge(user)

    storage = LocalStorage(str(tmp_path))
    monkeypatch.setattr(automations_routes, "get_storage", lambda: storage)
    monkeypatch.setitem(app.dependency_overrides, automations_routes.get_current_user, lambda: user)
    monkeypatch.setitem(app.dependency_overrides, automations_routes.get_effective_user, lambda: user)
    with TestClient(app) as client:
        headers = {"X-CSRF-Token": _csrf(client)}
        creation = client.get("/automations/new")
        assert creation.status_code == 200
        assert "na-preview" in creation.text
        assert 'name="calendar_times"' in creation.text
        assert 'name="camouflage_opacity_pct"' in creation.text
        assert 'id="video-file-list"' not in creation.text
        for option in ('stagger_enabled', 'jitter_enabled', 'posts_per_batch', 'rest_minutes'):
            assert f'name="{option}"' in creation.text
        story = client.get("/automations/new/story")
        assert story.status_code == 200
        assert 'action="/automations/new/story"' in story.text
        assert 'name="content_type" value="story"' in story.text
        empty = client.get("/automations")
        assert empty.status_code == 200
        assert "Nenhuma automação ativa no momento" in empty.text
        assert 'href="/automations/new/calendar"' in empty.text
        draft = client.post(
            "/automations/new/reel-draft",
            data={"name": "Reels sem conta", "schedule_mode": "now"},
            headers=headers,
        )
        assert draft.status_code == 200, draft.text
        assert draft.json()["reel_videos_remaining"] is None
        auto_id = draft.json()["automation_id"]
        upload = client.post(
            f"/automations/{auto_id}/upload-batch",
            files={"videos": ("video.mp4", b"test-media", "video/mp4")},
            headers=headers,
        )
        assert upload.status_code == 200, upload.text
        finish = client.post(f"/automations/{auto_id}/upload-finish", headers=headers)
        assert finish.status_code == 200, finish.text
        assert finish.json()["redirect"] == "/automations?ok=draft&n=1"
        listing = client.get(finish.json()["redirect"])
        assert listing.status_code == 200
        assert "Nenhuma automação ativa no momento" not in listing.text
        assert "1 item restante no ciclo" in listing.text
        assert f"/automations/{auto_id}/resume" in listing.text
        assert f"/automations/{auto_id}/edit" in listing.text
