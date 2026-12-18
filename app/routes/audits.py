"""Website Audit & Batch Prospect Scanner API routes."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, select, update
from sqlalchemy.orm import Session

from app.auth import get_or_create_workspace_settings
from app.config import PLANS
from app.database import get_db
from app.models import AuditReport, Lead
from app.schemas import AuditDetail, AuditRequest, AuditSummary, BatchAuditRequest
from app.services.auditor import run_website_audit
from app.services.fix_pack import generate_fix_pack, render_fix_pack_markdown
from app.services.outreach import generate_outreach_pitch, infer_company_name
from app.services.reporter import generate_audit_pdf

router = APIRouter(prefix="/api/audits", tags=["audits"])


def _to_summary(row: AuditReport) -> AuditSummary:
    return AuditSummary(
        id=row.id,
        url=row.url,
        domain=row.domain,
        mode=row.mode,
        http_status=row.http_status,
        ttfb_ms=row.ttfb_ms,
        total_time_ms=row.total_time_ms,
        page_size_kb=row.page_size_kb,
        overall_score=row.overall_score,
        seo_score=row.seo_score,
        performance_score=row.performance_score,
        security_score=row.security_score,
        ux_score=row.ux_score,
        opportunity_score=row.opportunity_score,
        page_title=row.page_title,
        critical_count=row.critical_count,
        warning_count=row.warning_count,
        passed_count=row.passed_count,
        created_at=row.created_at,
    )


def _persist_audit(db: Session, result: dict[str, Any]) -> AuditReport:
    row = AuditReport(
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
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.post("/run", response_model=AuditDetail)
async def create_audit(payload: AuditRequest, db: Session = Depends(get_db)) -> AuditDetail:
    """Run an instant website audit and store the full structured report."""
    try:
        result = await run_website_audit(
            payload.url,
            demo_mode=payload.demo_mode,
            sample_profile=payload.sample_profile,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    row = _persist_audit(db, result)
    summary = _to_summary(row)
    return AuditDetail(**summary.model_dump(), details=result)


@router.post("/batch")
async def run_batch_prospect_scan(
    payload: BatchAuditRequest, db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Scan multiple prospect websites concurrently and optionally add them to the Lead CRM."""
    ws = get_or_create_workspace_settings(db)
    plan = PLANS.get(ws.plan_id, PLANS["free"])

    cleaned_urls = [u.strip() for u in payload.urls if u.strip()]
    if not cleaned_urls:
        raise HTTPException(status_code=400, detail="Provide at least one website URL.")
    if len(cleaned_urls) > plan.batch_limit:
        raise HTTPException(
            status_code=402,
            detail=f"Your {plan.name} plan supports up to {plan.batch_limit} domains per batch scan.",
        )

    profiles = ["local_clinic", "ecommerce_store", "saas_startup"]

    async def _scan_one(idx: int, raw_url: str) -> dict[str, Any]:
        try:
            res = await run_website_audit(
                raw_url,
                demo_mode=payload.demo_mode,
                sample_profile=profiles[idx % len(profiles)],
            )
            return {"ok": True, "result": res}
        except Exception as exc:
            return {"ok": False, "url": raw_url, "error": str(exc)}

    scan_results = await asyncio.gather(
        *[_scan_one(i, u) for i, u in enumerate(cleaned_urls)]
    )

    items: list[dict[str, Any]] = []
    created_leads = 0

    for entry in scan_results:
        if not entry["ok"]:
            items.append(entry)
            continue

        result = entry["result"]
        audit_row = _persist_audit(db, result)
        company = infer_company_name(result["url"], result.get("page_title", ""))
        pitch = generate_outreach_pitch(
            result,
            company_name=company,
            niche=payload.niche,
            agency_name=ws.agency_name,
            agency_website=ws.agency_website,
            offer_price_usd=ws.default_offer_price_usd,
        )

        lead_id = None
        if payload.auto_create_leads:
            lead = Lead(
                company_name=company,
                website_url=result["url"],
                niche=payload.niche,
                stage="new",
                estimated_value_usd=ws.default_offer_price_usd,
                opportunity_score=result["opportunity_score"],
                overall_site_score=result["overall_score"],
                audit_id=audit_row.id,
                outreach_subject=pitch["subject"],
                outreach_body=pitch["body"],
            )
            db.add(lead)
            db.commit()
            db.refresh(lead)
            lead_id = lead.id
            created_leads += 1

        items.append(
            {
                "ok": True,
                "audit": _to_summary(audit_row).model_dump(mode="json"),
                "company_name": company,
                "lead_id": lead_id,
                "pitch": pitch,
            }
        )

    # Sort successful prospects by highest Opportunity Score first
    items.sort(
        key=lambda x: x["audit"]["opportunity_score"] if x.get("ok") else -1,
        reverse=True,
    )

    return {
        "scanned_count": sum(1 for x in items if x.get("ok")),
        "failed_count": sum(1 for x in items if not x.get("ok")),
        "leads_created": created_leads,
        "results": items,
    }


