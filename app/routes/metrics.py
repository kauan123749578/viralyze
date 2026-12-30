"""Página Métricas — performance dos reels publicados pelo ZayonFlow."""
from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from app.deps import get_current_user
from app.templating import templates
from app.utils.metrics_data import build_metrics
from core.database import get_db
from models.models import User

router = APIRouter(tags=["metricas"])
_NO_STORE = {"Cache-Control": "private, no-store"}


def _account(raw: str | None) -> int | None:
    try:
        return int(raw) if raw not in (None, "", "all") else None
    except (TypeError, ValueError):
        return None


@router.get("/metricas")
def metrics_page(
    request: Request,
    periodo: str = Query("30d"),
    conta: str | None = Query(None),
    inicio: str | None = Query(None),
    fim: str | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    data = build_metrics(db, user.id, period=periodo, account_id=_account(conta), start=inicio, end=fim)
    return templates.TemplateResponse(
        "metrics.html",
        {"request": request, "user": user, "metrics": data},
        headers=_NO_STORE,
    )


@router.get("/metricas/dados")
def metrics_data(
    periodo: str = Query("30d"),
    conta: str | None = Query(None),
    inicio: str | None = Query(None),
    fim: str | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    data = build_metrics(db, user.id, period=periodo, account_id=_account(conta), start=inicio, end=fim)
    return JSONResponse(data, headers=_NO_STORE)


@router.get("/metricas/exportar")
def metrics_export(
    periodo: str = Query("30d"),
    conta: str | None = Query(None),
    inicio: str | None = Query(None),
    fim: str | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    data = build_metrics(db, user.id, period=periodo, account_id=_account(conta), start=inicio, end=fim)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Período", f"{data['start']} a {data['end']}"])
    w.writerow([])
    w.writerow(["Data", "Reels", "Views", "Curtidas"])
    s = data["series"]
    for label, r, v, lk in zip(s["labels"], s["reels"], s["views"], s["likes"]):
        w.writerow([label, r, v, lk])
    w.writerow([])
    w.writerow(["Conta", "Posts", "Views", "Curtidas", "Engajamento (%)"])
    for row in data["matrix"]:
        eng = "" if row["engagement"] is None else str(row["engagement"]).replace(".", ",")
        w.writerow([f"@{row['username']}", row["posts"], row["views"], row["likes"], eng])
    w.writerow([])
    w.writerow(["Top reels", "Conta", "Postado", "Views", "Curtidas", "Link"])
    for reel in data["top"]:
        w.writerow([reel["title"], f"@{reel['account']}", reel["posted"], reel["views"], reel["likes"], reel["url"]])
    name = f"zayonflow-metricas-{data['start']}-a-{data['end']}.csv"
    return Response(
        "\ufeff" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"', **_NO_STORE},
    )
