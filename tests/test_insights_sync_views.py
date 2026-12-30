"""A tarefa de insights volta a gravar views (play_count) junto com as curtidas."""
import datetime as dt
from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from celery_app.tasks import insights
from core.database import Base
from models.models import InstagramAccount, PublishLog, User


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)

    @contextmanager
    def scope():
        with Session(engine, expire_on_commit=False) as db:
            yield db
            db.commit()

    monkeypatch.setattr(insights, "session_scope", scope)
    monkeypatch.setattr(insights, "decrypt_secret", lambda value: value)
    monkeypatch.setattr(insights, "fetch_media_permalink", lambda *a, **k: "https://www.instagram.com/reel/abc/")
    monkeypatch.setattr(insights, "_sync_meta_followers", lambda: 0)

    with scope() as db:
        user = User(username="dono", password_hash="x")
        db.add(user)
        db.flush()
        account = InstagramAccount(
            user_id=user.id, username="perfil", provider="meta",
            meta_ig_user_id="ig-1", encrypted_meta_access_token="token",
        )
        db.add(account)
        db.flush()
        account_id = account.id
    return scope, account_id


def _log(scope, account_id, *, media_id, age_hours, fetched_hours_ago=None, content_type="reel"):
    now = dt.datetime.utcnow()
    with scope() as db:
        row = PublishLog(
            account_id=account_id, status="success", content_type=content_type, media_id=media_id,
            created_at=now - dt.timedelta(hours=age_hours),
            insights_fetched_at=None if fetched_hours_ago is None else now - dt.timedelta(hours=fetched_hours_ago),
        )
        db.add(row)
        db.flush()
        return row.id


def test_sync_one_log_stores_views_and_likes(env, monkeypatch):
    scope, account_id = env
    log_id = _log(scope, account_id, media_id="m1", age_hours=5)
    seen = {}

    def stats(token, media_id, **kw):
        seen.update(kw, media_id=media_id)
        return {"views": 2400, "likes": 130}

    monkeypatch.setattr(insights, "fetch_media_stats", stats)
    assert insights._sync_one_log(log_id, account_id, "m1", "reel") is True
    with scope() as db:
        row = db.get(PublishLog, log_id)
        assert (row.play_count, row.like_count) == (2400, 130)
        assert row.media_url == "https://www.instagram.com/reel/abc/"
        assert row.insights_fetched_at is not None
    assert seen["media_id"] == "m1" and seen["content_type"] == "reel"


def test_missing_views_does_not_erase_old_value(env, monkeypatch):
    scope, account_id = env
    log_id = _log(scope, account_id, media_id="m2", age_hours=5)
    with scope() as db:
        db.get(PublishLog, log_id).play_count = 900
    monkeypatch.setattr(insights, "fetch_media_stats", lambda *a, **k: {"views": None, "likes": 10})
    insights._sync_one_log(log_id, account_id, "m2", "reel")
    with scope() as db:
        row = db.get(PublishLog, log_id)
        assert (row.play_count, row.like_count) == (900, 10)


def test_round_picks_new_and_stale_posts_only(env, monkeypatch):
    scope, account_id = env
    never = _log(scope, account_id, media_id="never", age_hours=1)
    fresh_stale = _log(scope, account_id, media_id="fresh_stale", age_hours=20, fetched_hours_ago=4)
    fresh_ok = _log(scope, account_id, media_id="fresh_ok", age_hours=20, fetched_hours_ago=1)
    old_ok = _log(scope, account_id, media_id="old_ok", age_hours=24 * 5, fetched_hours_ago=6)
    old_stale = _log(scope, account_id, media_id="old_stale", age_hours=24 * 5, fetched_hours_ago=13)
    too_old = _log(scope, account_id, media_id="too_old", age_hours=24 * 20)
    picked = []
    monkeypatch.setattr(insights, "_sync_one_log", lambda log_id, *a: picked.append(log_id) or True)
    monkeypatch.setattr(insights, "_sync_account_batch", lambda *a: None)  # lote falha → post a post

    class FakeRedis:
        def set(self, *a, **k):
            return True

        def delete(self, *a):
            return 1

    import redis

    monkeypatch.setattr(redis.Redis, "from_url", classmethod(lambda cls, *a, **k: FakeRedis()))
    monkeypatch.setattr(insights.time, "sleep", lambda s: None)
    result = insights.sync_all_views.run()
    assert set(picked) == {never, fresh_stale, old_stale}
    assert {fresh_ok, old_ok, too_old}.isdisjoint(picked)
    assert result["updated"] == 3


def test_account_batch_updates_many_posts_with_one_listing(env, monkeypatch):
    scope, account_id = env
    a = _log(scope, account_id, media_id="111", age_hours=2)
    b = _log(scope, account_id, media_id="222", age_hours=30, fetched_hours_ago=5)
    fresh = _log(scope, account_id, media_id="333", age_hours=3, fetched_hours_ago=1)
    calls = []

    def listing(token, ig_user_id, **kw):
        calls.append((ig_user_id, kw))
        return {
            "111": {"views": 500, "likes": 20, "permalink": "https://www.instagram.com/reel/a/"},
            "222": {"views": 9000, "likes": None, "permalink": None},
            "333": {"views": 1, "likes": 1, "permalink": None},
        }

    monkeypatch.setattr(insights, "fetch_user_media_stats", listing)
    monkeypatch.setattr(insights, "check_proxy", lambda p: True)
    assert insights._sync_account_batch(account_id, None, dt.datetime.utcnow()) == 2
    assert len(calls) == 1 and calls[0][0] == "ig-1"
    with scope() as db:
        ra, rb, rf = db.get(PublishLog, a), db.get(PublishLog, b), db.get(PublishLog, fresh)
        assert (ra.play_count, ra.like_count, ra.media_url) == (500, 20, "https://www.instagram.com/reel/a/")
        assert (rb.play_count, rb.like_count) == (9000, None)
        assert rf.play_count is None  # já estava em dia, não entra


def test_round_uses_batch_then_skips_covered_posts(env, monkeypatch):
    scope, account_id = env
    reel = _log(scope, account_id, media_id="r1", age_hours=2)
    story = _log(scope, account_id, media_id="s1", age_hours=2, content_type="story")
    monkeypatch.setattr(
        insights, "fetch_user_media_stats",
        lambda *a, **k: {"r1": {"views": 70, "likes": 4, "permalink": None}},
    )
    monkeypatch.setattr(insights, "check_proxy", lambda p: True)
    per_post = []
    monkeypatch.setattr(insights, "_sync_one_log", lambda log_id, *a: per_post.append(log_id) or True)

    class FakeRedis:
        def set(self, *a, **k):
            return True

        def delete(self, *a):
            return 1

    import redis

    monkeypatch.setattr(redis.Redis, "from_url", classmethod(lambda cls, *a, **k: FakeRedis()))
    monkeypatch.setattr(insights.time, "sleep", lambda s: None)
    result = insights.sync_all_views.run()
    assert result["batch_updated"] == 1 and result["batch_accounts"] == 1
    assert per_post == [story]  # só o story vai post a post
    with scope() as db:
        assert db.get(PublishLog, reel).play_count == 70
