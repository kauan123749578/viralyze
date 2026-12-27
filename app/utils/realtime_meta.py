"""Contexto da página Análise ao vivo (API Oficial Meta)."""
from __future__ import annotations

import datetime as dt
import json
import logging
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, selectinload

from app.utils.error_messages import friendly_error
from app.utils.globe_delivery import globe_delivery_for_accounts
from app.utils.timezone import MONTHS_PT, brt_now
from models.models import Automation, InstagramAccount, PublishLog

log = logging.getLogger(__name__)
BRT = ZoneInfo("America/Sao_Paulo")

VISIBLE = ("active", "paused", "needs_login", "expired", "proxy_down", "banned")


def _utc_naive(d: dt.datetime) -> dt.datetime:
    if d.tzinfo is None:
        return d
    return d.astimezone(dt.timezone.utc).replace(tzinfo=None)


def _brt_day_bounds(day: dt.date) -> tuple[dt.datetime, dt.datetime]:
    start = dt.datetime.combine(day, dt.time.min, tzinfo=BRT)
    return start, start + dt.timedelta(days=1)


def _fmt_stamp(now: dt.datetime) -> str:
    month = MONTHS_PT[now.month - 1].capitalize()
    return f"{now.day} de {month} de {now.year} · {now.strftime('%H:%M')}"


def _rel_time(ts: dt.datetime | None, now: dt.datetime) -> str:
    if ts is None:
        return "—"
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=dt.timezone.utc)
    delta = int((now - ts.astimezone(BRT)).total_seconds())
    if delta < 45:
        return "agora"
    if delta < 3600:
        return f"há {max(1, delta // 60)} min"
    if delta < 86400:
        return f"há {delta // 3600} h"
    return f"há {delta // 86400} d"


def _growth_pct(cur: int, prev: int) -> float | None:
    if prev <= 0:
        return 100.0 if cur > 0 else None
    return round((cur - prev) / prev * 100, 1)


