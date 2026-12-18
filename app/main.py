"""FastAPI application entry point for AuditForge."""

from __future__ import annotations

import asyncio
import html
import json
import mimetypes
import os
import zipfile
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import Session

# Ensure reliable static asset MIME types on Windows regardless of registry settings.
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("image/x-icon", ".ico")
mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("text/vtt", ".vtt")

from app.auth import get_or_create_workspace_settings
from app.config import PLANS, settings
from app.database import IS_SQLITE, get_db, init_db
from app.models import AuditReport, Lead, MonitoredSite
from app.routes import audits, auth, autopilot as autopilot_routes, billing, email as email_routes, leads, monitors, prospects
from app.services.auditor import run_website_audit
from app.services.autopilot import autopilot_scheduler_loop
from app.services.outreach import generate_outreach_pitch, infer_company_name
from app.services.proposal import render_client_proposal_html
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    scheduler_task = asyncio.create_task(autopilot_scheduler_loop())
    try:
        yield
    finally:
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title=settings.APP_NAME,
    description="Micro-SaaS Website Audit Platform & B2B Lead Generation Engine",
    version="1.1.0",
    lifespan=lifespan,
)

if settings.CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.include_router(audits.router)
app.include_router(prospects.router)
app.include_router(leads.router)
app.include_router(monitors.router)
app.include_router(billing.router)
app.include_router(email_routes.router)
app.include_router(autopilot_routes.router)
app.include_router(auth.router)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def add_security_and_cache_headers(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path in ("/", "/app", "/launch", "/landing", "/widget") or path.startswith("/static/"):
        response.headers.setdefault("Cache-Control", "no-cache")
    # Harden HTTP security headers on every response (allow cross-origin embedding only on /widget)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    if not path.startswith("/widget"):
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if not path.startswith(("/docs", "/redoc", "/openapi.json")):
        frame_ancestors = "*" if path.startswith("/widget") else "'self'"
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self' https:; "
            "img-src 'self' data: https:; "
            "media-src 'self' https:; "
            "script-src 'self' 'unsafe-inline' https:; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' data: https://fonts.gstatic.com; "
            f"frame-ancestors {frame_ancestors}",
        )
    return response


@app.get("/robots.txt", include_in_schema=False)
def serve_robots_txt(request: Request) -> Response:
    """Serve clean crawl directives and XML sitemap pointer."""
    origin = settings.APP_URL if not settings.APP_URL.startswith("http://localhost") else str(request.base_url).rstrip("/")
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n\n"
        f"Sitemap: {origin}/sitemap.xml\n"
    )
    return Response(content=body, media_type="text/plain; charset=utf-8")


@app.get("/sitemap.xml", include_in_schema=False)
def serve_sitemap_xml(request: Request) -> Response:
    """Serve XML sitemap for public landing and legal pages."""
    origin = settings.APP_URL if not settings.APP_URL.startswith("http://localhost") else str(request.base_url).rstrip("/")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{html.escape(origin)}/</loc><priority>1.0</priority></url>\n"
        f"  <url><loc>{html.escape(origin)}/launch</loc><priority>0.9</priority></url>\n"
        f"  <url><loc>{html.escape(origin)}/app</loc><priority>0.8</priority></url>\n"
        f"  <url><loc>{html.escape(origin)}/privacy</loc><priority>0.4</priority></url>\n"
        f"  <url><loc>{html.escape(origin)}/terms</loc><priority>0.4</priority></url>\n"
        "</urlset>\n"
    )
    return Response(content=xml, media_type="application/xml; charset=utf-8")


@app.get("/favicon.ico", include_in_schema=False)
def serve_favicon() -> FileResponse:
    """Serve the multi-resolution AuditForge favicon."""
    ico_path = STATIC_DIR / "img" / "favicon.ico"
    if not ico_path.exists():
        raise HTTPException(status_code=404, detail="Favicon not found.")
    return FileResponse(str(ico_path), media_type="image/x-icon")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "app": settings.APP_NAME,
        "version": "1.1.0",
        "database": "sqlite" if IS_SQLITE else "postgresql",
        "billing_provider": settings.BILLING_PROVIDER,
    }


