"""ORM models for AuditForge."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class WorkspaceSettings(Base):
    """White-label agency branding and active subscription tier."""

    __tablename__ = "workspace_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    plan_id: Mapped[str] = mapped_column(String(32), default="agency")
    billing_provider: Mapped[str] = mapped_column(String(32), default="mock")
    agency_name: Mapped[str] = mapped_column(String(120), default="AuditForge Studio")
    agency_tagline: Mapped[str] = mapped_column(
        String(200), default="High-Converting Web Engineering & Technical SEO"
    )
    agency_email: Mapped[str] = mapped_column(String(160), default="hello@yourstudio.com")
    agency_website: Mapped[str] = mapped_column(String(200), default="https://yourstudio.com")
    accent_color: Mapped[str] = mapped_column(String(16), default="#0F766E")
    default_offer_price_usd: Mapped[int] = mapped_column(Integer, default=1200)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class User(Base):
    """SaaS user account for multi-tenant deployment."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(180), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(256))
    plan_id: Mapped[str] = mapped_column(String(32), default="free")
    api_token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditReport(Base):
    """Stored website audit report with structured metrics and issues JSON."""

    __tablename__ = "audit_reports"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    url: Mapped[str] = mapped_column(String(500), index=True)
    domain: Mapped[str] = mapped_column(String(255), index=True)
    status: Mapped[str] = mapped_column(String(32), default="completed")
    mode: Mapped[str] = mapped_column(String(32), default="live")
    http_status: Mapped[int] = mapped_column(Integer, default=200)
    ttfb_ms: Mapped[float] = mapped_column(Float, default=0.0)
    total_time_ms: Mapped[float] = mapped_column(Float, default=0.0)
    page_size_kb: Mapped[float] = mapped_column(Float, default=0.0)

    overall_score: Mapped[int] = mapped_column(Integer, default=0)
    seo_score: Mapped[int] = mapped_column(Integer, default=0)
    performance_score: Mapped[int] = mapped_column(Integer, default=0)
    security_score: Mapped[int] = mapped_column(Integer, default=0)
    ux_score: Mapped[int] = mapped_column(Integer, default=0)
    opportunity_score: Mapped[int] = mapped_column(Integer, default=0)

    page_title: Mapped[str] = mapped_column(String(300), default="")
    critical_count: Mapped[int] = mapped_column(Integer, default=0)
    warning_count: Mapped[int] = mapped_column(Integer, default=0)
    passed_count: Mapped[int] = mapped_column(Integer, default=0)

    report_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    leads: Mapped[list["Lead"]] = relationship("Lead", back_populates="audit")


class Lead(Base):
    """B2B outbound prospect tracked in the sales CRM pipeline."""

    __tablename__ = "leads"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    company_name: Mapped[str] = mapped_column(String(180))
    website_url: Mapped[str] = mapped_column(String(500), index=True)
    contact_email: Mapped[str] = mapped_column(String(180), default="")
    niche: Mapped[str] = mapped_column(String(120), default="Small Business")
    stage: Mapped[str] = mapped_column(String(32), default="new", index=True)
    estimated_value_usd: Mapped[int] = mapped_column(Integer, default=1200)
    opportunity_score: Mapped[int] = mapped_column(Integer, default=0)
    overall_site_score: Mapped[int] = mapped_column(Integer, default=0)
    audit_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("audit_reports.id", ondelete="SET NULL"), nullable=True
    )
    outreach_subject: Mapped[str] = mapped_column(String(300), default="")
    outreach_body: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    audit: Mapped[AuditReport | None] = relationship("AuditReport", back_populates="leads")


