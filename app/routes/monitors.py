"""Recurring Website Watchlist & Retainer Monitor API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.auth import get_or_create_workspace_settings
from app.config import PLANS
from app.database import get_db
from app.models import MonitoredSite
from app.schemas import MonitorCreate, MonitorOut
from app.services.auditor import normalize_url
from app.services.monitor import check_monitored_site

router = APIRouter(prefix="/api/monitors", tags=["monitors"])


def _to_out(row: MonitoredSite) -> MonitorOut:
    return MonitorOut(
        id=row.id,
        label=row.label,
        url=row.url,
        client_type=row.client_type,
        monthly_retainer_usd=row.monthly_retainer_usd,
        last_score=row.last_score,
        previous_score=row.previous_score,
        score_delta=row.score_delta,
        last_http_status=row.last_http_status,
        last_audit_id=row.last_audit_id,
        alert_message=row.alert_message,
        last_checked_at=row.last_checked_at,
        created_at=row.created_at,
    )


@router.get("", response_model=list[MonitorOut])
def list_monitors(db: Session = Depends(get_db)) -> list[MonitorOut]:
    """List all monitored client and competitor websites."""
    rows = db.scalars(select(MonitoredSite).order_by(desc(MonitoredSite.created_at))).all()
    return [_to_out(r) for r in rows]


@router.post("", response_model=MonitorOut)
async def add_monitor(
    payload: MonitorCreate,
    demo_mode: bool = False,
    db: Session = Depends(get_db),
) -> MonitorOut:
    """Add a website to the recurring Watchlist and run its baseline audit."""
    ws = get_or_create_workspace_settings(db)
    plan = PLANS.get(ws.plan_id, PLANS["free"])
    existing_count = len(db.scalars(select(MonitoredSite)).all())
    if existing_count >= plan.monitored_sites_limit:
        raise HTTPException(
            status_code=402,
            detail=f"Your {plan.name} plan allows up to {plan.monitored_sites_limit} monitored websites.",
        )

    try:
        normalized = normalize_url(payload.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    duplicate = db.scalar(select(MonitoredSite).where(MonitoredSite.url == normalized))
    if duplicate:
        raise HTTPException(status_code=409, detail="This URL is already in your Watchlist.")

    site = MonitoredSite(
        label=payload.label,
        url=normalized,
        client_type=payload.client_type,
        monthly_retainer_usd=payload.monthly_retainer_usd,
    )
    db.add(site)
    db.commit()
    db.refresh(site)

    site, _ = await check_monitored_site(db, site, demo_mode=demo_mode)
    return _to_out(site)


@router.post("/{monitor_id}/check", response_model=MonitorOut)
async def run_monitor_check(
    monitor_id: str,
    demo_mode: bool = False,
    db: Session = Depends(get_db),
) -> MonitorOut:
    """Trigger an immediate health re-check for a monitored website."""
    site = db.get(MonitoredSite, monitor_id)
    if site is None:
        raise HTTPException(status_code=404, detail="Monitored site not found.")
    site, _ = await check_monitored_site(db, site, demo_mode=demo_mode)
    return _to_out(site)


@router.delete("/{monitor_id}")
def delete_monitor(monitor_id: str, db: Session = Depends(get_db)) -> dict[str, bool]:
    """Remove a website from the Watchlist."""
    site = db.get(MonitoredSite, monitor_id)
    if site is None:
        raise HTTPException(status_code=404, detail="Monitored site not found.")
    db.delete(site)
    db.commit()
    return {"deleted": True}
