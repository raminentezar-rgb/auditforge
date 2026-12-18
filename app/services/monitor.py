"""Recurring website watchlist check & score regression service."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models import AuditReport, MonitoredSite
from app.services.auditor import run_website_audit


async def check_monitored_site(
    db: Session,
    site: MonitoredSite,
    *,
    demo_mode: bool = False,
) -> tuple[MonitoredSite, AuditReport]:
    """Run a fresh audit for a monitored website and compute score delta & alerts."""
    result = await run_website_audit(site.url, demo_mode=demo_mode)

    audit = AuditReport(
        url=result["url"],
        domain=result["domain"],
        mode=result["mode"],
        http_status=result["http_status"],
        ttfb_ms=result["ttfb_ms"],
        total_time_ms=result["total_time_ms"],
        page_size_kb=result["page_size_kb"],
        overall_score=result["overall_score"],
        seo_score=result["seo_score"],
        performance_score=result["performance_score"],
        security_score=result["security_score"],
        ux_score=result["ux_score"],
        opportunity_score=result["opportunity_score"],
        page_title=result["page_title"],
        critical_count=result["critical_count"],
        warning_count=result["warning_count"],
        passed_count=result["passed_count"],
        report_json=json.dumps(result),
    )
    db.add(audit)
    db.flush()

    prev = site.last_score if site.last_checked_at is not None else result["overall_score"]
    delta = result["overall_score"] - prev

    if result["http_status"] >= 400:
        alert = f"HTTP error {result['http_status']} detected — check uptime immediately."
    elif delta <= -5:
        alert = f"Regression alert: score dropped by {abs(delta)} pts ({prev} → {result['overall_score']})."
    elif result["critical_count"] > 0:
        alert = f"{result['critical_count']} critical issue(s) active — opportunity for retainer fix."
    else:
        alert = "Healthy — no regressions detected."

    site.previous_score = prev
    site.last_score = result["overall_score"]
    site.score_delta = delta
    site.last_http_status = result["http_status"]
    site.last_audit_id = audit.id
    site.alert_message = alert
    site.last_checked_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(site)
    db.refresh(audit)
    return site, audit