@app.get("/api/export/zip")
def export_project_zip() -> Response:
    """Download the complete AuditForge project source code as a clean ZIP archive (excluding secrets & DB)."""
    if not settings.ALLOW_SOURCE_ZIP_EXPORT:
        raise HTTPException(
            status_code=403,
            detail="Source ZIP export is disabled in production (set ALLOW_SOURCE_ZIP_EXPORT=true to override).",
        )
    exclude_dirs = {".venv", "venv", "__pycache__", ".pytest_cache", ".git", "node_modules"}
    exclude_files = {"auditforge.db", ".env"}
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(BASE_DIR):
            dirs[:] = [d for d in dirs if d not in exclude_dirs]
            for filename in sorted(files):
                if filename in exclude_files or filename.endswith((".pyc", ".mp4")):
                    continue
                full_path = os.path.join(root, filename)
                rel_path = os.path.relpath(full_path, BASE_DIR)
                zf.write(full_path, rel_path)
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="auditforge.zip"'},
    )


@app.get("/api/overview")
def overview(db: Session = Depends(get_db)) -> dict[str, Any]:
    """High-level SaaS & agency revenue cockpit metrics."""
    ws = get_or_create_workspace_settings(db)
    all_audits = db.scalars(select(AuditReport)).all()
    all_leads = db.scalars(select(Lead)).all()
    all_monitors = db.scalars(select(MonitoredSite)).all()

    open_pipeline = sum(l.estimated_value_usd for l in all_leads if l.stage not in ("won", "lost"))
    won_revenue = sum(l.estimated_value_usd for l in all_leads if l.stage == "won")
    retainer_mrr = sum(
        m.monthly_retainer_usd for m in all_monitors if m.client_type == "client"
    )
    avg_score = (
        round(sum(a.overall_score for a in all_audits) / len(all_audits))
        if all_audits
        else 0
    )

    return {
        "active_plan": PLANS.get(ws.plan_id, PLANS["free"]).name,
        "plan_id": ws.plan_id,
        "agency_name": ws.agency_name,
        "agency_tagline": ws.agency_tagline,
        "agency_email": ws.agency_email,
        "agency_website": ws.agency_website,
        "app_version": "1.1.0",
        "total_audits": len(all_audits),
        "avg_audit_score": avg_score,
        "total_leads": len(all_leads),
        "open_pipeline_usd": open_pipeline,
        "won_revenue_usd": won_revenue,
        "retainer_mrr_usd": retainer_mrr,
        "monitored_sites": len(all_monitors),
    }


