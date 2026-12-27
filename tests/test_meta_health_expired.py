import datetime as dt
from contextlib import contextmanager

import pytest
import requests
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from celery_app.tasks import health
from core import meta_instagram
from core.database import Base
from models.models import AccountFolder, Automation, InstagramAccount, User, UserMetaApp


rechecks = []


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.ok = "error" not in payload
        self.content = b"x"
        self.text = "x"

    def json(self):
        return self.payload


def graph_error(code, subcode=None):
    return {"error": {"message": "falha", "code": code, "error_subcode": subcode}}


@pytest.fixture
def setup(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)

    @contextmanager
    def scope():
        with Session(engine, expire_on_commit=False) as db:
            yield db
            db.commit()

    monkeypatch.setattr(health, "session_scope", scope)
    monkeypatch.setattr(health, "decrypt_secret", lambda value: value)
    monkeypatch.setattr(health, "create_notification", lambda *a, **k: None)
    monkeypatch.setattr(health, "_claim_health_round", lambda: True)
    monkeypatch.setattr(health, "_recheck_later", lambda *a: rechecks.append(a))
    rechecks.clear()

    def create(unified):
        with scope() as db:
            user = User(username="dono", password_hash="x")
            db.add(user)
            db.flush()
            folder = AccountFolder(user_id=user.id, name="Cliente")
            app = UserMetaApp(
                user_id=user.id, name="App", ig_app_id="1", encrypted_ig_app_secret="x",
                config_id="cfg" if unified else None,
            )
            db.add_all([folder, app])
            db.flush()
            account = InstagramAccount(
                user_id=user.id, username="perfil", provider="meta", folder_id=folder.id,
                user_meta_app_id=app.id, meta_ig_user_id="ig-1",
                encrypted_meta_access_token="token",
            )
            db.add(account)
            db.flush()
            return account.id

    def check(account_id, reply):
        def http(*_args, **_kwargs):
            if isinstance(reply, Exception):
                raise reply
            return FakeResponse(reply)

        monkeypatch.setattr(meta_instagram, "_http", http)
        health.check_account_health(account_id)
        with scope() as db:
            return db.get(InstagramAccount, account_id)

    return create, check, scope


@pytest.mark.parametrize("unified", [False, True])
def test_dead_token_goes_to_expired_folder(setup, unified):
    create, check, _ = setup
    account = check(create(unified), graph_error(190))
    assert account.status == "expired"
    assert account.auto_moved_to_expired_folder is True


@pytest.mark.parametrize("unified", [False, True])
@pytest.mark.parametrize("error", [(10, None), (200, None), (100, 33)])
def test_denied_access_expires_only_when_confirmed(setup, unified, error):
    create, check, _ = setup
    account_id = create(unified)
    assert check(account_id, graph_error(*error)).status == "active"
    assert check(account_id, graph_error(*error)).status == "expired"


def test_success_between_denials_resets_confirmation(setup):
    create, check, _ = setup
    account_id = create(True)
    check(account_id, graph_error(200))
    assert check(account_id, {"id": "ig-1", "username": "perfil"}).last_error is None
    assert check(account_id, graph_error(200)).status == "active"


@pytest.mark.parametrize("unified", [False, True])
@pytest.mark.parametrize(
    "reply", [graph_error(2), graph_error(4), requests.ConnectionError("access_token=token")]
)
def test_temporary_failure_never_expires(setup, unified, reply):
    create, check, _ = setup
    account_id = create(unified)
    for _ in range(3):
        account = check(account_id, reply)
        assert account.status == "active"
        assert account.last_health_check_at is not None


def test_proxy_down_accounts_do_not_starve_active_ones(setup, monkeypatch):
    create, _, scope = setup
    active_id = create(False)
    with scope() as db:
        owner = db.get(InstagramAccount, active_id).user_id
        db.add_all(
            InstagramAccount(
                user_id=owner, username=f"p{i}", status="proxy_down",
                last_health_check_at=dt.datetime.utcnow(),
            )
            for i in range(120)
        )
    queued = []
    monkeypatch.setattr(health.recover_publish_after_phantom, "delay", lambda: None)
    monkeypatch.setattr(
        health.check_account_health, "apply_async", lambda args, countdown: queued.append(args[0])
    )
    health.check_all_accounts()
    assert queued[0] == active_id


def test_denied_and_rate_limited_checks_are_retried_soon(setup):
    create, check, _ = setup
    account_id = create(False)
    check(account_id, graph_error(100, 33))
    check(account_id, graph_error(4))
    assert rechecks == [
        (account_id, health.META_CONFIRM_DELAY_SEC, 0),
        (account_id, health.META_RATE_LIMIT_RETRY_SEC, 1),
    ]


def test_accounts_that_do_not_publish_are_checked_first(setup, monkeypatch):
    create, _, scope = setup
    base_id = create(False)
    now = dt.datetime.utcnow()
    with scope() as db:
        base = db.get(InstagramAccount, base_id)
        base.last_health_check_at = now - dt.timedelta(days=5)

        def add(name, **extra):
            account = InstagramAccount(user_id=base.user_id, username=name, provider="meta", **extra)
            db.add(account)
            db.flush()
            return account

        old = now - dt.timedelta(hours=9)
        silent = add("parada", last_login_at=old, last_health_check_at=now - dt.timedelta(hours=4))
        alive = add("publicou", last_login_at=now)
        renew = add("renovar", last_login_at=now, meta_token_expires_at=now + dt.timedelta(days=2))
        db.add(Automation(
            user_id=base.user_id, name="K.S", video_key="a.mp4", status="active",
            accounts=[silent, alive, renew],
        ))
        ids = silent.id, alive.id, renew.id
    queued = []
    monkeypatch.setattr(health.recover_publish_after_phantom, "delay", lambda: None)
    monkeypatch.setattr(
        health.check_account_health, "apply_async", lambda args, countdown: queued.append(args[0])
    )
    health.check_all_accounts()
    assert set(queued[:2]) == {ids[0], ids[2]}
    assert queued[2] == base_id
    assert ids[1] not in queued