@router.get("", response_model=list[AuditSummary])
def list_audits(limit: int = 30, db: Session = Depends(get_db)) -> list[AuditSummary]:
    """List recent website audit reports."""
    rows = db.scalars(
        select(AuditReport).order_by(desc(AuditReport.created_at)).limit(min(limit, 100))
    ).all()
    return [_to_summary(r) for r in rows]


@router.get("/{audit_id}", response_model=AuditDetail)
def get_audit(audit_id: str, db: Session = Depends(get_db)) -> AuditDetail:
    """Return full details for a stored website audit."""
    row = db.get(AuditReport, audit_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Audit report not found.")
    summary = _to_summary(row)
    return AuditDetail(**summary.model_dump(), details=json.loads(row.report_json))


@router.get("/{audit_id}/pdf")
def download_audit_pdf(audit_id: str, db: Session = Depends(get_db)) -> Response:
    """Download a branded White-Label PDF version of an audit report."""
    row = db.get(AuditReport, audit_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Audit report not found.")

    ws = get_or_create_workspace_settings(db)
    plan = PLANS.get(ws.plan_id, PLANS["free"])
    audit_data = json.loads(row.report_json)

    pdf_bytes = generate_audit_pdf(
        audit_data,
        white_label=plan.white_label_pdf,
        agency_name=ws.agency_name,
        agency_tagline=ws.agency_tagline,
        agency_email=ws.agency_email,
        agency_website=ws.agency_website,
        accent_color=ws.accent_color,
    )
    safe_domain = "".join(c if c.isalnum() or c in "-." else "_" for c in row.domain)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="audit-{safe_domain}.pdf"',
        },
    )


@router.get("/{audit_id}/fix-pack")
def get_audit_fix_pack(audit_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return a tailored step-by-step Fix Pack & ready-to-paste code snippets for an audit."""
    row = db.get(AuditReport, audit_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Audit report not found.")
    ws = get_or_create_workspace_settings(db)
    audit_data = json.loads(row.report_json)
    return generate_fix_pack(
        audit_data,
        agency_name=ws.agency_name,
        agency_email=ws.agency_email,
    )


@router.get("/{audit_id}/fix-pack/download")
def download_audit_fix_pack(audit_id: str, db: Session = Depends(get_db)) -> Response:
    """Download the tailored Implementation Fix Pack as a developer-ready Markdown guide."""
    row = db.get(AuditReport, audit_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Audit report not found.")
    ws = get_or_create_workspace_settings(db)
    audit_data = json.loads(row.report_json)
    pack = generate_fix_pack(
        audit_data,
        agency_name=ws.agency_name,
        agency_email=ws.agency_email,
    )
    md_text = render_fix_pack_markdown(pack)
    safe_domain = "".join(c if c.isalnum() or c in "-." else "_" for c in row.domain)
    return Response(
        content=md_text.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="fix-pack-{safe_domain}.md"',
        },
    )


class BulkAuditDeleteRequest(BaseModel):
    ids: list[str] = Field(default_factory=list)
    only_demo: bool = False
    delete_all: bool = False


@router.post("/bulk-delete")
def bulk_delete_audits(
    payload: BulkAuditDeleteRequest, db: Session = Depends(get_db)
) -> dict[str, int]:
    """Delete selected audits, all demo/fallback scans, or the entire audit history safely."""
    if payload.delete_all:
        rows = db.scalars(select(AuditReport)).all()
    elif payload.only_demo:
        rows = db.scalars(
            select(AuditReport).where(AuditReport.mode.in_(["demo", "fallback_demo"]))
        ).all()
    elif payload.ids:
        rows = db.scalars(select(AuditReport).where(AuditReport.id.in_(payload.ids))).all()
    else:
        return {"deleted_count": 0}

    if not rows:
        return {"deleted_count": 0}

    target_ids = [r.id for r in rows]
    db.execute(
        update(Lead).where(Lead.audit_id.in_(target_ids)).values(audit_id=None)
    )
    for row in rows:
        db.delete(row)
    db.commit()
    return {"deleted_count": len(target_ids)}


@router.delete("/{audit_id}")
def delete_audit(audit_id: str, db: Session = Depends(get_db)) -> dict[str, bool]:
    """Delete an audit report while safely detaching any linked CRM leads."""
    row = db.get(AuditReport, audit_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Audit report not found.")
    linked_leads = db.scalars(select(Lead).where(Lead.audit_id == audit_id)).all()
    for lead in linked_leads:
        lead.audit_id = None
    db.delete(row)
    db.commit()
    return {"deleted": True}
