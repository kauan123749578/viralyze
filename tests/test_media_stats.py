"""Views + curtidas por post: 1 chamada de insights, sem métricas descontinuadas."""
import json

from core.meta_instagram import MetaInstagramError, fetch_media_stats, fetch_user_media_stats


class _Resp:
    def __init__(self, status: int, payload: dict):
        self.status_code = status
        self.ok = status < 400
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


def _record(monkeypatch, handler):
    calls = []

    def fake_http(method, url, **kwargs):
        params = dict(kwargs.get("params") or {})
        calls.append((url, params))
        return handler(url, params)

    monkeypatch.setattr("core.meta_instagram._http", fake_http)
    return calls


def test_reel_views_and_likes_in_one_call(monkeypatch):
    calls = _record(
        monkeypatch,
        lambda url, p: _Resp(200, {"data": [
            {"name": "views", "values": [{"value": 1530}]},
            {"name": "likes", "values": [{"value": 87}]},
        ]}),
    )
    assert fetch_media_stats("tok", "1790001", content_type="reel") == {"views": 1530, "likes": 87}
    assert len(calls) == 1
    url, params = calls[0]
    assert url.endswith("/1790001/insights")
    assert params["metric"] == "views,likes"
    assert "period" not in params
    assert "graph.instagram.com" in url


def test_unified_login_uses_facebook_host(monkeypatch):
    calls = _record(monkeypatch, lambda url, p: _Resp(200, {"data": [
        {"name": "views", "values": [{"value": 5}]},
        {"name": "likes", "values": [{"value": 1}]},
    ]}))
    fetch_media_stats("tok", "1790001", content_type="reel", unified=True)
    assert "graph.facebook.com" in calls[0][0]


def test_story_asks_only_views(monkeypatch):
    calls = _record(monkeypatch, lambda url, p: _Resp(200, {"data": [{"name": "views", "values": [{"value": 40}]}]}))
    assert fetch_media_stats("tok", "1790002", content_type="story") == {"views": 40, "likes": None}
    assert [p["metric"] for _, p in calls] == ["views"]


def test_empty_insights_falls_back_to_like_count(monkeypatch):
    def handler(url, p):
        if url.endswith("/insights"):
            return _Resp(200, {"data": []})
        return _Resp(200, {"like_count": 12, "id": "1790003"})

    calls = _record(monkeypatch, handler)
    assert fetch_media_stats("tok", "1790003", content_type="reel") == {"views": None, "likes": 12}
    assert calls[1][1]["fields"] == "like_count"


def test_insights_permission_error_still_reads_likes(monkeypatch):
    def handler(url, p):
        if url.endswith("/insights"):
            return _Resp(400, {"error": {"message": "(#10) Application does not have permission", "code": 10}})
        return _Resp(200, {"like_count": 3})

    _record(monkeypatch, handler)
    assert fetch_media_stats("tok", "1790004", content_type="reel") == {"views": None, "likes": 3}


def test_both_failing_raises(monkeypatch):
    _record(monkeypatch, lambda url, p: _Resp(400, {"error": {"message": "Invalid OAuth access token", "code": 190}}))
    try:
        fetch_media_stats("tok", "1790005", content_type="reel")
    except MetaInstagramError as exc:
        assert exc.code == 190
    else:
        raise AssertionError("token morto deveria subir")


def test_zero_views_is_kept(monkeypatch):
    _record(monkeypatch, lambda url, p: _Resp(200, {"data": [
        {"name": "views", "values": [{"value": 0}]},
        {"name": "likes", "values": [{"value": 0}]},
    ]}))
    assert fetch_media_stats("tok", "1790006", content_type="reel") == {"views": 0, "likes": 0}


def _item(mid, ts, views, likes):
    row = {"id": mid, "timestamp": ts, "like_count": likes, "permalink": f"https://www.instagram.com/reel/{mid}/"}
    if views is not None:
        row["insights"] = {"data": [{"name": "views", "period": "lifetime", "values": [{"value": views}]}]}
    return row


def test_user_media_listing_reads_views_likes_and_pages(monkeypatch):
    import datetime as dt

    pages = {
        "first": {"data": [_item("1", "2026-12-30T10:00:00+0000", 300, 12), _item("2", "2026-12-29T10:00:00+0000", None, 5)],
                  "paging": {"next": "https://graph.instagram.com/v25.0/ig-1/media?after=X"}},
        "second": {"data": [_item("3", "2026-12-10T10:00:00+0000", 40, 1)],
                   "paging": {"next": "https://graph.instagram.com/v25.0/ig-1/media?after=Y"}},
    }

    def handler(url, p):
        return _Resp(200, pages["second" if "after=X" in url else "first"])

    calls = _record(monkeypatch, handler)
    out = fetch_user_media_stats("tok", "ig-1", since=dt.datetime(2026, 12, 20))
    assert out["1"] == {"views": 300, "likes": 12, "permalink": "https://www.instagram.com/reel/1/"}
    assert out["2"]["views"] is None and out["2"]["likes"] == 5
    assert out["3"]["views"] == 40
    assert len(calls) == 2  # parou: a 2ª página já passou de `since`
    first_url, first_params = calls[0]
    assert first_url.endswith("/ig-1/media")
    assert "insights.metric(views)" in first_params["fields"]
    assert "like_count" in first_params["fields"] and "permalink" in first_params["fields"]


def test_user_media_listing_error_raises(monkeypatch):
    _record(monkeypatch, lambda url, p: _Resp(400, {"error": {"message": "bad", "code": 100}}))
    try:
        fetch_user_media_stats("tok", "ig-1")
    except MetaInstagramError:
        pass
    else:
        raise AssertionError("erro da Meta deveria subir")
