"""Dashboard premium viralyze."""
from __future__ import annotations

import datetime as dt
import math
import threading
import time
from zoneinfo import ZoneInfo

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import desc, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, load_only, selectinload

from app.deps import get_current_user, maybe_current_user, maybe_effective_user
from app.media_access import signed_media_path
from app.templating import templates
from app.config import settings
from app.utils.charts import attach_chart_paths
from app.utils.official_analytics import user_official_insights_summary
from app.utils.timezone import brt_now
from core.database import get_db
from models.models import Automation, CommentAutoReply, InstagramAccount, PublishLog, User, automation_accounts

router = APIRouter(tags=["dashboard"])
log = logging.getLogger(__name__)
BRT = ZoneInfo("America/Sao_Paulo")
WEEKDAY_LABELS = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
# 0 = ontem (BRT); 90 = “Tudo” (janela prática)
ALLOWED_CHART_DAYS = {0, 1, 7, 30}
VISIBLE_ACCOUNT_STATUSES = ("active", "paused", "needs_login", "expired", "proxy_down", "banned")
PROBLEM_ACCOUNT_STATUSES = ("needs_login", "expired", "proxy_down", "banned")
_PROBLEM_STATUS_HINT = {
    "needs_login": "Reconecte a sessão para voltar a publicar",
    "expired": "Reconecte a sessão para voltar a publicar",
    "proxy_down": "Proxy offline — verifique a rede da conta",
    "banned": "Conta bloqueada no Instagram",
}
_PROBLEM_STATUS_ORDER = {"needs_login": 0, "expired": 0, "proxy_down": 1, "banned": 2}
_AUTOMATION_DASH_COLS = (
    Automation.id,
    Automation.name,
    Automation.content_type,
    Automation.interval_minutes,
    Automation.status,
    Automation.next_run_at,
    Automation.video_key,
    Automation.thumb_key,
    Automation.video_original_name,
)
_RANK_CACHE: dict[tuple, tuple[float, list[dict]]] = {}
_RANK_CACHE_TTL = 120.0
_PROFILE_PIC_ENQUEUE_AT: dict[int, float] = {}
_PROFILE_PIC_ENQUEUE_COOLDOWN = 90.0


def _problem_accounts(accounts: list[InstagramAccount]) -> list[dict]:
    """Contas que precisam de ação (sessão, proxy ou ban)."""
    rows: list[dict] = []
    for acc in accounts:
        st = (getattr(acc, "status", None) or "").strip()
        if st not in PROBLEM_ACCOUNT_STATUSES:
            continue
        rows.append(
            {
                "account": acc,
                "status": st,
                "hint": _PROBLEM_STATUS_HINT.get(st, st),
            }
        )
    rows.sort(
        key=lambda r: (
            _PROBLEM_STATUS_ORDER.get(r["status"], 9),
            (r["account"].username or "").lower(),
        )
    )
    return rows


def _count_comment_replies(db: Session, user_id: int) -> int:
    """Respostas a comentários (auto-reply + manual registradas)."""
    return int(
        _dashboard_safe_scalar(
            db,
            select(func.count(CommentAutoReply.id))
            .join(InstagramAccount, CommentAutoReply.account_id == InstagramAccount.id)
            .where(
                InstagramAccount.user_id == user_id,
                CommentAutoReply.reply_text != "(já respondido)",
            ),
            label="comment_replies",
        )
        or 0
    )


def _maybe_enqueue_profile_pics(user_id: int, accounts: list[InstagramAccount]) -> None:
    """Dispara backfill de fotos Meta se alguma conta ainda não tem /media/avatar."""
    missing = [
        int(a.id)
        for a in accounts
        if getattr(a, "provider", None) == "meta"
        and not (getattr(a, "profile_pic_url", None) or "").startswith("/media/")
    ]
    if not missing:
        return
    now = time.monotonic()
    last = _PROFILE_PIC_ENQUEUE_AT.get(user_id, 0.0)
    if now - last < _PROFILE_PIC_ENQUEUE_COOLDOWN:
        return
    _PROFILE_PIC_ENQUEUE_AT[user_id] = now
    try:
        from celery_app.tasks.insights import refresh_missing_profile_pics

        refresh_missing_profile_pics.delay(missing[:40])
        log.info(
            "enfileirou refresh_missing_profile_pics user=%s n=%s",
            user_id,
            min(len(missing), 40),
        )
    except Exception as exc:
        log.warning("falha ao enfileirar profile pics: %s", exc)


DASH_DAYS_COOKIE = "zf_dash_days"


def _parse_chart_days(raw: str | int | None) -> int:
    try:
        days = int(raw if raw is not None else 1)
    except (TypeError, ValueError):
        return 1
    return days if days in ALLOWED_CHART_DAYS else 1


def _chart_days_from_request(request: Request, days: int | None) -> int:
    if days is not None:
        return _parse_chart_days(days)
    return _parse_chart_days(request.cookies.get(DASH_DAYS_COOKIE))


def _remember_chart_days(response, chart_days: int) -> None:
    response.set_cookie(
        DASH_DAYS_COOKIE,
        str(chart_days),
        max_age=60 * 60 * 24 * 365,
        path="/",
        samesite="lax",
        secure=settings.is_production,
        httponly=False,
    )


def _period_window(chart_days: int) -> tuple[dt.date, dt.date, str]:
    """Retorna (start_day, end_day_exclusive_label_day, period_key) em BRT."""
    today = brt_now().date()
    if chart_days == 0:
        y = today - dt.timedelta(days=1)
        return y, y, "yesterday"
    if chart_days == 1:
        return today, today, "today"
    start = today - dt.timedelta(days=chart_days - 1)
    return start, today, f"d{chart_days}"


