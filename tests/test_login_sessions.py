import datetime as dt

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.routes.auth import _issue_login_session
from app.utils.login_sessions import (
    BROWSER_COOKIE,
    current_session_row,
    list_active_sessions,
    session_dicts_for_profile,
    session_still_valid,
)
from models.models import User, UserLoginSession


def browser_request(agent, browser=None):
    headers = [(b"user-agent", agent.encode())]
    if browser:
        headers.append((b"cookie", f"{BROWSER_COOKIE}={browser}".encode()))
    return Request({"type": "http", "headers": headers, "session": {}})


@pytest.mark.parametrize("allow_multi_session", [False, True])
def test_relogin_replaces_browser_but_keeps_other_device(allow_multi_session):
    engine = create_engine("sqlite://")
    User.__table__.create(engine)
    UserLoginSession.__table__.create(engine)
    with Session(engine) as db:
        user = User(username="session-test", password_hash="unused", allow_multi_session=allow_multi_session)
        db.add(user)
        db.commit()
        desktop = browser_request("Windows Chrome/130")
        mobile = browser_request("Android Mobile Chrome/130")
        _issue_login_session(desktop, db, user, remember=True)
        _issue_login_session(mobile, db, user)
        assert session_still_valid(desktop, db, user)
        assert len(list_active_sessions(db, user.id)) == 2

        desktop_again = browser_request("Windows Chrome/131", desktop.state.login_browser_cookie)
        _issue_login_session(desktop_again, db, user)
        assert not session_still_valid(desktop, db, user)
        assert session_still_valid(mobile, db, user)
        sessions = session_dicts_for_profile(desktop_again, db, user)
        assert [(s["device_type"], s["is_current"]) for s in sessions] == [
            ("desktop", True),
            ("mobile", False),
        ]

        current_session_row(mobile, db, user).expires_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1)
        db.commit()
        assert not session_still_valid(mobile, db, user)
        assert len(list_active_sessions(db, user.id)) == 1
    engine.dispose()



def test_session_slides_while_in_use_and_expires_when_idle(monkeypatch):
    import app.utils.login_sessions as ls_mod
    import app.utils.session_ttl as ttl_mod
    from app.utils.session_ttl import SESSION_SHORT_SEC, refresh_session_ttl, session_ttl_ok

    clock = [1_000_000.0]

    class FakeDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime.fromtimestamp(clock[0], tz)

    monkeypatch.setattr(ttl_mod.time, "time", lambda: clock[0])
    monkeypatch.setattr(ls_mod.dt, "datetime", FakeDateTime)
    engine = create_engine("sqlite://")
    User.__table__.create(engine)
    UserLoginSession.__table__.create(engine)
    with Session(engine) as db:
        user = User(username="slide-test", password_hash="unused")
        db.add(user)
        db.commit()
        req = browser_request("Windows Chrome/130")
        _issue_login_session(req, db, user, remember=False)
        login_exp = req.session["auth_expires_at"]

        # Usa o painel a cada 2 dias por um mês: nunca cai.
        for _ in range(15):
            clock[0] += 2 * 24 * 60 * 60
            assert session_ttl_ok(req)
            refresh_session_ttl(req)
            assert session_still_valid(req, db, user)
        assert req.session["auth_expires_at"] > login_exp + SESSION_SHORT_SEC

        # Parado mais de 7 dias: expira.
        clock[0] += SESSION_SHORT_SEC + 1
        assert not session_ttl_ok(req)
        assert not session_still_valid(req, db, user)
    engine.dispose()
