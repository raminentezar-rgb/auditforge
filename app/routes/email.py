"""Outbound email settings, HTML preview, and real prospect delivery API routes."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.auth import get_or_create_workspace_settings
from app.config import PLANS, settings
from app.database import get_db
from app.models import (
    AuditReport,
    AutopilotConfig,
    EmailLog,
    EmailSettings,
    Lead,
    SenderAccount,
    WorkspaceSettings,
)
from app.schemas import (
    EmailSettingsUpdate,
    LeadEmailRequest,
    SenderAccountCreate,
    SenderAccountUpdate,
    TestEmailRequest,
)
from app.services.mailer import (
    EMAIL_LOGO_CID,
    EffectiveEmailConfig,
    get_email_logo_bytes,
    get_email_logo_data_uri,
    get_sender_pool_summary,
    is_valid_email,
    lookup_lead_original_sender_id,
    record_sender_dispatch,
    render_outreach_email_html,
    render_test_email_html,
    resolve_email_config,
    safe_domain_slug,
    select_next_sender,
    send_email_message,
    sender_account_to_config,
)
from app.services.reporter import generate_audit_pdf

router = APIRouter(tags=["email"])


def get_or_create_email_settings(db: Session) -> EmailSettings:
    """Return singleton outbound email settings row."""
    row = db.get(EmailSettings, 1)
    if row is None:
        row = EmailSettings(id=1)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def _serialize_email_settings(cfg: EffectiveEmailConfig) -> dict[str, Any]:
    from_display = f"{cfg.from_name} <{cfg.from_email}>" if cfg.from_email else cfg.from_name
    return {
        "provider": cfg.provider,
        "smtp_host": cfg.smtp_host,
        "smtp_port": cfg.smtp_port,
        "smtp_username": cfg.smtp_username,
        "smtp_use_tls": cfg.smtp_use_tls,
        "has_smtp_password": bool(cfg.smtp_password),
        "has_resend_api_key": bool(cfg.resend_api_key),
        "from_name": cfg.from_name,
        "from_email": cfg.from_email,
        "reply_to_email": cfg.reply_to_email,
        "attach_pdf_default": cfg.attach_pdf_default,
        "configured": cfg.configured,
        "active_source": cfg.active_source,
        "missing_fields": cfg.missing_fields,
        "from_display": from_display,
    }


def _serialize_log(log: EmailLog) -> dict[str, Any]:
    return {
        "id": log.id,
        "lead_id": log.lead_id,
        "audit_id": log.audit_id,
        "company_name": log.company_name,
        "to_email": log.to_email,
        "subject": log.subject,
        "provider": log.provider,
        "status": log.status,
        "attached_pdf": bool(log.attached_pdf),
        "message_id": log.message_id,
        "error_message": log.error_message,
        "sent_at": log.sent_at.isoformat() if log.sent_at else "",
    }


def _build_lead_email_artifacts(
    lead: Lead,
    payload: LeadEmailRequest,
    ws: WorkspaceSettings,
    cfg: EffectiveEmailConfig,
    db: Session,
    *,
    for_preview: bool = False,
) -> dict[str, Any]:
    """Assemble subject, plain text, branded HTML, and audit metadata for a lead email."""
    audit: AuditReport | None = db.get(AuditReport, lead.audit_id) if lead.audit_id else None
    audit_data: dict[str, Any] | None = None
    if audit is not None:
        try:
            audit_data = json.loads(audit.report_json)
        except Exception:
            audit_data = None

    domain = (audit.domain if audit else "") or lead.website_url
    subject = (payload.subject or lead.outreach_subject or f"Website Health Audit for {domain}").strip()
    body = (payload.body or lead.outreach_body or "").strip()
    to_email = (payload.to_email or lead.contact_email or "").strip()

    plan = PLANS.get(ws.plan_id, PLANS["free"])
    use_wl = bool(plan.white_label_pdf)
    brand_name = (cfg.from_name or ws.agency_name) if use_wl else "AuditForge"
    brand_tagline = ws.agency_tagline if use_wl else "Website Performance, SEO & Conversion Audit"
    brand_email = (cfg.reply_to_email or cfg.from_email or ws.agency_email) if use_wl else "hello@auditforge.app"
    brand_website = ws.agency_website if use_wl else settings.APP_URL
    brand_accent = ws.accent_color if use_wl else "#0F766E"

    will_attach_pdf = bool(payload.attach_pdf and audit is not None and audit_data is not None)
    pdf_filename = f"audit-{safe_domain_slug(domain)}.pdf" if will_attach_pdf else ""

    base_url = settings.APP_URL.rstrip("/")
    report_url = f"{base_url}/report/{audit.id}" if audit is not None else ""
    proposal_url = f"{base_url}/proposal/{audit.id}" if audit is not None else ""

    logo_src = (
        get_email_logo_data_uri()
        if for_preview
        else (f"cid:{EMAIL_LOGO_CID}" if get_email_logo_bytes() else "")
    )

    html_body = render_outreach_email_html(
        subject=subject,
        body=body,
        company_name=lead.company_name,
        domain=domain,
        niche=lead.niche,
        audit_data=audit_data,
        agency_name=brand_name,
        agency_tagline=brand_tagline,
        agency_email=brand_email,
        agency_website=brand_website,
        accent_color=brand_accent,
        attach_pdf=will_attach_pdf,
        pdf_filename=pdf_filename,
        report_url=report_url,
        proposal_url=proposal_url,
        reply_to_email=cfg.reply_to_email or brand_email,
        channel=payload.channel,
        logo_src=logo_src,
    )

    return {
        "audit": audit,
        "audit_data": audit_data,
        "domain": domain,
        "to_email": to_email,
        "subject": subject,
        "plain_text": body,
        "html_body": html_body,
        "will_attach_pdf": will_attach_pdf,
        "pdf_filename": pdf_filename,
        "white_label": use_wl,
    }


def _sync_autopilot_pool_capacity(db: Session, ws: WorkspaceSettings) -> None:
    """Keep Autopilot daily limit synced upward when user adds/activates more sender inboxes."""
    pool = get_sender_pool_summary(db, ws)
    ap_cfg = db.get(AutopilotConfig, 1)
    if ap_cfg is not None and pool["total_daily_capacity"] > 0:
        ap_cfg.daily_email_limit = min(200, int(pool["total_daily_capacity"]))
        db.commit()


@router.get("/api/email/settings")
def get_email_settings(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return masked outbound email configuration & Multi-Sender Pool readiness status."""
    ws = get_or_create_workspace_settings(db)
    row = get_or_create_email_settings(db)
    cfg = resolve_email_config(row, ws)
    pool = get_sender_pool_summary(db, ws)
    data = _serialize_email_settings(cfg)
    data["pool_active_count"] = pool["active_count"]
    data["pool_daily_capacity"] = pool["total_daily_capacity"]
    if pool["configured"]:
        data["configured"] = True
    return data