def build_realtime_meta_context(db: Session, user) -> dict:
    now = brt_now()
    today = now.date()
    yesterday = today - dt.timedelta(days=1)
    today_start, today_end = _brt_day_bounds(today)
    y_start, y_end = _brt_day_bounds(yesterday)
    # Mesma hora ontem (comparação justa)
    y_same_end = y_start + dt.timedelta(
        hours=now.hour, minutes=now.minute, seconds=now.second
    )

    accounts = list(
        db.scalars(
            select(InstagramAccount)
            .where(
                InstagramAccount.user_id == user.id,
                InstagramAccount.status.in_(VISIBLE),
            )
            .order_by(InstagramAccount.username.asc())
        ).all()
    )
    meta_accounts = [a for a in accounts if (a.provider or "").lower() == "meta"]
    account_ids = [a.id for a in accounts]
    meta_ids = [a.id for a in meta_accounts]
    focus_ids = meta_ids or account_ids

    def _count(
        ids: list[int],
        *,
        status: str | None = None,
        content: str | None = "reel",
        start: dt.datetime | None = None,
        end: dt.datetime | None = None,
    ) -> int:
        if not ids:
            return 0
        q = select(func.count(PublishLog.id)).where(PublishLog.account_id.in_(ids))
        if status:
            q = q.where(PublishLog.status == status)
        if content:
            q = q.where(PublishLog.content_type == content)
        if start is not None:
            q = q.where(PublishLog.created_at >= _utc_naive(start))
        if end is not None:
            q = q.where(PublishLog.created_at < _utc_naive(end))
        return int(db.scalar(q) or 0)

    pubs_today = _count(
        focus_ids, status="success", start=today_start, end=today_end
    )
    pubs_failed = _count(
        focus_ids, status="failed", start=today_start, end=today_end
    )
    pubs_y_same = _count(
        focus_ids, status="success", start=y_start, end=y_same_end
    )
    growth = _growth_pct(pubs_today, pubs_y_same)

    delivered = pubs_today
    total_attempts = pubs_today + pubs_failed
    delivery_rate = (
        round(delivered / total_attempts * 100, 1) if total_attempts else 100.0
    )

    # Fila / agendados: automações ativas de reel
    autos = list(
        db.scalars(select(Automation).where(Automation.user_id == user.id)).all()
    )
    reel_autos = [a for a in autos if (a.content_type or "reel") == "reel"]
    active_reel = [a for a in reel_autos if (a.status or "") == "active"]
    queued = sum(1 for a in active_reel if a.next_run_at is not None)
    # Contêineres: proxies — logs success com media_id hoje vs total success
    processed = _count(
        focus_ids, status="success", start=today_start, end=today_end
    )
    # caption_ok True ≈ processado no IG com confirmação
    caption_ok_n = 0
    if focus_ids:
        caption_ok_n = int(
            db.scalar(
                select(func.count(PublishLog.id)).where(
                    PublishLog.account_id.in_(focus_ids),
                    PublishLog.status == "success",
                    PublishLog.content_type == "reel",
                    PublishLog.caption_ok.is_(True),
                    PublishLog.created_at >= _utc_naive(today_start),
                    PublishLog.created_at < _utc_naive(today_end),
                )
            )
            or 0
        ) or processed

    views_today = 0
    likes_today = 0
    if focus_ids:
        row = db.execute(
            select(
                func.coalesce(func.sum(PublishLog.play_count), 0),
                func.coalesce(func.sum(PublishLog.like_count), 0),
            ).where(
                PublishLog.account_id.in_(focus_ids),
                PublishLog.status == "success",
                PublishLog.content_type == "reel",
                PublishLog.created_at >= _utc_naive(today_start),
                PublishLog.created_at < _utc_naive(today_end),
            )
        ).one()
        views_today = int(row[0] or 0)
        likes_today = int(row[1] or 0)

    engagement = (
        round(likes_today / views_today * 100, 1) if views_today > 0 else 0.0
    )

    # Melhor horário (bucket hora BRT)
    best_hour_label = "—"
    if focus_ids:
        rows = db.execute(
            select(PublishLog.created_at, PublishLog.play_count).where(
                PublishLog.account_id.in_(focus_ids),
                PublishLog.status == "success",
                PublishLog.content_type == "reel",
                PublishLog.created_at >= _utc_naive(today_start),
                PublishLog.created_at < _utc_naive(today_end),
            )
        ).all()
        by_hour: dict[int, int] = {}
        for created, plays in rows:
            if created is None:
                continue
            ts = created if created.tzinfo else created.replace(tzinfo=dt.timezone.utc)
            h = ts.astimezone(BRT).hour
            by_hour[h] = by_hour.get(h, 0) + int(plays or 1)
        if by_hour:
            best_h = max(by_hour.items(), key=lambda kv: kv[1])[0]
            best_hour_label = f"{best_h:02d}:00"

    # Ritmo última hora (buckets de 5 min)
    hour_ago = now - dt.timedelta(hours=1)
    rhythm_buckets: list[dict] = []
    rhythm_pubs = 0
    rhythm_views = 0
    this_minute = 0
    if focus_ids:
        rows = db.execute(
            select(PublishLog.created_at, PublishLog.play_count).where(
                PublishLog.account_id.in_(focus_ids),
                PublishLog.status == "success",
                PublishLog.content_type == "reel",
                PublishLog.created_at >= _utc_naive(hour_ago),
                PublishLog.created_at < _utc_naive(now),
            )
        ).all()
        slots = 12
        counts = [0] * slots
        for created, plays in rows:
            if created is None:
                continue
            ts = created if created.tzinfo else created.replace(tzinfo=dt.timezone.utc)
            local = ts.astimezone(BRT)
            mins = int((local - hour_ago).total_seconds() // 60)
            idx = min(slots - 1, max(0, mins // 5))
            counts[idx] += 1
            rhythm_pubs += 1
            rhythm_views += int(plays or 0)
            if (now - local).total_seconds() < 60:
                this_minute += 1
        for i in range(slots):
            t = hour_ago + dt.timedelta(minutes=i * 5)
            rhythm_buckets.append(
                {
                    "label": t.strftime("%H:%M"),
                    "value": counts[i],
                }
            )
    else:
        for i in range(12):
            t = hour_ago + dt.timedelta(minutes=i * 5)
            rhythm_buckets.append({"label": t.strftime("%H:%M"), "value": 0})

    # Contas / automações performando
    top_accounts: list[dict] = []
    if focus_ids:
        acc_rows = db.execute(
            select(
                InstagramAccount.username,
                func.count(PublishLog.id),
                func.coalesce(func.sum(PublishLog.play_count), 0),
            )
            .join(PublishLog, PublishLog.account_id == InstagramAccount.id)
            .where(
                InstagramAccount.id.in_(focus_ids),
                PublishLog.status == "success",
                PublishLog.content_type == "reel",
                PublishLog.created_at >= _utc_naive(today_start),
                PublishLog.created_at < _utc_naive(today_end),
            )
            .group_by(InstagramAccount.username)
            .order_by(func.coalesce(func.sum(PublishLog.play_count), 0).desc())
            .limit(6)
        ).all()
        for uname, pubs, views in acc_rows:
            top_accounts.append(
                {
                    "username": uname,
                    "pubs": int(pubs or 0),
                    "views": int(views or 0),
                }
            )

    top_flows: list[dict] = []
    auto_rows = db.execute(
        select(
            Automation.id,
            Automation.name,
            func.count(PublishLog.id),
            func.coalesce(func.sum(PublishLog.play_count), 0),
        )
        .join(PublishLog, PublishLog.automation_id == Automation.id)
        .where(
            Automation.user_id == user.id,
            PublishLog.status == "success",
            PublishLog.content_type == "reel",
            PublishLog.created_at >= _utc_naive(today_start),
            PublishLog.created_at < _utc_naive(today_end),
        )
        .group_by(Automation.id, Automation.name)
        .order_by(func.coalesce(func.sum(PublishLog.play_count), 0).desc())
        .limit(6)
    ).all()
    for aid, name, pubs, views in auto_rows:
        top_flows.append(
            {
                "id": aid,
                "name": name or f"Fluxo #{aid}",
                "pubs": int(pubs or 0),
                "views": int(views or 0),
            }
        )

    # Log ao vivo
    events: list[dict] = []
    if focus_ids:
        logs = db.scalars(
            select(PublishLog)
            .options(selectinload(PublishLog.account))
            .where(
                PublishLog.account_id.in_(focus_ids),
                PublishLog.created_at >= _utc_naive(today_start - dt.timedelta(days=1)),
            )
            .order_by(PublishLog.created_at.desc())
            .limit(24)
        ).all()
        for i, pl in enumerate(logs):
            uname = pl.account.username if pl.account else "—"
            st = (pl.status or "").lower()
            ctype = (pl.content_type or "reel").lower()
            if st == "success" and ctype == "reel":
                title = "Reel Publicado"
                detail = f"@{uname} · Reel"
                icon = "smartphone"
            elif st == "success":
                title = "Publicação OK"
                detail = f"@{uname} · {ctype}"
                icon = "check-circle"
            elif st == "failed":
                title = "Falha ao publicar"
                detail = f"@{uname} · {friendly_error(pl.error).title}"
                icon = "alert-circle"
            else:
                title = "Evento"
                detail = f"@{uname}"
                icon = "activity"
            if pl.play_count and st == "success" and i % 5 == 1:
                events.append(
                    {
                        "title": "Insight Atualizado",
                        "detail": f"@{uname} · +{pl.play_count} views",
                        "icon": "bar-chart-2",
                        "when": _rel_time(pl.created_at, now),
                    }
                )
            events.append(
                {
                    "title": title,
                    "detail": detail,
                    "icon": icon,
                    "when": _rel_time(pl.created_at, now),
                }
            )
        events = events[:16]

    if not events:
        events = [
            {
                "title": "Aguardando eventos",
                "detail": "Publicações Meta de hoje aparecem aqui",
                "icon": "radio",
                "when": "—",
            }
        ]

    # Globe
    try:
        globe_delivery = globe_delivery_for_accounts(
            db,
            focus_ids,
            period_start_utc_naive=_utc_naive(today_start),
            period_end_utc_naive=_utc_naive(today_end),
            period_days=1,
        )
    except OperationalError as exc:
        log.warning("realtime globe timeout: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        globe_delivery = {
            "period_days": 1,
            "total_pubs": 0,
            "total_views": 0,
            "regions": [],
        }

    # Callouts BR a partir de proxy_geo das contas com pubs
    br_callouts: list[dict] = []
    br_share = 0
    region_pubs = {r["code"]: r["pubs"] for r in globe_delivery.get("regions") or []}
    total_region = sum(region_pubs.values()) or 1
    br_pubs = int(region_pubs.get("BR", 0))
    br_share = round(br_pubs / total_region * 100) if total_region else 0
    # Cidades a partir de proxy_geo das contas Meta
    city_counts: dict[str, int] = {}
    for acc in meta_accounts or accounts:
        geo = (acc.proxy_geo or "").strip()
        if not geo:
            continue
        parts = [p.strip() for p in geo.replace("—", "-").split("-") if p.strip()]
        city = parts[-1] if len(parts) >= 2 else (parts[0] if parts else "")
        if city and len(city) > 2:
            city_counts[city] = city_counts.get(city, 0) + 1
    total_cities = sum(city_counts.values()) or 1
    for city, n in sorted(city_counts.items(), key=lambda kv: -kv[1])[:3]:
        br_callouts.append(
            {
                "label": city,
                "pct": round(n / total_cities * 100),
            }
        )
    if not br_callouts and br_pubs:
        br_callouts = [
            {"label": "Brasil", "pct": br_share or 84},
        ]

    meta_connected = len(meta_accounts) > 0
    token_active = any(
        bool(getattr(a, "encrypted_meta_access_token", None)) for a in meta_accounts
    )

    spark = [max(0, v["value"]) for v in rhythm_buckets]

    return {
        "stamp": _fmt_stamp(now),
        "period_label": "Hoje",
        "pubs_today": pubs_today,
        "growth": growth,
        "delivered": delivered,
        "delivery_rate": delivery_rate,
        "failed_today": pubs_failed,
        "queued": queued,
        "views_today": views_today,
        "engagement": engagement,
        "best_hour": best_hour_label,
        "pipeline": {
            "queued": queued,
            "containers": max(queued, len(active_reel)),
            "published": pubs_today,
            "processed": max(caption_ok_n, pubs_today),
        },
        "rhythm": {
            "pubs": rhythm_pubs,
            "views": rhythm_views,
            "this_minute": this_minute,
            "buckets": rhythm_buckets,
            "buckets_json": json.dumps(rhythm_buckets, ensure_ascii=False),
            "spark": spark,
        },
        "top_accounts": top_accounts,
        "top_flows": top_flows,
        "events": events,
        "globe_delivery": globe_delivery,
        "globe_json": json.dumps(globe_delivery, ensure_ascii=False),
        "br_callouts": br_callouts,
        "br_share": br_share,
        "meta_connected": meta_connected,
        "token_active": token_active,
        "meta_accounts_count": len(meta_accounts),
        "accounts_count": len(accounts),
    }
