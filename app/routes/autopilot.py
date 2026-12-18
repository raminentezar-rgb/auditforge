"""Autopilot Engine API routes (configuration, 1-click toggle, live status, manual cycle & IMAP reply check)."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.auth import get_or_create_workspace_settings
from app.database import get_db
from app.models import AutopilotEvent, EmailSettings
from app.schemas import AutopilotConfigUpdate, AutopilotRunRequest, AutopilotToggleRequest
from app.services.autopilot import (
    DEFAULT_TARGET_CITIES,
    DEFAULT_TARGET_NICHES,
    build_autopilot_status_snapshot,
    check_gmail_replies,
    get_or_create_autopilot_config,
    log_autopilot_event,
    run_autopilot_cycle,
)
from app.services.mailer import get_sender_pool_summary, resolve_email_config

router = APIRouter(prefix="/api/autopilot", tags=["autopilot"])


@router.get("/status")
def get_autopilot_status(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return full Autopilot dashboard state, live global market windows, and recent events."""
    return build_autopilot_status_snapshot(db)


@router.put("/config")
def update_autopilot_config(
    payload: AutopilotConfigUpdate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Save Autopilot industries, global cities, timezone windows, and daily safety guardrails."""
    cfg = get_or_create_autopilot_config(db)
    data = payload.model_dump(exclude_unset=True)

    if "target_niches" in data:
        cleaned_n = [str(x).strip() for x in (data.pop("target_niches") or []) if str(x).strip()]
        cfg.target_niches_json = json.dumps(cleaned_n or DEFAULT_TARGET_NICHES)
    if "target_cities" in data:
        cleaned_c = [str(x).strip() for x in (data.pop("target_cities") or []) if str(x).strip()]
        cfg.target_cities_json = json.dumps(cleaned_c or DEFAULT_TARGET_CITIES)

    for key, val in data.items():
        if hasattr(cfg, key):
            setattr(cfg, key, val)

    if cfg.business_end_hour <= cfg.business_start_hour:
        cfg.business_end_hour = min(23, cfg.business_start_hour + 1)

    db.commit()
    db.refresh(cfg)
    return build_autopilot_status_snapshot(db)


@router.post("/toggle")
def toggle_autopilot(
    payload: AutopilotToggleRequest, db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Activate or pause the 24/7 autonomous prospecting & outreach engine."""
    cfg = get_or_create_autopilot_config(db)
    ws = get_or_create_workspace_settings(db)
    email_cfg = resolve_email_config(db.get(EmailSettings, 1), ws)
    pool = get_sender_pool_summary(db, ws)

    if payload.enabled and cfg.mode == "full_auto" and not (pool["configured"] or email_cfg.configured):
        raise HTTPException(
            status_code=400,
            detail=(
                "Connect your Gmail App Password, SMTP, or Resend API in White-Label & Plans first "
                "(or switch Autopilot Mode to 'Smart Queue Only')."
            ),
        )

    cfg.enabled = bool(payload.enabled)
    cfg.last_status_message = (
        "Active — monitoring global business-hour markets and dispatching automatically."
        if cfg.enabled
        else "Paused by user — no automatic emails will be sent while paused."
    )
    db.commit()
    log_autopilot_event(
        db,
        "info",
        "Autopilot ACTIVATED" if cfg.enabled else "Autopilot PAUSED",
        cfg.last_status_message,
    )
    return build_autopilot_status_snapshot(db)


@router.post("/run-now")
async def run_autopilot_now(
    payload: AutopilotRunRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Run one immediate intelligent Autopilot cycle (supports optional dry_run preview)."""
    req = payload or AutopilotRunRequest()
    result = await run_autopilot_cycle(
        db,
        force_now=True,
        dry_run=req.dry_run,
        ignore_business_hours=req.ignore_business_hours,
    )
    return {
        "cycle": result,
        "status": build_autopilot_status_snapshot(db),
    }


@router.post("/check-replies")
async def check_replies_now(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Scan Gmail/IMAP inbox immediately for prospect replies and stop follow-ups automatically."""
    cfg = get_or_create_autopilot_config(db)
    ws = get_or_create_workspace_settings(db)
    email_cfg = resolve_email_config(db.get(EmailSettings, 1), ws)
    res = await check_gmail_replies(db, cfg, email_cfg)
    return {
        "reply_check": res,
        "status": build_autopilot_status_snapshot(db),
    }


@router.delete("/events")
def clear_autopilot_events(db: Session = Depends(get_db)) -> dict[str, bool]:
    """Clear the Autopilot activity feed history."""
    db.execute(delete(AutopilotEvent))
    db.commit()
    return {"cleared": True}
