"""B2B Lead CRM Pipeline & Personalized Outreach API routes."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.auth import get_or_create_workspace_settings
from app.database import get_db
from app.models import AuditReport, Lead
from app.schemas import LeadCreate, LeadOut, LeadUpdate
from app.services.outreach import generate_multichannel_outreach, generate_outreach_pitch

router = APIRouter(prefix="/api/leads", tags=["leads"])


def _to_lead_out(lead: Lead) -> LeadOut:
    return LeadOut(
        id=lead.id,
        company_name=lead.company_name,
        website_url=lead.website_url,
        contact_email=lead.contact_email,
        niche=lead.niche,
        stage=lead.stage,
        estimated_value_usd=lead.estimated_value_usd,
        opportunity_score=lead.opportunity_score,
        overall_site_score=lead.overall_site_score,
        audit_id=lead.audit_id,
        outreach_subject=lead.outreach_subject,
        outreach_body=lead.outreach_body,
        notes=lead.notes,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
    )


@router.get("", response_model=list[LeadOut])
def list_leads(stage: str | None = None, db: Session = Depends(get_db)) -> list[LeadOut]:
    """List B2B prospects ordered by opportunity score and recency."""
    stmt = select(Lead).order_by(desc(Lead.opportunity_score), desc(Lead.created_at))
    if stage:
        stmt = stmt.where(Lead.stage == stage)
    rows = db.scalars(stmt).all()
    return [_to_lead_out(r) for r in rows]


@router.get("/stats")
def pipeline_stats(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Summarize CRM revenue pipeline metrics in USD."""
    rows = db.scalars(select(Lead)).all()
    by_stage: dict[str, int] = {
        "new": 0,
        "audit_sent": 0,
        "replied": 0,
        "proposal": 0,
        "won": 0,
        "lost": 0,
    }
    open_pipeline_usd = 0
    won_revenue_usd = 0

    for lead in rows:
        by_stage[lead.stage] = by_stage.get(lead.stage, 0) + 1
        if lead.stage == "won":
            won_revenue_usd += lead.estimated_value_usd
        elif lead.stage != "lost":
            open_pipeline_usd += lead.estimated_value_usd

    return {
        "total_leads": len(rows),
        "open_pipeline_usd": open_pipeline_usd,
        "won_revenue_usd": won_revenue_usd,
        "by_stage": by_stage,
    }


@router.get("/export.csv")
def export_leads_csv(stage: str | None = None, db: Session = Depends(get_db)) -> Response:
    """Export CRM leads and personalized cold emails as CSV for Instantly/Smartlead/Excel."""
    stmt = select(Lead).order_by(desc(Lead.opportunity_score), desc(Lead.created_at))
    if stage:
        stmt = stmt.where(Lead.stage == stage)
    rows = db.scalars(stmt).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Company",
            "Website",
            "Contact Email",
            "Niche",
            "Stage",
            "Estimated Deal USD",
            "Site Health Score",
            "Opportunity Score",
            "Outreach Subject",
            "Outreach Body",
            "Notes",
        ]
    )
    for lead in rows:
        writer.writerow(
            [
                lead.company_name,
                lead.website_url,
                lead.contact_email,
                lead.niche,
                lead.stage,
                lead.estimated_value_usd,
                lead.overall_site_score,
                lead.opportunity_score,
                lead.outreach_subject,
                lead.outreach_body,
                lead.notes,
            ]
        )

    return Response(
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="auditforge-leads.csv"'},
    )


