"""Números da página Métricas: reels publicados, views, curtidas e seguidores por período."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from pathlib import PurePosixPath
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from models.models import InstagramAccount, PublishLog

BRT = ZoneInfo("America/Sao_Paulo")
UTC = dt.timezone.utc
VISIBLE = ("active", "paused", "needs_login", "expired", "proxy_down", "banned")
PERIODS = {"hoje": 1, "7d": 7, "30d": 30, "90d": 90}
MAX_CUSTOM_DAYS = 180
WEEKDAYS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")


def _as_utc(value: dt.datetime) -> dt.datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _db_time(value: dt.datetime) -> dt.datetime:
    """Limite de consulta: UTC sem fuso (funciona em SQLite e Postgres)."""
    return value.astimezone(UTC).replace(tzinfo=None)


def _pct(current: float, previous: float) -> float | None:
    if not previous:
        return None
    return round((current - previous) / previous * 100, 1)


def _reel_title(log: PublishLog) -> str:
    key = (log.video_key or "").strip()
    if key:
        name = PurePosixPath(key.replace("\\", "/")).stem
        name = name.replace("_", " ").replace("-", " ").strip()
        if name:
            return name[:80]
    if log.automation is not None and getattr(log.automation, "name", None):
        return str(log.automation.name)[:80]
    return "Reel"


def resolve_window(
    period: str | None, start: str | None = None, end: str | None = None
) -> tuple[str, dt.datetime, dt.datetime, bool]:
    """Devolve (período, início BRT, fim BRT, por_hora)."""
    now = dt.datetime.now(BRT)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    key = (period or "30d").strip().lower()
    if key == "custom" and start and end:
        try:
            d0 = dt.date.fromisoformat(start)
            d1 = dt.date.fromisoformat(end)
        except ValueError:
            d0 = d1 = None
        if d0 and d1:
            if d1 < d0:
                d0, d1 = d1, d0
            d1 = min(d1, today.date())
            d0 = max(d0, d1 - dt.timedelta(days=MAX_CUSTOM_DAYS - 1))
            begin = dt.datetime(d0.year, d0.month, d0.day, tzinfo=BRT)
            finish = dt.datetime(d1.year, d1.month, d1.day, tzinfo=BRT) + dt.timedelta(days=1)
            return "custom", begin, min(finish, now), d0 == d1
    if key not in PERIODS:
        key = "30d"
    days = PERIODS[key]
    begin = today - dt.timedelta(days=days - 1)
    return key, begin, now, days == 1


def build_metrics(
    db: Session,
    user_id: int,
    *,
    period: str | None = "30d",
    account_id: int | None = None,
    start: str | None = None,
    end: str | None = None,
) -> dict:
    period, begin, finish, hourly = resolve_window(period, start, end)
    span = finish - begin
    prev_begin = begin - span

    accounts = list(
        db.scalars(
            select(InstagramAccount)
            .where(InstagramAccount.user_id == user_id, InstagramAccount.status.in_(VISIBLE))
            .order_by(InstagramAccount.username.asc())
        ).all()
    )
    if account_id is not None and not any(a.id == account_id for a in accounts):
        account_id = None
    scoped = [a for a in accounts if account_id is None or a.id == account_id]
    ids = [a.id for a in scoped]
    names = {a.id: a.username for a in scoped}

    # Buckets do gráfico (hora a hora em "Hoje", senão dia a dia)
    if hourly:
        slots = [begin + dt.timedelta(hours=h) for h in range(24)]
        slots = [s for s in slots if s < finish] or slots[:1]  # hoje: só até a hora atual
        labels = [s.strftime("%Hh") for s in slots]
    else:
        last_day = (finish - dt.timedelta(microseconds=1)).date()
        n = max(1, (last_day - begin.date()).days + 1)
        slots = [begin + dt.timedelta(days=d) for d in range(n)]
        labels = [s.strftime("%d/%m") for s in slots]
    index = {(s.hour if hourly else s.date()): i for i, s in enumerate(slots)}
    size = len(slots)

    views = [0] * size
    likes = [0] * size
    reels = [0] * size
    day_top: list[tuple[int, int] | None] = [None] * size  # (views, log id)
    acc_views = defaultdict(lambda: [0] * size)
    acc_stats = defaultdict(lambda: {"posts": 0, "views": 0, "likes": 0})
    hour_views = defaultdict(list)
    weekday_views = defaultdict(list)
    prev = {"views": 0, "likes": 0, "reels": 0}
    with_views = 0

    if ids:
        rows = db.execute(
            select(
                PublishLog.id,
                PublishLog.account_id,
                PublishLog.created_at,
                PublishLog.play_count,
                PublishLog.like_count,
            ).where(
                PublishLog.account_id.in_(ids),
                PublishLog.status == "success",
                PublishLog.content_type == "reel",
                PublishLog.created_at >= _db_time(prev_begin),
                PublishLog.created_at < _db_time(finish),
            )
        ).all()
        for log_id, aid, created, plays, hearts in rows:
            when = _as_utc(created).astimezone(BRT)
            v = int(plays or 0)
            lk = int(hearts or 0)
            if when < begin:
                prev["views"] += v
                prev["likes"] += lk
                prev["reels"] += 1
                continue
            i = index.get(when.hour if hourly else when.date())
            if i is None:
                continue
            views[i] += v
            likes[i] += lk
            reels[i] += 1
            if plays is not None:
                with_views += 1
            if day_top[i] is None or v > day_top[i][0]:
                day_top[i] = (v, log_id)
            acc_views[aid][i] += v
            st = acc_stats[aid]
            st["posts"] += 1
            st["views"] += v
            st["likes"] += lk
            if plays is not None:
                hour_views[when.hour].append(v)
                weekday_views[when.weekday()].append(v)

    total_views = sum(views)
    total_likes = sum(likes)
    total_reels = sum(reels)

    # Destaque de cada dia (título do reel mais visto) — só os ids necessários
    top_ids = {t[1] for t in day_top if t and t[0] > 0}
    titles: dict[int, dict] = {}
    if top_ids:
        for log in db.scalars(select(PublishLog).where(PublishLog.id.in_(top_ids))).all():
            titles[log.id] = {"title": _reel_title(log), "account": names.get(log.account_id, "")}
    tops = [titles.get(t[1]) if t and t[0] > 0 else None for t in day_top]

    peak_i = max(range(size), key=lambda i: views[i]) if total_views else None
    peak = None
    if peak_i is not None:
        peak = {"index": peak_i, "label": labels[peak_i], "views": views[peak_i], "top": tops[peak_i]}

    # Top performers
    top_reels = []
    if ids:
        q = (
            select(PublishLog)
            .where(
                PublishLog.account_id.in_(ids),
                PublishLog.status == "success",
                PublishLog.content_type == "reel",
                or_(PublishLog.play_count.is_not(None), PublishLog.like_count.is_not(None)),
                PublishLog.created_at >= _db_time(begin),
                PublishLog.created_at < _db_time(finish),
            )
            # Views primeiro; enquanto a Meta não manda views, vale a curtida.
            .order_by(
                func.coalesce(PublishLog.play_count, -1).desc(),
                func.coalesce(PublishLog.like_count, -1).desc(),
            )
            .limit(10)
        )
        for log in db.scalars(q).all():
            top_reels.append(
                {
                    "title": _reel_title(log),
                    "account": names.get(log.account_id, ""),
                    "views": None if log.play_count is None else int(log.play_count),
                    "likes": int(log.like_count or 0),
                    "url": log.media_url or "",
                    "posted": _as_utc(log.created_at).astimezone(BRT).strftime("%d/%m %H:%M"),
                }
            )

    matrix = []
    for aid, st in acc_stats.items():
        matrix.append(
            {
                "username": names.get(aid, ""),
                "posts": st["posts"],
                "views": st["views"],
                "likes": st["likes"],
                "engagement": round(st["likes"] / st["views"] * 100, 1) if st["views"] else None,
                "spark": acc_views[aid],
            }
        )
    matrix.sort(key=lambda r: (r["views"], r["posts"]), reverse=True)

    followers = [a for a in scoped if a.followers_count is not None]
    total_followers = sum(int(a.followers_count or 0) for a in followers)
    top_followers = sorted(followers, key=lambda a: a.followers_count or 0, reverse=True)[:3]

    engagement = round(total_likes / total_views * 100, 1) if total_views else None
    prev_engagement = round(prev["likes"] / prev["views"] * 100, 1) if prev["views"] else None

    insights = _insights(
        total_views=total_views,
        prev_views=prev["views"],
        total_reels=total_reels,
        with_views=with_views,
        hour_views=hour_views,
        weekday_views=weekday_views,
        matrix=matrix,
        peak=peak,
        hourly=hourly,
    )

    return {
        "period": period,
        "start": begin.date().isoformat(),
        "end": (finish - dt.timedelta(seconds=1)).date().isoformat(),
        "hourly": hourly,
        "account_id": account_id,
        "accounts": [{"id": a.id, "username": a.username} for a in accounts],
        "updated_at": dt.datetime.now(BRT).strftime("%H:%M"),
        "totals": {
            "views": total_views,
            "views_delta": _pct(total_views, prev["views"]),
            "likes": total_likes,
            "likes_delta": _pct(total_likes, prev["likes"]),
            "reels": total_reels,
            "reels_delta": _pct(total_reels, prev["reels"]),
            "reels_prev": prev["reels"],
            "engagement": engagement,
            "engagement_prev": prev_engagement,
            "avg_views": round(total_views / size) if size else 0,
            "avg_likes_reel": round(total_likes / total_reels) if total_reels else 0,
            "with_views": with_views,
            "followers": total_followers if followers else None,
            "followers_accounts": len(followers),
            "accounts": len(scoped),
            "avg_followers": round(total_followers / len(followers)) if followers else None,
            "top_followers": [
                {"username": a.username, "followers": int(a.followers_count or 0)} for a in top_followers
            ],
        },
        "series": {"labels": labels, "views": views, "likes": likes, "reels": reels, "tops": tops},
        "peak": peak,
        "matrix": matrix[:12],
        "matrix_total": len(matrix),
        "top": top_reels,
        "insights": insights,
    }


def _fmt(n: float) -> str:
    n = float(n or 0)
    for size, suffix in ((1_000_000, "M"), (1_000, "K")):
        if abs(n) >= size:
            return f"{n / size:.1f}".rstrip("0").rstrip(".").replace(".", ",") + suffix
    return f"{int(round(n))}"


def _insights(*, total_views, prev_views, total_reels, with_views, hour_views, weekday_views, matrix, peak, hourly):
    out: list[dict] = []
    if not total_reels:
        return [{"title": "Sem reels no período", "text": "Assim que suas automações publicarem, os números aparecem aqui."}]
    delta = _pct(total_views, prev_views)
    if delta is not None:
        word = "subiram" if delta >= 0 else "caíram"
        out.append({"title": "Comparado ao período anterior", "text": f"As views {word} {abs(delta):.1f}%.".replace(".", ",", 1)})
    best_hours = sorted(
        ((h, sum(v) / len(v)) for h, v in hour_views.items() if len(v) >= 2), key=lambda x: x[1], reverse=True
    )
    if best_hours:
        h, avg = best_hours[0]
        out.append({"title": "Melhor horário", "text": f"Reels postados às {h:02d}h têm em média {_fmt(avg)} views."})
    if not hourly:
        best_days = sorted(
            ((d, sum(v) / len(v)) for d, v in weekday_views.items() if len(v) >= 2), key=lambda x: x[1], reverse=True
        )
        if best_days:
            d, avg = best_days[0]
            out.append({"title": "Melhor dia", "text": f"Na {WEEKDAYS[d]} os reels rendem em média {_fmt(avg)} views."})
    if matrix and matrix[0]["views"]:
        m = matrix[0]
        share = m["views"] / total_views * 100 if total_views else 0
        out.append({"title": "Conta destaque", "text": f"@{m['username']} trouxe {share:.0f}% das views ({_fmt(m['views'])})."})
    if peak and peak.get("top"):
        out.append({"title": "Pico do período", "text": f"{peak['label']}: {_fmt(peak['views'])} views, puxado por “{peak['top']['title']}”."})
    missing = total_reels - with_views
    if missing > 0:
        out.append({"title": "Views ainda chegando", "text": f"{missing} reel(s) ainda sem números da Meta — atualizam sozinhos."})
    return out
