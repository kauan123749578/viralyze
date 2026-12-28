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
