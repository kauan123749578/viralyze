import datetime as dt
import time
from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.utils import publish_cycle as cycle
from app.utils.auth_failures import expire_meta_accounts_from_logs
from celery_app import beat
from celery_app.tasks import publish
from core.database import Base
from core.meta_instagram import MetaInstagramError
from models.models import Automation, InstagramAccount, PublishLog, User, UserMetaApp

DENIED = (
    "API oficial: Falha ao criar container da Meta: Sem permissão para publicar"
    " | type=GraphMethodException | code=100 | subcode=33 | trace=x"
)


class FakeRedis:
    def __init__(self):
        self.kv, self.z = {}, {}

    def pipeline(self):
        return self

    def execute(self):
        return []

    def expire(self, *_):
        return True

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        self.kv[key + "#ttl"] = ex
        return True

    def get(self, key):
        return self.kv.get(key)

    def ttl(self, key):
        return self.kv.get(key + "#ttl") or -2

    def exists(self, key):
        return int(key in self.kv or bool(self.z.get(key)))

    def delete(self, *keys):
        for key in keys:
            self.kv.pop(key, None)
            self.kv.pop(key + "#ttl", None)

    def zadd(self, key, values, xx=False):
        zset = self.z.setdefault(key, {})
        zset.update({k: v for k, v in values.items() if not xx or k in zset})

    def zscore(self, key, member):
        return self.z.get(key, {}).get(member)

    def zrem(self, key, member):
        self.z.get(key, {}).pop(member, None)

    def zcard(self, key):
        return len(self.z.get(key, {}))

    def zremrangebyscore(self, key, _low, high):
        old = [m for m, score in self.z.get(key, {}).items() if score <= high]
        for member in old:
            del self.z[key][member]
        return len(old)


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)

    @contextmanager
    def scope():
        with Session(engine, expire_on_commit=False) as db:
            yield db
            db.commit()

    redis = FakeRedis()
    monkeypatch.setattr(publish, "_redis", lambda: redis)
    monkeypatch.setattr(publish, "session_scope", scope)
    monkeypatch.setattr(publish, "decrypt_secret", lambda value: value)
    monkeypatch.setattr(publish, "create_notification", lambda *a, **k: None)
    monkeypatch.setattr("core.notifications.create_notification", lambda *a, **k: None)
    monkeypatch.setattr(publish, "get_storage", lambda: None)
    monkeypatch.setattr(publish, "_prepare_meta_publish_key", lambda *a, **k: "tmp.mp4")
    monkeypatch.setattr(publish, "_cleanup_temp_camu_key", lambda *_: None)
    monkeypatch.setattr(beat, "session_scope", scope)
    with scope() as db:
        user = User(username="dono", password_hash="x", plan_id="pro", is_owner=True)
        db.add(user)
        db.flush()
        app = UserMetaApp(user_id=user.id, name="App", ig_app_id="1", encrypted_ig_app_secret="x")
        db.add(app)
        db.flush()
        account = InstagramAccount(
            user_id=user.id, username="perfil", provider="meta", user_meta_app_id=app.id,
            meta_ig_user_id="ig-1", encrypted_meta_access_token="token",
        )
        auto = Automation(
            user_id=user.id, name="K.S", video_key="a.mp4", interval_minutes=120,
            schedule_type="interval", status="active", accounts=[account],
            next_run_at=dt.datetime.utcnow() - dt.timedelta(minutes=1),
        )
        db.add_all([account, auto])
        db.flush()
        ids = (auto.id, account.id)
    return redis, scope, *ids


def execute_publish(auto_id, account_id):
    return publish._execute_publish(auto_id, account_id, "a.mp4", None, "oi", "reel", cycle_id="c1")


def failing(code, subcode=None):
    def call(*_args, **_kwargs):
        raise MetaInstagramError(f"falha | code={code} | subcode={subcode}", code=code, subcode=subcode)

    return call


def test_next_round_waits_until_all_168_accounts_finish(env, monkeypatch):
    redis, scope, auto_id, _ = env
    monkeypatch.setattr("redis.Redis.from_url", lambda *a, **k: redis)
    monkeypatch.setattr("celery_app.tasks.health.recover_publish_after_phantom.apply_async", lambda **k: None)
    sent = []
    monkeypatch.setattr(beat.execute_automation, "delay", lambda *args: sent.append(args[0]))
    cycle.start_cycle(redis, auto_id, "c1", dict.fromkeys(range(1, 169), 0))
    for account in range(1, 89):
        cycle.finish_account(redis, auto_id, "c1", account)

    result = beat.tick.run()
    assert result["held"] == 1 and sent == []
    with scope() as db:
        auto = db.get(Automation, auto_id)
        assert auto.next_run_at > dt.datetime.utcnow()
        assert not auto.posts_in_batch
        auto.next_run_at = dt.datetime.utcnow() - dt.timedelta(minutes=1)

    for account in range(89, 169):
        cycle.finish_account(redis, auto_id, "c1", account)
    assert beat.tick.run()["held"] == 0
    assert sent == [auto_id]


