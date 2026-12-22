"""Autonomous B2B prospecting, live qualification, timezone-aware outreach & IMAP reply engine."""

from __future__ import annotations

import asyncio
import email
import imaplib
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.auth import get_or_create_workspace_settings
from app.config import PLANS, settings
from app.database import SessionLocal
from app.models import (
    AuditReport,
    AutopilotConfig,
    AutopilotEvent,
    EmailLog,
    EmailSettings,
    Lead,
)
from app.services.auditor import run_website_audit
from app.services.mailer import (
    EMAIL_LOGO_CID,
    EffectiveEmailConfig,
    get_email_logo_bytes,
    get_sender_pool_summary,
    is_valid_email,
    lookup_lead_original_sender_id,
    record_sender_dispatch,
    render_outreach_email_html,
    render_personal_outreach_html,
    resolve_email_config,
    safe_domain_slug,
    select_next_sender,
    send_email_message,
    verify_email_domain_mx,
)
from app.services.outreach import (
    generate_multichannel_outreach,
    generate_outreach_pitch,
    infer_company_name,
)
from app.services.prospect_finder import NICHE_PRESETS, discover_prospects, is_non_target_domain
from app.services.reporter import generate_audit_pdf

logger = logging.getLogger("auditforge.autopilot")

_CYCLE_LOCK = asyncio.Lock()

DEFAULT_TARGET_NICHES: list[str] = [
    "dental",
    "medspa",
    "law_firm",
    "hotels_resorts",
    "real_estate",
    "roofing_hvac",
    "vet_clinic",
    "architecture_design",
    "car_dealerships",
    "accounting_tax",
]

_NICHE_ALIAS_MAP: dict[str, str] = {
    "hotel_resort": "hotels_resorts",
    "auto_dealer": "car_dealerships",
}

_FREE_MAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "protonmail.com",
    "proton.me",
}


def normalize_niche_id(raw_id: str) -> str:
    key = (raw_id or "").strip().lower()
    return _NICHE_ALIAS_MAP.get(key, key)


def format_niche_label(niche_id: str) -> str:
    norm = normalize_niche_id(niche_id)
    if norm in NICHE_PRESETS:
        return NICHE_PRESETS[norm].label
    return norm.replace("_", " ").strip().title() or "Local Business"


def _root_domain(host: str) -> str:
    parts = [p for p in (host or "").lower().removeprefix("www.").split(".") if p]
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "gov", "ac") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return host.lower()


def _email_belongs_to_business(email_addr: str, site_domain: str) -> bool:
    """Reject scraped third-party/developer emails whose domain does not match the audited business."""
    em = (email_addr or "").strip().lower()
    if "@" not in em:
        return False
    em_dom = em.split("@", 1)[1]
    if em_dom in _FREE_MAIL_DOMAINS:
        return True
    return _root_domain(em_dom) == _root_domain(site_domain)


def count_city_sends_today(db: Session, now_utc: datetime | None = None) -> dict[str, int]:
    """Count outreach emails dispatched per city in the last 24h for balanced global market pacing."""
    ref = _as_utc(now_utc) or _utcnow()
    cutoff = ref - timedelta(hours=24)
    events = db.scalars(
        select(AutopilotEvent).where(
            AutopilotEvent.event_type == "email_sent",
            AutopilotEvent.created_at >= cutoff,
        )
    ).all()
    counts: dict[str, int] = {}
    for ev in events:
        c = (ev.city or "").strip().lower()
        if c:
            counts[c] = counts.get(c, 0) + 1
    return counts