@router.put("/api/email/settings")
def update_email_settings(
    payload: EmailSettingsUpdate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Save primary SMTP or Resend outbound email configuration (preserves stored secrets if left blank)."""
    ws = get_or_create_workspace_settings(db)
    row = get_or_create_email_settings(db)

    row.provider = payload.provider
    row.smtp_host = payload.smtp_host.strip()
    row.smtp_port = payload.smtp_port
    row.smtp_username = payload.smtp_username.strip()
    row.smtp_use_tls = payload.smtp_use_tls
    row.from_name = payload.from_name.strip()
    row.from_email = payload.from_email.strip()
    row.reply_to_email = payload.reply_to_email.strip()
    row.attach_pdf_default = payload.attach_pdf_default

    if payload.smtp_password is not None and payload.smtp_password.strip():
        row.smtp_password = payload.smtp_password.strip()
    if payload.resend_api_key is not None and payload.resend_api_key.strip():
        row.resend_api_key = payload.resend_api_key.strip()

    # Keep the primary SenderAccount synced if only 1 account exists in pool
    existing_senders = list(db.scalars(select(SenderAccount).order_by(SenderAccount.created_at)).all())
    if len(existing_senders) == 1:
        primary = existing_senders[0]
        primary.provider = row.provider
        primary.smtp_host = row.smtp_host
        primary.smtp_port = row.smtp_port
        primary.smtp_username = row.smtp_username
        primary.smtp_password = row.smtp_password
        primary.smtp_use_tls = row.smtp_use_tls
        primary.api_key = row.resend_api_key if row.provider == "resend" else primary.api_key
        primary.from_name = row.from_name
        primary.from_email = row.from_email
        primary.reply_to_email = row.reply_to_email

    db.commit()
    db.refresh(row)
    cfg = resolve_email_config(row, ws)
    return _serialize_email_settings(cfg)


# --- Multi-Sender Inbox Rotation Pool Endpoints ---


@router.get("/api/email/senders")
def list_sender_accounts(db: Session = Depends(get_db)) -> dict[str, Any]:
    """List all sender accounts in the Multi-Sender Rotation Pool with live 24h usage."""
    ws = get_or_create_workspace_settings(db)
    return get_sender_pool_summary(db, ws)


@router.post("/api/email/senders")
def create_sender_account(
    payload: SenderAccountCreate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Add a new Gmail, Custom SMTP, Brevo API, or Resend API inbox to the rotation pool."""
    ws = get_or_create_workspace_settings(db)
    from_email = payload.from_email.strip() or (
        payload.smtp_username.strip() if is_valid_email(payload.smtp_username) else ""
    )
    if not is_valid_email(from_email):
        raise HTTPException(status_code=400, detail="Please enter a valid Sender Email address.")

    reply_to = payload.reply_to_email.strip() or from_email
    label = payload.label.strip() or (
        f"Gmail · {from_email.split('@')[0]}"
        if "gmail.com" in from_email.lower()
        else f"{payload.provider.upper()} · {from_email}"
    )

    acc = SenderAccount(
        label=label,
        provider=payload.provider,
        smtp_host=payload.smtp_host.strip() or "smtp.gmail.com",
        smtp_port=payload.smtp_port,
        smtp_username=payload.smtp_username.strip() or from_email,
        smtp_password=payload.smtp_password.strip(),
        smtp_use_tls=payload.smtp_use_tls,
        api_key=payload.api_key.strip(),
        from_name=payload.from_name.strip() or ws.agency_name,
        from_email=from_email,
        reply_to_email=reply_to,
        daily_limit=payload.daily_limit,
        is_active=payload.is_active,
    )
    cfg = sender_account_to_config(acc, ws)
    if not cfg.configured:
        raise HTTPException(
            status_code=400,
            detail=f"Missing required credentials for {payload.provider.upper()}: {', '.join(cfg.missing_fields)}.",
        )

    db.add(acc)
    db.commit()
    db.refresh(acc)
    _sync_autopilot_pool_capacity(db, ws)
    return {
        "created_id": acc.id,
        "pool": get_sender_pool_summary(db, ws),
    }


@router.patch("/api/email/senders/{sender_id}")
def update_sender_account(
    sender_id: str,
    payload: SenderAccountUpdate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Toggle a sender account active/paused, change its daily limit, or update credentials."""
    acc = db.get(SenderAccount, sender_id)
    if acc is None:
        raise HTTPException(status_code=404, detail="Sender account not found.")

    ws = get_or_create_workspace_settings(db)
    data = payload.model_dump(exclude_unset=True)
    for secret_key in ("smtp_password", "api_key"):
        if secret_key in data and not (data[secret_key] or "").strip():
            data.pop(secret_key)
    for k, v in data.items():
        if hasattr(acc, k):
            setattr(acc, k, v.strip() if isinstance(v, str) else v)

    db.commit()
    db.refresh(acc)
    _sync_autopilot_pool_capacity(db, ws)
    return get_sender_pool_summary(db, ws)


@router.post("/api/email/senders/{sender_id}/test")
def test_sender_account(
    sender_id: str,
    payload: TestEmailRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Send a styled white-label test email specifically from this sender account."""
    acc = db.get(SenderAccount, sender_id)
    if acc is None:
        raise HTTPException(status_code=404, detail="Sender account not found.")

    to_email = payload.to_email.strip()
    if not is_valid_email(to_email):
        raise HTTPException(status_code=400, detail="Please enter a valid recipient email address.")

    ws = get_or_create_workspace_settings(db)
    cfg = sender_account_to_config(acc, ws)
    if not cfg.configured:
        raise HTTPException(
            status_code=400,
            detail=f"Sender '{acc.label}' is missing: {', '.join(cfg.missing_fields)}.",
        )

    subject, plain_text, html_body = render_test_email_html(
        cfg=cfg, ws=ws, recipient_email=to_email
    )
    try:
        msg_id = send_email_message(
            cfg,
            to_email=to_email,
            subject=subject,
            plain_text=plain_text,
            html_body=html_body,
        )
    except Exception as exc:
        acc.last_error = str(exc)[:400]
        db.add(
            EmailLog(
                company_name=f"Test ({acc.label})",
                to_email=to_email,
                subject=subject,
                provider=cfg.provider,
                status="failed",
                attached_pdf=False,
                error_message=str(exc),
            )
        )
        db.commit()
        raise HTTPException(status_code=502, detail=str(exc))

    acc.last_error = ""
    log = EmailLog(
        company_name=f"Test ({acc.label})",
        to_email=to_email,
        subject=subject,
        provider=cfg.provider,
        status="sent",
        attached_pdf=False,
        message_id=msg_id,
    )
    db.add(log)
    db.commit()
    return {
        "ok": True,
        "sender_id": acc.id,
        "sender_label": acc.label,
        "from_email": cfg.from_email,
        "to_email": to_email,
        "message": f"Test email sent from {acc.label} ({cfg.from_email}) to {to_email}!",
    }


@router.delete("/api/email/senders/{sender_id}")
def delete_sender_account(sender_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Remove a sender account from the rotation pool."""
    acc = db.get(SenderAccount, sender_id)
    if acc is None:
        raise HTTPException(status_code=404, detail="Sender account not found.")
    ws = get_or_create_workspace_settings(db)
    db.delete(acc)
    db.commit()
    _sync_autopilot_pool_capacity(db, ws)
    return get_sender_pool_summary(db, ws)


@router.get("/api/email/logs")
def list_email_logs(
    lead_id: str | None = None,
    limit: int = 30,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Return recent sent/failed email logs, optionally filtered by lead_id."""
    safe_limit = max(1, min(limit, 100))
    stmt = select(EmailLog).order_by(desc(EmailLog.sent_at)).limit(safe_limit)
    if lead_id:
        stmt = stmt.where(EmailLog.lead_id == lead_id)
    rows = db.scalars(stmt).all()
    return [_serialize_log(r) for r in rows]


@router.post("/api/email/test")
def send_test_email(payload: TestEmailRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Send a styled white-label test email to verify SMTP / Resend delivery."""
    to_email = payload.to_email.strip()
    if not is_valid_email(to_email):
        raise HTTPException(status_code=400, detail="Please enter a valid recipient email address.")

    ws = get_or_create_workspace_settings(db)
    row = get_or_create_email_settings(db)
    cfg = resolve_email_config(row, ws)
    if not cfg.configured:
        missing = ", ".join(cfg.missing_fields) or "credentials"
        raise HTTPException(
            status_code=400,
            detail=f"Email sender is not configured yet (missing: {missing}). Save your SMTP or Resend credentials first.",
        )

    subject, plain_text, html_body = render_test_email_html(
        cfg=cfg, ws=ws, recipient_email=to_email
    )

    try:
        msg_id = send_email_message(
            cfg,
            to_email=to_email,
            subject=subject,
            plain_text=plain_text,
            html_body=html_body,
        )
    except Exception as exc:
        log = EmailLog(
            company_name="Test Delivery",
            to_email=to_email,
            subject=subject,
            provider=cfg.provider,
            status="failed",
            attached_pdf=False,
            error_message=str(exc),
        )
        db.add(log)
        db.commit()
        raise HTTPException(status_code=502, detail=str(exc))

    log = EmailLog(
        company_name="Test Delivery",
        to_email=to_email,
        subject=subject,
        provider=cfg.provider,
        status="sent",
        attached_pdf=False,
        message_id=msg_id,
    )
    db.add(log)
    db.commit()
    db.refresh(log)

    return {
        "ok": True,
        "provider": cfg.provider,
        "to_email": to_email,
        "subject": subject,
        "message_id": msg_id,
        "log_id": log.id,
        "message": f"Styled test email sent to {to_email} via {cfg.provider.upper()}! Check your inbox.",
    }


@router.post("/api/leads/{lead_id}/email-preview")
def preview_lead_email(
    lead_id: str,
    payload: LeadEmailRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Render a live preview of the styled white-label HTML email for a lead before sending."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found.")

    ws = get_or_create_workspace_settings(db)
    row = get_or_create_email_settings(db)
    cfg = resolve_email_config(row, ws)
    art = _build_lead_email_artifacts(lead, payload, ws, cfg, db, for_preview=True)

    from_display = (
        f"{cfg.from_name} <{cfg.from_email}>"
        if cfg.from_email
        else f"{ws.agency_name} <{ws.agency_email}>"
    )
    return {
        "lead_id": lead.id,
        "company_name": lead.company_name,
        "from_display": from_display,
        "to_email": art["to_email"],
        "subject": art["subject"],
        "html": art["html_body"],
        "plain_text": art["plain_text"],
        "attached_pdf": art["will_attach_pdf"],
        "pdf_filename": art["pdf_filename"],
        "has_audit": art["audit"] is not None,
        "email_configured": cfg.configured,
        "provider": cfg.provider,
        "missing_fields": cfg.missing_fields,
    }


@router.post("/api/leads/{lead_id}/send-email")
def send_lead_email(
    lead_id: str,
    payload: LeadEmailRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Send the styled white-label HTML outreach email (with optional PDF report) directly to a prospect."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found.")

    ws = get_or_create_workspace_settings(db)
    preferred_sid = lookup_lead_original_sender_id(db, lead.id) if payload.channel == "followup_email" else None
    try:
        cfg, sender_acc = select_next_sender(
            db, ws, preferred_sender_id=preferred_sid, enforce_per_sender_limit=True
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    art = _build_lead_email_artifacts(lead, payload, ws, cfg, db, for_preview=False)

    to_email = art["to_email"]
    if not is_valid_email(to_email):
        raise HTTPException(
            status_code=400,
            detail="Please enter a valid Prospect Email address before sending (e.g. info@company.com).",
        )
    if not art["subject"]:
        raise HTTPException(status_code=400, detail="Email Subject cannot be empty.")
    if not art["plain_text"]:
        raise HTTPException(status_code=400, detail="Email Body cannot be empty.")

    # Persist latest contact email / deal value / cold pitch edits onto the lead
    lead.contact_email = to_email
    if payload.deal_value_usd is not None:
        lead.estimated_value_usd = payload.deal_value_usd
    if payload.channel == "cold_email":
        lead.outreach_subject = art["subject"]
        lead.outreach_body = art["plain_text"]
    db.commit()

    if not cfg.configured:
        missing = ", ".join(cfg.missing_fields) or "SMTP / Resend credentials"
        raise HTTPException(
            status_code=400,
            detail=(
                f"Email sender is not configured yet (missing: {missing}). "
                "Open White-Label & Plans -> Outbound Email Delivery to connect Gmail, SMTP, or Resend."
            ),
        )

    pdf_bytes: bytes | None = None
    if art["will_attach_pdf"] and art["audit_data"] is not None:
        pdf_bytes = generate_audit_pdf(
            art["audit_data"],
            white_label=art["white_label"],
            agency_name=ws.agency_name,
            agency_tagline=ws.agency_tagline,
            agency_email=ws.agency_email,
            agency_website=ws.agency_website,
            accent_color=ws.accent_color,
        )

    try:
        msg_id = send_email_message(
            cfg,
            to_email=to_email,
            subject=art["subject"],
            plain_text=art["plain_text"],
            html_body=art["html_body"],
            pdf_bytes=pdf_bytes,
            pdf_filename=art["pdf_filename"],
        )
    except Exception as exc:
        fail_log = EmailLog(
            lead_id=lead.id,
            audit_id=lead.audit_id,
            company_name=lead.company_name,
            to_email=to_email,
            subject=art["subject"],
            provider=cfg.provider,
            status="failed",
            attached_pdf=bool(pdf_bytes),
            error_message=str(exc),
        )
        db.add(fail_log)
        db.commit()
        db.refresh(fail_log)
        record_sender_dispatch(
            db,
            sender_acc,
            lead_id=lead.id,
            email_log_id=fail_log.id,
            from_email=cfg.from_email,
            to_email=to_email,
            status="failed",
            error_message=str(exc),
        )
        raise HTTPException(status_code=502, detail=str(exc))

    # Automatically advance stage from "new" -> "audit_sent"
    if lead.stage == "new":
        lead.stage = "audit_sent"

    sent_log = EmailLog(
        lead_id=lead.id,
        audit_id=lead.audit_id,
        company_name=lead.company_name,
        to_email=to_email,
        subject=art["subject"],
        provider=cfg.provider,
        status="sent",
        attached_pdf=bool(pdf_bytes),
        message_id=msg_id,
    )
    db.add(sent_log)
    db.commit()
    db.refresh(sent_log)
    db.refresh(lead)
    record_sender_dispatch(
        db,
        sender_acc,
        lead_id=lead.id,
        email_log_id=sent_log.id,
        from_email=cfg.from_email,
        to_email=to_email,
        status="sent",
    )

    pdf_note = f" with {art['pdf_filename']} attached" if pdf_bytes else ""
    sender_note = f" via {cfg.sender_label}" if cfg.sender_label else ""
    return {
        "ok": True,
        "status": "sent",
        "provider": cfg.provider,
        "from_email": cfg.from_email,
        "sender_label": cfg.sender_label,
        "to_email": to_email,
        "subject": art["subject"],
        "attached_pdf": bool(pdf_bytes),
        "pdf_filename": art["pdf_filename"] if pdf_bytes else "",
        "lead_stage": lead.stage,
        "message_id": msg_id,
        "log_id": sent_log.id,
        "sent_at": sent_log.sent_at.isoformat() if sent_log.sent_at else "",
        "message": f"Styled audit email sent to {to_email}{sender_note}{pdf_note}!",
    }
