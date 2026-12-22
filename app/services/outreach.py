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


def generate_outreach_pitch(
    audit_data: dict[str, Any],
    *,
    company_name: str | None = None,
    niche: str = "Small Business",
    agency_name: str = "AuditForge Studio",
    agency_website: str = "https://yourstudio.com",
    offer_price_usd: int = 1200,
    pdf_attached: bool = False,
) -> dict[str, str]:
    """Generate a concise, high-converting cold email grounded in exact audit findings."""
    company = company_name or infer_company_name(
        audit_data.get("url", ""), audit_data.get("page_title", "")
    )
    domain = _clean_display_domain(audit_data.get("domain") or audit_data.get("url", ""))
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

    clean_niche = (niche or "local business").replace("_", " ").strip().lower()

    if overall < 60:
        angle = f"Quick fix list for {domain} (scored {overall}/100)"
    elif overall < 82:
        angle = f"3 quick wins spotted on {domain}"
    else:
        angle = f"Small speed & conversion note for {domain}"

    if pdf_attached:
        pdf_line = (
            "I've attached a short, step-by-step PDF fix checklist your team can use right away — zero strings attached."
        )
        closing_q = 'Just reply "Yes" if you would like a quick 2-minute breakdown on how to fix these with zero downtime.'
    else:
        pdf_line = (
            "I put together a short, step-by-step PDF fix checklist your team or developer can follow — completely free, zero strings attached."
        )
        closing_q = 'Just reply "Yes" and I will send the full PDF report right over.'

    sig_site = f"\n{agency_website.strip()}" if (agency_website or "").strip() else ""
    body = (
        f"Hi {company} team,\n\n"
        f"I was reviewing {clean_niche} websites today and ran a quick technical & speed check on {domain} "
        f"(overall health score: {overall}/100).\n\n"
        f"Here are the top {len(actionable)} issues currently holding back your Google visibility or inquiries:\n"
        f"{bullets_text}\n\n"
        f"{pdf_line}\n\n"
        f"{closing_q}\n\n"
        f"Best,\n"
        f"{agency_name}"
        f"{sig_site}"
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
) -> dict[str, Any]:
    """Generate Cold Email, Day-3 Follow-Up, and punchy WhatsApp/LinkedIn DM from real audit findings."""
    cold = generate_outreach_pitch(
        audit_data,
        company_name=company_name,
        niche=niche,
        agency_name=agency_name,
        agency_website=agency_website,
        offer_price_usd=offer_price_usd,
    )
    company = company_name or infer_company_name(
        audit_data.get("url", ""), audit_data.get("page_title", "")
    )
    domain = _clean_display_domain(audit_data.get("domain") or audit_data.get("url", ""))
    overall = int(audit_data.get("overall_score", 0))
    findings = audit_data.get("findings") or []
    top_issues = [f for f in findings if f.get("severity") in ("critical", "warning")][:2]
    issue_names = " and ".join(str(i.get("title", "")).strip() for i in top_issues) or "a few technical SEO & speed gaps"

    report_line = f"\nHere is the live interactive report: {report_url}" if report_url else ""
    proposal_line = f"\nI also drafted a 3-option fixed-price fix roadmap here: {proposal_url}" if proposal_url else ""

    sig_site = f"\n{agency_website.strip()}" if (agency_website or "").strip() else ""
    followup_subject = f"Re: {cold['subject']}"
    followup_body = (
        f"Hi {company} team,\n\n"
        f"Just bumping this up in case my earlier note got buried — I still have the free step-by-step PDF fix checklist "
        f"ready for {domain} (currently scoring {overall}/100, mainly due to {issue_names}).{report_line}{proposal_line}\n\n"
        f'Happy to drop it straight into your inbox with zero strings attached — just reply "Yes" if you would like a copy.\n\n'
        f"Best,\n{agency_name}{sig_site}"
    )

    dm_link = f" Full visual breakdown: {report_url}" if report_url else ""
    social_dm = (
        f"Hi {company} team! Quick heads-up — I ran a technical check on {domain} and noticed it's scoring "
        f"{overall}/100 due to {issue_names}.{dm_link} "
        f"We fix these exact gaps in 3–5 days (starts at ${max(350, int(round((offer_price_usd * 0.5) / 50) * 50)):,}). "
        f"Want me to send over the free PDF fix checklist?"
    )

    return {
        "cold_email": cold,
        "followup_email": {"subject": followup_subject, "body": followup_body},
        "social_dm": {"body": social_dm},
    }
