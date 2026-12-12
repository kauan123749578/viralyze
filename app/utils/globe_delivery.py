"""Agrega publicações por país (geo do proxy da conta) para o globo do dashboard."""
from __future__ import annotations

import datetime as dt
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models.models import InstagramAccount, PublishLog

# Centróide aproximado (capitais) + código do SVG em dash-globe.js
_COUNTRY: dict[str, dict] = {
    "BR": {"lat": -15.78, "lon": -47.93, "label": "Brasil", "flag": "br"},
    "US": {"lat": 38.9, "lon": -77.04, "label": "EUA", "flag": "us"},
    "PT": {"lat": 38.72, "lon": -9.14, "label": "Portugal", "flag": "pt"},
    "GB": {"lat": 51.51, "lon": -0.13, "label": "Reino Unido", "flag": "gb"},
    "MX": {"lat": 19.43, "lon": -99.13, "label": "México", "flag": "mx"},
    "AR": {"lat": -34.6, "lon": -58.38, "label": "Argentina", "flag": "ar"},
    "CO": {"lat": 4.71, "lon": -74.07, "label": "Colômbia", "flag": "co"},
    "CL": {"lat": -33.45, "lon": -70.67, "label": "Chile", "flag": "cl"},
    "ES": {"lat": 40.42, "lon": -3.7, "label": "Espanha", "flag": "es"},
    "FR": {"lat": 48.86, "lon": 2.35, "label": "França", "flag": "fr"},
    "DE": {"lat": 52.52, "lon": 13.41, "label": "Alemanha", "flag": "de"},
    "IT": {"lat": 41.9, "lon": 12.5, "label": "Itália", "flag": "it"},
    "CA": {"lat": 45.42, "lon": -75.7, "label": "Canadá", "flag": "ca"},
    "IN": {"lat": 28.61, "lon": 77.21, "label": "Índia", "flag": "in"},
    "ID": {"lat": -6.21, "lon": 106.85, "label": "Indonésia", "flag": "id"},
    "NL": {"lat": 52.37, "lon": 4.9, "label": "Holanda", "flag": "nl"},
    "AE": {"lat": 24.45, "lon": 54.65, "label": "Emirados", "flag": "ae"},
    "NG": {"lat": 9.08, "lon": 7.49, "label": "Nigéria", "flag": "ng"},
    "ZA": {"lat": -25.75, "lon": 28.19, "label": "África do Sul", "flag": "za"},
    "JP": {"lat": 35.68, "lon": 139.69, "label": "Japão", "flag": "jp"},
}

_CODE_RE = re.compile(r"^[A-Za-z]{2}")


def country_code_from_proxy_geo(proxy_geo: str | None) -> str:
    if not proxy_geo or not str(proxy_geo).strip():
        return "BR"
    head = str(proxy_geo).strip().split(" - ")[0].strip().upper()
    if len(head) >= 2 and head[:2].isalpha():
        return head[:2]
    m = _CODE_RE.match(str(proxy_geo).strip())
    if m:
        return m.group(0).upper()
    return "BR"


def globe_delivery_for_accounts(
    db: Session,
    account_ids: list[int],
    *,
    period_start_utc_naive: dt.datetime,
    period_end_utc_naive: dt.datetime,
    period_days: int,
) -> dict:
    """Publicações bem-sucedidas agrupadas por país (proxy da conta)."""
    empty: dict = {
        "period_days": period_days,
        "total_pubs": 0,
        "total_views": 0,
        "regions": [],
    }
    if not account_ids:
        return apply_globe_demo_if_empty(empty)

    rows = db.execute(
        select(
            InstagramAccount.proxy_geo,
            func.count(PublishLog.id),
            func.coalesce(func.sum(PublishLog.play_count), 0),
        )
        .join(InstagramAccount, PublishLog.account_id == InstagramAccount.id)
        .where(
            PublishLog.account_id.in_(account_ids),
            PublishLog.status == "success",
            PublishLog.created_at >= period_start_utc_naive,
            PublishLog.created_at < period_end_utc_naive,
        )
        .group_by(InstagramAccount.proxy_geo)
    ).all()

    agg: dict[str, dict[str, int]] = {}
    for proxy_geo, pubs, views in rows:
        cc = country_code_from_proxy_geo(proxy_geo)
        slot = agg.setdefault(cc, {"pubs": 0, "views": 0})
        slot["pubs"] += int(pubs or 0)
        slot["views"] += int(views or 0)

    regions: list[dict] = []
    total_pubs = 0
    total_views = 0
    for cc, data in agg.items():
        pubs = data["pubs"]
        views = data["views"]
        total_pubs += pubs
        total_views += views
        meta = _COUNTRY.get(cc)
        if meta:
            regions.append(
                {
                    "code": cc,
                    "label": meta["label"],
                    "lat": meta["lat"],
                    "lon": meta["lon"],
                    "flag": meta["flag"],
                    "pubs": pubs,
                    "views": views,
                }
            )
        else:
            regions.append(
                {
                    "code": cc,
                    "label": cc,
                    "lat": 20.0,
                    "lon": (hash(cc) % 360) - 180,
                    "flag": "",
                    "pubs": pubs,
                    "views": views,
                }
            )

    regions.sort(key=lambda r: (-r["pubs"], -r["views"], r["label"]))
    return apply_globe_demo_if_empty(
        {
            "period_days": period_days,
            "total_pubs": total_pubs,
            "total_views": total_views,
            "regions": regions[:12],
        }
    )


def apply_globe_demo_if_empty(payload: dict) -> dict:
    """Preview no globo quando ainda não há posts (some com dados reais)."""
    if int(payload.get("total_pubs") or 0) > 0:
        out = dict(payload)
        out["demo"] = False
        return out
    days = int(payload.get("period_days") or 7)
    return {
        "period_days": days,
        "total_pubs": 24,
        "total_views": 11_800,
        "demo": True,
        "regions": [
            {
                "code": "BR",
                "label": "Brasil",
                "lat": _COUNTRY["BR"]["lat"],
                "lon": _COUNTRY["BR"]["lon"],
                "flag": "br",
                "pubs": 16,
                "views": 7200,
            },
            {
                "code": "US",
                "label": "EUA",
                "lat": _COUNTRY["US"]["lat"],
                "lon": _COUNTRY["US"]["lon"],
                "flag": "us",
                "pubs": 5,
                "views": 2800,
            },
            {
                "code": "PT",
                "label": "Portugal",
                "lat": _COUNTRY["PT"]["lat"],
                "lon": _COUNTRY["PT"]["lon"],
                "flag": "pt",
                "pubs": 3,
                "views": 1800,
            },
        ],
    }