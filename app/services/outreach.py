"""Personalized B2B cold outreach and redesign proposal generator."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse


def infer_company_name(url: str, page_title: str = "") -> str:
    """Derive a clean company name from a domain or page title, skipping WAF/error titles."""
    bad_titles = (
        "home",
        "welcome",
        "index",
        "homepage",
        "access denied",
        "403",
        "404",
        "not found",
        "just a moment",
        "attention required",
        "cloudflare",
        "blocked",
        "error",
        "forbidden",
        "untitled",
    )
    if page_title:
        cleaned = page_title.split("|")[0].split("—")[0].split("–")[0].split("-")[0].strip()
        low = cleaned.lower()
        if cleaned and len(cleaned) <= 45 and not any(b == low or b in low for b in bad_titles):
            return cleaned
    host = urlparse(url).netloc.lower()
    host = host.removeprefix("www.")
    root = host.split(".")[0]
    parts = [p.capitalize() for p in root.replace("_", "-").split("-") if p]
    return " ".join(parts) if parts else "Your Team"


def _clean_display_domain(domain_or_url: str) -> str:
    """Ensure email subjects/bodies always display a clean hostname, never raw tracking URLs."""
    raw = (domain_or_url or "").strip()
    if not raw:
        return ""
    if "://" in raw or "/" in raw or "?" in raw:
        parsed = urlparse(raw if "://" in raw else f"https://{raw}")
        if parsed.hostname:
            return parsed.hostname.lower()
    return raw.split("/")[0].split("?")[0].lower()


def _format_signature(agency_name: str, sender_name: str = "", agency_website: str = "") -> str:
    """Build a natural human + studio email signature."""
    clean_sender = (sender_name or "").strip()
    clean_agency = (agency_name or "AuditForge Studio").strip()
    clean_site = (agency_website or "").strip()
    lines: list[str] = []
    if clean_sender and clean_sender.lower() != clean_agency.lower():
        lines.append(clean_sender)
    lines.append(clean_agency)
    if clean_site:
        lines.append(clean_site)
    return "\n".join(lines)


def generate_outreach_pitch(
    audit_data: dict[str, Any],
    *,
    company_name: str | None = None,
    niche: str = "Small Business",
    agency_name: str = "AuditForge Studio",
    agency_website: str = "https://yourstudio.com",
    offer_price_usd: int = 1200,
    pdf_attached: bool = False,
    sender_name: str = "",
) -> dict[str, str]:
    """Generate a natural, human-sounding cold email grounded in exact audit findings."""
    company = company_name or infer_company_name(
        audit_data.get("url", ""), audit_data.get("page_title", "")
    )
    domain = _clean_display_domain(audit_data.get("domain") or audit_data.get("url", ""))
    bare_domain = domain.removeprefix("www.") or domain
    overall = audit_data.get("overall_score", 0)
    findings = audit_data.get("findings", [])

    actionable = [f for f in findings if f.get("severity") in ("critical", "warning")][:3]
    if not actionable:
        actionable = [
            {
                "title": "Minor conversion & speed polish opportunities",
                "business_impact": "Fine-tuning page speed and above-the-fold CTA copy can lift inquiry rate.",
                "metric": f"{overall}/100",
            }
        ]

    bullet_lines = []
    for item in actionable:
        metric_suffix = f" ({item['metric']})" if item.get("metric") else ""
        bullet_lines.append(f"- {item['title']}{metric_suffix}: {item['business_impact']}")
    bullets_text = "\n".join(bullet_lines)

    if overall < 60:
        angle = f"quick note on {bare_domain}"
    elif overall < 82:
        angle = f"spotted a couple issues on {bare_domain}"
    else:
        angle = f"quick speed note on {bare_domain}"

    if pdf_attached:
        pdf_line = (
            "I attached a short, step-by-step PDF checklist your developer or team can use right away — zero strings attached."
        )
        closing_q = 'Happy to share a quick 2-minute walkthrough on fixing these without downtime if helpful — just reply "Yes".'
    else:
        pdf_line = (
            "I put together a short, step-by-step PDF checklist showing how your developer or team can fix these quickly — happy to send it over for free, no strings attached."
        )
        closing_q = 'Would you like me to email it over? Just reply "Yes".'

    signature = _format_signature(agency_name, sender_name=sender_name, agency_website=agency_website)
    body = (
        f"Hi {company} team,\n\n"
        f"I was just looking at {bare_domain} and noticed {len(actionable)} technical issues that are likely "
        f"holding back your Google visibility and inquiries:\n\n"
        f"{bullets_text}\n\n"
        f"{pdf_line}\n\n"
        f"{closing_q}\n\n"
        f"Best,\n"
        f"{signature}"
    )

    return {
        "subject": angle,
        "body": body,
    }


def generate_multichannel_outreach(
    audit_data: dict[str, Any],
    *,
    company_name: str | None = None,
    niche: str = "Small Business",
    agency_name: str = "AuditForge Studio",
    agency_website: str = "https://yourstudio.com",
    offer_price_usd: int = 1200,
    report_url: str = "",
    proposal_url: str = "",
    sender_name: str = "",
    original_subject: str = "",
) -> dict[str, Any]:
    """Generate Cold Email, Day-3 Follow-Up, and punchy WhatsApp/LinkedIn DM from real audit findings."""
    cold = generate_outreach_pitch(
        audit_data,
        company_name=company_name,
        niche=niche,
        agency_name=agency_name,
        agency_website=agency_website,
        offer_price_usd=offer_price_usd,
        sender_name=sender_name,
    )
    company = company_name or infer_company_name(
        audit_data.get("url", ""), audit_data.get("page_title", "")
    )
    domain = _clean_display_domain(audit_data.get("domain") or audit_data.get("url", ""))
    bare_domain = domain.removeprefix("www.") or domain
    overall = int(audit_data.get("overall_score", 0))
    findings = audit_data.get("findings") or []
    top_issues = [f for f in findings if f.get("severity") in ("critical", "warning")][:2]
    issue_names = " and ".join(str(i.get("title", "")).strip() for i in top_issues) or "a few technical SEO & speed gaps"

    report_line = f"\nLive report link: {report_url}" if report_url else ""
    proposal_line = f"\nOptional fix roadmap: {proposal_url}" if proposal_url else ""

    signature = _format_signature(agency_name, sender_name=sender_name, agency_website=agency_website)
    base_subj = (original_subject or cold["subject"]).strip()
    followup_subject = base_subj if base_subj.lower().startswith("re:") else f"Re: {base_subj}"
    followup_body = (
        f"Hi {company} team,\n\n"
        f"Just floating this back to the top of your inbox in case it got buried — I still have the free PDF fix checklist "
        f"ready for {bare_domain} (covering {issue_names}).{report_line}{proposal_line}\n\n"
        f'Want me to send it over? A quick "Yes" is all I need.\n\n'
        f"Best,\n{signature}"
    )

    dm_link = f" Full visual breakdown: {report_url}" if report_url else ""
    social_dm = (
        f"Hi {company} team! Quick heads-up — I ran a technical check on {bare_domain} and noticed it's scoring "
        f"{overall}/100 due to {issue_names}.{dm_link} "
        f"We fix these exact gaps in 3–5 days (starts at ${max(350, int(round((offer_price_usd * 0.5) / 50) * 50)):,}). "
        f"Want me to send over the free PDF fix checklist?"
    )

    return {
        "cold_email": cold,
        "followup_email": {"subject": followup_subject, "body": followup_body},
        "social_dm": {"body": social_dm},
    }