@app.get("/report/{audit_id}", response_class=HTMLResponse)
def public_shareable_report(audit_id: str, db: Session = Depends(get_db)) -> HTMLResponse:
    """Clean white-label shareable web report link for sending directly to USD prospects."""
    row = db.get(AuditReport, audit_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Audit report not found.")

    ws = get_or_create_workspace_settings(db)
    plan = PLANS.get(ws.plan_id, PLANS["free"])
    brand_name = ws.agency_name if plan.white_label_pdf else "AuditForge"
    brand_tagline = ws.agency_tagline if plan.white_label_pdf else "Website Health & Conversion Audit"
    brand_email = ws.agency_email if plan.white_label_pdf else "hello@auditforge.app"
    brand_web = ws.agency_website if plan.white_label_pdf else settings.APP_URL
    accent = ws.accent_color if plan.white_label_pdf else "#0F766E"

    data = json.loads(row.report_json)
    findings_html = []
    for item in data.get("findings", []):
        sev = html.escape(str(item.get("severity", "warning")))
        findings_html.append(
            f"""
            <article class="finding finding--{sev}">
              <div class="finding__head">
                <span class="pill pill--{sev}">{sev.upper()}</span>
                <span class="cat">{html.escape(str(item.get("category", "")).upper())}</span>
                <span class="metric">{html.escape(str(item.get("metric", "")))}</span>
              </div>
              <h3>{html.escape(str(item.get("title", "")))}</h3>
              <p class="impact"><strong>Business impact:</strong> {html.escape(str(item.get("business_impact", "")))}</p>
              <p class="fix"><strong>Recommended fix:</strong> {html.escape(str(item.get("recommendation", "")))}</p>
            </article>
            """
        )

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Website Audit Report — {html.escape(row.domain)}</title>
  <link rel="icon" type="image/svg+xml" href="/static/img/favicon.svg?v=1.3.0">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
  <style>
    :root {{ --accent: {html.escape(accent)}; --ink: #0F172A; --muted: #475569; --paper: #F8F7F4; --border: rgba(15,23,42,0.1); }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: 'Plus Jakarta Sans', system-ui, sans-serif; background: var(--paper); color: var(--ink); line-height: 1.55; }}
    .wrap {{ max-width: 860px; margin: 40px auto; padding: 0 20px 60px; }}
    .sheet {{ background: #fff; border: 1px solid var(--border); border-radius: 14px; padding: 36px; box-shadow: 0 10px 30px rgba(15,23,42,0.05); }}
    .top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; border-bottom: 2px solid var(--accent); padding-bottom: 18px; margin-bottom: 24px; flex-wrap: wrap; }}
    .brand {{ font-size: 1.15rem; font-weight: 700; color: var(--accent); }}
    .sub {{ font-size: 0.85rem; color: var(--muted); }}
    h1 {{ font-size: 1.75rem; margin: 0 0 6px; letter-spacing: -0.02em; }}
    .meta {{ font-family: 'JetBrains Mono', monospace; font-size: 0.82rem; color: var(--muted); margin-bottom: 24px; }}
    .scores {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 12px; margin-bottom: 28px; }}
    .score-box {{ background: var(--paper); border: 1px solid var(--border); border-radius: 10px; padding: 14px; text-align: center; }}
    .score-box small {{ display: block; font-size: 0.72rem; letter-spacing: 0.06em; color: var(--muted); font-weight: 600; }}
    .score-box strong {{ font-size: 1.65rem; font-weight: 700; }}
    .finding {{ border-top: 1px solid var(--border); padding: 16px 0; }}
    .finding__head {{ display: flex; align-items: center; gap: 10px; margin-bottom: 6px; font-size: 0.76rem; }}
    .pill {{ padding: 2px 8px; border-radius: 999px; font-weight: 700; letter-spacing: 0.04em; }}
    .pill--critical {{ background: #FEE2E2; color: #B91C1C; }}
    .pill--warning {{ background: #FEF3C7; color: #B45309; }}
    .pill--passed {{ background: #DCFCE7; color: #15803D; }}
    .cat {{ color: var(--muted); font-weight: 600; }}
    .metric {{ margin-left: auto; font-family: 'JetBrains Mono', monospace; color: var(--muted); }}
    .finding h3 {{ margin: 0 0 6px; font-size: 1.02rem; }}
    .finding p {{ margin: 4px 0; font-size: 0.92rem; color: var(--muted); }}
    .finding p.fix {{ color: var(--ink); }}
    .cta {{ margin-top: 28px; padding: 20px 24px; background: var(--paper); border: 1px solid var(--accent); border-radius: 10px; display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap; }}
    .btn {{ display: inline-block; background: var(--accent); color: #fff; text-decoration: none; padding: 10px 16px; border-radius: 8px; font-weight: 600; font-size: 0.9rem; }}
    @media print {{ body {{ background: #fff; }} .wrap {{ margin: 0; }} .sheet {{ box-shadow: none; border: none; padding: 0; }} .no-print {{ display: none; }} }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="sheet">
      <div class="top">
        <div style="display:flex; align-items:center; gap:12px;">
          <img src="/static/img/logo-mark.svg?v=1.3.0" alt="" width="36" height="36" style="border-radius:9px; display:block;">
          <div>
            <div class="brand">{html.escape(brand_name)}</div>
            <div class="sub">{html.escape(brand_tagline)}</div>
          </div>
        </div>
        <div class="no-print">
          <a class="btn" href="/api/audits/{html.escape(row.id)}/pdf">Download PDF</a>
        </div>
      </div>
      <h1>Website Health Audit: {html.escape(row.domain)}</h1>
      <div class="meta">{html.escape(row.url)} · HTTP {row.http_status} · TTFB {row.ttfb_ms} ms · {row.page_size_kb} KB</div>
      <div class="scores">
        <div class="score-box"><small>OVERALL</small><strong>{row.overall_score}</strong></div>
        <div class="score-box"><small>SEO</small><strong>{row.seo_score}</strong></div>
        <div class="score-box"><small>SPEED</small><strong>{row.performance_score}</strong></div>
        <div class="score-box"><small>SECURITY</small><strong>{row.security_score}</strong></div>
        <div class="score-box"><small>UX &amp; CRO</small><strong>{row.ux_score}</strong></div>
      </div>
      {''.join(findings_html)}
      <div class="cta">
        <div>
          <strong>Ready to fix these issues in 5–7 days?</strong>
          <div class="sub">Prepared by {html.escape(brand_name)} · {html.escape(brand_email)}</div>
        </div>
        <a class="btn" href="{html.escape(brand_web)}" target="_blank" rel="noopener">Book a Walkthrough</a>
      </div>
    </div>
  </div>
</body>
</html>"""
    return HTMLResponse(content=page)


@app.get("/proposal/{audit_id}", response_class=HTMLResponse)
def public_client_proposal(audit_id: str, db: Session = Depends(get_db)) -> HTMLResponse:
    """Branded 3-tier Good/Better/Best client proposal & quote page (Print-to-PDF ready)."""
    row = db.get(AuditReport, audit_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Audit report not found.")
    ws = get_or_create_workspace_settings(db)
    plan = PLANS.get(ws.plan_id, PLANS["free"])
    audit_data = json.loads(row.report_json)
    page = render_client_proposal_html(
        audit_data,
        audit_id=row.id,
        white_label=plan.white_label_pdf,
        agency_name=ws.agency_name,
        agency_tagline=ws.agency_tagline,
        agency_email=ws.agency_email,
        agency_website=ws.agency_website,
        accent_color=ws.accent_color,
        offer_price_usd=ws.default_offer_price_usd,
    )
    return HTMLResponse(content=page)


class WidgetAuditRequest(BaseModel):
    url: str = Field(..., min_length=3, max_length=500)
    email: str = Field(..., min_length=5, max_length=180)
    company_name: str = Field(default="", max_length=180)
    demo_mode: bool = Field(default=False)


@app.post("/api/widget/audit")
async def run_embed_widget_audit(
    payload: WidgetAuditRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Public lead-capture endpoint for the embeddable agency widget: audits site & saves hot Lead in CRM."""
    clean_email = payload.email.strip().lower()
    if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid work email address.")

    try:
        result = await run_website_audit(payload.url, demo_mode=payload.demo_mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    audit_row = audits._persist_audit(db, result)
    ws = get_or_create_workspace_settings(db)
    company = payload.company_name.strip() or infer_company_name(
        result["url"], result.get("page_title", "")
    )
    pitch = generate_outreach_pitch(
        result,
        company_name=company,
        niche="Inbound Website Audit Request",
        agency_name=ws.agency_name,
        agency_website=ws.agency_website,
        offer_price_usd=ws.default_offer_price_usd,
    )

    lead = Lead(
        company_name=company,
        website_url=result["url"],
        contact_email=clean_email,
        niche="Inbound Widget Lead",
        stage="new",
        estimated_value_usd=ws.default_offer_price_usd,
        opportunity_score=result["opportunity_score"],
        overall_site_score=result["overall_score"],
        audit_id=audit_row.id,
        outreach_subject=pitch["subject"],
        outreach_body=pitch["body"],
        notes=f"Hot inbound lead captured via Embeddable Audit Widget ({clean_email}).",
    )
    db.add(lead)
    db.commit()
    db.refresh(lead)

    top_issues = [
        f for f in result.get("findings", []) if f.get("severity") in ("critical", "warning")
    ][:3]
    return {
        "audit_id": audit_row.id,
        "lead_id": lead.id,
        "domain": audit_row.domain,
        "overall_score": audit_row.overall_score,
        "seo_score": audit_row.seo_score,
        "performance_score": audit_row.performance_score,
        "security_score": audit_row.security_score,
        "ux_score": audit_row.ux_score,
        "top_issues": top_issues,
        "report_url": f"/report/{audit_row.id}",
        "proposal_url": f"/proposal/{audit_row.id}",
        "agency_name": ws.agency_name,
        "agency_website": ws.agency_website,
    }


@app.get("/widget", response_class=HTMLResponse)
def serve_embeddable_widget(db: Session = Depends(get_db)) -> HTMLResponse:
    """White-label embeddable free website audit widget that captures inbound leads straight into CRM."""
    ws = get_or_create_workspace_settings(db)
    plan = PLANS.get(ws.plan_id, PLANS["free"])
    brand = ws.agency_name if plan.white_label_pdf else "AuditForge"
    tagline = ws.agency_tagline if plan.white_label_pdf else "Free Instant Website Health Check"
    accent = ws.accent_color if (plan.white_label_pdf and ws.accent_color.startswith("#")) else "#0F766E"
    agency_web = ws.agency_website or "https://yourstudio.com"

    widget_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Free Website Audit — {html.escape(brand)}</title>
  <style>
    :root {{ --accent:{html.escape(accent)}; --ink:#0F172A; --sub:#475569; --muted:#64748B; --bg:#F7F6F2; --card:#FFFFFF; --border:rgba(15,23,42,0.11); }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; padding:18px; font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; background:transparent; color:var(--ink); }}
    .wcard {{
      max-width:680px; margin:0 auto; background:var(--card); border:1px solid var(--border);
      border-top:3px solid var(--accent); border-radius:16px; padding:24px;
      box-shadow:0 12px 32px rgba(15,23,42,0.08);
    }}
    .whead {{ display:flex; align-items:center; justify-content:space-between; gap:10px; margin-bottom:14px; flex-wrap:wrap; }}
    .wbrand {{ display:flex; align-items:center; gap:9px; font-weight:800; font-size:0.98rem; color:var(--accent); }}
    .wbadge {{ font-size:0.7rem; font-weight:700; text-transform:uppercase; letter-spacing:0.06em; color:var(--accent); background:#E6F4F1; padding:4px 10px; border-radius:999px; }}
    h1 {{ margin:0 0 6px; font-size:1.38rem; letter-spacing:-0.025em; }}
    .sub {{ margin:0 0 18px; font-size:0.88rem; color:var(--sub); }}
    .wform {{ display:grid; grid-template-columns:1fr 1fr; gap:10px; }}
    .winput {{ width:100%; padding:11px 13px; border:1px solid var(--border); border-radius:9px; font-size:0.9rem; background:var(--bg); color:var(--ink); }}
    .winput:focus {{ outline:2px solid var(--accent); background:#FFFFFF; }}
    .wbtn {{
      grid-column:1 / -1; padding:12px 18px; border:none; border-radius:10px;
      background:var(--accent); color:#FFFFFF; font-weight:700; font-size:0.94rem; cursor:pointer;
    }}
    .wbtn:disabled {{ opacity:0.65; cursor:wait; }}
    .werr {{ margin-top:10px; color:#B91C1C; font-size:0.84rem; display:none; }}
    .wres {{ margin-top:18px; padding-top:18px; border-top:1px solid var(--border); display:none; }}
    .wscores {{ display:grid; grid-template-columns:repeat(5, 1fr); gap:8px; margin-bottom:14px; }}
    .ws {{ background:var(--bg); border:1px solid var(--border); border-radius:10px; padding:10px 6px; text-align:center; }}
    .ws small {{ display:block; font-size:0.66rem; font-weight:700; color:var(--muted); }}
    .ws strong {{ font-size:1.25rem; font-weight:800; }}
    .wissues {{ display:grid; gap:7px; margin-bottom:14px; }}
    .wi {{ font-size:0.82rem; padding:9px 11px; border-radius:8px; background:#FEF4E2; color:#7C2D12; border:1px solid rgba(180,83,9,0.2); }}
    .wcta {{ display:flex; gap:10px; flex-wrap:wrap; }}
    .wcta a {{ flex:1; text-align:center; padding:10px 14px; border-radius:9px; text-decoration:none; font-weight:700; font-size:0.84rem; }}
    .wcta-p {{ background:var(--accent); color:#FFFFFF; }}
    .wcta-s {{ background:var(--bg); color:var(--ink); border:1px solid var(--border); }}
    @media (max-width:540px) {{ .wform {{ grid-template-columns:1fr; }} .wscores {{ grid-template-columns:repeat(3, 1fr); }} }}
  </style>
</head>
<body>
  <div class="wcard">
    <div class="whead">
      <div class="wbrand">
        <img src="/static/img/logo-mark.svg?v=1.3.0" alt="" width="28" height="28" style="border-radius:7px;">
        <span>{html.escape(brand)}</span>
      </div>
      <span class="wbadge">Free 30-Second Audit</span>
    </div>
    <h1>How healthy is your website right now?</h1>
    <p class="sub">{html.escape(tagline)} — Get an instant SEO, Speed, Security &amp; Conversion score sent straight to your inbox.</p>
    <form class="wform" id="wf">
      <input type="text" id="w-url" class="winput" placeholder="Your website (e.g. yourclinic.com)" required>
      <input type="email" id="w-email" class="winput" placeholder="Work email (for full PDF report)" required>
      <button type="submit" id="w-btn" class="wbtn">Get My Free Website Score &rarr;</button>
    </form>
    <div id="w-err" class="werr"></div>
    <div id="w-res" class="wres">
      <div class="wscores" id="w-scores"></div>
      <div class="wissues" id="w-issues"></div>
      <div class="wcta">
        <a id="w-report" class="wcta-s" href="#" target="_blank" rel="noopener">Open Full Report</a>
        <a id="w-book" class="wcta-p" href="{html.escape(agency_web)}" target="_blank" rel="noopener">Book Free 15-Min Fix Call &rarr;</a>
      </div>
    </div>
  </div>
  <script>
    const tone = (v) => v >= 80 ? '#15803D' : v >= 55 ? '#B45309' : '#B91C1C';
    document.getElementById('wf').addEventListener('submit', async (e) => {{
      e.preventDefault();
      const btn = document.getElementById('w-btn');
      const err = document.getElementById('w-err');
      const resBox = document.getElementById('w-res');
      err.style.display = 'none';
      btn.disabled = true;
      btn.textContent = 'Analyzing SEO, Speed & Security...';
      try {{
        const r = await fetch('/api/widget/audit', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{
            url: document.getElementById('w-url').value.trim(),
            email: document.getElementById('w-email').value.trim()
          }})
        }});
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || 'Could not audit website.');
        const metrics = [['OVERALL', d.overall_score], ['SEO', d.seo_score], ['SPEED', d.performance_score], ['SECURITY', d.security_score], ['UX', d.ux_score]];
        document.getElementById('w-scores').innerHTML = metrics.map(([k, v]) =>
          `<div class="ws"><small>${{k}}</small><strong style="color:${{tone(v)}}">${{v}}</strong></div>`
        ).join('');
        const issues = d.top_issues || [];
        document.getElementById('w-issues').innerHTML = issues.length
          ? issues.map(i => `<div class="wi"><strong>${{i.title}}:</strong> ${{i.business_impact}}</div>`).join('')
          : '<div class="wi" style="background:#E8F7EE;color:#15803D;border-color:#BBF7D0;">Strong technical baseline! Ready for ongoing growth monitoring.</div>';
        document.getElementById('w-report').href = d.report_url;
        resBox.style.display = 'block';
      }} catch (ex) {{
        err.textContent = ex.message;
        err.style.display = 'block';
      }} finally {{
        btn.disabled = false;
        btn.textContent = 'Get My Free Website Score →';
      }}
    }});
  </script>
</body>
</html>"""
    return HTMLResponse(content=widget_html)


def _render_legal_page(
    *,
    title: str,
    eyebrow: str,
    intro: str,
    sections_html: str,
    brand_name: str,
    brand_email: str,
) -> HTMLResponse:
    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} — {html.escape(brand_name)}</title>
  <link rel="icon" type="image/svg+xml" href="/static/img/favicon.svg?v=1.3.0">
  <link rel="icon" href="/favicon.ico?v=1.3.0" sizes="any">
  <style>
    :root {{ --bg:#F7F6F2; --card:#FFFFFF; --ink:#0F172A; --muted:#64748B; --body:#334155; --accent:#0F766E; --border:rgba(15,23,42,0.1); }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; background:var(--bg); color:var(--ink); line-height:1.68; }}
    header {{ background:rgba(247,246,242,0.92); backdrop-filter:blur(10px); border-bottom:1px solid var(--border); position:sticky; top:0; }}
    .nav {{ max-width:900px; margin:0 auto; padding:14px 20px; display:flex; align-items:center; justify-content:space-between; gap:14px; flex-wrap:wrap; }}
    .brand {{ display:flex; align-items:center; gap:10px; text-decoration:none; color:var(--ink); font-weight:800; font-size:1.05rem; letter-spacing:-0.02em; }}
    .links {{ display:flex; gap:14px; align-items:center; font-size:0.88rem; }}
    .links a {{ text-decoration:none; color:var(--muted); font-weight:600; }}
    .links a:hover {{ color:var(--ink); }}
    .btn {{ background:var(--accent); color:#fff !important; padding:7px 14px; border-radius:8px; }}
    .wrap {{ max-width:900px; margin:34px auto 64px; padding:0 20px; }}
    .sheet {{ background:var(--card); border:1px solid var(--border); border-radius:16px; padding:34px 36px; box-shadow:0 8px 24px rgba(15,23,42,0.05); }}
    .eyebrow {{ font-size:0.75rem; font-weight:700; letter-spacing:0.08em; text-transform:uppercase; color:var(--accent); margin-bottom:8px; }}
    h1 {{ margin:0 0 10px; font-size:1.85rem; letter-spacing:-0.03em; }}
    .intro {{ margin:0 0 26px; color:var(--muted); font-size:0.98rem; border-bottom:1px solid var(--border); padding-bottom:20px; }}
    h2 {{ margin:26px 0 8px; font-size:1.12rem; letter-spacing:-0.015em; color:var(--ink); }}
    p, li {{ color:var(--body); font-size:0.94rem; }}
    ul {{ padding-left:20px; margin:8px 0 14px; }}
    .legal-foot {{ margin-top:32px; padding-top:18px; border-top:1px solid var(--border); display:flex; justify-content:space-between; flex-wrap:wrap; gap:10px; font-size:0.84rem; color:var(--muted); }}
    .legal-foot a {{ color:var(--accent); text-decoration:none; font-weight:600; }}
    @media (max-width:640px) {{ .sheet {{ padding:24px 20px; }} }}
  </style>
</head>
<body>
  <header>
    <div class="nav">
      <a class="brand" href="/launch">
        <img src="/static/img/logo-mark.svg?v=1.3.0" alt="" width="30" height="30" style="border-radius:8px; display:block;">
        <span>{html.escape(brand_name)}</span>
      </a>
      <div class="links">
        <a href="/launch">Sales Page</a>
        <a href="/privacy">Privacy</a>
        <a href="/terms">Terms</a>
        <a href="/app" class="btn">Open Workspace</a>
      </div>
    </div>
  </header>
  <main class="wrap">
    <article class="sheet">
      <div class="eyebrow">{html.escape(eyebrow)}</div>
      <h1>{html.escape(title)}</h1>
      <p class="intro">{html.escape(intro)}</p>
      {sections_html}
      <div class="legal-foot">
        <span>Questions? Contact <a href="mailto:{html.escape(brand_email)}">{html.escape(brand_email)}</a></span>
        <span>&copy; 2026 {html.escape(brand_name)} &middot; <a href="/app">Return to Workspace</a></span>
      </div>
    </article>
  </main>
</body>
</html>"""
    return HTMLResponse(content=page)


@app.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
def serve_privacy_policy(db: Session = Depends(get_db)) -> HTMLResponse:
    """Serve the Privacy Policy page linked from workspace and marketing footers."""
    ws = get_or_create_workspace_settings(db)
    sections = """
      <h2>1. What Data AuditForge Processes</h2>
      <p>AuditForge inspects publicly accessible web pages, HTTP response headers, SEO metadata, robots.txt/sitemap files, and publicly published business contact details submitted by you during website audits or prospect discovery.</p>
      <h2>2. Workspace &amp; CRM Storage</h2>
      <p>Audit reports, CRM leads, outreach drafts, retainer monitors, and white-label brand settings are stored in your configured SQLite or PostgreSQL database. We never sell or share your lead lists with third parties.</p>
      <h2>3. Payment Processing</h2>
      <p>Subscription checkouts and invoices are handled directly by your chosen external billing provider (Lemon Squeezy, Stripe, Paddle, NOWPayments, or Cryptomus). AuditForge never stores raw credit card numbers or CVV codes.</p>
      <h2>4. Data Export &amp; Deletion</h2>
      <p>You can export CRM leads in CSV format at any time via <code>/api/leads/export.csv</code>, or delete individual audits, leads, and monitored sites directly from the workspace UI or REST API.</p>
    """
    return _render_legal_page(
        title="Privacy Policy",
        eyebrow="LEGAL & DATA GOVERNANCE",
        intro="Effective 2026 — How AuditForge handles public website scan data, CRM records, and billing webhooks.",
        sections_html=sections,
        brand_name=ws.agency_name or settings.APP_NAME,
        brand_email=ws.agency_email or "hello@auditforge.io",
    )


@app.get("/terms", response_class=HTMLResponse, include_in_schema=False)
def serve_terms_of_service(db: Session = Depends(get_db)) -> HTMLResponse:
    """Serve the Terms of Service & Billing Policy page."""
    ws = get_or_create_workspace_settings(db)
    sections = """
      <h2>1. Acceptable Use</h2>
      <p>AuditForge performs lightweight, non-intrusive technical health checks (SEO, speed, HTTPS/security headers, and UX signals). You agree to audit only websites you own, have client authorization to review, or are evaluating through standard public HTTP requests without abusive traffic volume.</p>
      <h2>2. White-Label Reports &amp; Outreach</h2>
      <p>Paid plans grant full commercial rights to export white-label PDF reports, share public <code>/report/{id}</code> links with prospective clients, and customize generated B2B outreach templates under your own agency brand. You remain responsible for complying with applicable email outreach laws (CAN-SPAM, GDPR, PECR).</p>
      <h2 id="billing">3. Subscriptions, Upgrades &amp; Refunds</h2>
      <p>Plans bill monthly or annually in USD via Lemon Squeezy, Stripe, Paddle, or supported USDT/crypto gateways. Subscriptions may be canceled anytime prior to the next renewal cycle. For billing inquiries or 14-day first-time subscription refund requests, reach out to our support email below.</p>
      <h2>4. Service Availability</h2>
      <p>Audit scores are automated technical diagnostics intended to guide web optimization and client consultations and do not constitute formal legal or penetration-testing guarantees.</p>
    """
    return _render_legal_page(
        title="Terms of Service",
        eyebrow="LEGAL & BILLING TERMS",
        intro="Effective 2026 — Terms governing use of the AuditForge website audit workspace, white-label reports, and USD plans.",
        sections_html=sections,
        brand_name=ws.agency_name or settings.APP_NAME,
        brand_email=ws.agency_email or "hello@auditforge.io",
    )


@app.get("/app")
def serve_workspace() -> FileResponse:
    """Serve the primary AuditForge SaaS workspace UI."""
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend not built yet.")
    return FileResponse(str(index_path))


@app.get("/launch")
@app.get("/landing")
def serve_landing_page() -> FileResponse:
    """Serve the English Sales & Product Hunt Launch Landing Page."""
    landing_path = STATIC_DIR / "landing.html"
    if not landing_path.exists():
        raise HTTPException(status_code=404, detail="Landing page not built yet.")
    return FileResponse(str(landing_path))


@app.get("/")
def serve_home() -> FileResponse:
    """Serve the workspace (default) or the English Sales Landing Page when LANDING_AS_HOME=true."""
    target = "landing.html" if settings.LANDING_AS_HOME else "index.html"
    page_path = STATIC_DIR / target
    if not page_path.exists():
        raise HTTPException(status_code=404, detail="Frontend not built yet.")
    return FileResponse(str(page_path))