class MonitoredSite(Base):
    """Client or competitor site monitored for score regressions and uptime."""

    __tablename__ = "monitored_sites"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    label: Mapped[str] = mapped_column(String(140))
    url: Mapped[str] = mapped_column(String(500), unique=True)
    client_type: Mapped[str] = mapped_column(String(32), default="client")
    monthly_retainer_usd: Mapped[int] = mapped_column(Integer, default=79)
    last_score: Mapped[int] = mapped_column(Integer, default=0)
    previous_score: Mapped[int] = mapped_column(Integer, default=0)
    score_delta: Mapped[int] = mapped_column(Integer, default=0)
    last_http_status: Mapped[int] = mapped_column(Integer, default=0)
    last_audit_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    alert_message: Mapped[str] = mapped_column(String(300), default="")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PaymentTransaction(Base):
    """Recorded SaaS checkout sessions and verified webhook payments."""

    __tablename__ = "payment_transactions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    plan_id: Mapped[str] = mapped_column(String(32))
    customer_email: Mapped[str] = mapped_column(String(180), default="")
    amount_usd: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(16), default="USD")
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    external_id: Mapped[str] = mapped_column(String(140), default="", index=True)
    checkout_url: Mapped[str] = mapped_column(String(500), default="")
    raw_payload: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class EmailSettings(Base):
    """Outbound SMTP / Resend email delivery settings (singleton id=1)."""

    __tablename__ = "email_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    provider: Mapped[str] = mapped_column(String(32), default="smtp")  # smtp | resend
    smtp_host: Mapped[str] = mapped_column(String(200), default="")
    smtp_port: Mapped[int] = mapped_column(Integer, default=587)
    smtp_username: Mapped[str] = mapped_column(String(200), default="")
    smtp_password: Mapped[str] = mapped_column(String(300), default="")
    smtp_use_tls: Mapped[bool] = mapped_column(Boolean, default=True)
    resend_api_key: Mapped[str] = mapped_column(String(300), default="")
    from_name: Mapped[str] = mapped_column(String(140), default="")
    from_email: Mapped[str] = mapped_column(String(180), default="")
    reply_to_email: Mapped[str] = mapped_column(String(180), default="")
    attach_pdf_default: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class EmailLog(Base):
    """Audit trail of outreach and test emails sent from AuditForge."""

    __tablename__ = "email_logs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    lead_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    audit_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    company_name: Mapped[str] = mapped_column(String(180), default="")
    to_email: Mapped[str] = mapped_column(String(180), index=True)
    subject: Mapped[str] = mapped_column(String(300), default="")
    provider: Mapped[str] = mapped_column(String(32), default="smtp")
    status: Mapped[str] = mapped_column(String(32), default="sent", index=True)  # sent | failed
    attached_pdf: Mapped[bool] = mapped_column(Boolean, default=False)
    message_id: Mapped[str] = mapped_column(String(200), default="")
    error_message: Mapped[str] = mapped_column(Text, default="")
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class AutopilotConfig(Base):
    """Autonomous discovery, qualification, timezone-aware outreach & follow-up settings (singleton id=1)."""

    __tablename__ = "autopilot_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    mode: Mapped[str] = mapped_column(String(32), default="full_auto")  # full_auto | queue_only
    daily_email_limit: Mapped[int] = mapped_column(Integer, default=12)
    min_delay_minutes: Mapped[int] = mapped_column(Integer, default=6)
    max_site_score: Mapped[int] = mapped_column(Integer, default=78)
    min_site_score: Mapped[int] = mapped_column(Integer, default=10)
    respect_business_hours: Mapped[bool] = mapped_column(Boolean, default=True)
    allow_weekends: Mapped[bool] = mapped_column(Boolean, default=False)
    business_start_hour: Mapped[int] = mapped_column(Integer, default=9)
    business_end_hour: Mapped[int] = mapped_column(Integer, default=17)
    auto_followup_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    followup_after_days: Mapped[int] = mapped_column(Integer, default=3)
    imap_reply_check_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    imap_host: Mapped[str] = mapped_column(String(200), default="imap.gmail.com")
    imap_port: Mapped[int] = mapped_column(Integer, default=993)
    attach_pdf: Mapped[bool] = mapped_column(Boolean, default=True)
    target_niches_json: Mapped[str] = mapped_column(
        Text,
        default='["dental","medspa","law_firm","hotels_resorts","real_estate","roofing_hvac","vet_clinic","architecture_design","car_dealerships","accounting_tax"]',
    )
    target_cities_json: Mapped[str] = mapped_column(
        Text,
        default='["Austin, TX","Miami, FL","New York, NY","Denver, CO","London, UK","Manchester, UK","Toronto, CA","Vancouver, CA","Dubai, UAE","Sydney, AU","Dublin, IE"]',
    )
    cursor_index: Mapped[int] = mapped_column(Integer, default=0)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_email_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_reply_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status_message: Mapped[str] = mapped_column(String(300), default="Paused — flip the switch to start 24/7 autonomous prospecting.")
    total_discovered: Mapped[int] = mapped_column(Integer, default=0)
    total_emails_sent: Mapped[int] = mapped_column(Integer, default=0)
    total_followups_sent: Mapped[int] = mapped_column(Integer, default=0)
    total_replies_detected: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AutopilotEvent(Base):
    """Live chronological activity log for every Autopilot discovery, send, skip, and reply."""

    __tablename__ = "autopilot_events"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    event_type: Mapped[str] = mapped_column(String(32), default="info", index=True)
    title: Mapped[str] = mapped_column(String(220), default="")
    details: Mapped[str] = mapped_column(Text, default="")
    lead_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    city: Mapped[str] = mapped_column(String(120), default="")
    niche: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class SenderAccount(Base):
    """Individual outbound email inbox in the Multi-Sender Rotation Pool (Gmail, SMTP, Brevo, Resend)."""

    __tablename__ = "sender_accounts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    label: Mapped[str] = mapped_column(String(120), default="Gmail Sender")
    provider: Mapped[str] = mapped_column(String(32), default="smtp")  # smtp | resend | brevo
    smtp_host: Mapped[str] = mapped_column(String(200), default="smtp.gmail.com")
    smtp_port: Mapped[int] = mapped_column(Integer, default=465)
    smtp_username: Mapped[str] = mapped_column(String(200), default="")
    smtp_password: Mapped[str] = mapped_column(String(300), default="")
    smtp_use_tls: Mapped[bool] = mapped_column(Boolean, default=True)
    api_key: Mapped[str] = mapped_column(String(300), default="")
    from_name: Mapped[str] = mapped_column(String(140), default="")
    from_email: Mapped[str] = mapped_column(String(180), default="", index=True)
    reply_to_email: Mapped[str] = mapped_column(String(180), default="")
    daily_limit: Mapped[int] = mapped_column(Integer, default=12)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    total_sent: Mapped[int] = mapped_column(Integer, default=0)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SenderDispatch(Base):
    """Per-sender dispatch ledger for accurate 24h inbox caps and Day-3 follow-up thread pinning."""

    __tablename__ = "sender_dispatches"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    sender_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("sender_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    lead_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    email_log_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    from_email: Mapped[str] = mapped_column(String(180), default="")
    to_email: Mapped[str] = mapped_column(String(180), default="")
    status: Mapped[str] = mapped_column(String(32), default="sent", index=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