def _reels_metric_sums(
    db: Session,
    account_ids: list[int],
    start: dt.date,
    end: dt.date,
) -> dict:
    """Views/likes/count de Reels no intervalo BRT [start, end] inclusive."""
    if not account_ids:
        return {"views": 0, "likes": 0, "reels": 0}
    start_dt, _ = _brt_day_bounds(start)
    _, end_dt = _brt_day_bounds(end)
    try:
        row = db.execute(
            select(
                func.coalesce(func.sum(PublishLog.play_count), 0),
                func.coalesce(func.sum(PublishLog.like_count), 0),
                func.count(PublishLog.id),
            ).where(
                PublishLog.account_id.in_(account_ids),
                PublishLog.status == "success",
                PublishLog.content_type == "reel",
                PublishLog.created_at >= _utc_naive(start_dt),
                PublishLog.created_at < _utc_naive(end_dt),
            )
        ).one()
        return {
            "views": int(row[0] or 0),
            "likes": int(row[1] or 0),
            "reels": int(row[2] or 0),
        }
    except OperationalError as exc:
        log.warning("reels metric sums timeout: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        return {"views": 0, "likes": 0, "reels": 0}


def _reels_hourly_chart(db: Session, account_ids: list[int], day: dt.date) -> list[dict]:
    """Buckets 00/03/06/…/21 de views (play_count) no dia BRT."""
    hours = list(range(0, 24, 3))
    buckets = {h: 0 for h in hours}
    reel_buckets = {h: 0 for h in hours}
    if not account_ids:
        return [{"label": f"{h:02d}h", "views": 0, "eng": 0, "reels": 0, "success": 0} for h in hours]
    start, end = _brt_day_bounds(day)
    try:
        rows = db.execute(
            select(PublishLog.created_at, PublishLog.play_count, PublishLog.like_count).where(
                PublishLog.account_id.in_(account_ids),
                PublishLog.status == "success",
                PublishLog.content_type == "reel",
                PublishLog.created_at >= _utc_naive(start),
                PublishLog.created_at < _utc_naive(end),
            )
        ).all()
    except OperationalError as exc:
        log.warning("reels hourly chart timeout: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        rows = []
    likes_buckets = {h: 0 for h in hours}
    for created_at, plays, likes in rows:
        if created_at is None:
            continue
        local = created_at.replace(tzinfo=dt.timezone.utc) if created_at.tzinfo is None else created_at
        local = local.astimezone(BRT)
        h = (local.hour // 3) * 3
        buckets[h] = buckets.get(h, 0) + int(plays or 0)
        likes_buckets[h] = likes_buckets.get(h, 0) + int(likes or 0)
        reel_buckets[h] = reel_buckets.get(h, 0) + 1
    out = []
    for h in hours:
        v = buckets[h]
        lk = likes_buckets[h]
        eng = round(lk / v * 100, 1) if v else 0.0
        n = reel_buckets[h]
        out.append({"label": f"{h:02d}h", "views": v, "eng": eng, "reels": n, "success": n})
    return out


def _reels_last_24h_chart(db: Session, account_ids: list[int], end: dt.datetime) -> list[dict]:
    """8 faixas completas de 3h terminando em `end` (BRT)."""
    span = dt.timedelta(hours=3)
    start = end - span * 8
    counts = [0] * 8
    if account_ids:
        try:
            rows = db.scalars(
                select(PublishLog.created_at).where(
                    PublishLog.account_id.in_(account_ids),
                    PublishLog.status == "success",
                    PublishLog.content_type == "reel",
                    PublishLog.created_at >= _utc_naive(start),
                    PublishLog.created_at < _utc_naive(end),
                )
            ).all()
        except OperationalError as exc:
            log.warning("reels 24h chart timeout: %s", exc)
            try:
                db.rollback()
            except Exception:
                pass
            rows = []
        for created_at in rows:
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=dt.timezone.utc)
            counts[min(7, max(0, int((created_at - start) / span)))] += 1
    out = []
    for i, n in enumerate(counts):
        since = (start + span * i).astimezone(BRT)
        until = since + span
        out.append({
            "label": until.strftime("%Hh"),
            "tip": f"{since:%H:%M} às {until:%H:%M}",
            "reels": n,
            "success": n,
        })
    return out


def _reels_daily_views_chart(
    db: Session, account_ids: list[int], start: dt.date, end: dt.date
) -> list[dict]:
    day_list = []
    cur = start
    while cur <= end:
        day_list.append(cur)
        cur += dt.timedelta(days=1)
    if not account_ids or not day_list:
        return [
            {
                "label": d.strftime("%d/%m"),
                "views": 0,
                "eng": 0,
                "reels": 0,
                "success": 0,
            }
            for d in day_list
        ]
    start_dt, _ = _brt_day_bounds(start)
    _, end_dt = _brt_day_bounds(end)
    by_day: dict[dt.date, dict] = {d: {"views": 0, "likes": 0, "reels": 0} for d in day_list}
    try:
        rows = db.execute(
            select(PublishLog.created_at, PublishLog.play_count, PublishLog.like_count).where(
                PublishLog.account_id.in_(account_ids),
                PublishLog.status == "success",
                PublishLog.content_type == "reel",
                PublishLog.created_at >= _utc_naive(start_dt),
                PublishLog.created_at < _utc_naive(end_dt),
            )
        ).all()
    except OperationalError as exc:
        log.warning("reels daily chart timeout: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        rows = []
    for created_at, plays, likes in rows:
        if created_at is None:
            continue
        d = _brt_date_from_db(created_at)
        if d not in by_day:
            continue
        by_day[d]["views"] += int(plays or 0)
        by_day[d]["likes"] += int(likes or 0)
        by_day[d]["reels"] += 1
    out = []
    for d in day_list:
        v = by_day[d]["views"]
        lk = by_day[d]["likes"]
        n = by_day[d]["reels"]
        eng = round(lk / v * 100, 1) if v else 0.0
        label = WEEKDAY_LABELS[d.weekday()] if len(day_list) <= 7 else d.strftime("%d/%m")
        out.append({"label": label, "views": v, "eng": eng, "reels": n, "success": n})
    return out


def _nice_chart_max(raw: int) -> int:
    """Escala do eixo com 4 faixas, para os rótulos baterem com a grade."""
    peak = max(0, int(raw or 0))
    if peak <= 4:
        return 4
    if peak % 4 == 0:
        return peak
    step = max(1, math.ceil(peak / 4))
    if step >= 10:
        grain = 5 if step < 50 else 10
        step = math.ceil(step / grain) * grain
    return int(step * 4)


def _build_reels_overview(
    db: Session,
    user: User,
    *,
    chart_days: int,
    account_ids: list[int],
    active_automations: int,
    comment_replies_total: int,
    total_followers: int | None,
) -> dict:
    start, end, period_key = _period_window(chart_days)
    cur = _reels_metric_sums(db, account_ids, start, end)
    span = (end - start).days + 1
    prev_end = start - dt.timedelta(days=1)
    prev_start = prev_end - dt.timedelta(days=span - 1)
    prev = _reels_metric_sums(db, account_ids, prev_start, prev_end)

    views_growth = _growth_pct(cur["views"], prev["views"])
    reels_growth = _growth_pct(cur["reels"], prev["reels"])
    engagement = round(cur["likes"] / cur["views"] * 100, 1) if cur["views"] else 0.0
    prev_eng = round(prev["likes"] / prev["views"] * 100, 1) if prev["views"] else 0.0
    eng_delta = round(engagement - prev_eng, 1) if cur["views"] or prev["views"] else None

    if period_key == "today":
        # Últimas 24h: zerar à meia-noite deixava o gráfico vazio de madrugada.
        now = brt_now()
        chart_raw = _reels_last_24h_chart(db, account_ids, now)
        prev_raw = _reels_last_24h_chart(db, account_ids, now - dt.timedelta(days=1))
    elif period_key == "yesterday":
        chart_raw = _reels_hourly_chart(db, account_ids, start)
        prev_raw = _reels_hourly_chart(db, account_ids, prev_end)
    else:
        chart_raw = _reels_daily_views_chart(db, account_ids, start, end)
        prev_raw = _reels_daily_views_chart(db, account_ids, prev_start, prev_end)

    # Curva branca: Reels do período. Tracejada cinza: o período anterior, na mesma escala.
    peak = 0
    for pt in chart_raw:
        peak = max(peak, int(pt.get("reels") or 0))
    for pt in prev_raw:
        peak = max(peak, int(pt.get("reels") or 0))
    scale_max = _nice_chart_max(peak)
    chart, line_path, area_path, max_val = attach_chart_paths(
        chart_raw,
        value_key="reels",
        width=700,
        max_h=150,
        base_y=195,
        scale_max=scale_max,
    )
    prev_series = [
        {"label": pt.get("label"), "reels": int(pt.get("reels") or 0)}
        for pt in prev_raw
    ]
    prev_chart, prev_line, _, _ = attach_chart_paths(
        prev_series,
        value_key="reels",
        width=700,
        max_h=150,
        base_y=195,
        scale_max=scale_max,
    )
    for i, pt in enumerate(chart):
        prev_pt = prev_chart[i] if i < len(prev_chart) else None
        pt["prev"] = int(prev_pt.get("reels") or 0) if prev_pt else 0
        pt["prev_y"] = prev_pt.get("y") if prev_pt else 195

    return {
        "period_key": period_key,
        "views_total": cur["views"],
        "views_growth": views_growth,
        "engagement_pct": engagement,
        "engagement_delta": eng_delta,
        "likes_total": cur["likes"],
        "comment_replies_total": comment_replies_total,
        "reels_published": cur["reels"],
        "reels_growth": reels_growth,
        "active_automations": int(active_automations or 0),
        "followers_total": total_followers,
        "chart": chart,
        "chart_line_path": line_path,
        "chart_area_path": area_path,
        "chart_eng_path": "",
        "chart_views_path": prev_line,
        "chart_max_val": int(max_val or scale_max),
        "chart_y_ticks": [
            int(scale_max),
            int(scale_max * 0.75),
            int(scale_max * 0.5),
            int(scale_max * 0.25),
            0,
        ],
    }


def _brt_day_bounds(day: dt.date) -> tuple[dt.datetime, dt.datetime]:
    start = dt.datetime.combine(day, dt.time.min, tzinfo=BRT)
    end = start + dt.timedelta(days=1)
    return start, end


def _utc_naive(d: dt.datetime) -> dt.datetime:
    if d.tzinfo is None:
        return d
    return d.astimezone(dt.timezone.utc).replace(tzinfo=None)


def _brt_date_from_db(value: dt.datetime) -> dt.date:
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(BRT).date()


def _visible_account_ids(db: Session, user_id: int) -> list[int]:
    return list(
        db.scalars(
            select(InstagramAccount.id).where(
                InstagramAccount.user_id == user_id,
                InstagramAccount.status.in_(VISIBLE_ACCOUNT_STATUSES),
            )
        ).all()
    )


def _automation_account_counts(db: Session, automation_ids: list[int]) -> dict[int, int]:
    if not automation_ids:
        return {}
    return dict(
        db.execute(
            select(automation_accounts.c.automation_id, func.count())
            .where(automation_accounts.c.automation_id.in_(automation_ids))
            .group_by(automation_accounts.c.automation_id)
        ).all()
    )


def _count_logs_by_accounts(
    db: Session,
    account_ids: list[int],
    *,
    status: str | None = None,
    day: dt.date | None = None,
) -> int:
    if not account_ids:
        return 0
    q = select(func.count(PublishLog.id)).where(PublishLog.account_id.in_(account_ids))
    if status:
        q = q.where(PublishLog.status == status)
    if day is not None:
        start, end = _brt_day_bounds(day)
        q = q.where(
            PublishLog.created_at >= _utc_naive(start),
            PublishLog.created_at < _utc_naive(end),
        )
    return db.scalar(q) or 0


def _minutes_of_day_brt(value: dt.datetime) -> int:
    """Minutos desde 00:00 em America/Sao_Paulo."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    local = value.astimezone(BRT)
    return local.hour * 60 + local.minute


def _orbit_day_payload(
    db: Session,
    user: User,
    *,
    account_ids: list[int] | None = None,
    accounts_count: int | None = None,
    success_rate: float | None = None,
    active_automations: int | None = None,
) -> dict:
    """Dados da Órbita do dia — mesmas fontes do KPI (PublishLog + automações)."""
    today = brt_now().date()
    ids = account_ids if account_ids is not None else _visible_account_ids(db, user.id)
    if accounts_count is None:
        accounts_count = len(ids)

    posts: list[dict] = []
    if ids:
        start, end = _brt_day_bounds(today)
        try:
            rows = db.execute(
                select(PublishLog.created_at)
                .where(
                    PublishLog.account_id.in_(ids),
                    PublishLog.status == "success",
                    PublishLog.created_at >= _utc_naive(start),
                    PublishLog.created_at < _utc_naive(end),
                )
                .order_by(PublishLog.created_at.asc())
                .limit(96)
            ).all()
            for (created_at,) in rows:
                if created_at is None:
                    continue
                posts.append({"m": _minutes_of_day_brt(created_at), "status": "done"})
        except OperationalError as exc:
            log.warning("orbit posts today timeout: %s", exc)
            try:
                db.rollback()
            except Exception:
                pass

    # Agendadas: próximas runs de automações ativas ainda hoje (BRT)
    try:
        upcoming = db.scalars(
            select(Automation)
            .where(
                Automation.user_id == user.id,
                Automation.status == "active",
                Automation.next_run_at.is_not(None),
            )
            .options(load_only(Automation.id, Automation.next_run_at, Automation.status))
            .order_by(Automation.next_run_at.asc())
            .limit(24)
        ).all()
    except OperationalError as exc:
        log.warning("orbit scheduled timeout: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        upcoming = []

    now = brt_now()
    now_min = now.hour * 60 + now.minute
    for auto in upcoming:
        nxt = auto.next_run_at
        if nxt is None:
            continue
        if nxt.tzinfo is None:
            nxt_aware = nxt.replace(tzinfo=dt.timezone.utc)
        else:
            nxt_aware = nxt
        local = nxt_aware.astimezone(BRT)
        if local.date() != today:
            continue
        m = local.hour * 60 + local.minute
        if m > now_min:
            posts.append({"m": m, "status": "sched"})

    if success_rate is None:
        pubs = _count_logs_by_accounts(db, ids, status="success", day=today)
        failed = _count_logs_by_accounts(db, ids, status="failed", day=today)
        skipped = _count_logs_by_accounts(db, ids, status="skipped", day=today)
        total = pubs + failed + skipped
        success_rate = round(pubs / total * 100, 1) if total else 0.0

    if active_automations is None:
        active_automations = _dashboard_safe_scalar(
            db,
            select(func.count(Automation.id)).where(
                Automation.user_id == user.id,
                Automation.status == "active",
            ),
            label="orbit_active_automations",
        )

    done = sum(1 for p in posts if p.get("status") == "done")
    return {
        "contas": int(accounts_count or 0),
        "taxa": float(success_rate or 0),
        "auto": int(active_automations or 0),
        "posts": posts,
        "published": done,
        "scheduled": sum(1 for p in posts if p.get("status") == "sched"),
    }


def _count_logs(
    db: Session,
    user_id: int,
    *,
    status: str | None = None,
    day: dt.date | None = None,
    account_ids: list[int] | None = None,
) -> int:
    ids = account_ids if account_ids is not None else _visible_account_ids(db, user_id)
    return _count_logs_by_accounts(db, ids, status=status, day=day)


def _recent_publish_logs(
    db: Session,
    account_ids: list[int],
    *,
    limit: int = 12,
    status: str | None = None,
    user: User | None = None,
) -> list[PublishLog]:
    """Últimos PublishLog para cards do dashboard (HTML, sem depender do poll JS)."""
    if not account_ids:
        return []
    q = (
        select(PublishLog)
        .where(PublishLog.account_id.in_(account_ids))
        .options(
            selectinload(PublishLog.account),
            selectinload(PublishLog.automation),
        )
        .order_by(PublishLog.id.desc())
        .limit(limit)
    )
    if status:
        q = q.where(PublishLog.status == status)
    cleared_at = getattr(user, "logs_cleared_at", None) if user is not None else None
    if cleared_at is not None:
        q = q.where(PublishLog.created_at > cleared_at)
    return list(db.scalars(q).all())


def _batch_status_counts(
    db: Session,
    account_ids: list[int],
    days: list[dt.date],
) -> dict[dt.date, dict[str, int]]:
    """Uma query (Postgres) ou um scan limitado (SQLite) para todos os dias do gráfico/KPI."""
    out: dict[dt.date, dict[str, int]] = {
        d: {"success": 0, "failed": 0, "skipped": 0} for d in days
    }
    if not account_ids or not days:
        return out

    first_start, _ = _brt_day_bounds(min(days))
    _, last_end = _brt_day_bounds(max(days))
    time_filters = (
        PublishLog.created_at >= _utc_naive(first_start),
        PublishLog.created_at < _utc_naive(last_end),
    )

    # Bucket em Python com o mesmo BRT de _count_logs_by_accounts / Top do Dia.
    # Agrupar no Postgres com timezone('UTC', timestamptz) + America/Sao_Paulo
    # jogava posts da noite de hoje no dia seguinte → KPI 0 e gráfico vazio.
    rows = db.execute(
        select(PublishLog.created_at, PublishLog.status)
        .where(PublishLog.account_id.in_(account_ids), *time_filters)
    ).all()
    for created_at, status in rows:
        day = _brt_date_from_db(created_at)
        if day in out and status in out[day]:
            out[day][status] += 1
    return out


def _status_counts_for_days(
    db: Session,
    user_id: int,
    days: list[dt.date],
    account_ids: list[int] | None = None,
) -> dict[dt.date, dict[str, int]]:
    ids = account_ids if account_ids is not None else _visible_account_ids(db, user_id)
    return _batch_status_counts(db, ids, days)


def _chart_performance(
    db: Session,
    user_id: int,
    days: int = 7,
    account_ids: list[int] | None = None,
) -> list[dict]:
    days = _parse_chart_days(days)
    today = brt_now().date()
    if days == 0:
        day_list = [today - dt.timedelta(days=1)]
        days_for_label = 1
    else:
        day_list = [today - dt.timedelta(days=(days - 1 - i)) for i in range(days)]
        days_for_label = days
    ids = account_ids if account_ids is not None else _visible_account_ids(db, user_id)
    by_day = _status_counts_for_days(db, user_id, day_list, account_ids=ids)

    max_val = 1
    chart = []
    for d in day_list:
        stats = by_day.get(d, {"success": 0, "failed": 0, "skipped": 0})
        pubs = stats["success"]
        max_val = max(max_val, pubs, stats["success"], stats["failed"])
        # 7D: dia da semana; 30/90D: data curta para caber no eixo
        label = WEEKDAY_LABELS[d.weekday()] if days_for_label <= 7 else d.strftime("%d/%m")
        chart.append({
            "label": label,
            "date": d.strftime("%d/%m"),
            "pubs": pubs,
            "success": stats["success"],
            "failed": stats["failed"],
            "skipped": stats["skipped"],
        })

    for pt in chart:
        m = max_val or 1
        pt["pubs_pct"] = round(pt["pubs"] / m * 100, 1)
        pt["success_pct"] = round(pt["success"] / m * 100, 1)
        pt["failed_pct"] = round(pt["failed"] / m * 100, 1)

    return chart


def _dashboard_day_totals(db: Session, user_id: int, today: dt.date, yesterday: dt.date) -> dict:
    counts = _status_counts_for_days(db, user_id, [yesterday, today])
    today_counts = counts.get(today, {"success": 0, "failed": 0, "skipped": 0})
    yesterday_counts = counts.get(yesterday, {"success": 0, "failed": 0, "skipped": 0})
    success_today = today_counts.get("success", 0)
    pubs_today = success_today
    success_yesterday = yesterday_counts.get("success", 0)
    pubs_yesterday = success_yesterday
    total_logs_today = sum(today_counts.values())
    total_yesterday = sum(yesterday_counts.values())
    return {
        "pubs_today": pubs_today,
        "pubs_yesterday": pubs_yesterday,
        "success_today": success_today,
        "total_logs_today": total_logs_today,
        "success_yesterday": success_yesterday,
        "total_yesterday": total_yesterday,
    }


def _chart_weekly_from_performance(chart: list[dict]) -> list[dict]:
    max_val = max((pt["pubs"] for pt in chart), default=0) or 1
    weekly = []
    for pt in chart:
        copy = dict(pt)
        copy["bar_pct"] = round(copy["pubs"] / max_val * 100, 1)
        weekly.append(copy)
    return weekly


def _chart_performance_7d(db: Session, user_id: int) -> list[dict]:
    return _chart_performance(db, user_id, 7)


def _chart_weekly_bars(db: Session, user_id: int, days: int = 7) -> list[dict]:
    chart = _chart_performance(db, user_id, days)
    max_val = max((pt["pubs"] for pt in chart), default=0) or 1
    for pt in chart:
        pt["bar_pct"] = round(pt["pubs"] / max_val * 100, 1)
    return chart


def _growth_pct(current: int, previous: int) -> float | None:
    if previous == 0:
        return 100.0 if current > 0 else None
    return round((current - previous) / previous * 100, 1)


def _rank_sees_private_users(viewer: User | None) -> bool:
    """Owner e usuários Meu veem o rank completo; outros admins (ex.: caue) não."""
    if viewer is None:
        return False
    if getattr(viewer, "is_owner", False):
        return True
    return bool(getattr(viewer, "owner_private", False))


def _top_platform_players(
    db: Session,
    start: dt.datetime,
    end: dt.datetime,
    viewer: User | None = None,
    *,
    limit: int = 50,
) -> list[dict]:
    """Top usuários da plataforma por publicações no período.

    Usuários Meu (owner_private) só ficam ocultos no rank para quem não é Owner nem Meu.
    """
    query = (
        select(
            User.id,
            User.username,
            User.display_name,
            User.avatar_key,
            User.is_demo,
            func.count(PublishLog.id).label("post_count"),
            func.coalesce(func.sum(PublishLog.play_count), 0).label("view_count"),
        )
        .join(InstagramAccount, InstagramAccount.user_id == User.id)
        .join(PublishLog, PublishLog.account_id == InstagramAccount.id)
        .where(
            PublishLog.status == "success",
            PublishLog.created_at >= _utc_naive(start),
            PublishLog.created_at < _utc_naive(end),
        )
    )
    if not _rank_sees_private_users(viewer):
        query = query.where(User.owner_private.isnot(True))
    rows = db.execute(
        query
        .group_by(User.id, User.username, User.display_name, User.avatar_key, User.is_demo)
        .order_by(desc(func.count(PublishLog.id)))
        .limit(max(1, min(int(limit or 50), 100)))
    ).all()
    return [
        {
            "user_id": r.id,
            "username": r.username,
            "display_name": (r.display_name or r.username),
            "avatar_url": signed_media_path(r.avatar_key) if r.avatar_key else None,
            "post_count": int(r.post_count),
            "view_count": int(r.view_count or 0),
            "tier": _rank_tier(int(r.post_count)),
            "is_demo": bool(r.is_demo),
        }
        for r in rows
    ]


def _cached_top_platform_players(
    db: Session,
    start: dt.datetime,
    end: dt.datetime,
    viewer: User | None = None,
    *,
    limit: int = 50,
) -> list[dict]:
    viewer_key = (
        viewer.id if viewer else None,
        _rank_sees_private_users(viewer),
    )
    key = (start.isoformat(), end.isoformat(), viewer_key, limit)
    now = time.time()
    hit = _RANK_CACHE.get(key)
    if hit and now - hit[0] < _RANK_CACHE_TTL:
        return hit[1]
    data = _top_platform_players(db, start, end, viewer=viewer, limit=limit)
    _RANK_CACHE[key] = (now, data)
    if len(_RANK_CACHE) > 48:
        _RANK_CACHE.clear()
    return data


def _rank_tier(posts: int) -> str:
    """Faixas calibradas para ranking diário."""
    if posts >= 50:
        return "LENDA"
    if posts >= 25:
        return "ELITE"
    if posts >= 10:
        return "PRO"
    if posts >= 3:
        return "RISING"
    return "PLAYER"


def _viewer_rank_entry(
    db: Session,
    start: dt.datetime,
    end: dt.datetime,
    viewer: User,
) -> dict | None:
    """Posição do usuário logado no ranking (mesmo fora do top)."""
    my_count = db.scalar(
        select(func.count(PublishLog.id))
        .join(InstagramAccount, PublishLog.account_id == InstagramAccount.id)
        .where(
            InstagramAccount.user_id == viewer.id,
            PublishLog.status == "success",
            PublishLog.created_at >= _utc_naive(start),
            PublishLog.created_at < _utc_naive(end),
        )
    ) or 0
    my_count = int(my_count)
    my_views = db.scalar(
        select(func.coalesce(func.sum(PublishLog.play_count), 0))
        .join(InstagramAccount, PublishLog.account_id == InstagramAccount.id)
        .where(
            InstagramAccount.user_id == viewer.id,
            PublishLog.status == "success",
            PublishLog.created_at >= _utc_naive(start),
            PublishLog.created_at < _utc_naive(end),
        )
    ) or 0
    my_views = int(my_views)

    better_filters = [
        User.is_demo.is_not(True),
        PublishLog.status == "success",
        PublishLog.created_at >= _utc_naive(start),
        PublishLog.created_at < _utc_naive(end),
    ]
    if not _rank_sees_private_users(viewer):
        better_filters.append(User.owner_private.isnot(True))
    better_q = (
        select(func.count())
        .select_from(
            select(User.id)
            .join(InstagramAccount, InstagramAccount.user_id == User.id)
            .join(PublishLog, PublishLog.account_id == InstagramAccount.id)
            .where(*better_filters)
            .group_by(User.id)
            .having(func.count(PublishLog.id) > my_count)
            .subquery()
        )
    )
    better = int(db.scalar(better_q) or 0)
    return {
        "user_id": viewer.id,
        "username": viewer.username,
        "display_name": (viewer.display_name or viewer.username),
        "avatar_url": signed_media_path(viewer.avatar_key) if viewer.avatar_key else None,
        "post_count": my_count,
        "view_count": my_views,
        "rank": better + 1 if my_count > 0 else None,
        "tier": _rank_tier(my_count),
    }


def _top_platform_players_today(db: Session, day: dt.date, viewer: User | None = None) -> list[dict]:
    """Top da plataforma só no dia (BRT)."""
    start, end = _brt_day_bounds(day)
    items = _cached_top_platform_players(db, start, end, viewer=viewer, limit=50)
    return [{**item, "posts_today": item["post_count"]} for item in items]


@router.get("/api/dashboard/rank")
def api_dashboard_rank(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Ranking diário fora do GET / — evita travar o login no dashboard."""
    today = brt_now().date()
    top_players = _top_platform_players_today(db, today, viewer=user)
    today_start, today_end = _brt_day_bounds(today)
    my_rank = _viewer_rank_entry(db, today_start, today_end, user)
    return {
        "top_players": [
            {
                "display_name": p["display_name"],
                "username": p["username"],
                "avatar_url": p.get("avatar_url"),
                "tier": p["tier"],
                "is_demo": p["is_demo"],
                "posts_today": p["posts_today"],
            }
            for p in top_players
        ],
        "my_rank": {
            "rank": my_rank.get("rank") if my_rank else None,
            "post_count": int((my_rank or {}).get("post_count") or 0),
            "tier": (my_rank or {}).get("tier"),
            "display_name": (my_rank or {}).get("display_name"),
        }
        if my_rank
        else None,
    }


@router.get("/api/dashboard/kpi")
def api_dashboard_kpi(
    request: Request,
    days: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """KPIs do painel — carregados após GET / para não travar o login."""
    chart_days = _chart_days_from_request(request, days)
    return JSONResponse(_dashboard_fast_context(db, user, chart_days))


@router.get("/api/dashboard/load")
def api_dashboard_load(
    request: Request,
    days: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """HTML do painel pesado — carregado após login para não travar GET /."""
    chart_days = _chart_days_from_request(request, days)
    ctx = _dashboard_heavy_context(db, user, chart_days)
    ctx["request"] = request
    ctx["user"] = user
    return templates.TemplateResponse("partials/dashboard_heavy.html", ctx)


def _dashboard_shell_context(chart_days: int) -> dict:
    """Shell instantâneo — zero queries além da sessão."""
    return {
        "chart_days": chart_days,
        "kpi_lazy": True,
        "dash_lazy": True,
        "accounts_count": 0,
        "active_automations": 0,
        "comment_replies_total": 0,
        "total_automations": 0,
        "pubs_today": 0,
        "pubs_growth": None,
        "success_rate": 0,
        "rate_delta": None,
        "new_accounts_month": 0,
        "new_automations_month": 0,
        "now_brt": brt_now(),
        "recent_activity": [],
        "recent_failures": [],
        "latest_log_id": 0,
        "accounts_data": [],
        "problem_accounts": [],
        "official": {"meta_accounts_count": 0, "account_rows": [], "reel_views_days": chart_days},
        "next_publications": [],
        "automation_account_counts": {},
        "orbit": {
            "contas": 0,
            "taxa": 0.0,
            "auto": 0,
            "posts": [],
            "published": 0,
            "scheduled": 0,
        },
        "reels": {
            "period_key": "today",
            "views_total": 0,
            "views_growth": None,
            "engagement_pct": 0.0,
            "engagement_delta": None,
            "likes_total": 0,
            "comment_replies_total": 0,
            "reels_published": 0,
            "reels_growth": None,
            "active_automations": 0,
            "followers_total": None,
            "chart": [],
            "chart_line_path": "",
            "chart_area_path": "",
            "chart_eng_path": "",
            "chart_views_path": "",
            "chart_max_val": 4,
            "chart_y_ticks": [4, 3, 2, 1, 0],
        },
    }


def _dashboard_safe_scalar(db: Session, stmt, *, default=0, label: str = "kpi"):
    """KPI leve: nunca derruba o painel se o Postgres cancelar por timeout/lock."""
    try:
        if not settings.is_sqlite:
            # lock_timeout: sob FOR UPDATE do worker, falha em ms — não espera 2.5s.
            db.execute(text("SET LOCAL lock_timeout = '500ms'"))
            db.execute(text("SET LOCAL statement_timeout = '1500ms'"))
        return db.scalar(stmt) or default
    except OperationalError as exc:
        log.warning("dashboard %s timeout/erro — fallback %s: %s", label, default, exc)
        try:
            db.rollback()
        except Exception:
            pass
        return default


def _dashboard_statement_timeout(db: Session, timeout_ms: int) -> None:
    if settings.is_sqlite:
        return
    ms = max(1000, int(timeout_ms))
    db.execute(text("SET LOCAL lock_timeout = '500ms'"))
    db.execute(text(f"SET LOCAL statement_timeout = '{ms}ms'"))


def _dashboard_context(
    db: Session,
    user: User,
    chart_days: int,
    *,
    statement_timeout_ms: int = 4000,
) -> dict:
    """Monta o painel inteiro com o mínimo de round-trips ao Postgres."""
    # 4s: Insights agregados + gráfico; 1.5s estourava e o painel vinha vazio.
    _dashboard_statement_timeout(db, statement_timeout_ms)

    today = brt_now().date()
    yesterday = today - dt.timedelta(days=1)
    month_start = today.replace(day=1)
    chart_days = _parse_chart_days(chart_days)
    if chart_days == 0:
        day_list = [yesterday]
    else:
        day_list = [today - dt.timedelta(days=(chart_days - 1 - i)) for i in range(chart_days)]

    try:
        account_ids = _visible_account_ids(db, user.id)
        log_by_day = _batch_status_counts(db, account_ids, day_list)
        accounts = db.scalars(
            select(InstagramAccount)
            .where(
                InstagramAccount.user_id == user.id,
                InstagramAccount.status.in_(VISIBLE_ACCOUNT_STATUSES),
            )
            .order_by(InstagramAccount.username.asc())
        ).all()
    except OperationalError as exc:
        log.warning("dashboard accounts/batch timeout — nova tentativa: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        try:
            _dashboard_statement_timeout(db, statement_timeout_ms)
            account_ids = _visible_account_ids(db, user.id)
            log_by_day = _batch_status_counts(db, account_ids, day_list)
            accounts = db.scalars(
                select(InstagramAccount)
                .where(
                    InstagramAccount.user_id == user.id,
                    InstagramAccount.status.in_(VISIBLE_ACCOUNT_STATUSES),
                )
                .order_by(InstagramAccount.username.asc())
            ).all()
        except OperationalError:
            log.exception("dashboard accounts/batch timeout após nova tentativa")
            raise

    # NÃO fazer COUNT(*) em automations — sob FOR UPDATE do worker isso trava
    # o painel (QueryCanceled em loop). KPI vem da lista limitada abaixo.
    new_accounts_month = _dashboard_safe_scalar(
        db,
        select(func.count(InstagramAccount.id)).where(
            InstagramAccount.user_id == user.id,
            InstagramAccount.status.in_(VISIBLE_ACCOUNT_STATUSES),
            InstagramAccount.created_at >= _utc_naive(_brt_day_bounds(month_start)[0]),
        ),
        label="new_accounts_month",
    )
    new_automations_month = 0
    comment_replies_total = _count_comment_replies(db, user.id)

    # KPI do dia: bounds BRT (igual /logs e Top do Dia), não só o dict do gráfico.
    pubs_today = _count_logs_by_accounts(db, account_ids, status="success", day=today)
    pubs_yesterday = _count_logs_by_accounts(db, account_ids, status="success", day=yesterday)
    failed_today = _count_logs_by_accounts(db, account_ids, status="failed", day=today)
    skipped_today = _count_logs_by_accounts(db, account_ids, status="skipped", day=today)
    failed_yesterday = _count_logs_by_accounts(db, account_ids, status="failed", day=yesterday)
    skipped_yesterday = _count_logs_by_accounts(db, account_ids, status="skipped", day=yesterday)
    pubs_growth = _growth_pct(pubs_today, pubs_yesterday)
    total_logs_today = pubs_today + failed_today + skipped_today
    total_yesterday = pubs_yesterday + failed_yesterday + skipped_yesterday
    success_rate = round(pubs_today / total_logs_today * 100, 1) if total_logs_today else 0.0
    rate_yesterday = (
        round(pubs_yesterday / total_yesterday * 100, 1) if total_yesterday else 0.0
    )
    rate_delta = round(success_rate - rate_yesterday, 1) if total_yesterday or total_logs_today else None

    try:
        automations = db.scalars(
            select(Automation)
            .where(Automation.user_id == user.id, Automation.status == "active")
            .options(load_only(*_AUTOMATION_DASH_COLS))
            .order_by(Automation.next_run_at.asc().nullslast(), desc(Automation.created_at))
            .limit(8)
        ).all()
        next_publications = db.scalars(
            select(Automation)
            .where(
                Automation.user_id == user.id,
                Automation.status == "active",
                Automation.next_run_at.is_not(None),
            )
            .options(load_only(*_AUTOMATION_DASH_COLS))
            .order_by(Automation.next_run_at.asc())
            .limit(6)
        ).all()
        auto_ids = list({a.id for a in automations} | {a.id for a in next_publications})
        automation_account_counts = _automation_account_counts(db, auto_ids)
    except OperationalError as exc:
        log.warning("dashboard automations list timeout — lista vazia: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        automations = []
        next_publications = []
        automation_account_counts = {}

    active_automations = len(automations)
    total_automations = active_automations

    # Contagem de posts por conta (30d). Timeout local já está em 1500ms.
    account_publish_counts: dict[int, int] = {}
    if account_ids:
        try:
            account_publish_counts = dict(
                db.execute(
                    select(PublishLog.account_id, func.count(PublishLog.id))
                    .where(
                        PublishLog.account_id.in_(account_ids),
                        PublishLog.status == "success",
                        PublishLog.created_at
                        >= _utc_naive(_brt_day_bounds(today - dt.timedelta(days=30))[0]),
                    )
                    .group_by(PublishLog.account_id)
                ).all()
            )
        except OperationalError as exc:
            log.warning("dashboard account publish counts timeout: %s", exc)
            try:
                db.rollback()
            except Exception:
                pass
            if not settings.is_sqlite:
                try:
                    db.execute(text("SET LOCAL lock_timeout = '500ms'"))
                    db.execute(text("SET LOCAL statement_timeout = '1500ms'"))
                except Exception:
                    pass

    accounts_data = [
        {"account": acc, "publish_count": account_publish_counts.get(acc.id, 0)}
        for acc in accounts
    ]
    accounts_data.sort(key=lambda x: (-x["publish_count"], x["account"].username.lower()))
    problem_accounts = _problem_accounts(accounts)
    _maybe_enqueue_profile_pics(user.id, accounts)

    max_val = 1
    chart_performance: list[dict] = []
    for d in day_list:
        stats = log_by_day.get(d, {"success": 0, "failed": 0, "skipped": 0})
        pubs = stats["success"]
        max_val = max(max_val, pubs, stats["failed"])
        label = WEEKDAY_LABELS[d.weekday()] if chart_days <= 7 else d.strftime("%d/%m")
        chart_performance.append(
            {
                "label": label,
                "date": d.strftime("%d/%m"),
                "pubs": pubs,
                "success": stats["success"],
                "failed": stats["failed"],
                "skipped": stats["skipped"],
            }
        )
    for pt in chart_performance:
        m = max_val or 1
        pt["pubs_pct"] = round(pt["pubs"] / m * 100, 1)
        pt["success_pct"] = round(pt["success"] / m * 100, 1)
        pt["failed_pct"] = round(pt["failed"] / m * 100, 1)

    chart_performance, chart_line_path, chart_area_path, chart_max_val = attach_chart_paths(
        chart_performance
    )

    insights_days = 1 if chart_days in (0, 1) else chart_days
    try:
        official = user_official_insights_summary(
            db,
            user.id,
            reel_views_days=insights_days,
            include_recent_reels=False,
        )
    except OperationalError as exc:
        log.warning("dashboard official insights timeout: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        from app.utils.official_analytics import empty_official_summary

        official = empty_official_summary(reel_views_days=insights_days)

    recent_activity: list[PublishLog] = []
    recent_failures: list[PublishLog] = []
    try:
        recent_activity = _recent_publish_logs(db, account_ids, limit=12, user=user)
        recent_failures = _recent_publish_logs(
            db, account_ids, limit=8, status="failed", user=user
        )
    except OperationalError as exc:
        log.warning("dashboard recent logs timeout: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass

    latest_log_id = recent_activity[0].id if recent_activity else 0

    orbit = _orbit_day_payload(
        db,
        user,
        account_ids=account_ids,
        accounts_count=len(account_ids),
        success_rate=success_rate,
        active_automations=active_automations,
    )

    reels = _build_reels_overview(
        db,
        user,
        chart_days=chart_days,
        account_ids=account_ids,
        active_automations=active_automations,
        comment_replies_total=comment_replies_total,
        total_followers=official.get("total_followers"),
    )

    return {
        "chart_days": chart_days,
        "accounts_count": len(account_ids),
        "accounts_data": accounts_data,
        "problem_accounts": problem_accounts,
        "active_automations": active_automations,
        "comment_replies_total": comment_replies_total,
        "total_automations": total_automations,
        "automations": automations,
        "pubs_today": pubs_today,
        "pubs_growth": pubs_growth,
        "success_rate": success_rate,
        "rate_delta": rate_delta,
        "new_accounts_month": new_accounts_month,
        "new_automations_month": new_automations_month,
        "next_publications": next_publications,
        "automation_account_counts": automation_account_counts,
        "recent_activity": recent_activity,
        "recent_failures": recent_failures,
        "latest_log_id": latest_log_id,
        "chart_performance": chart_performance,
        "chart_line_path": chart_line_path,
        "chart_area_path": chart_area_path,
        "chart_max_val": chart_max_val,
        "now_brt": brt_now(),
        "official": official,
        "orbit": orbit,
        "reels": reels,
    }


def _dashboard_fast_context(db: Session, user: User, chart_days: int) -> dict:
    if not settings.is_sqlite:
        db.execute(text("SET LOCAL lock_timeout = '500ms'"))
        db.execute(text("SET LOCAL statement_timeout = '1500ms'"))

    today = brt_now().date()
    yesterday = today - dt.timedelta(days=1)
    month_start = today.replace(day=1)
    try:
        account_ids = _visible_account_ids(db, user.id)
    except OperationalError as exc:
        log.warning("dashboard fast account_ids timeout — fallback []: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        account_ids = []

    accounts_count = len(account_ids)
    # Sem COUNT em automations (lock do worker). KPI fica 0 aqui; lista no HTML.
    active_automations = 0
    total_automations = 0
    new_automations_month = 0
    comment_replies_total = _count_comment_replies(db, user.id)

    pubs_today = _count_logs_by_accounts(db, account_ids, status="success", day=today)
    pubs_yesterday = _count_logs_by_accounts(db, account_ids, status="success", day=yesterday)
    pubs_growth = _growth_pct(pubs_today, pubs_yesterday)

    failed_today = _count_logs_by_accounts(db, account_ids, status="failed", day=today)
    skipped_today = _count_logs_by_accounts(db, account_ids, status="skipped", day=today)
    total_logs_today = pubs_today + failed_today + skipped_today
    success_rate = round(pubs_today / total_logs_today * 100, 1) if total_logs_today else 0.0

    failed_yesterday = _count_logs_by_accounts(db, account_ids, status="failed", day=yesterday)
    skipped_yesterday = _count_logs_by_accounts(db, account_ids, status="skipped", day=yesterday)
    total_yesterday = pubs_yesterday + failed_yesterday + skipped_yesterday
    rate_yesterday = round(pubs_yesterday / total_yesterday * 100, 1) if total_yesterday else 0.0
    rate_delta = round(success_rate - rate_yesterday, 1) if total_yesterday or total_logs_today else None

    new_accounts_month = _dashboard_safe_scalar(
        db,
        select(func.count(InstagramAccount.id)).where(
            InstagramAccount.user_id == user.id,
            InstagramAccount.status.in_(VISIBLE_ACCOUNT_STATUSES),
            InstagramAccount.created_at >= _utc_naive(_brt_day_bounds(month_start)[0]),
        ),
        label="new_accounts_month",
    )

    # active_automations no fast path é 0 (evita COUNT sob lock) — órbita conta com timeout curto.
    orbit = _orbit_day_payload(
        db,
        user,
        account_ids=account_ids,
        accounts_count=accounts_count,
        success_rate=success_rate,
        active_automations=None,
    )

    return {
        "chart_days": chart_days,
        "kpi_lazy": False,
        "accounts_count": accounts_count,
        "active_automations": int(orbit.get("auto") or 0),
        "comment_replies_total": comment_replies_total,
        "total_automations": int(orbit.get("auto") or 0),
        "pubs_today": pubs_today,
        "pubs_growth": pubs_growth,
        "success_rate": success_rate,
        "rate_delta": rate_delta,
        "new_accounts_month": new_accounts_month,
        "new_automations_month": new_automations_month,
        "now_brt": brt_now(),
        "orbit": orbit,
    }


def _dashboard_heavy_context(db: Session, user: User, chart_days: int) -> dict:
    today = brt_now().date()
    account_ids = _visible_account_ids(db, user.id)

    accounts = db.scalars(
        select(InstagramAccount)
        .where(
            InstagramAccount.user_id == user.id,
            InstagramAccount.status.in_(VISIBLE_ACCOUNT_STATUSES),
        )
        .order_by(InstagramAccount.username.asc())
    ).all()

    automations = db.scalars(
        select(Automation)
        .where(Automation.user_id == user.id, Automation.status == "active")
        .options(selectinload(Automation.accounts))
        .order_by(Automation.next_run_at.asc().nullslast(), desc(Automation.created_at))
        .limit(8)
    ).all()

    next_publications = db.scalars(
        select(Automation)
        .where(
            Automation.user_id == user.id,
            Automation.status == "active",
            Automation.next_run_at.is_not(None),
        )
        .options(selectinload(Automation.accounts))
        .order_by(Automation.next_run_at.asc())
        .limit(6)
    ).all()

    account_publish_counts: dict[int, int] = {}
    if account_ids:
        account_publish_counts = dict(
            db.execute(
                select(PublishLog.account_id, func.count(PublishLog.id))
                .where(
                    PublishLog.account_id.in_(account_ids),
                    PublishLog.status == "success",
                    PublishLog.created_at
                    >= _utc_naive(_brt_day_bounds(today - dt.timedelta(days=30))[0]),
                )
                .group_by(PublishLog.account_id)
            ).all()
        )

    accounts_data = [
        {"account": acc, "publish_count": account_publish_counts.get(acc.id, 0)}
        for acc in accounts
    ]
    accounts_data.sort(key=lambda x: x["publish_count"], reverse=True)
    problem_accounts = _problem_accounts(accounts)
    _maybe_enqueue_profile_pics(user.id, accounts)

    recent_activity: list[PublishLog] = []
    recent_failures: list[PublishLog] = []
    try:
        recent_activity = _recent_publish_logs(db, account_ids, limit=12, user=user)
        recent_failures = _recent_publish_logs(
            db, account_ids, limit=8, status="failed", user=user
        )
    except OperationalError as exc:
        log.warning("dashboard heavy recent logs timeout: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass

    latest_log_id = recent_activity[0].id if recent_activity else 0

    chart_performance = _chart_performance(db, user.id, chart_days, account_ids=account_ids)
    chart_performance, chart_line_path, chart_area_path, chart_max_val = attach_chart_paths(
        chart_performance
    )

    automation_account_counts = {
        a.id: len(a.accounts or []) for a in next_publications
    }

    return {
        "chart_days": chart_days,
        "accounts_data": accounts_data,
        "problem_accounts": problem_accounts,
        "automations": automations,
        "next_publications": next_publications,
        "automation_account_counts": automation_account_counts,
        "recent_activity": recent_activity,
        "recent_failures": recent_failures,
        "latest_log_id": latest_log_id,
        "chart_performance": chart_performance,
        "chart_line_path": chart_line_path,
        "chart_area_path": chart_area_path,
        "chart_max_val": chart_max_val,
        "official": user_official_insights_summary(
            db,
            user.id,
            reel_views_days=chart_days,
            include_recent_reels=False,
        ),
    }


@router.get("/")
def home(
    request: Request,
    user: User | None = Depends(maybe_effective_user),
):
    """Landing pública; logado → painel."""
    if user is not None:
        return RedirectResponse("/dashboard", status_code=303)
    return templates.TemplateResponse(
        "landing.html",
        {"request": request},
        headers={"Cache-Control": "no-store, max-age=0, must-revalidate"},
    )


@router.get("/dashboard")
def dashboard_page(
    request: Request,
    days: int | None = None,
    db: Session = Depends(get_db),
    user: User | None = Depends(maybe_effective_user),
):
    if user is None:
        return RedirectResponse("/login", status_code=303)

    chart_days = _chart_days_from_request(request, days)
    viewing = bool(getattr(request.state, "view_as_active", False))
    if viewing:
        # Ver como: o dono precisa ver os números do usuário já no primeiro HTML.
        # O shell lazy deixava o painel em “Carregando…” e, se /api/dashboard/panel
        # estourava o timeout, a tela ficava vazia.
        try:
            ctx = _dashboard_context(db, user, chart_days, statement_timeout_ms=12000)
            ctx["dash_lazy"] = False
        except OperationalError:
            log.exception("view-as dashboard timeout — shell com nova carga do painel")
            ctx = _dashboard_shell_context(chart_days)
    else:
        # HTML leve: números e listas entram depois por /api/dashboard/panel.
        ctx = _dashboard_shell_context(chart_days)
    ctx["request"] = request
    ctx["user"] = user
    show_promo = bool(request.session.pop("promo_zayonotp", None))
    if request.query_params.get("otp_promo") == "1":
        show_promo = True
    ctx["show_otp_promo"] = show_promo and not viewing
    response = templates.TemplateResponse("dashboard.html", ctx)
    _remember_chart_days(response, chart_days)
    return response


@router.get("/api/dashboard/panel")
def api_dashboard_panel(
    request: Request,
    days: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """KPIs, gráfico e listas do painel, depois do HTML inicial."""
    chart_days = _chart_days_from_request(request, days)
    viewing = bool(getattr(request.state, "view_as_active", False))
    try:
        ctx = _dashboard_context(
            db,
            user,
            chart_days,
            statement_timeout_ms=12000 if viewing else 4000,
        )
    except OperationalError:
        log.exception("dashboard panel timeout")
        return JSONResponse(
            {"error": "Não foi possível carregar o painel agora."},
            status_code=503,
            headers={"Cache-Control": "no-store, max-age=0, must-revalidate"},
        )
    ctx["request"] = request
    ctx["user"] = user
    return templates.TemplateResponse(
        "partials/dashboard_panel.html",
        ctx,
        headers={"Cache-Control": "no-store, max-age=0, must-revalidate"},
    )


@router.get("/api/dashboard/views-diag")
def api_dashboard_views_diag(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Compara a resposta crua da Meta com o que o painel soma. Sem token."""
    from app.security import decrypt_secret
    from celery_app.tasks.insights import _account_uses_unified_login
    from core.meta_instagram import fetch_ig_user_views, fetch_media_insights, probe_graph_get

    row = db.execute(
        select(PublishLog, InstagramAccount)
        .join(InstagramAccount, PublishLog.account_id == InstagramAccount.id)
        .options(selectinload(InstagramAccount.meta_app))
        .where(
            InstagramAccount.user_id == user.id,
            InstagramAccount.provider == "meta",
            PublishLog.status == "success",
            PublishLog.content_type == "reel",
            PublishLog.media_id.is_not(None),
            PublishLog.media_id != "",
        )
        .order_by(desc(PublishLog.created_at))
        .limit(1)
    ).first()
    if not row:
        return JSONResponse(
            {"ok": False, "reason": "Nenhum Reel com media_id para este usuário."},
            headers={"Cache-Control": "no-store"},
        )
    log_row, account = row
    token = decrypt_secret(account.encrypted_meta_access_token) or ""
    unified = _account_uses_unified_login(account)
    proxy = (account.proxy or "").strip() or None
    media_id = str(log_row.media_id or "")
    ig_user_id = str(account.meta_ig_user_id or "").strip()
    processed = None
    processed_error = None
    processed_account_views = None
    now_brt = brt_now()
    day_start = now_brt.replace(hour=0, minute=0, second=0, microsecond=0)
    since = int(day_start.timestamp())
    until = int(now_brt.timestamp())
    if token:
        try:
            processed = fetch_media_insights(token, media_id, proxy=proxy, unified=unified)
        except Exception as exc:
            processed_error = str(exc)[:400]
            if token:
                processed_error = processed_error.replace(token, "[token]")
        if ig_user_id:
            processed_account_views = fetch_ig_user_views(
                token,
                ig_user_id,
                since=since,
                until=until,
                proxy=proxy,
                unified=unified,
            )
    missing = {"ok": False, "error_message": "token ausente"}
    raw_views = probe_graph_get(
        token,
        f"{media_id}/insights",
        {"metric": "views"},
        proxy=proxy,
        unified=unified,
    ) if token else missing
    raw_views_period = probe_graph_get(
        token,
        f"{media_id}/insights",
        {"metric": "views", "period": "lifetime"},
        proxy=proxy,
        unified=unified,
    ) if token else missing
    raw_views_reach = probe_graph_get(
        token,
        f"{media_id}/insights",
        {"metric": "views,reach"},
        proxy=proxy,
        unified=unified,
    ) if token else missing
    raw_engagement = probe_graph_get(
        token,
        f"{media_id}/insights",
        {"metric": "likes,comments,shares,saved,total_interactions"},
        proxy=proxy,
        unified=unified,
    ) if token else missing
    raw_likes = probe_graph_get(
        token,
        media_id,
        {"fields": "id,like_count,comments_count,media_type,media_product_type"},
        proxy=proxy,
        unified=unified,
    ) if token else missing
    permissions = probe_graph_get(
        token,
        "me/permissions",
        {},
        proxy=proxy,
        unified=unified,
    ) if token else missing
    account_views = None
    account_views_day = None
    if token and ig_user_id:
        account_views = probe_graph_get(
            token,
            f"{ig_user_id}/insights",
            {
                "metric": "views",
                "period": "day",
                "metric_type": "total_value",
                "since": since,
                "until": until,
            },
            proxy=proxy,
            unified=unified,
        )
        account_views_day = probe_graph_get(
            token,
            f"{ig_user_id}/insights",
            {"metric": "views", "period": "day", "metric_type": "total_value"},
            proxy=proxy,
            unified=unified,
        )
    token_kind = "ausente"
    if token.startswith("IG"):
        token_kind = "instagram"
    elif token.startswith("EAA") or token.startswith("EAAG"):
        token_kind = "facebook"
    elif token:
        token_kind = "outro"
    media_fields = raw_likes.get("fields") if isinstance(raw_likes, dict) else {}
    returned_id = str((media_fields or {}).get("id") or "")
    return JSONResponse(
        {
            "ok": True,
            "user_id": user.id,
            "account_id": account.id,
            "account_status": account.status,
            "unified": unified,
            "graph_version": settings.meta_instagram_graph_version,
            "mock": bool(settings.meta_http_mock),
            "token_kind": token_kind,
            "has_token": bool(token),
            "has_ig_user_id": bool(ig_user_id),
            "media_id_len": len(media_id),
            "media_id_digits": media_id.isdigit(),
            "media_id_matches_graph": bool(returned_id) and returned_id == media_id,
            "stored_play_count": log_row.play_count,
            "stored_like_count": log_row.like_count,
            "insights_fetched": bool(log_row.insights_fetched_at),
            "raw_media_views": raw_views,
            "raw_media_views_lifetime": raw_views_period,
            "raw_media_views_reach": raw_views_reach,
            "raw_media_engagement": raw_engagement,
            "raw_media_fields": raw_likes,
            "permissions": permissions,
            "raw_account_views": account_views,
            "raw_account_views_24h": account_views_day,
            "processed": processed,
            "processed_account_views": processed_account_views,
            "processed_error": processed_error,
        },
        headers={"Cache-Control": "no-store, max-age=0, must-revalidate"},
    )


@router.get("/analytics")
def analytics_page():
    """Aba Analytics removida da navegação."""
    return RedirectResponse("/dashboard", status_code=303)
