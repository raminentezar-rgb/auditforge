"""Pydantic schemas for AuditForge API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AuditRequest(BaseModel):
    url: str = Field(..., min_length=3, max_length=500, description="Website URL or domain to audit")
    demo_mode: bool = Field(
        default=False,
        description="If true, runs deterministic local HTML audit sample without outbound network",
    )
    sample_profile: str = Field(
        default="local_clinic",
        description="Built-in sample profile for instant demo: local_clinic, saas_startup, ecommerce_store",
    )


class BatchAuditRequest(BaseModel):
    urls: list[str] = Field(..., min_length=1, max_length=100)
    niche: str = Field(default="Local Business", max_length=120)
    auto_create_leads: bool = Field(default=True)
    demo_mode: bool = Field(default=False)


class AuditSummary(BaseModel):
    id: str
    url: str
    domain: str
    mode: str
    http_status: int
    ttfb_ms: float
    total_time_ms: float
    page_size_kb: float
    overall_score: int
    seo_score: int
    performance_score: int
    security_score: int
    ux_score: int
    opportunity_score: int
    page_title: str
    critical_count: int
    warning_count: int
    passed_count: int
    created_at: datetime


class AuditDetail(AuditSummary):
    details: dict[str, Any]


class LeadCreate(BaseModel):
    company_name: str = Field(..., min_length=1, max_length=180)
    website_url: str = Field(..., min_length=3, max_length=500)
    contact_email: str = Field(default="", max_length=180)
    niche: str = Field(default="Small Business", max_length=120)
    estimated_value_usd: int = Field(default=1200, ge=0, le=100000)
    audit_id: str | None = None
    notes: str = ""


class LeadUpdate(BaseModel):
    company_name: str | None = None
    contact_email: str | None = None
    niche: str | None = None
    stage: str | None = Field(
        default=None,
        pattern="^(new|audit_sent|replied|proposal|won|lost)$",
    )
    estimated_value_usd: int | None = Field(default=None, ge=0, le=100000)
    outreach_subject: str | None = None
    outreach_body: str | None = None
    notes: str | None = None


class LeadOut(BaseModel):
    id: str
    company_name: str
    website_url: str
    contact_email: str
    niche: str
    stage: str
    estimated_value_usd: int
    opportunity_score: int
    overall_site_score: int
    audit_id: str | None
    outreach_subject: str
    outreach_body: str
    notes: str
    created_at: datetime
    updated_at: datetime


class MonitorCreate(BaseModel):
    label: str = Field(..., min_length=1, max_length=140)
    url: str = Field(..., min_length=3, max_length=500)
    client_type: str = Field(default="client", pattern="^(client|competitor)$")
    monthly_retainer_usd: int = Field(default=79, ge=0, le=50000)


class MonitorOut(BaseModel):
    id: str
    label: str
    url: str
    client_type: str
    monthly_retainer_usd: int
    last_score: int
    previous_score: int
    score_delta: int
    last_http_status: int
    last_audit_id: str | None
    alert_message: str
    last_checked_at: datetime | None
    created_at: datetime


class BrandingUpdate(BaseModel):
    agency_name: str | None = Field(default=None, max_length=120)
    agency_tagline: str | None = Field(default=None, max_length=200)
    agency_email: str | None = Field(default=None, max_length=160)
    agency_website: str | None = Field(default=None, max_length=200)
    accent_color: str | None = Field(default=None, pattern="^#[0-9A-Fa-f]{6}$")
    default_offer_price_usd: int | None = Field(default=None, ge=100, le=50000)


class PlanSwitchRequest(BaseModel):
    plan_id: str = Field(..., pattern="^(free|pro|agency)$")
    billing_provider: str | None = Field(
        default=None, pattern="^(mock|stripe|lemonsqueezy|paddle|crypto)$"
    )


class CheckoutRequest(BaseModel):
    plan_id: str = Field(..., pattern="^(pro|agency)$")
    provider: str = Field(default="mock", pattern="^(mock|stripe|lemonsqueezy|paddle|crypto)$")
    customer_email: str = Field(default="founder@example.com")


class UserRegister(BaseModel):
    email: str = Field(..., min_length=5, max_length=180)
    full_name: str = Field(..., min_length=2, max_length=120)
    password: str = Field(..., min_length=6, max_length=128)


class UserLogin(BaseModel):
    email: str
    password: str


class ProspectDiscoverRequest(BaseModel):
    niche: str = Field(default="dental", min_length=2, max_length=120)
    location: str = Field(default="Austin, TX", min_length=2, max_length=120)
    limit: int = Field(default=10, ge=1, le=30)
    provider: str = Field(
        default="auto",
        pattern="^(auto|osm|serper|google_places|demo)$",
    )
    enrich_contacts: bool = Field(default=True)
    demo_mode: bool = Field(default=False)


class ProspectEnrichRequest(BaseModel):
    url: str = Field(..., min_length=3, max_length=500)


class ProspectCandidateInput(BaseModel):
    company_name: str = Field(default="", max_length=180)
    website_url: str = Field(..., min_length=3, max_length=500)
    contact_email: str = Field(default="", max_length=180)
    phone: str = Field(default="", max_length=80)
    location: str = Field(default="", max_length=120)
    niche: str = Field(default="", max_length=120)
    tech_stack: list[str] = Field(default_factory=list)
    redesign_signals: list[str] = Field(default_factory=list)
    estimated_deal_usd: int = Field(default=1200, ge=0, le=100000)


class ProspectImportRequest(BaseModel):
    prospects: list[ProspectCandidateInput] = Field(..., min_length=1, max_length=100)
    niche: str = Field(default="Local Business", max_length=120)
    demo_mode: bool = Field(default=False)


class EmailSettingsUpdate(BaseModel):
    provider: str = Field(default="smtp", pattern="^(smtp|resend)$")
    smtp_host: str = Field(default="", max_length=200)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = Field(default="", max_length=200)
    smtp_password: str | None = Field(default=None, max_length=300)
    smtp_use_tls: bool = Field(default=True)
    resend_api_key: str | None = Field(default=None, max_length=300)
    from_name: str = Field(default="", max_length=140)
    from_email: str = Field(default="", max_length=180)
    reply_to_email: str = Field(default="", max_length=180)
    attach_pdf_default: bool = Field(default=True)


class LeadEmailRequest(BaseModel):
    to_email: str = Field(default="", max_length=180)
    subject: str = Field(default="", max_length=300)
    body: str = Field(default="", max_length=12000)
    attach_pdf: bool = Field(default=True)
    channel: str = Field(default="cold_email", pattern="^(cold_email|followup_email)$")
    deal_value_usd: int | None = Field(default=None, ge=0, le=100000)


class TestEmailRequest(BaseModel):
    to_email: str = Field(..., min_length=5, max_length=180)


class AutopilotConfigUpdate(BaseModel):
    enabled: bool | None = None
    mode: str | None = Field(default=None, pattern="^(full_auto|queue_only)$")
    daily_email_limit: int | None = Field(default=None, ge=1, le=200)
    min_delay_minutes: int | None = Field(default=None, ge=1, le=120)
    max_site_score: int | None = Field(default=None, ge=20, le=95)
    min_site_score: int | None = Field(default=None, ge=0, le=60)
    respect_business_hours: bool | None = None
    allow_weekends: bool | None = None
    business_start_hour: int | None = Field(default=None, ge=0, le=23)
    business_end_hour: int | None = Field(default=None, ge=1, le=24)
    auto_followup_enabled: bool | None = None
    followup_after_days: int | None = Field(default=None, ge=1, le=14)
    imap_reply_check_enabled: bool | None = None
    imap_host: str | None = Field(default=None, max_length=200)
    imap_port: int | None = Field(default=None, ge=1, le=65535)
    attach_pdf: bool | None = None
    target_niches: list[str] | None = None
    target_cities: list[str] | None = None


class AutopilotToggleRequest(BaseModel):
    enabled: bool


class AutopilotRunRequest(BaseModel):
    dry_run: bool = Field(default=False)
    ignore_business_hours: bool = Field(default=False)


class SenderAccountCreate(BaseModel):
    label: str = Field(default="", max_length=120)
    provider: str = Field(default="smtp", pattern="^(smtp|resend|brevo)$")
    smtp_host: str = Field(default="smtp.gmail.com", max_length=200)
    smtp_port: int = Field(default=465, ge=1, le=65535)
    smtp_username: str = Field(default="", max_length=200)
    smtp_password: str = Field(default="", max_length=300)
    smtp_use_tls: bool = Field(default=True)
    api_key: str = Field(default="", max_length=300)
    from_name: str = Field(default="", max_length=140)
    from_email: str = Field(default="", max_length=180)
    reply_to_email: str = Field(default="", max_length=180)
    daily_limit: int = Field(default=12, ge=1, le=300)
    is_active: bool = Field(default=True)


class SenderAccountUpdate(BaseModel):
    label: str | None = Field(default=None, max_length=120)
    provider: str | None = Field(default=None, pattern="^(smtp|resend|brevo)$")
    smtp_host: str | None = Field(default=None, max_length=200)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_username: str | None = Field(default=None, max_length=200)
    smtp_password: str | None = Field(default=None, max_length=300)
    smtp_use_tls: bool | None = None
    api_key: str | None = Field(default=None, max_length=300)
    from_name: str | None = Field(default=None, max_length=140)
    from_email: str | None = Field(default=None, max_length=180)
    reply_to_email: str | None = Field(default=None, max_length=180)
    daily_limit: int | None = Field(default=None, ge=1, le=300)
    is_active: bool | None = None