def compute_per_city_daily_cap(cfg: AutopilotConfig, cities: list[str]) -> int:
    """Balance daily quota across cities so morning markets leave half the daily quota for USA & Canada."""
    total_cap = max(1, int(cfg.daily_email_limit or 12))
    if len(cities) <= 1:
        return total_cap
    if len(cities) == 2:
        return max(4, (total_cap + 1) // 2)
    if len(cities) >= 6:
        # Cap each city at max 6/day so 4 morning/EU cities (Dubai/London/Manchester/Dublin = 24)
        # ALWAYS leave 24+ slots for USA & Canada when they wake up at 17:00 Turkey time!
        return max(4, min(6, max(4, total_cap // 6)))
    return max(4, min(10, total_cap // 3))

DEFAULT_TARGET_CITIES: list[str] = [
    "Austin, TX",
    "Miami, FL",
    "New York, NY",
    "Denver, CO",
    "London, UK",
    "Manchester, UK",
    "Toronto, CA",
    "Vancouver, CA",
    "Dubai, UAE",
    "Sydney, AU",
    "Dublin, IE",
]

GLOBAL_MARKET_PRESETS: list[dict[str, str]] = [
    {"city": "Austin, TX", "region": "USA Central", "tz": "America/Chicago"},
    {"city": "Miami, FL", "region": "USA East", "tz": "America/New_York"},
    {"city": "New York, NY", "region": "USA East", "tz": "America/New_York"},
    {"city": "Denver, CO", "region": "USA Mountain", "tz": "America/Denver"},
    {"city": "Los Angeles, CA", "region": "USA West", "tz": "America/Los_Angeles"},
    {"city": "Toronto, CA", "region": "Canada East", "tz": "America/Toronto"},
    {"city": "Vancouver, CA", "region": "Canada West", "tz": "America/Vancouver"},
    {"city": "London, UK", "region": "United Kingdom", "tz": "Europe/London"},
    {"city": "Manchester, UK", "region": "United Kingdom", "tz": "Europe/London"},
    {"city": "Dublin, IE", "region": "Ireland", "tz": "Europe/Dublin"},
    {"city": "Zurich, CH", "region": "Europe Central", "tz": "Europe/Zurich"},
    {"city": "Berlin, DE", "region": "Europe Central", "tz": "Europe/Berlin"},
    {"city": "Paris, FR", "region": "Europe Central", "tz": "Europe/Paris"},
    {"city": "Milan, IT", "region": "Europe Central", "tz": "Europe/Rome"},
    {"city": "Dubai, UAE", "region": "Middle East", "tz": "Asia/Dubai"},
    {"city": "Abu Dhabi, UAE", "region": "Middle East", "tz": "Asia/Dubai"},
    {"city": "Doha, QA", "region": "Middle East", "tz": "Asia/Qatar"},
    {"city": "Riyadh, SA", "region": "Middle East", "tz": "Asia/Riyadh"},
    {"city": "Singapore, SG", "region": "Asia-Pacific", "tz": "Asia/Singapore"},
    {"city": "Sydney, AU", "region": "Australia", "tz": "Australia/Sydney"},
    {"city": "Melbourne, AU", "region": "Australia", "tz": "Australia/Melbourne"},
    {"city": "Antalya, TR", "region": "Turkey", "tz": "Europe/Istanbul"},
    {"city": "Istanbul, TR", "region": "Turkey", "tz": "Europe/Istanbul"},
]

_CITY_TZ_MAP: dict[str, str] = {m["city"].lower(): m["tz"] for m in GLOBAL_MARKET_PRESETS}
_FALLBACK_UTC_OFFSETS: dict[str, int] = {
    "America/New_York": -5,
    "America/Toronto": -5,
    "America/Chicago": -6,
    "America/Denver": -7,
    "America/Los_Angeles": -8,
    "America/Vancouver": -8,
    "Europe/London": 0,
    "Europe/Dublin": 0,
    "Europe/Zurich": 1,
    "Europe/Berlin": 1,
    "Europe/Paris": 1,
    "Europe/Rome": 1,
    "Europe/Istanbul": 3,
    "Asia/Qatar": 3,
    "Asia/Riyadh": 3,
    "Asia/Dubai": 4,
    "Asia/Singapore": 8,
    "Australia/Sydney": 11,
    "Australia/Melbourne": 11,
}

_UNSAFE_EMAIL_PREFIXES = (
    "noreply",
    "no-reply",
    "donotreply",
    "do-not-reply",
    "mailer-daemon",
    "postmaster",
    "abuse",
    "spam",
    "unsubscribe",
    "privacy",
    "gdpr",
    "dpo",
    "webmaster",
    "hostmaster",
    "root",
    "bounce",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def get_or_create_autopilot_config(db: Session) -> AutopilotConfig:
    """Return singleton AutopilotConfig row."""
    cfg = db.get(AutopilotConfig, 1)
    if cfg is None:
        cfg = AutopilotConfig(
            id=1,
            target_niches_json=json.dumps(DEFAULT_TARGET_NICHES),
            target_cities_json=json.dumps(DEFAULT_TARGET_CITIES),
        )
        db.add(cfg)
        db.commit()
        db.refresh(cfg)
    return cfg


def parse_json_list(raw: str, fallback: list[str]) -> list[str]:
    try:
        items = json.loads(raw or "[]")
        if isinstance(items, list):
            cleaned = [str(x).strip() for x in items if str(x).strip()]
            return cleaned or list(fallback)
    except Exception:
        pass
    return list(fallback)


def _is_parked_or_non_target_site(url: str, page_title: str = "") -> bool:
    """Detect domain-parking landers, government/edu sites, and global mega-chains."""
    low_url = (url or "").strip().lower()
    host = (urlparse(low_url).hostname or "").removeprefix("www.")
    if is_non_target_domain(host):
        return True
    if any(k in low_url for k in ("utm_medium=parking", "sales_lander", "sedoparking", "domain-for-sale", "buydomains")):
        return True
    low_title = (page_title or "").strip().lower()
    if any(k in low_title for k in ("domain is for sale", "buy this domain", "domain for sale", "parked free", "sedo domain parking")):
        return True
    return False


def is_safe_outreach_email(addr: str) -> bool:
    """Reject malformed, URL-encoded, role-trap, gov/edu, mega-chain, or placeholder emails."""
    em = (addr or "").strip().lower()
    if "%" in em or not is_valid_email(em):
        return False
    local, domain = em.split("@", 1)
    if any(local == p or local.startswith(p + ".") or local.startswith(p + "-") for p in _UNSAFE_EMAIL_PREFIXES):
        return False
    if domain in ("example.com", "example.org", "test.com", "yourstudio.com", "sentry.io", "wixpress.com"):
        return False
    if is_non_target_domain(domain):
        return False
    return True


def resolve_city_timezone(city: str) -> str:
    """Resolve a city/market label to an IANA timezone name."""
    low = (city or "").strip().lower()
    if low in _CITY_TZ_MAP:
        return _CITY_TZ_MAP[low]

    # Match by city name prefix
    city_part = low.split(",")[0].strip()
    for key, tz in _CITY_TZ_MAP.items():
        if key.split(",")[0].strip() == city_part:
            return tz

    # Match by trailing state/country code
    suffix = low.split(",")[-1].strip() if "," in low else low
    suffix_map = {
        "uk": "Europe/London",
        "gb": "Europe/London",
        "united kingdom": "Europe/London",
        "england": "Europe/London",
        "ie": "Europe/Dublin",
        "ireland": "Europe/Dublin",
        "tx": "America/Chicago",
        "il": "America/Chicago",
        "fl": "America/New_York",
        "ny": "America/New_York",
        "ma": "America/New_York",
        "ga": "America/New_York",
        "co": "America/Denver",
        "az": "America/Denver",
        "ut": "America/Denver",
        "wa": "America/Los_Angeles",
        "or": "America/Los_Angeles",
        "nv": "America/Los_Angeles",
        "usa": "America/New_York",
        "us": "America/New_York",
        "ca": "America/Toronto",
        "canada": "America/Toronto",
        "au": "Australia/Sydney",
        "australia": "Australia/Sydney",
        "uae": "Asia/Dubai",
        "ae": "Asia/Dubai",
        "qa": "Asia/Qatar",
        "qatar": "Asia/Qatar",
        "sa": "Asia/Riyadh",
        "saudi arabia": "Asia/Riyadh",
        "sg": "Asia/Singapore",
        "singapore": "Asia/Singapore",
        "tr": "Europe/Istanbul",
        "turkey": "Europe/Istanbul",
        "de": "Europe/Berlin",
        "fr": "Europe/Paris",
        "it": "Europe/Rome",
        "es": "Europe/Madrid",
        "ch": "Europe/Zurich",
        "nl": "Europe/Amsterdam",
    }
    if suffix in suffix_map:
        return suffix_map[suffix]
    return "America/New_York"


def get_local_datetime(tz_name: str, now_utc: datetime | None = None) -> datetime:
    """Return local timezone-aware datetime with graceful fallback if tzdata is missing."""
    ref = _as_utc(now_utc) or _utcnow()
    try:
        return ref.astimezone(ZoneInfo(tz_name))
    except Exception:
        offset_h = _FALLBACK_UTC_OFFSETS.get(tz_name, 0)
        return ref.astimezone(timezone(timedelta(hours=offset_h)))


def evaluate_city_window(
    city: str,
    *,
    start_hour: int = 9,
    end_hour: int = 17,
    allow_weekends: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Check whether a target city is currently within local B2B business hours."""
    tz_name = resolve_city_timezone(city)
    local_dt = get_local_datetime(tz_name, now_utc=now_utc)
    weekday_idx = local_dt.weekday()  # 0=Mon .. 6=Sun
    is_weekend = weekday_idx >= 5
    in_hours = start_hour <= local_dt.hour < end_hour
    is_open = in_hours and (allow_weekends or not is_weekend)

    if is_open:
        status = "open"
        note = "Business hours active"
    elif is_weekend and not allow_weekends:
        status = "weekend"
        note = "Weekend (paused until Mon)"
    else:
        status = "sleeping"
        note = f"Opens at {start_hour:02d}:00 local"

    return {
        "city": city,
        "timezone": tz_name,
        "local_time": local_dt.strftime("%H:%M"),
        "local_day": local_dt.strftime("%a"),
        "is_open": is_open,
        "status": status,
        "note": note,
    }


def infer_lead_city(lead: Lead) -> str:
    """Infer target city/market from lead notes or website TLD for timezone routing."""
    notes = lead.notes or ""
    m = re.search(r"Location:\s*([^|\n]+)", notes, re.I)
    if m and m.group(1).strip():
        return m.group(1).strip()

    host = (urlparse(lead.website_url or "").hostname or "").lower()
    if host.endswith(".co.uk") or host.endswith(".uk"):
        return "London, UK"
    if host.endswith(".ca"):
        return "Toronto, CA"
    if host.endswith(".au"):
        return "Sydney, AU"
    if host.endswith(".ae"):
        return "Dubai, UAE"
    if host.endswith(".qa"):
        return "Doha, QA"
    if host.endswith(".sa"):
        return "Riyadh, SA"
    if host.endswith(".sg"):
        return "Singapore, SG"
    if host.endswith(".ie"):
        return "Dublin, IE"
    if host.endswith(".de") or host.endswith(".at") or host.endswith(".ch"):
        return "Zurich, CH"
    if host.endswith(".fr"):
        return "Paris, FR"
    if host.endswith(".it"):
        return "Milan, IT"
    if host.endswith(".tr"):
        return "Istanbul, TR"
    return "Austin, TX"


def log_autopilot_event(
    db: Session,
    event_type: str,
    title: str,
    details: str = "",
    *,
    lead_id: str | None = None,
    city: str = "",
    niche: str = "",
) -> AutopilotEvent:
    ev = AutopilotEvent(
        event_type=event_type,
        title=title[:220],
        details=details[:1200],
        lead_id=lead_id,
        city=city[:120],
        niche=niche[:120],
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return ev


def count_outreach_emails_sent_today(db: Session) -> int:
    """Count real prospect emails sent in the last 24 hours (excludes Test Delivery)."""
    cutoff = _utcnow() - timedelta(hours=24)
    rows = db.scalars(
        select(EmailLog).where(
            EmailLog.status == "sent",
            EmailLog.sent_at >= cutoff,
        )
    ).all()
    return sum(1 for r in rows if (r.company_name or "") != "Test Delivery")


def _extract_domain(url_or_domain: str) -> str:
    raw = (url_or_domain or "").strip().lower()
    if "://" in raw:
        raw = urlparse(raw).netloc.lower()
    return raw.removeprefix("www.").split("/")[0]


def _imap_scan_sync(
    host: str,
    port: int,
    username: str,
    password: str,
    tracked_emails: dict[str, list[str]],
    tracked_domains: dict[str, list[str]],
    lookback_days: int = 14,
) -> dict[str, Any]:
    """Synchronous IMAP inbox scan for replies from sent leads (runs in worker thread)."""
    clean_pwd = password.replace(" ", "") if "gmail.com" in host.lower() else password
    since_str = (_utcnow() - timedelta(days=lookback_days)).strftime("%d-%b-%Y")
    matched: dict[str, dict[str, str]] = {}

    try:
        with imaplib.IMAP4_SSL(host, port, timeout=8) as imap:
            imap.login(username, clean_pwd)
            imap.select("INBOX", readonly=True)
            typ, data = imap.search(None, f'(SINCE "{since_str}")')
            if typ != "OK" or not data or not data[0]:
                return {"ok": True, "reachable": True, "matches": {}}
            msg_ids = data[0].split()[-120:]  # inspect most recent 120 messages
            for mid in reversed(msg_ids):
                ftyp, fdata = imap.fetch(mid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                if ftyp != "OK" or not fdata or not isinstance(fdata[0], tuple):
                    continue
                hdr_bytes = fdata[0][1]
                parsed = email.message_from_bytes(hdr_bytes)
                raw_from = parsed.get("From", "")
                raw_subj = parsed.get("Subject", "")
                _, sender_addr = parseaddr(raw_from)
                sender_addr = (sender_addr or "").strip().lower()
                if not sender_addr or sender_addr == username.strip().lower():
                    continue

                lead_ids = list(tracked_emails.get(sender_addr, []))
                if not lead_ids and "@" in sender_addr:
                    s_dom = sender_addr.split("@", 1)[1]
                    if s_dom in tracked_domains and "re:" in raw_subj.lower():
                        lead_ids = list(tracked_domains[s_dom])

                for lid in lead_ids:
                    if lid not in matched:
                        matched[lid] = {
                            "from": sender_addr,
                            "subject": raw_subj[:180],
                        }
        return {"ok": True, "reachable": True, "matches": matched}
    except (TimeoutError, OSError) as exc:
        return {
            "ok": False,
            "reachable": False,
            "error": (
                f"IMAP {host}:{port} unreachable on current network ({exc}). "
                "Reply auto-detection activates automatically on an open network or cloud server."
            ),
            "matches": {},
        }
    except imaplib.IMAP4.error as exc:
        return {
            "ok": False,
            "reachable": True,
            "error": f"IMAP login/folder error: {exc}",
            "matches": {},
        }
    except Exception as exc:
        return {
            "ok": False,
            "reachable": False,
            "error": f"IMAP check skipped: {exc}",
            "matches": {},
        }


async def check_gmail_replies(
    db: Session,
    cfg: AutopilotConfig,
    email_cfg: EffectiveEmailConfig,
) -> dict[str, Any]:
    """Check IMAP inbox for replies from 'audit_sent' leads and mark them 'replied' immediately."""
    sent_leads = db.scalars(
        select(Lead).where(Lead.stage == "audit_sent")
    ).all()
    cfg.last_reply_check_at = _utcnow()

    if not sent_leads:
        db.commit()
        return {
            "ok": True,
            "reachable": True,
            "checked_leads": 0,
            "replies_found": 0,
            "message": "No active 'audit_sent' leads waiting for replies.",
        }

    if not email_cfg.smtp_username or not email_cfg.smtp_password:
        db.commit()
        return {
            "ok": False,
            "reachable": False,
            "checked_leads": len(sent_leads),
            "replies_found": 0,
            "message": "Configure Gmail/SMTP username & App Password to enable automatic IMAP reply checks.",
        }

    tracked_emails: dict[str, list[str]] = {}
    tracked_domains: dict[str, list[str]] = {}
    lead_by_id: dict[str, Lead] = {}

    for ld in sent_leads:
        lead_by_id[ld.id] = ld
        em = (ld.contact_email or "").strip().lower()
        if em:
            tracked_emails.setdefault(em, []).append(ld.id)
            if "@" in em:
                dom = em.split("@", 1)[1]
                if dom not in ("gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com"):
                    tracked_domains.setdefault(dom, []).append(ld.id)

    scan = await asyncio.to_thread(
        _imap_scan_sync,
        cfg.imap_host or "imap.gmail.com",
        int(cfg.imap_port or 993),
        email_cfg.smtp_username,
        email_cfg.smtp_password,
        tracked_emails,
        tracked_domains,
    )

    if not scan.get("ok"):
        db.commit()
        return {
            "ok": False,
            "reachable": bool(scan.get("reachable")),
            "checked_leads": len(sent_leads),
            "replies_found": 0,
            "message": scan.get("error", "IMAP check failed."),
        }

    matches: dict[str, dict[str, str]] = scan.get("matches") or {}
    found_companies: list[str] = []
    for lid, info in matches.items():
        ld = lead_by_id.get(lid)
        if ld is None or ld.stage != "audit_sent":
            continue
        ld.stage = "replied"
        stamp = _utcnow().strftime("%Y-%m-%d %H:%M UTC")
        note_line = f"[Autopilot Reply Detected {stamp}] From {info['from']} — {info['subject']}"
        ld.notes = (f"{ld.notes}\n{note_line}".strip()) if ld.notes else note_line
        cfg.total_replies_detected = int(cfg.total_replies_detected or 0) + 1
        found_companies.append(ld.company_name)
        log_autopilot_event(
            db,
            "reply_detected",
            f"Hot reply detected from {ld.company_name}!",
            f"Sender: {info['from']} · Subject: {info['subject']}. Automatic follow-ups stopped — jump into Gmail to close the deal!",
            lead_id=ld.id,
            city=infer_lead_city(ld),
            niche=ld.niche,
        )

    db.commit()
    return {
        "ok": True,
        "reachable": True,
        "checked_leads": len(sent_leads),
        "replies_found": len(found_companies),
        "replied_companies": found_companies,
        "message": (
            f"Detected {len(found_companies)} new prospect reply(s): {', '.join(found_companies)}!"
            if found_companies
            else f"Checked {len(sent_leads)} active lead(s) — no new replies yet."
        ),
    }


def _dispatch_lead_email_sync(
    db: Session,
    lead: Lead,
    *,
    channel: str,
    attach_pdf: bool,
    email_cfg: EffectiveEmailConfig | None = None,
) -> dict[str, Any]:
    """Build and dispatch a styled HTML email (+ optional PDF) via Round-Robin Sender Rotation."""
    ws = get_or_create_workspace_settings(db)
    preferred_sid = lookup_lead_original_sender_id(db, lead.id) if channel == "followup_email" else None
    sender_acc = None
    if email_cfg is None or email_cfg.active_source == "pool":
        email_cfg, sender_acc = select_next_sender(
            db, ws, preferred_sender_id=preferred_sid, enforce_per_sender_limit=True
        )
    audit = db.get(AuditReport, lead.audit_id) if lead.audit_id else None
    audit_data: dict[str, Any] | None = None
    if audit is not None:
        try:
            audit_data = json.loads(audit.report_json)
        except Exception:
            audit_data = None

    domain = (audit.domain if audit else "") or lead.website_url
    plan = PLANS.get(ws.plan_id, PLANS["free"])
    use_wl = bool(plan.white_label_pdf)
    brand_name = (email_cfg.from_name or ws.agency_name) if use_wl else "AuditForge"
    brand_tagline = ws.agency_tagline if use_wl else "Website Performance, SEO & Conversion Audit"
    brand_email = (email_cfg.reply_to_email or email_cfg.from_email or ws.agency_email) if use_wl else "hello@auditforge.app"
    brand_website = ws.agency_website if use_wl else settings.APP_URL
    brand_accent = ws.accent_color if use_wl else "#0F766E"

    base_url = settings.APP_URL.rstrip("/")
    report_url = f"{base_url}/report/{audit.id}" if audit is not None else ""
    proposal_url = f"{base_url}/proposal/{audit.id}" if audit is not None else ""

    if channel == "followup_email":
        mc = generate_multichannel_outreach(
            audit_data or {"url": lead.website_url, "domain": domain, "overall_score": lead.overall_site_score, "findings": []},
            company_name=lead.company_name,
            niche=lead.niche,
            agency_name=ws.agency_name,
            agency_website=ws.agency_website,
            offer_price_usd=lead.estimated_value_usd or ws.default_offer_price_usd,
            report_url=report_url if not report_url.startswith("http://localhost") else "",
            proposal_url=proposal_url if not proposal_url.startswith("http://localhost") else "",
            sender_name=email_cfg.from_name or "",
            original_subject=(lead.outreach_subject or "").strip(),
        )
        subject = mc["followup_email"]["subject"]
        plain_text = mc["followup_email"]["body"]
        will_attach_pdf = False
    else:
        subject = (lead.outreach_subject or f"quick note on {domain.removeprefix('www.')}").strip()
        plain_text = (lead.outreach_body or "").strip()
        if not plain_text and audit_data:
            pitch = generate_outreach_pitch(
                audit_data,
                company_name=lead.company_name,
                niche=lead.niche,
                agency_name=ws.agency_name,
                agency_website=ws.agency_website,
                offer_price_usd=lead.estimated_value_usd or ws.default_offer_price_usd,
                sender_name=email_cfg.from_name or "",
            )
            subject = pitch["subject"]
            plain_text = pitch["body"]
        will_attach_pdf = bool(attach_pdf and audit is not None and audit_data is not None)

    pdf_filename = f"audit-{safe_domain_slug(domain)}.pdf" if will_attach_pdf else ""

    # Use personal 1-on-1 Gmail-style HTML for cold first-touch & Day-3 follow-ups (no banner/image
    # footprint -> maximum Primary Inbox delivery & open rate). Reserve the Executive Scorecard HTML
    # for when the PDF report is attached or sent manually from Lead CRM.
    if not will_attach_pdf:
        html_body = render_personal_outreach_html(plain_text)
    else:
        logo_src = (
            f"cid:{EMAIL_LOGO_CID}"
            if (email_cfg.provider in ("smtp", "resend") and get_email_logo_bytes())
            else ""
        )
        html_body = render_outreach_email_html(
            subject=subject,
            body=plain_text,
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
            reply_to_email=email_cfg.reply_to_email or brand_email,
            channel=channel,
            logo_src=logo_src,
        )

    pdf_bytes: bytes | None = None
    if will_attach_pdf and audit_data is not None:
        pdf_bytes = generate_audit_pdf(
            audit_data,
            white_label=use_wl,
            agency_name=ws.agency_name,
            agency_tagline=ws.agency_tagline,
            agency_email=ws.agency_email,
            agency_website=ws.agency_website,
            accent_color=ws.accent_color,
        )

    to_email = lead.contact_email.strip()
    try:
        msg_id = send_email_message(
            email_cfg,
            to_email=to_email,
            subject=subject,
            plain_text=plain_text,
            html_body=html_body,
            pdf_bytes=pdf_bytes,
            pdf_filename=pdf_filename,
        )
    except Exception as exc:
        fail_log = EmailLog(
            lead_id=lead.id,
            audit_id=lead.audit_id,
            company_name=lead.company_name,
            to_email=to_email,
            subject=subject,
            provider=email_cfg.provider,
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
            from_email=email_cfg.from_email,
            to_email=to_email,
            status="failed",
            error_message=str(exc),
        )
        raise

    if lead.stage == "new":
        lead.stage = "audit_sent"

    sent_log = EmailLog(
        lead_id=lead.id,
        audit_id=lead.audit_id,
        company_name=lead.company_name,
        to_email=to_email,
        subject=subject,
        provider=email_cfg.provider,
        status="sent",
        attached_pdf=bool(pdf_bytes),
        message_id=msg_id,
    )
    db.add(sent_log)
    db.commit()
    db.refresh(sent_log)
    record_sender_dispatch(
        db,
        sender_acc,
        lead_id=lead.id,
        email_log_id=sent_log.id,
        from_email=email_cfg.from_email,
        to_email=to_email,
        status="sent",
    )
    return {
        "to_email": to_email,
        "from_email": email_cfg.from_email,
        "sender_label": email_cfg.sender_label or email_cfg.from_email,
        "subject": subject,
        "attached_pdf": bool(pdf_bytes),
        "pdf_filename": pdf_filename,
        "provider": email_cfg.provider,
        "message_id": msg_id,
    }


def _select_next_city_niche(
    cfg: AutopilotConfig,
    *,
    ignore_business_hours: bool = False,
    now_utc: datetime | None = None,
    city_counts: dict[str, int] | None = None,
) -> tuple[str, str, dict[str, Any]] | None:
    """Pick the next (city, niche) target, balancing daily quota across open global markets."""
    raw_niches = parse_json_list(cfg.target_niches_json, DEFAULT_TARGET_NICHES)
    niches = list(dict.fromkeys(normalize_niche_id(n) for n in raw_niches))
    cities = parse_json_list(cfg.target_cities_json, DEFAULT_TARGET_CITIES)
    if not niches or not cities:
        return None

    per_city_cap = compute_per_city_daily_cap(cfg, cities)
    counts = city_counts or {}

    active_cities: list[tuple[str, dict[str, Any]]] = []
    all_windows: list[tuple[str, dict[str, Any]]] = []
    for city in cities:
        win = evaluate_city_window(
            city,
            start_hour=cfg.business_start_hour,
            end_hour=cfg.business_end_hour,
            allow_weekends=cfg.allow_weekends,
            now_utc=now_utc,
        )
        sent_c = counts.get(city.strip().lower(), 0)
        is_capped = sent_c >= per_city_cap
        win["sent_today"] = sent_c
        win["city_cap"] = per_city_cap
        win["city_capped"] = is_capped
        if not is_capped:
            all_windows.append((city, win))
            if win["is_open"]:
                active_cities.append((city, win))

    if cfg.respect_business_hours and not ignore_business_hours:
        if not active_cities:
            return None
        pool = active_cities
    else:
        pool = active_cities or all_windows
        if not pool:
            return None

    cursor = int(cfg.cursor_index or 0)
    city, win = pool[cursor % len(pool)]
    niche = niches[(cursor // max(1, len(pool))) % len(niches)]
    return city, niche, win


def _find_due_followup_lead(
    db: Session,
    cfg: AutopilotConfig,
    *,
    ignore_business_hours: bool = False,
    now_utc: datetime | None = None,
) -> tuple[Lead, str] | None:
    """Find an 'audit_sent' lead eligible for an automatic Day-3 follow-up."""
    if not cfg.auto_followup_enabled:
        return None
    ref = _as_utc(now_utc) or _utcnow()
    threshold = ref - timedelta(days=max(1, int(cfg.followup_after_days or 3)))
    allowed_cities = {
        c.strip().lower()
        for c in parse_json_list(cfg.target_cities_json, DEFAULT_TARGET_CITIES)
        if c and c.strip()
    }

    candidates = db.scalars(
        select(Lead)
        .where(Lead.stage == "audit_sent")
        .order_by(desc(Lead.opportunity_score))
    ).all()

    for ld in candidates:
        if not is_safe_outreach_email(ld.contact_email):
            continue
        logs = db.scalars(
            select(EmailLog)
            .where(EmailLog.lead_id == ld.id, EmailLog.status == "sent")
            .order_by(EmailLog.sent_at)
        ).all()
        if len(logs) != 1:
            continue
        first_sent = _as_utc(logs[0].sent_at)
        if first_sent is None or first_sent > threshold:
            continue

        city = infer_lead_city(ld)
        if allowed_cities and city.strip().lower() not in allowed_cities:
            continue
        if cfg.respect_business_hours and not ignore_business_hours:
            win = evaluate_city_window(
                city,
                start_hour=cfg.business_start_hour,
                end_hour=cfg.business_end_hour,
                allow_weekends=cfg.allow_weekends,
                now_utc=ref,
            )
            if not win["is_open"]:
                continue
        return ld, city
    return None


def _find_ready_new_lead(
    db: Session,
    cfg: AutopilotConfig,
    *,
    ignore_business_hours: bool = False,
    now_utc: datetime | None = None,
    city_counts: dict[str, int] | None = None,
) -> tuple[Lead, str] | None:
    """Find a qualified HTTP 200 'new' lead in CRM that has never been emailed yet."""
    ref = _as_utc(now_utc) or _utcnow()
    cities = parse_json_list(cfg.target_cities_json, DEFAULT_TARGET_CITIES)
    allowed_cities = {c.strip().lower() for c in cities if c and c.strip()}
    per_city_cap = compute_per_city_daily_cap(cfg, cities)
    counts = city_counts or {}

    emailed_addresses = {
        (e or "").strip().lower()
        for e in db.scalars(select(EmailLog.to_email).where(EmailLog.status == "sent")).all()
        if e
    }

    candidates = db.scalars(
        select(Lead)
        .where(Lead.stage == "new")
        .order_by(desc(Lead.opportunity_score), Lead.created_at)
    ).all()

    for ld in candidates:
        em = (ld.contact_email or "").strip().lower()
        if not is_safe_outreach_email(em) or em in emailed_addresses:
            continue
        if not ld.audit_id:
            continue
        audit = db.get(AuditReport, ld.audit_id)
        if audit is None:
            continue
        # Strict quality gate: real HTTP 200 live audit inside configured health score band
        if audit.mode != "live" or int(audit.http_status or 0) != 200:
            continue
        score = int(audit.overall_score or 0)
        if score < cfg.min_site_score or score > cfg.max_site_score:
            continue

        city = infer_lead_city(ld)
        if allowed_cities and city.strip().lower() not in allowed_cities:
            continue
        if counts.get(city.strip().lower(), 0) >= per_city_cap:
            continue
        if cfg.respect_business_hours and not ignore_business_hours:
            win = evaluate_city_window(
                city,
                start_hour=cfg.business_start_hour,
                end_hour=cfg.business_end_hour,
                allow_weekends=cfg.allow_weekends,
                now_utc=ref,
            )
            if not win["is_open"]:
                continue
        return ld, city
    return None


async def run_autopilot_cycle(
    db: Session,
    *,
    force_now: bool = False,
    dry_run: bool = False,
    ignore_business_hours: bool = False,
    demo_mode: bool = False,
) -> dict[str, Any]:
    """Execute one safe, intelligent Autopilot decision cycle (reply check -> follow-up -> send -> discover)."""
    if _CYCLE_LOCK.locked():
        return {"ok": True, "action": "busy", "message": "An Autopilot cycle is already running."}

    async with _CYCLE_LOCK:
        now = _utcnow()
        cfg = get_or_create_autopilot_config(db)
        ws = get_or_create_workspace_settings(db)
        pool_summary = get_sender_pool_summary(db, ws)
        try:
            email_cfg, _next_acc = select_next_sender(db, ws, enforce_per_sender_limit=False)
        except Exception:
            email_cfg = resolve_email_config(db.get(EmailSettings, 1), ws)
        has_available_sender = (
            pool_summary["total_remaining_today"] > 0
            if pool_summary["configured"]
            else email_cfg.configured
        )
        cfg.last_run_at = now

        # 1) Periodic IMAP reply detection (never blocks sending if campus blocks port 993)
        reply_summary: dict[str, Any] | None = None
        if cfg.imap_reply_check_enabled and not dry_run:
            last_rc = _as_utc(cfg.last_reply_check_at)
            if force_now or last_rc is None or (now - last_rc) >= timedelta(minutes=15):
                reply_summary = await check_gmail_replies(db, cfg, email_cfg)

        # 2) Daily safe limit check (respects BOTH global Autopilot cap & per-inbox pool capacity)
        sent_today = count_outreach_emails_sent_today(db)
        can_send_now = (
            cfg.mode == "full_auto"
            and has_available_sender
            and sent_today < cfg.daily_email_limit
            and not dry_run
        )

        # 3) Human-like spacing guard (autonomous mode only)
        if not force_now and can_send_now and cfg.last_email_sent_at is not None:
            last_sent = _as_utc(cfg.last_email_sent_at)
            if last_sent is not None:
                elapsed_min = (now - last_sent).total_seconds() / 60.0
                if elapsed_min < max(1, int(cfg.min_delay_minutes or 6)):
                    wait_left = max(1, int(round(cfg.min_delay_minutes - elapsed_min)))
                    cfg.last_status_message = f"Spacing guard active — next email dispatch in ~{wait_left} min."
                    db.commit()
                    return {
                        "ok": True,
                        "action": "waiting_spacing",
                        "sent_today": sent_today,
                        "daily_limit": cfg.daily_email_limit,
                        "message": cfg.last_status_message,
                        "reply_check": reply_summary,
                    }

        # 4) Priority A: Automatic Day-3 Follow-Up
        followup_candidate = _find_due_followup_lead(
            db, cfg, ignore_business_hours=ignore_business_hours, now_utc=now
        )
        if followup_candidate and (can_send_now or dry_run):
            lead, city = followup_candidate
            if dry_run:
                return {
                    "ok": True,
                    "action": "dry_run_followup",
                    "lead_id": lead.id,
                    "company_name": lead.company_name,
                    "to_email": lead.contact_email,
                    "city": city,
                    "message": f"[Dry Run] Would send Day-{cfg.followup_after_days} Follow-Up to {lead.company_name} ({lead.contact_email}).",
                }
            try:
                res = await asyncio.to_thread(
                    _dispatch_lead_email_sync,
                    db,
                    lead,
                    channel="followup_email",
                    attach_pdf=False,
                    email_cfg=email_cfg,
                )
                cfg.last_email_sent_at = _utcnow()
                cfg.total_followups_sent = int(cfg.total_followups_sent or 0) + 1
                cfg.last_status_message = f"Sent Day-{cfg.followup_after_days} follow-up to {lead.company_name} ({city})."
                db.commit()
                log_autopilot_event(
                    db,
                    "followup_sent",
                    f"Day-{cfg.followup_after_days} follow-up sent to {lead.company_name}",
                    f"To: {res['to_email']} · From: {res['sender_label']} ({res['from_email']}) · Subject: {res['subject']}",
                    lead_id=lead.id,
                    city=city,
                    niche=lead.niche,
                )
                return {
                    "ok": True,
                    "action": "followup_sent",
                    "lead_id": lead.id,
                    "company_name": lead.company_name,
                    "to_email": res["to_email"],
                    "city": city,
                    "sent_today": sent_today + 1,
                    "daily_limit": cfg.daily_email_limit,
                    "message": cfg.last_status_message,
                    "reply_check": reply_summary,
                }
            except Exception as exc:
                cfg.last_status_message = f"Follow-up error for {lead.company_name}: {exc}"
                db.commit()
                log_autopilot_event(
                    db,
                    "error",
                    f"Follow-up delivery failed for {lead.company_name}",
                    str(exc),
                    lead_id=lead.id,
                    city=city,
                    niche=lead.niche,
                )
                return {"ok": False, "action": "error", "message": str(exc)}

        # 5) Priority B: Send to an already-qualified HTTP 200 'new' lead in CRM (respecting balanced per-city cap)
        city_counts = count_city_sends_today(db, now_utc=now)
        ready_candidate = _find_ready_new_lead(
            db, cfg, ignore_business_hours=ignore_business_hours, now_utc=now, city_counts=city_counts
        )
        if ready_candidate and (can_send_now or dry_run):
            lead, city = ready_candidate
            if not dry_run:
                mx_ok, mx_reason = await asyncio.to_thread(verify_email_domain_mx, lead.contact_email)
                if not mx_ok:
                    lead.stage = "lost"
                    lead.notes = (f"{lead.notes}\n[Autopilot MX Skip]: No valid MX mail record ({mx_reason})").strip()
                    db.commit()
                    log_autopilot_event(
                        db,
                        "skipped",
                        f"Skipped undeliverable domain for {lead.company_name}",
                        f"{lead.contact_email} has no active MX mail server ({mx_reason}) — avoided hard bounce.",
                        lead_id=lead.id,
                        city=city,
                        niche=lead.niche,
                    )
                    return {
                        "ok": True,
                        "action": "skipped_no_mx",
                        "company_name": lead.company_name,
                        "message": f"Skipped {lead.contact_email} (no MX mail server) to protect inbox reputation.",
                    }
            if dry_run:
                return {
                    "ok": True,
                    "action": "dry_run_send",
                    "lead_id": lead.id,
                    "company_name": lead.company_name,
                    "to_email": lead.contact_email,
                    "city": city,
                    "message": f"[Dry Run] Would send styled audit email + PDF to {lead.company_name} ({lead.contact_email}) during {city} business hours.",
                }
            try:
                res = await asyncio.to_thread(
                    _dispatch_lead_email_sync,
                    db,
                    lead,
                    channel="cold_email",
                    attach_pdf=bool(cfg.attach_pdf),
                    email_cfg=email_cfg,
                )
                cfg.last_email_sent_at = _utcnow()
                cfg.total_emails_sent = int(cfg.total_emails_sent or 0) + 1
                cfg.last_status_message = f"Sent styled audit email + PDF to {lead.company_name} ({city})."
                db.commit()
                log_autopilot_event(
                    db,
                    "email_sent",
                    f"Sent audit email to {lead.company_name}",
                    f"To: {res['to_email']} · From: {res['sender_label']} ({res['from_email']}) · Score: {lead.overall_site_score}/100 · PDF: {'Attached' if res['attached_pdf'] else 'No'}",
                    lead_id=lead.id,
                    city=city,
                    niche=lead.niche,
                )
                return {
                    "ok": True,
                    "action": "email_sent",
                    "lead_id": lead.id,
                    "company_name": lead.company_name,
                    "to_email": res["to_email"],
                    "city": city,
                    "sent_today": sent_today + 1,
                    "daily_limit": cfg.daily_email_limit,
                    "message": cfg.last_status_message,
                    "reply_check": reply_summary,
                }
            except Exception as exc:
                cfg.last_status_message = f"Email send error for {lead.company_name}: {exc}"
                db.commit()
                log_autopilot_event(
                    db,
                    "error",
                    f"Email send failed for {lead.company_name}",
                    str(exc),
                    lead_id=lead.id,
                    city=city,
                    niche=lead.niche,
                )
                return {"ok": False, "action": "error", "message": str(exc)}

        # If daily cap is reached and we're in full_auto, pause further discovery until tomorrow
        if cfg.mode == "full_auto" and sent_today >= cfg.daily_email_limit and not dry_run:
            cfg.last_status_message = f"Daily safe limit reached ({sent_today}/{cfg.daily_email_limit} sent today). Resumes automatically in next 24h window."
            db.commit()
            return {
                "ok": True,
                "action": "daily_limit_reached",
                "sent_today": sent_today,
                "daily_limit": cfg.daily_email_limit,
                "message": cfg.last_status_message,
                "reply_check": reply_summary,
            }

        # 6) Priority C: Autonomous Discovery + Strict HTTP 200 Qualification in an OPEN & non-capped market
        target = _select_next_city_niche(
            cfg, ignore_business_hours=ignore_business_hours, now_utc=now, city_counts=city_counts
        )
        if target is None:
            cfg.last_status_message = (
                "Active markets reached today's balanced city cap (or are sleeping) — saving remaining daily quota for London/Europe & USA/Canada."
            )
            db.commit()
            return {
                "ok": True,
                "action": "outside_business_hours",
                "sent_today": sent_today,
                "daily_limit": cfg.daily_email_limit,
                "message": cfg.last_status_message,
                "reply_check": reply_summary,
            }

        city, niche_id, win = target
        niche_label = format_niche_label(niche_id)
        cfg.cursor_index = int(cfg.cursor_index or 0) + 1
        db.commit()

        try:
            disc = await discover_prospects(
                niche=niche_id,
                location=city,
                limit=10,
                provider="demo" if demo_mode else "auto",
                enrich_contacts=True,
                demo_mode=demo_mode,
            )
        except Exception as exc:
            cfg.last_status_message = f"Discovery error in {city}: {exc}"
            db.commit()
            log_autopilot_event(
                db, "error", f"Discovery failed in {city} ({niche_label})", str(exc), city=city, niche=niche_label
            )
            return {"ok": False, "action": "error", "message": str(exc)}

        existing_domains = {
            _extract_domain(u)
            for u in db.scalars(select(Lead.website_url)).all()
            if u
        }
        existing_emails = {
            (e or "").strip().lower()
            for e in db.scalars(select(Lead.contact_email)).all()
            if e
        } | {
            (e or "").strip().lower()
            for e in db.scalars(select(EmailLog.to_email).where(EmailLog.status == "sent")).all()
            if e
        }

        fresh_candidates = []
        for p in disc.get("prospects", []):
            em = (p.get("contact_email") or "").strip().lower()
            dom = _extract_domain(p.get("website_url", ""))
            if not dom or dom in existing_domains:
                continue
            if not is_safe_outreach_email(em) or em in existing_emails:
                continue
            if not demo_mode and not _email_belongs_to_business(em, dom):
                continue
            if not demo_mode:
                mx_ok, _mx_reason = await asyncio.to_thread(verify_email_domain_mx, em)
                if not mx_ok:
                    continue
            existing_domains.add(dom)
            existing_emails.add(em)
            fresh_candidates.append(p)
            if len(fresh_candidates) >= 5:
                break

        if not fresh_candidates:
            cfg.last_status_message = f"Scanned {city} ({niche_label}) — no fresh businesses with verified emails."
            db.commit()
            log_autopilot_event(
                db,
                "skipped",
                f"No new qualified emails in {city} ({niche_label})",
                f"Reviewed {disc.get('count', 0)} discovered sites; rotating to next market on next cycle.",
                city=city,
                niche=niche_label,
            )
            return {
                "ok": True,
                "action": "no_new_candidates",
                "city": city,
                "niche": niche_label,
                "message": cfg.last_status_message,
                "reply_check": reply_summary,
            }

        async def _audit_one(cand: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
            try:
                res = await run_website_audit(
                    cand["website_url"],
                    demo_mode=demo_mode,
                    sample_profile="local_clinic",
                )
                return cand, res
            except Exception:
                return cand, None

        audited = await asyncio.gather(*[_audit_one(c) for c in fresh_candidates])

        added_leads: list[Lead] = []
        skipped_403 = 0
        skipped_strong = 0

        for cand, audit_data in audited:
            if not audit_data:
                continue
            if not demo_mode and (audit_data.get("mode") != "live" or int(audit_data.get("http_status", 0)) != 200):
                skipped_403 += 1
                continue
            if not demo_mode and _is_parked_or_non_target_site(
                audit_data.get("url", ""), audit_data.get("page_title", "")
            ):
                skipped_403 += 1
                continue
            score = int(audit_data.get("overall_score", 0))
            if score < cfg.min_site_score or score > cfg.max_site_score:
                skipped_strong += 1
                continue

            audit_row = AuditReport(
                url=audit_data["url"],
                domain=audit_data["domain"],
                mode=audit_data.get("mode", "live"),
                http_status=int(audit_data.get("http_status", 200)),
                ttfb_ms=float(audit_data.get("ttfb_ms", 0.0)),
                total_time_ms=float(audit_data.get("total_time_ms", 0.0)),
                page_size_kb=float(audit_data.get("page_size_kb", 0.0)),
                overall_score=score,
                seo_score=int(audit_data.get("seo_score", 0)),
                performance_score=int(audit_data.get("performance_score", 0)),
                security_score=int(audit_data.get("security_score", 0)),
                ux_score=int(audit_data.get("ux_score", 0)),
                opportunity_score=int(audit_data.get("opportunity_score", 0)),
                page_title=str(audit_data.get("page_title", ""))[:300],
                critical_count=int(audit_data.get("critical_count", 0)),
                warning_count=int(audit_data.get("warning_count", 0)),
                passed_count=int(audit_data.get("passed_count", 0)),
                report_json=json.dumps(audit_data),
            )
            db.add(audit_row)
            db.flush()

            company = (cand.get("company_name") or "").strip() or infer_company_name(
                audit_data["url"], audit_data.get("page_title", "")
            )
            deal_value = ws.default_offer_price_usd or int(cand.get("estimated_deal_usd") or 450)
            pitch = generate_outreach_pitch(
                audit_data,
                company_name=company,
                niche=niche_label,
                agency_name=ws.agency_name,
                agency_website=ws.agency_website,
                offer_price_usd=deal_value,
                pdf_attached=bool(cfg.attach_pdf),
                sender_name=email_cfg.from_name or "",
            )
            notes_parts = [f"Location: {city}", "Source: Autopilot"]
            if cand.get("phone"):
                notes_parts.append(f"Phone: {cand['phone']}")

            lead = Lead(
                company_name=company,
                website_url=audit_data["url"],
                contact_email=cand["contact_email"].strip(),
                niche=niche_label,
                stage="new",
                estimated_value_usd=deal_value,
                opportunity_score=int(audit_data.get("opportunity_score", 0)),
                overall_site_score=score,
                audit_id=audit_row.id,
                outreach_subject=pitch["subject"],
                outreach_body=pitch["body"],
                notes=" | ".join(notes_parts),
            )
            db.add(lead)
            added_leads.append(lead)

        cfg.total_discovered = int(cfg.total_discovered or 0) + len(added_leads)
        db.commit()
        for ld in added_leads:
            db.refresh(ld)

        log_autopilot_event(
            db,
            "discovery",
            f"Discovered {len(added_leads)} qualified lead(s) in {city} ({niche_label})",
            f"Local time: {win['local_time']} ({win['timezone']}) · Skipped {skipped_403} firewall/non-200 & {skipped_strong} strong sites.",
            city=city,
            niche=niche_label,
        )

        # Immediately email the #1 highest-opportunity fresh lead if in full_auto & allowed
        if added_leads and can_send_now:
            top_lead = sorted(added_leads, key=lambda x: x.opportunity_score, reverse=True)[0]
            try:
                res = await asyncio.to_thread(
                    _dispatch_lead_email_sync,
                    db,
                    top_lead,
                    channel="cold_email",
                    attach_pdf=bool(cfg.attach_pdf),
                    email_cfg=email_cfg,
                )
                cfg.last_email_sent_at = _utcnow()
                cfg.total_emails_sent = int(cfg.total_emails_sent or 0) + 1
                cfg.last_status_message = (
                    f"Discovered {len(added_leads)} in {city} & emailed {top_lead.company_name} ({top_lead.overall_site_score}/100)."
                )
                db.commit()
                log_autopilot_event(
                    db,
                    "email_sent",
                    f"Sent audit email to {top_lead.company_name}",
                    f"To: {res['to_email']} · From: {res['sender_label']} ({res['from_email']}) · Score: {top_lead.overall_site_score}/100 · PDF: {'Attached' if res['attached_pdf'] else 'No'}",
                    lead_id=top_lead.id,
                    city=city,
                    niche=niche_label,
                )
                return {
                    "ok": True,
                    "action": "discovered_and_sent",
                    "discovered_count": len(added_leads),
                    "lead_id": top_lead.id,
                    "company_name": top_lead.company_name,
                    "to_email": res["to_email"],
                    "city": city,
                    "niche": niche_label,
                    "sent_today": sent_today + 1,
                    "daily_limit": cfg.daily_email_limit,
                    "message": cfg.last_status_message,
                    "reply_check": reply_summary,
                }
            except Exception as exc:
                cfg.last_status_message = f"Added {len(added_leads)} lead(s), send failed: {exc}"
                db.commit()
                log_autopilot_event(
                    db, "error", f"Send failed for {top_lead.company_name}", str(exc), lead_id=top_lead.id, city=city, niche=niche_label
                )
                return {"ok": False, "action": "error", "message": str(exc)}

        if added_leads:
            mode_note = "queued in Lead CRM (Smart Queue mode)" if cfg.mode == "queue_only" else "queued in Lead CRM"
            cfg.last_status_message = f"Discovered {len(added_leads)} qualified lead(s) in {city} ({niche_label}) — {mode_note}."
        else:
            cfg.last_status_message = f"Audited {len(fresh_candidates)} sites in {city} ({niche_label}) — filtered out {skipped_403} WAF/non-200 & {skipped_strong} strong sites."
        db.commit()
        return {
            "ok": True,
            "action": "discovered_only",
            "discovered_count": len(added_leads),
            "city": city,
            "niche": niche_label,
            "sent_today": sent_today,
            "daily_limit": cfg.daily_email_limit,
            "message": cfg.last_status_message,
            "reply_check": reply_summary,
        }


def build_autopilot_status_snapshot(db: Session) -> dict[str, Any]:
    """Assemble full live status payload for the Autopilot UI dashboard."""
    now = _utcnow()
    cfg = get_or_create_autopilot_config(db)
    ws = get_or_create_workspace_settings(db)
    email_row = db.get(EmailSettings, 1)
    email_cfg = resolve_email_config(email_row, ws)
    sender_pool = get_sender_pool_summary(db, ws)
    any_email_configured = bool(sender_pool["configured"] or email_cfg.configured)

    raw_niches = parse_json_list(cfg.target_niches_json, DEFAULT_TARGET_NICHES)
    niches = list(dict.fromkeys(normalize_niche_id(n) for n in raw_niches))
    cities = parse_json_list(cfg.target_cities_json, DEFAULT_TARGET_CITIES)
    city_counts = count_city_sends_today(db, now_utc=now)
    per_city_cap = compute_per_city_daily_cap(cfg, cities)

    markets = []
    for c in cities:
        w = evaluate_city_window(
            c,
            start_hour=cfg.business_start_hour,
            end_hour=cfg.business_end_hour,
            allow_weekends=cfg.allow_weekends,
            now_utc=now,
        )
        sent_c = city_counts.get(c.strip().lower(), 0)
        w["sent_today"] = sent_c
        w["city_cap"] = per_city_cap
        w["city_capped"] = sent_c >= per_city_cap
        if w["city_capped"]:
            w["note"] = f"Daily city cap reached ({sent_c}/{per_city_cap}) — saving quota for other regions"
        markets.append(w)
    open_markets = [m for m in markets if m["is_open"] and not m["city_capped"]]

    sent_today = count_outreach_emails_sent_today(db)

    # Count ready qualified 'new' leads & due follow-ups
    emailed_addresses = {
        (e or "").strip().lower()
        for e in db.scalars(select(EmailLog.to_email).where(EmailLog.status == "sent")).all()
        if e
    }
    new_leads = db.scalars(select(Lead).where(Lead.stage == "new")).all()
    ready_count = 0
    for ld in new_leads:
        em = (ld.contact_email or "").strip().lower()
        if not is_safe_outreach_email(em) or em in emailed_addresses or not ld.audit_id:
            continue
        aud = db.get(AuditReport, ld.audit_id)
        if aud and aud.mode == "live" and int(aud.http_status or 0) == 200:
            if cfg.min_site_score <= int(aud.overall_score or 0) <= cfg.max_site_score:
                ready_count += 1

    followup_due = 0
    if cfg.auto_followup_enabled:
        threshold = now - timedelta(days=max(1, int(cfg.followup_after_days or 3)))
        sent_leads = db.scalars(select(Lead).where(Lead.stage == "audit_sent")).all()
        for ld in sent_leads:
            if not is_safe_outreach_email(ld.contact_email):
                continue
            logs = db.scalars(
                select(EmailLog).where(EmailLog.lead_id == ld.id, EmailLog.status == "sent")
            ).all()
            if len(logs) == 1:
                fs = _as_utc(logs[0].sent_at)
                if fs and fs <= threshold:
                    followup_due += 1

    next_target = _select_next_city_niche(
        cfg, ignore_business_hours=False, now_utc=now, city_counts=city_counts
    )
    next_preview = (
        {
            "city": next_target[0],
            "niche_id": next_target[1],
            "niche_label": format_niche_label(next_target[1]),
            "local_time": next_target[2]["local_time"],
        }
        if next_target
        else None
    )

    events = db.scalars(
        select(AutopilotEvent).order_by(desc(AutopilotEvent.created_at)).limit(25)
    ).all()

    return {
        "enabled": bool(cfg.enabled),
        "mode": cfg.mode,
        "daily_email_limit": cfg.daily_email_limit,
        "min_delay_minutes": cfg.min_delay_minutes,
        "max_site_score": cfg.max_site_score,
        "min_site_score": cfg.min_site_score,
        "respect_business_hours": bool(cfg.respect_business_hours),
        "allow_weekends": bool(cfg.allow_weekends),
        "business_start_hour": cfg.business_start_hour,
        "business_end_hour": cfg.business_end_hour,
        "auto_followup_enabled": bool(cfg.auto_followup_enabled),
        "followup_after_days": cfg.followup_after_days,
        "imap_reply_check_enabled": bool(cfg.imap_reply_check_enabled),
        "imap_host": cfg.imap_host,
        "imap_port": cfg.imap_port,
        "attach_pdf": bool(cfg.attach_pdf),
        "target_niches": niches,
        "target_cities": cities,
        "available_niches": [
            {"id": p.id, "label": p.label, "avg_deal_usd": p.avg_deal_usd, "group": p.group}
            for p in NICHE_PRESETS.values()
        ],
        "available_markets": GLOBAL_MARKET_PRESETS,
        "sent_today": sent_today,
        "daily_remaining": max(0, cfg.daily_email_limit - sent_today),
        "queued_ready_leads": ready_count,
        "followup_due_count": followup_due,
        "open_markets_count": len(open_markets),
        "per_city_daily_cap": per_city_cap,
        "markets": markets,
        "next_target": next_preview,
        "email_configured": any_email_configured,
        "email_provider": email_cfg.provider,
        "sender_pool": {
            "active_count": sender_pool["active_count"],
            "total_senders": sender_pool["total_senders"],
            "total_daily_capacity": sender_pool["total_daily_capacity"],
            "total_sent_today": sender_pool["total_sent_today"],
            "total_remaining_today": sender_pool["total_remaining_today"],
            "unified_reply_to": sender_pool["unified_reply_to"],
        },
        "last_run_at": cfg.last_run_at.isoformat() if cfg.last_run_at else "",
        "last_email_sent_at": cfg.last_email_sent_at.isoformat() if cfg.last_email_sent_at else "",
        "last_reply_check_at": cfg.last_reply_check_at.isoformat() if cfg.last_reply_check_at else "",
        "last_status_message": cfg.last_status_message,
        "totals": {
            "discovered": int(cfg.total_discovered or 0),
            "emails_sent": int(cfg.total_emails_sent or 0),
            "followups_sent": int(cfg.total_followups_sent or 0),
            "replies_detected": int(cfg.total_replies_detected or 0),
        },
        "recent_events": [
            {
                "id": e.id,
                "event_type": e.event_type,
                "title": e.title,
                "details": e.details,
                "lead_id": e.lead_id,
                "city": e.city,
                "niche": e.niche,
                "created_at": e.created_at.isoformat() if e.created_at else "",
            }
            for e in events
        ],
    }


async def autopilot_scheduler_loop() -> None:
    """Background 60-second heartbeat running inside FastAPI lifespan."""
    # Never auto-run background ticks during pytest
    if os.getenv("PYTEST_CURRENT_TEST"):
        return
    await asyncio.sleep(5)
    while True:
        try:
            db = SessionLocal()
            try:
                cfg = get_or_create_autopilot_config(db)
                if cfg.enabled:
                    await run_autopilot_cycle(db, force_now=False, dry_run=False)
            finally:
                db.close()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Autopilot heartbeat error: %s", exc)
        await asyncio.sleep(60)