def test_lost_tasks_do_not_hold_the_automation_forever(env):
    redis, _, auto_id, _ = env
    cycle.start_cycle(redis, auto_id, "c1", {1: 0, 2: 7200})
    redis.z[cycle._pending_key(auto_id)]["c1:1"] = time.time() - cycle.CYCLE_GRACE_SEC - 1
    assert cycle.remaining_accounts(redis, auto_id) == 1


def test_duplicate_delivery_does_not_publish_twice(env, monkeypatch):
    redis, _, auto_id, account_id = env
    cycle.start_cycle(redis, auto_id, "c1", {account_id: 0})
    calls = []
    monkeypatch.setattr(publish, "_execute_publish", lambda **k: calls.append(1) or {"ok": True})
    run = lambda: publish.publish_to_account.run(auto_id, account_id, "a.mp4", 0, cycle_id="c1")
    run()
    assert run()["reason"] == "already_done_in_cycle"
    assert calls == [1]
    assert cycle.remaining_accounts(redis, auto_id) == 0


def test_execute_tracks_every_account(env, monkeypatch):
    redis, _, auto_id, account_id = env
    sent = []
    monkeypatch.setattr(publish.publish_to_account, "apply_async", lambda **k: sent.append(k))
    publish.execute_automation.run(auto_id)
    assert cycle.is_waiting(redis, auto_id, sent[0]["kwargs"]["cycle_id"], account_id)
    assert cycle.remaining_accounts(redis, auto_id) == 1


def test_rate_limit_on_submit_defers_without_error_log(env, monkeypatch):
    redis, scope, auto_id, account_id = env
    monkeypatch.setattr(publish, "submit_media_container", failing(4))
    result = execute_publish(auto_id, account_id)
    assert result["deferred"] and result["reason"] == "meta_rate_limit:4"
    monkeypatch.setattr(publish, "submit_media_container", failing(999))
    assert execute_publish(auto_id, account_id)["reason"] == "meta_rate_limit:app"
    with scope() as db:
        assert db.scalars(select(PublishLog)).all() == []


@pytest.mark.parametrize("stage", ["status", "finalize"])
def test_rate_limit_while_polling_keeps_the_job(env, monkeypatch, stage):
    redis, scope, auto_id, account_id = env
    cycle.start_cycle(redis, auto_id, "c1", {account_id: 0})
    if stage == "status":
        monkeypatch.setattr(publish, "get_container_status", failing(4))
    else:
        monkeypatch.setattr(publish, "get_container_status", lambda *a, **k: ("FINISHED", ""))
        monkeypatch.setattr(publish, "finalize_media_publish", failing(4))
    sent = []
    monkeypatch.setattr(publish.meta_poll_container, "apply_async", lambda **k: sent.append(k))
    publish._save_meta_pending(account_id, {
        "job_token": "t", "container_id": "c", "automation_id": auto_id, "cycle_id": "c1",
        "submitted_at": dt.datetime.utcnow().isoformat(),
    })
    assert publish.meta_poll_container.run(account_id, "t")["status"] == "RATE_LIMITED"
    assert sent[0]["countdown"] >= publish.META_RATE_LIMIT_WAIT_SEC
    assert publish._load_meta_pending(account_id)["rate_limited_sec"] > 0
    assert cycle.remaining_accounts(redis, auto_id) == 1
    with scope() as db:
        assert db.scalars(select(PublishLog)).all() == []


def test_second_denied_publish_expires_the_account(env, monkeypatch):
    _, scope, auto_id, account_id = env
    monkeypatch.setattr(publish, "submit_media_container", failing(100, 33))
    with pytest.raises(MetaInstagramError):
        execute_publish(auto_id, account_id)
    with scope() as db:
        assert db.get(InstagramAccount, account_id).status == "active"
    assert execute_publish(auto_id, account_id) == {"error": "meta_access_denied"}
    with scope() as db:
        assert db.get(InstagramAccount, account_id).status == "expired"


@pytest.mark.parametrize(
    ("errors", "last_login_min_ago", "expired"),
    [
        ([DENIED, DENIED], 60, True),
        ([DENIED], 60, False),
        ([DENIED, DENIED], 0, False),  # reconectou ou publicou depois dos erros
        (["finalize: x | code=190 | subcode=460"], 60, True),
        (["poll status: x (#4) | code=4"] * 5, 60, False),
        (["poll status: x | code=100 | subcode=33"] * 3, 60, False),
    ],
)
def test_accounts_already_failing_are_expired_from_logs(env, errors, last_login_min_ago, expired):
    _, scope, _, account_id = env
    now = dt.datetime.utcnow()
    with scope() as db:
        db.get(InstagramAccount, account_id).last_login_at = now - dt.timedelta(minutes=last_login_min_ago)
        for error in errors:
            db.add(PublishLog(
                account_id=account_id, status="failed", error=error,
                created_at=now - dt.timedelta(minutes=10),
            ))
    with scope() as db:
        assert bool(expire_meta_accounts_from_logs(db)) is expired
    with scope() as db:
        assert db.get(InstagramAccount, account_id).status == ("expired" if expired else "active")
