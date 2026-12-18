"""Automated Foreign Prospect Finder & Contact Enrichment API routes."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.auth import get_or_create_workspace_settings
from app.config import PLANS
from app.database import get_db
from app.models import Lead
from app.routes.audits import _persist_audit, _to_summary
from app.schemas import (
    ProspectDiscoverRequest,
    ProspectEnrichRequest,
    ProspectImportRequest,
)
from app.services.auditor import run_website_audit
from app.services.city_search import suggest_cities
from app.services.outreach import generate_outreach_pitch, infer_company_name
from app.services.prospect_finder import (
    CITY_PRESETS,
    NICHE_PRESETS,
    discover_prospects,
    enrich_prospect_website,
    get_provider_readiness,
)

router = APIRouter(prefix="/api/prospects", tags=["prospects"])


@router.get("/presets")
def prospect_presets() -> dict[str, Any]:
    """Return high-converting USD B2B niches, target cities, and discovery provider readiness."""
    return {
        "niches": [
            {
                "id": p.id,
                "label": p.label,
                "avg_deal_usd": p.avg_deal_usd,
                "group": p.group,
            }
            for p in NICHE_PRESETS.values()
        ],
        "cities": list(CITY_PRESETS),
        "providers": get_provider_readiness(),
    }


@router.get("/cities")
async def autocomplete_cities(q: str = "", limit: int = 10) -> dict[str, Any]:
    """Smart global city & region autocomplete (200,000+ cities worldwide, English & Persian)."""
    items = await suggest_cities(q, limit=limit)
    return {"query": q, "count": len(items), "cities": items}


@router.post("/discover")
async def discover_foreign_prospects(payload: ProspectDiscoverRequest) -> dict[str, Any]:
    """Find foreign local businesses by niche + location and enrich public contact info."""
    try:
        return await discover_prospects(
            niche=payload.niche,
            location=payload.location,
            limit=payload.limit,
            provider=payload.provider,
            enrich_contacts=payload.enrich_contacts,
            demo_mode=payload.demo_mode,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/enrich")
async def enrich_single_prospect(payload: ProspectEnrichRequest) -> dict[str, Any]:
    """Extract public contact emails, phone, socials, and CMS tech stack from a URL."""
    return await enrich_prospect_website(payload.url)


@router.post("/audit-and-import")
async def audit_and_import_prospects(
    payload: ProspectImportRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Audit discovered prospects concurrently and push them into Lead CRM with contacts & pitches."""
    ws = get_or_create_workspace_settings(db)
    plan = PLANS.get(ws.plan_id, PLANS["free"])

    if len(payload.prospects) > plan.batch_limit:
        raise HTTPException(
            status_code=402,
            detail=f"Your {plan.name} plan supports up to {plan.batch_limit} prospects per import.",
        )

    profiles = ["local_clinic", "ecommerce_store", "saas_startup"]

    async def _scan_item(idx: int, item: Any) -> dict[str, Any]:
        try:
            audit_res = await run_website_audit(
                item.website_url,
                demo_mode=payload.demo_mode,
                sample_profile=profiles[idx % len(profiles)],
            )
            return {"ok": True, "item": item, "audit": audit_res}
        except Exception as exc:
            return {"ok": False, "url": item.website_url, "error": str(exc)}

    scanned = await asyncio.gather(
        *[_scan_item(i, p) for i, p in enumerate(payload.prospects)]
    )

    results: list[dict[str, Any]] = []
    created = 0

    for entry in scanned:
        if not entry["ok"]:
            results.append(entry)
            continue

        item = entry["item"]
        audit_data = entry["audit"]
        audit_row = _persist_audit(db, audit_data)
        company = item.company_name.strip() or infer_company_name(
            audit_data["url"], audit_data.get("page_title", "")
        )
        niche = item.niche.strip() or payload.niche
        deal_value = ws.default_offer_price_usd or item.estimated_deal_usd or 450

        pitch = generate_outreach_pitch(
            audit_data,
            company_name=company,
            niche=niche,
            agency_name=ws.agency_name,
            agency_website=ws.agency_website,
            offer_price_usd=deal_value,
        )

        notes_parts = []
        if item.location:
            notes_parts.append(f"Location: {item.location}")
        if item.phone:
            notes_parts.append(f"Phone: {item.phone}")
        if item.tech_stack:
            notes_parts.append(f"Tech Stack: {', '.join(item.tech_stack)}")
        if item.redesign_signals:
            notes_parts.append(f"Signals: {', '.join(item.redesign_signals)}")
        notes_text = " | ".join(notes_parts)

        lead = Lead(
            company_name=company,
            website_url=audit_data["url"],
            contact_email=item.contact_email.strip(),
            niche=niche,
            stage="new",
            estimated_value_usd=deal_value,
            opportunity_score=audit_data["opportunity_score"],
            overall_site_score=audit_data["overall_score"],
            audit_id=audit_row.id,
            outreach_subject=pitch["subject"],
            outreach_body=pitch["body"],
            notes=notes_text,
        )
        db.add(lead)
        db.commit()
        db.refresh(lead)
        created += 1

        results.append(
            {
                "ok": True,
                "lead_id": lead.id,
                "company_name": company,
                "contact_email": lead.contact_email,
                "audit": _to_summary(audit_row).model_dump(mode="json"),
                "pitch": pitch,
            }
        )

    results.sort(
        key=lambda x: x["audit"]["opportunity_score"] if x.get("ok") else -1,
        reverse=True,
    )

    return {
        "imported_count": created,
        "failed_count": sum(1 for r in results if not r.get("ok")),
        "results": results,
    }