@router.post("", response_model=LeadOut)
def create_lead(payload: LeadCreate, db: Session = Depends(get_db)) -> LeadOut:
    """Create a B2B lead, optionally linking an existing audit to auto-generate the pitch."""
    ws = get_or_create_workspace_settings(db)
    opp_score = 50
    overall_score = 0
    subject = ""
    body = ""

    if payload.audit_id:
        audit = db.get(AuditReport, payload.audit_id)
        if audit is not None:
            opp_score = audit.opportunity_score
            overall_score = audit.overall_score
            pitch = generate_outreach_pitch(
                json.loads(audit.report_json),
                company_name=payload.company_name,
                niche=payload.niche,
                agency_name=ws.agency_name,
                agency_website=ws.agency_website,
                offer_price_usd=payload.estimated_value_usd or ws.default_offer_price_usd,
            )
            subject = pitch["subject"]
            body = pitch["body"]

    lead = Lead(
        company_name=payload.company_name,
        website_url=payload.website_url,
        contact_email=payload.contact_email,
        niche=payload.niche,
        estimated_value_usd=payload.estimated_value_usd,
        opportunity_score=opp_score,
        overall_site_score=overall_score,
        audit_id=payload.audit_id,
        outreach_subject=subject,
        outreach_body=body,
        notes=payload.notes,
    )
    db.add(lead)
    db.commit()
    db.refresh(lead)
    return _to_lead_out(lead)


@router.patch("/{lead_id}", response_model=LeadOut)
def update_lead(lead_id: str, payload: LeadUpdate, db: Session = Depends(get_db)) -> LeadOut:
    """Update a lead's stage, contact info, deal value, or pitch."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found.")

    data = payload.model_dump(exclude_unset=True)
    for key, val in data.items():
        setattr(lead, key, val)

    db.commit()
    db.refresh(lead)
    return _to_lead_out(lead)


@router.post("/{lead_id}/regenerate-pitch", response_model=LeadOut)
def regenerate_pitch(lead_id: str, db: Session = Depends(get_db)) -> LeadOut:
    """Regenerate the cold outreach email using the latest agency branding & audit data."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found.")

    ws = get_or_create_workspace_settings(db)
    audit_data: dict[str, Any] = {
        "url": lead.website_url,
        "domain": lead.website_url,
        "overall_score": lead.overall_site_score or 58,
        "findings": [],
    }
    if lead.audit_id:
        audit = db.get(AuditReport, lead.audit_id)
        if audit:
            audit_data = json.loads(audit.report_json)

    pitch = generate_outreach_pitch(
        audit_data,
        company_name=lead.company_name,
        niche=lead.niche,
        agency_name=ws.agency_name,
        agency_website=ws.agency_website,
        offer_price_usd=lead.estimated_value_usd or ws.default_offer_price_usd,
    )
    lead.outreach_subject = pitch["subject"]
    lead.outreach_body = pitch["body"]
    db.commit()
    db.refresh(lead)
    return _to_lead_out(lead)


@router.get("/{lead_id}/channels")
def get_lead_outreach_channels(lead_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return Cold Email, Day-3 Follow-Up, and WhatsApp/LinkedIn DM tailored to this lead's real audit."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found.")

    ws = get_or_create_workspace_settings(db)
    audit_data: dict[str, Any] = {
        "url": lead.website_url,
        "domain": lead.website_url,
        "overall_score": lead.overall_site_score or 58,
        "findings": [],
    }
    report_url = ""
    proposal_url = ""
    if lead.audit_id:
        audit = db.get(AuditReport, lead.audit_id)
        if audit:
            audit_data = json.loads(audit.report_json)
            report_url = f"/report/{audit.id}"
            proposal_url = f"/proposal/{audit.id}"

    channels = generate_multichannel_outreach(
        audit_data,
        company_name=lead.company_name,
        niche=lead.niche,
        agency_name=ws.agency_name,
        agency_website=ws.agency_website,
        offer_price_usd=lead.estimated_value_usd or ws.default_offer_price_usd,
        report_url=report_url,
        proposal_url=proposal_url,
    )
    return {
        "lead_id": lead.id,
        "company_name": lead.company_name,
        "report_url": report_url,
        "proposal_url": proposal_url,
        **channels,
    }


@router.delete("/{lead_id}")
def delete_lead(lead_id: str, db: Session = Depends(get_db)) -> dict[str, bool]:
    """Delete a lead from the CRM pipeline."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found.")
    db.delete(lead)
    db.commit()
    return {"deleted": True}
