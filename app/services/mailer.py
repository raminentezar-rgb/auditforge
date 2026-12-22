"""White-label HTML email designer and real SMTP / Resend delivery service."""

from __future__ import annotations

import base64
import html
import re
import smtplib
import ssl
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import EmailSettings, SenderAccount, SenderDispatch, WorkspaceSettings


EMAIL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_MX_CACHE: dict[str, tuple[bool, float]] = {}

_BOGUS_MX_HOSTS = {
    "",
    ".",
    "localhost",
    "localhost.localdomain",
    "127.0.0.1",
    "0.0.0.0",
    "::1",
    "null",
    "invalid",
    "example.com",
}
_PARKING_MX_SUFFIXES = (
    "sedoparking.com",
    "bodis.com",
    "parkingcrew.net",
    "parklogic.com",
    "above.com",
    "dan.com",
    "hugedomains.com",
    ".local",
    ".localhost",
    ".invalid",
    ".internal",
)


def _extract_valid_mx_hosts(answers: list[dict[str, Any]]) -> list[str]:
    """Parse DNS MX answers, returning real non-null, non-localhost, non-parking MX exchange hosts."""
    parsed: list[tuple[int, str]] = []
    for a in answers:
        if int(a.get("type", 0)) != 15:
            continue
        raw = str(a.get("data", "")).strip()
        if not raw or raw == "0 .":
            continue
        parts = raw.split()
        try:
            prio = int(parts[0]) if len(parts) >= 2 else 10
        except ValueError:
            prio = 10
        exchange = parts[-1].rstrip(".").lower()
        if exchange in _BOGUS_MX_HOSTS or "." not in exchange:
            continue
        if any(exchange == s or exchange.endswith("." + s.lstrip(".")) or exchange.endswith(s) for s in _PARKING_MX_SUFFIXES):
            continue
        parsed.append((prio, exchange))
    parsed.sort(key=lambda item: item[0])
    return [host for _, host in parsed]


def verify_email_domain_mx(email_addr: str) -> tuple[bool, str]:
    """Verify recipient domain has valid, resolvable MX mail records via Cloudflare DNS-over-HTTPS (port 443).

    Rejects domains with missing MX, RFC 7505 Null MX ('0 .'), bogus localhost/parking MX targets,
    or unresolvable MX exchange hostnames. Fails open (True) only on transient network errors.
    """
    em = (email_addr or "").strip().lower()
    if not is_valid_email(em):
        return False, "invalid_syntax"
    domain = em.split("@", 1)[1]
    if domain in ("gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com"):
        return True, "major_provider"

    now_ts = datetime.now(timezone.utc).timestamp()
    cached = _MX_CACHE.get(domain)
    if cached and (now_ts - cached[1]) < 43200:  # 12-hour cache
        return cached[0], "cached"

    try:
        with httpx.Client(timeout=4.5) as client:
            resp = client.get(
                "https://cloudflare-dns.com/dns-query",
                params={"name": domain, "type": "MX"},
                headers={"Accept": "application/dns-json"},
            )
            if resp.status_code != 200:
                return True, "dns_http_fallback"
            data = resp.json()
            status = int(data.get("Status", 0))
            answers = data.get("Answer") or []
            if status != 0:
                _MX_CACHE[domain] = (False, now_ts)
                return False, "dns_nxdomain"

            mx_hosts = _extract_valid_mx_hosts(answers)
            if not mx_hosts:
                _MX_CACHE[domain] = (False, now_ts)
                return False, "no_valid_mx_record"

            # Verify primary MX exchange host actually resolves (catches dead / parked / bogus MX targets)
            mx_resolved = False
            for mx_host in mx_hosts[:2]:
                a_resp = client.get(
                    "https://cloudflare-dns.com/dns-query",
                    params={"name": mx_host, "type": "A"},
                    headers={"Accept": "application/dns-json"},
                )
                if a_resp.status_code != 200:
                    mx_resolved = True
                    break
                a_data = a_resp.json()
                a_ans = a_data.get("Answer") or []
                if int(a_data.get("Status", 0)) == 0 and any(int(x.get("type", 0)) in (1, 5, 28) for x in a_ans):
                    mx_resolved = True
                    break

            _MX_CACHE[domain] = (mx_resolved, now_ts)
            return mx_resolved, ("mx_ok" if mx_resolved else "mx_host_unresolvable")
    except Exception:
        return True, "dns_timeout_fallback"
EMAIL_LOGO_CID = "auditforge-logo"
_STATIC_IMG_DIR = Path(__file__).resolve().parent.parent.parent / "static" / "img"
EMAIL_LOGO_PATH = _STATIC_IMG_DIR / "email-logo.png"
_FALLBACK_LOGO_PATH = _STATIC_IMG_DIR / "auditforge-icon-512.png"


def get_email_logo_bytes() -> bytes | None:
    """Load the crisp transparent PNG AuditForge site logo for inline email embedding."""
    for path in (EMAIL_LOGO_PATH, _FALLBACK_LOGO_PATH):
        if path.exists():
            try:
                return path.read_bytes()
            except Exception:
                continue
    return None


def get_email_logo_data_uri() -> str:
    """Return a data URI of the site logo for browser-based email preview iframes."""
    raw = get_email_logo_bytes()
    if not raw:
        return ""
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def _break_auto_links(text: str) -> str:
    """Prevent Gmail/Apple Mail from auto-turning dark-banner text into ugly blue links."""
    escaped = html.escape(text)
    return escaped.replace(".", "&#8203;.").replace("@", "&#8203;@")


@dataclass
class EffectiveEmailConfig:
    """Resolved outbound email delivery configuration (UI settings with .env fallback)."""

    provider: str  # "smtp" | "resend" | "brevo"
    smtp_host: str
    smtp_port: int
    smtp_username: str
    smtp_password: str
    smtp_use_tls: bool
    resend_api_key: str
    from_name: str
    from_email: str
    reply_to_email: str
    attach_pdf_default: bool
    configured: bool
    active_source: str  # "ui" | "env" | "pool" | "none"
    missing_fields: list[str]
    brevo_api_key: str = ""
    sender_id: str | None = None
    sender_label: str = ""


def is_valid_email(addr: str) -> bool:
    return bool(addr and EMAIL_RE.match(addr.strip()))


def safe_hex(color: str | None, fallback: str = "#0F766E") -> str:
    val = (color or "").strip()
    return val if HEX_COLOR_RE.match(val) else fallback


def safe_domain_slug(domain_or_url: str) -> str:
    raw = (domain_or_url or "website").strip()
    if "://" in raw:
        raw = urlparse(raw).netloc or raw
    raw = raw.removeprefix("www.")
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", raw).strip("-.")
    return slug[:60] or "website"


def _agency_initials(agency_name: str) -> str:
    words = [w for w in re.split(r"[\s\-_]+", (agency_name or "AF").strip()) if w]
    if not words:
        return "AF"
    # Respect CamelCase brand first words like "AuditForge Studio" -> "AF"
    first_caps = [c for c in words[0] if c.isupper()]
    if len(first_caps) >= 2:
        return (first_caps[0] + first_caps[1])[:2]
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


def _score_palette(score: int) -> tuple[str, str, str, str]:
    """Return (fg_color, bg_tint, border_tint, status_label) for a 0-100 score."""
    if score >= 80:
        return ("#047857", "#ECFDF5", "#A7F3D0", "STRONG")
    if score >= 55:
        return ("#B45309", "#FFFBEB", "#FDE68A", "NEEDS WORK")
    return ("#B91C1C", "#FEF2F2", "#FECACA", "CRITICAL")


def _is_public_url(url: str) -> bool:
    if not url:
        return False
    low = url.strip().lower()
    if not (low.startswith("http://") or low.startswith("https://")):
        return False
    host = (urlparse(low).hostname or "").lower()
    return host not in ("localhost", "127.0.0.1", "0.0.0.0", "::1")


def resolve_email_config(
    row: EmailSettings | None,
    ws: WorkspaceSettings | None = None,
) -> EffectiveEmailConfig:
    """Resolve effective sender config, preferring saved UI values and falling back to .env."""
    ui_has_smtp = bool(row and row.smtp_host.strip())
    ui_has_resend = bool(row and row.resend_api_key.strip())
    ui_saved = bool(row and (ui_has_smtp or ui_has_resend or row.from_email.strip() or row.smtp_username.strip()))

    provider = (row.provider if row and ui_saved else settings.MAIL_PROVIDER) or "smtp"
    provider = provider.strip().lower()
    if provider not in ("smtp", "resend"):
        provider = "smtp"

    smtp_host = (row.smtp_host.strip() if row and row.smtp_host.strip() else settings.SMTP_HOST)
    smtp_port = int(row.smtp_port) if (row and row.smtp_port) else settings.SMTP_PORT
    smtp_username = (row.smtp_username.strip() if row and row.smtp_username.strip() else settings.SMTP_USERNAME)
    smtp_password = (row.smtp_password if row and row.smtp_password else settings.SMTP_PASSWORD)
    smtp_use_tls = bool(row.smtp_use_tls) if row is not None else settings.SMTP_USE_TLS
    resend_api_key = (row.resend_api_key.strip() if row and row.resend_api_key.strip() else settings.RESEND_API_KEY)

    default_agency_name = ws.agency_name if ws else settings.APP_NAME
    default_agency_email = ws.agency_email if ws else ""

    from_name = (
        (row.from_name.strip() if row and row.from_name.strip() else "")
        or settings.MAIL_FROM_NAME
        or default_agency_name
        or "AuditForge Studio"
    )
    from_email = (
        (row.from_email.strip() if row and row.from_email.strip() else "")
        or settings.MAIL_FROM_EMAIL
        or (smtp_username if is_valid_email(smtp_username) else "")
        or (default_agency_email if is_valid_email(default_agency_email) else "")
    )
    reply_to_email = (
        (row.reply_to_email.strip() if row and row.reply_to_email.strip() else "")
        or settings.MAIL_REPLY_TO
        or from_email
    )
    attach_pdf_default = bool(row.attach_pdf_default) if row is not None else True

    missing: list[str] = []
    if provider == "resend":
        if not resend_api_key:
            missing.append("Resend API Key")
        if not is_valid_email(from_email):
            missing.append("From Email")
    else:
        if not smtp_host:
            missing.append("SMTP Host")
        if not smtp_username:
            missing.append("SMTP Username")
        if not smtp_password:
            missing.append("SMTP Password")
        if not is_valid_email(from_email):
            missing.append("From Email")

    configured = len(missing) == 0
    if not configured:
        source = "none"
    elif (provider == "smtp" and ui_has_smtp) or (provider == "resend" and ui_has_resend):
        source = "ui"
    else:
        source = "env"

    return EffectiveEmailConfig(
        provider=provider,
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_username=smtp_username,
        smtp_password=smtp_password,
        smtp_use_tls=smtp_use_tls,
        resend_api_key=resend_api_key,
        from_name=from_name,
        from_email=from_email,
        reply_to_email=reply_to_email,
        attach_pdf_default=attach_pdf_default,
        configured=configured,
        active_source=source,
        missing_fields=missing,
    )


def _render_pillar_cell(label: str, score: int) -> str:
    fg, bg, _border, _tag = _score_palette(score)
    clamped = max(4, min(100, int(score)))
    return f"""
      <td width="50%" valign="top" style="padding:5px;">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:8px;">
          <tr>
            <td style="padding:9px 11px;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                <tr>
                  <td style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:10px;font-weight:700;letter-spacing:0.08em;color:#64748B;text-transform:uppercase;">{html.escape(label)}</td>
                  <td align="right" style="font-family:'SFMono-Regular',Consolas,'Liberation Mono',Menlo,monospace;font-size:13px;font-weight:700;color:{fg};">{score}<span style="font-size:10px;font-weight:500;color:#94A3B8;">/100</span></td>
                </tr>
              </table>
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-top:6px;background:#F1F5F9;border-radius:99px;height:5px;">
                <tr>
                  <td width="{clamped}%" style="background:{fg};border-radius:99px;height:5px;font-size:1px;line-height:5px;">&nbsp;</td>
                  <td style="font-size:1px;line-height:5px;">&nbsp;</td>
                </tr>
              </table>
            </td>
          </tr>
        </table>
      </td>
    """


def _render_bullet_card(line: str, accent: str, index: int) -> str:
    """Turn a '- Title (Metric): Impact' bullet line into a sleek executive finding card."""
    clean = re.sub(r"^[\-\*\u2022]\s*", "", line.strip())
    title_part = clean
    detail_part = ""
    if ":" in clean:
        left, right = clean.split(":", 1)
        if len(left.strip()) <= 95:
            title_part = left.strip()
            detail_part = right.strip()

    # Extract optional trailing (Metric) pill from title
    metric_badge = ""
    m = re.search(r"\(([^()]{1,36})\)\s*$", title_part)
    if m:
        metric_text = m.group(1).strip()
        title_part = title_part[: m.start()].strip()
        metric_badge = (
            f'<span style="display:inline-block;margin-left:8px;padding:2px 7px;border-radius:99px;'
            f"background:#FFFFFF;border:1px solid #E2E8F0;font-family:'SFMono-Regular',Consolas,monospace;"
            f'font-size:11px;font-weight:600;color:#475569;vertical-align:middle;">{html.escape(metric_text)}</span>'
        )

    low = clean.lower()
    if any(k in low for k in ("missing", "no https", "broken", "critical", "slow", "blocked", "exposed", "0/")):
        stripe = "#DC2626"
        bg = "#FEF2F2"
        dot_bg = "#DC2626"
    elif index == 0:
        stripe = "#D97706"
        bg = "#FFFBEB"
        dot_bg = "#D97706"
    else:
        stripe = accent
        bg = "#F8FAFC"
        dot_bg = accent

    detail_html = (
        f'<div style="margin-top:4px;font-size:13.5px;line-height:1.55;color:#475569;">{html.escape(detail_part)}</div>'
        if detail_part
        else ""
    )
    return f"""
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin:0 0 10px 0;background:{bg};border:1px solid #E2E8F0;border-left:4px solid {stripe};border-radius:8px;">
        <tr>
          <td style="padding:12px 14px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
            <div style="font-size:14px;font-weight:700;color:#0F172A;line-height:1.4;">
              <span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:{dot_bg};margin-right:7px;vertical-align:middle;"></span>{html.escape(title_part)}{metric_badge}
            </div>
            {detail_html}
          </td>
        </tr>
      </table>
    """


def _format_body_blocks(body: str, accent: str) -> tuple[str, bool]:
    """Convert plain-text outreach body into polished HTML blocks; returns (html, had_bullets)."""
    text = (body or "").replace("\r\n", "\n").strip()
    if not text:
        return ("", False)

    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    html_parts: list[str] = []
    had_bullets = False
    bullet_idx = 0

    for b_idx, block in enumerate(blocks):
        lines = [ln.rstrip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue

        # Check if this block contains bullet items (possibly preceded by a lead-in sentence)
        bullet_lines = [ln for ln in lines if re.match(r"^\s*[\-\*\u2022]\s+", ln)]
        if bullet_lines:
            had_bullets = True
            non_bullets_before: list[str] = []
            bullets_started = False
            trailing_lines: list[str] = []
            for ln in lines:
                if re.match(r"^\s*[\-\*\u2022]\s+", ln):
                    bullets_started = True
                    if non_bullets_before:
                        intro = "<br>".join(html.escape(x) for x in non_bullets_before)
                        html_parts.append(
                            f'<p style="margin:0 0 12px 0;font-size:15px;line-height:1.65;color:#1E293B;font-weight:600;">{intro}</p>'
                        )
                        non_bullets_before = []
                    html_parts.append(_render_bullet_card(ln, accent, bullet_idx))
                    bullet_idx += 1
                elif not bullets_started:
                    non_bullets_before.append(ln)
                else:
                    trailing_lines.append(ln)
            if trailing_lines:
                tail = "<br>".join(html.escape(x) for x in trailing_lines)
                html_parts.append(
                    f'<p style="margin:8px 0 14px 0;font-size:15px;line-height:1.65;color:#334155;">{tail}</p>'
                )
            continue

        # First short greeting line (e.g. "Hi Lo studio team,")
        if b_idx == 0 and len(lines) == 1 and len(lines[0]) <= 70:
            html_parts.append(
                f'<p style="margin:0 0 14px 0;font-size:16px;font-weight:700;line-height:1.5;color:#0F172A;">{html.escape(lines[0])}</p>'
            )
            continue

        # Trailing sign-off block ("Best,\nStudio Name\nhttps://...")
        if b_idx == len(blocks) - 1 and re.match(r"^(best|regards|cheers|thanks|warmly|sincerely)\b", lines[0], re.I):
            signoff_lines = []
            for s_i, sln in enumerate(lines):
                if sln.lower().startswith(("http://", "https://")):
                    safe_u = html.escape(sln)
                    signoff_lines.append(
                        f'<a href="{safe_u}" style="color:{accent};text-decoration:none;font-weight:600;">{safe_u}</a>'
                    )
                elif s_i == 1:
                    signoff_lines.append(f'<strong style="color:#0F172A;">{html.escape(sln)}</strong>')
                else:
                    signoff_lines.append(html.escape(sln))
            html_parts.append(
                '<p style="margin:18px 0 0 0;font-size:14.5px;line-height:1.65;color:#475569;">'
                + "<br>".join(signoff_lines)
                + "</p>"
            )
            continue

        # Standard paragraph (auto-link explicit https:// URLs)
        rendered_lines = []
        for ln in lines:
            escaped = html.escape(ln)
            escaped = re.sub(
                r"(https?://[^\s<]+)",
                rf'<a href="\1" style="color:{accent};text-decoration:underline;font-weight:600;">\1</a>',
                escaped,
            )
            rendered_lines.append(escaped)
        html_parts.append(
            '<p style="margin:0 0 14px 0;font-size:15px;line-height:1.65;color:#334155;">'
            + "<br>".join(rendered_lines)
            + "</p>"
        )

    return ("\n".join(html_parts), had_bullets)


def render_outreach_email_html(
    *,
    subject: str,
    body: str,
    company_name: str,
    domain: str,
    niche: str = "Business",
    audit_data: dict[str, Any] | None = None,
    agency_name: str = "AuditForge Studio",
    agency_tagline: str = "High-Converting Web Engineering & Technical SEO",
    agency_email: str = "hello@yourstudio.com",
    agency_website: str = "https://yourstudio.com",
    accent_color: str = "#0F766E",
    attach_pdf: bool = True,
    pdf_filename: str = "",
    report_url: str = "",
    proposal_url: str = "",
    reply_to_email: str = "",
    channel: str = "cold_email",
    logo_src: str = "",
) -> str:
    """Render an executive, email-client-safe white-label HTML outreach email."""
    accent = safe_hex(accent_color, "#0F766E")
    initials = _agency_initials(agency_name)
    clean_domain = (domain or "").replace("https://", "").replace("http://", "").split("/")[0] or "your website"
    badge_label = "FOLLOW-UP AUDIT BRIEF" if channel == "followup_email" else "WEBSITE HEALTH AUDIT"

    if logo_src:
        hero_logo_cell = (
            f'<td width="44" height="44" align="center" valign="middle" style="line-height:0;">'
            f'<img src="{html.escape(logo_src)}" width="44" height="44" alt="{html.escape(agency_name)}" '
            f'style="display:block;width:44px;height:44px;border:0;border-radius:11px;">'
            f"</td>"
        )
        footer_logo_cell = (
            f'<td width="28" valign="middle" style="padding-right:10px;line-height:0;">'
            f'<img src="{html.escape(logo_src)}" width="28" height="28" alt="{html.escape(agency_name)}" '
            f'style="display:block;width:28px;height:28px;border:0;border-radius:7px;">'
            f"</td>"
        )
    else:
        hero_logo_cell = (
            f'<td width="40" height="40" align="center" valign="middle" '
            f'style="background-color:{accent};border-radius:10px;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Helvetica,Arial,sans-serif;font-size:15px;font-weight:800;color:#FFFFFF;letter-spacing:-0.02em;">'
            f"{html.escape(initials)}</td>"
        )
        footer_logo_cell = ""

    domain_href = f"https://{clean_domain}" if "." in clean_domain and " " not in clean_domain else ""
    if domain_href:
        hero_domain_html = (
            f'<a href="{html.escape(domain_href)}" target="_blank" '
            f'style="color:#FFFFFF;text-decoration:none;">{_break_auto_links(clean_domain)}</a>'
        )
    else:
        hero_domain_html = _break_auto_links(clean_domain)

    overall = None
    seo = speed = security = ux = None
    crit_count = warn_count = 0
    findings: list[dict[str, Any]] = []
    if audit_data:
        overall = int(audit_data.get("overall_score", 0))
        seo = int(audit_data.get("seo_score", 0))
        speed = int(audit_data.get("performance_score", 0))
        security = int(audit_data.get("security_score", 0))
        ux = int(audit_data.get("ux_score", 0))
        crit_count = int(audit_data.get("critical_count", 0))
        warn_count = int(audit_data.get("warning_count", 0))
        findings = list(audit_data.get("findings") or [])

    preheader = (
        f"Technical & conversion audit for {clean_domain} — Overall Score {overall}/100 ({crit_count} critical findings)."
        if overall is not None
        else f"Personalized website performance & SEO audit for {clean_domain}."
    )

    # 1) Visual Scorecard Dashboard Strip
    scorecard_html = ""
    if overall is not None:
        o_fg, o_bg, o_border, o_label = _score_palette(overall)
        counts_line = (
            f"{crit_count} Critical &middot; {warn_count} Warnings"
            if (crit_count or warn_count)
            else "Technical Health Snapshot"
        )
        scorecard_html = f"""
          <tr>
            <td style="padding:24px 28px 6px 28px;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:12px;">
                <tr>
                  <td style="padding:14px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                      <tr>
                        <td class="af-stack-overall" width="34%" valign="middle" align="center" style="background:{o_bg};border:1px solid {o_border};border-radius:10px;padding:14px 10px;">
                          <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:10px;font-weight:700;letter-spacing:0.1em;color:#475569;text-transform:uppercase;">OVERALL HEALTH</div>
                          <div style="margin:6px 0 4px 0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:34px;font-weight:800;line-height:1;color:{o_fg};">{overall}<span style="font-size:14px;font-weight:600;color:#64748B;">/100</span></div>
                          <div style="display:inline-block;padding:3px 9px;border-radius:99px;background:{o_fg};color:#FFFFFF;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:10px;font-weight:700;letter-spacing:0.06em;">{o_label}</div>
                          <div style="margin-top:7px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:11px;color:#64748B;">{counts_line}</div>
                        </td>
                        <td class="af-stack-pillars" width="66%" valign="middle" style="padding-left:10px;">
                          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                            <tr>
                              {_render_pillar_cell("SEO", seo or 0)}
                              {_render_pillar_cell("Speed", speed or 0)}
                            </tr>
                            <tr>
                              {_render_pillar_cell("Security", security or 0)}
                              {_render_pillar_cell("UX & CRO", ux or 0)}
                            </tr>
                          </table>
                        </td>
                      </tr>
                    </table>
                  </td>
                </tr>
              </table>
            </td>
          </tr>
        """

    # 2) Formatted Editorial Body
    body_html, had_bullets = _format_body_blocks(body, accent)

    # If the user's message has no bullet findings (e.g. Day-3 Follow-Up), show a sleek compact 2-finding snapshot
    extra_findings_html = ""
    if not had_bullets and findings:
        top_two = [f for f in findings if f.get("severity") in ("critical", "warning")][:2]
        if top_two:
            cards = []
            for idx, item in enumerate(top_two):
                metric_sfx = f" ({item.get('metric')})" if item.get("metric") else ""
                cards.append(
                    _render_bullet_card(
                        f"- {item.get('title', 'Technical opportunity')}{metric_sfx}: {item.get('business_impact', '')}",
                        accent,
                        idx,
                    )
                )
            extra_findings_html = f"""
              <div style="margin-top:16px;padding-top:14px;border-top:1px dashed #E2E8F0;">
                <div style="margin-bottom:10px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:11px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;color:#64748B;">TOP PRIORITY OPPORTUNITIES SPOTTED</div>
                {"".join(cards)}
              </div>
            """

    # 3) PDF Attachment Pill + CTA Buttons
    pdf_badge_html = ""
    if attach_pdf and pdf_filename:
        pdf_badge_html = f"""
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-bottom:14px;background:#FFFFFF;border:1px solid #CBD5E1;border-radius:8px;">
            <tr>
              <td style="padding:10px 14px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
                <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                  <tr>
                    <td style="font-size:13px;font-weight:700;color:#0F172A;">
                      <span style="display:inline-block;padding:2px 7px;border-radius:5px;background:{accent};color:#FFFFFF;font-size:10px;font-weight:700;letter-spacing:0.06em;margin-right:8px;vertical-align:middle;">PDF ATTACHED</span>
                      <span style="font-family:'SFMono-Regular',Consolas,monospace;font-size:12.5px;color:#0F172A;">{html.escape(pdf_filename)}</span>
                    </td>
                  </tr>
                  <tr>
                    <td style="padding-top:4px;font-size:12.5px;color:#64748B;">
                      Full white-label technical breakdown &amp; prioritized fix checklist included as an attachment.
                    </td>
                  </tr>
                </table>
              </td>
            </tr>
          </table>
        """

    cta_buttons: list[str] = []
    if _is_public_url(report_url):
        cta_buttons.append(
            f'<td style="padding:0 10px 8px 0;">'
            f'<a href="{html.escape(report_url)}" target="_blank" style="display:inline-block;padding:12px 20px;border-radius:8px;background:{accent};color:#FFFFFF;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Helvetica,Arial,sans-serif;font-size:14px;font-weight:700;text-decoration:none;">View Interactive Audit Report &rarr;</a>'
            f"</td>"
        )
    if _is_public_url(proposal_url):
        cta_buttons.append(
            f'<td style="padding:0 0 8px 0;">'
            f'<a href="{html.escape(proposal_url)}" target="_blank" style="display:inline-block;padding:11px 18px;border-radius:8px;background:#FFFFFF;border:1px solid #CBD5E1;color:#0F172A;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Helvetica,Arial,sans-serif;font-size:13.5px;font-weight:700;text-decoration:none;">Review 3-Option Proposal</a>'
            f"</td>"
        )
    if not cta_buttons:
        reply_addr = reply_to_email or agency_email
        if is_valid_email(reply_addr):
            mailto_href = f"mailto:{reply_addr}?subject={quote('Re: ' + (subject or 'Website Audit'))}"
            cta_buttons.append(
                f'<td style="padding:0 10px 8px 0;">'
                f'<a href="{html.escape(mailto_href)}" style="display:inline-block;padding:12px 22px;border-radius:8px;background:{accent};color:#FFFFFF;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Helvetica,Arial,sans-serif;font-size:14px;font-weight:700;text-decoration:none;">Reply to Request Your 5-Day Fix Plan &rarr;</a>'
                f"</td>"
            )

    cta_row_html = (
        f'<table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr>{"".join(cta_buttons)}</tr></table>'
        if cta_buttons
        else ""
    )

    website_clean = (agency_website or "").strip()
    website_display = website_clean.replace("https://", "").replace("http://", "").rstrip("/")
    website_link_html = (
        f' &middot; <a href="{html.escape(website_clean)}" style="color:{accent};text-decoration:none;font-weight:600;">{html.escape(website_display)}</a>'
        if website_clean.startswith(("http://", "https://"))
        else ""
    )
    email_link_html = (
        f'<a href="mailto:{html.escape(agency_email)}" style="color:#475569;text-decoration:none;">{html.escape(agency_email)}</a>'
        if is_valid_email(agency_email)
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="x-apple-disable-message-reformatting">
  <title>{html.escape(subject or f"Website Health Audit — {clean_domain}")}</title>
  <style>
    @media only screen and (max-width: 520px) {{
      .af-stack-overall, .af-stack-pillars {{ display: block !important; width: 100% !important; box-sizing: border-box !important; }}
      .af-stack-pillars {{ padding-left: 0 !important; padding-top: 10px !important; }}
      .af-hide-sm {{ display: none !important; }}
    }}
  </style>
</head>
<body style="margin:0;padding:0;background-color:#F4F3EF;-webkit-font-smoothing:antialiased;">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;font-size:1px;line-height:1px;">
    {html.escape(preheader)}
  </div>
  <table role="presentation" dir="ltr" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:#F4F3EF;padding:28px 14px;direction:ltr;text-align:left;">
    <tr>
      <td align="center">
        <table role="presentation" dir="ltr" width="600" cellspacing="0" cellpadding="0" border="0" style="max-width:600px;width:100%;background-color:#FFFFFF;border-radius:16px;overflow:hidden;border:1px solid #E2E8F0;box-shadow:0 12px 32px rgba(15,23,42,0.08);direction:ltr;text-align:left;">
          <!-- Top Brand Accent Bar -->
          <tr>
            <td style="height:5px;background-color:{accent};font-size:1px;line-height:5px;">&nbsp;</td>
          </tr>

          <!-- Executive Obsidian Hero Banner -->
          <tr>
            <td style="background-color:#0B1220;padding:26px 28px 24px 28px;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                <tr>
                  <td valign="middle">
                    <table role="presentation" cellspacing="0" cellpadding="0" border="0">
                      <tr>
                        {hero_logo_cell}
                        <td style="padding-left:12px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
                          <div style="font-size:15.5px;font-weight:700;color:#FFFFFF;line-height:1.25;">{html.escape(agency_name)}</div>
                          <div style="font-size:11.5px;color:#94A3B8;line-height:1.3;margin-top:2px;">{html.escape(agency_tagline)}</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td align="right" valign="middle" class="af-hide-sm">
                    <span style="display:inline-block;padding:5px 10px;border-radius:99px;background-color:#13233A;border:1px solid #1E3A5F;font-family:'SFMono-Regular',Consolas,monospace;font-size:10px;font-weight:700;letter-spacing:0.08em;color:#5EEAD4;">{badge_label}</span>
                  </td>
                </tr>
              </table>

              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-top:20px;border-top:1px solid #1E293B;padding-top:18px;">
                <tr>
                  <td style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
                    <div style="font-size:10.5px;font-weight:700;letter-spacing:0.12em;text-transform:uppercase;color:#5EEAD4;">PREPARED EXCLUSIVELY FOR {html.escape((company_name or 'YOUR TEAM').upper())}</div>
                    <div style="margin-top:6px;font-size:23px;font-weight:800;letter-spacing:-0.02em;color:#FFFFFF;line-height:1.25;">{hero_domain_html}</div>
                    <div style="margin-top:5px;font-size:12.5px;color:#94A3B8;">Industry Benchmark: {_break_auto_links(niche or 'Local Business')} &middot; Live Technical &amp; Conversion Diagnostics</div>
                  </td>
                </tr>
              </table>
            </td>
          </tr>

          <!-- Visual Scorecard Strip -->
          {scorecard_html}

          <!-- Personalized Email Body -->
          <tr>
            <td style="padding:22px 28px 18px 28px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
              {body_html}
              {extra_findings_html}
            </td>
          </tr>

          <!-- Action CTA & Attachment Banner -->
          <tr>
            <td style="padding:4px 28px 26px 28px;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:#F0FDFA;border:1px solid #CCFBF1;border-radius:12px;">
                <tr>
                  <td style="padding:18px 20px;">
                    {pdf_badge_html}
                    {cta_row_html}
                    <div style="margin-top:6px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:12.5px;line-height:1.5;color:#475569;">
                      Questions or want a quick 5-minute Loom walkthrough? Simply hit <strong>Reply</strong> directly to this email.
                    </div>
                  </td>
                </tr>
              </table>
            </td>
          </tr>

          <!-- Executive Agency Footer -->
          <tr>
            <td style="background:#F8FAFC;border-top:1px solid #E2E8F0;padding:18px 28px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                <tr>
                  <td valign="middle">
                    <table role="presentation" cellspacing="0" cellpadding="0" border="0">
                      <tr>
                        {footer_logo_cell}
                        <td style="font-size:12.5px;color:#334155;">
                          <strong style="color:#0F172A;">{html.escape(agency_name)}</strong>
                          <div style="margin-top:2px;font-size:12px;color:#64748B;">
                            {email_link_html}{website_link_html}
                          </div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td align="right" valign="middle" style="font-size:11px;color:#94A3B8;">
                    Verified Technical Audit Dispatch
                  </td>
                </tr>
              </table>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def render_personal_outreach_html(body: str) -> str:
    """Render ultra-lightweight, 1-on-1 human-style HTML for cold first-touch & follow-up emails.

    Avoids heavy dark banners, tables, and inline images so emails land in Primary Inbox and
    read like a genuine personal note typed directly in Gmail rather than an automated blast.
    """
    text = (body or "").replace("\r\n", "\n").strip()
    if not text:
        return "<!DOCTYPE html><html><body></body></html>"

    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    parts: list[str] = []
    for block in blocks:
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        if all(re.match(r"^[\-\*\u2022]\s+", ln) for ln in lines):
            items_html: list[str] = []
            for ln in lines:
                clean = re.sub(r"^[\-\*\u2022]\s+", "", ln).strip()
                if ":" in clean:
                    left, right = clean.split(":", 1)
                    if len(left.strip()) <= 95:
                        items_html.append(
                            f'<li style="margin:0 0 6px 0;"><strong>{html.escape(left.strip())}:</strong> '
                            f"{html.escape(right.strip())}</li>"
                        )
                        continue
                items_html.append(f'<li style="margin:0 0 6px 0;">{html.escape(clean)}</li>')
            parts.append(
                '<ul style="margin:0 0 14px 0;padding-left:20px;">' + "".join(items_html) + "</ul>"
            )
            continue

        # Mixed paragraph + bullet lines inside a single block
        para_buf: list[str] = []
        list_buf: list[str] = []

        def _flush_para() -> None:
            if para_buf:
                joined = "<br>".join(html.escape(x) for x in para_buf)
                parts.append(f'<p style="margin:0 0 13px 0;">{joined}</p>')
                para_buf.clear()

        def _flush_list() -> None:
            if list_buf:
                parts.append(
                    '<ul style="margin:0 0 14px 0;padding-left:20px;">' + "".join(list_buf) + "</ul>"
                )
                list_buf.clear()

        for ln in lines:
            if re.match(r"^[\-\*\u2022]\s+", ln):
                _flush_para()
                clean = re.sub(r"^[\-\*\u2022]\s+", "", ln).strip()
                if ":" in clean:
                    left, right = clean.split(":", 1)
                    if len(left.strip()) <= 95:
                        list_buf.append(
                            f'<li style="margin:0 0 6px 0;"><strong>{html.escape(left.strip())}:</strong> '
                            f"{html.escape(right.strip())}</li>"
                        )
                        continue
                list_buf.append(f'<li style="margin:0 0 6px 0;">{html.escape(clean)}</li>')
            else:
                _flush_list()
                para_buf.append(ln)
        _flush_para()
        _flush_list()

    inner = "\n".join(parts)
    return (
        '<!DOCTYPE html><html lang="en" dir="ltr"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1.0"></head>'
        '<body dir="ltr" style="margin:0;padding:0;background:#FFFFFF;color:#1F2937;'
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"
        'font-size:14.5px;line-height:1.6;">'
        f'<div dir="ltr" style="max-width:600px;color:#1F2937;">{inner}</div>'
        "</body></html>"
    )


def render_test_email_html(
    *,
    cfg: EffectiveEmailConfig,
    ws: WorkspaceSettings,
    recipient_email: str,
) -> tuple[str, str, str]:
    """Build (subject, plain_text, html_body) for the 'Send Test Email' verification."""
    subject = f"{ws.agency_name} — Outbound Email Delivery Verified"
    sample_audit = {
        "domain": "sample-prospect.com",
        "overall_score": 62,
        "seo_score": 54,
        "performance_score": 58,
        "security_score": 48,
        "ux_score": 88,
        "critical_count": 2,
        "warning_count": 3,
        "findings": [],
    }
    sent_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    sig_site = f"\n{ws.agency_website.strip()}" if (ws.agency_website or "").strip() else ""
    sender_note = f" ({cfg.sender_label})" if cfg.sender_label else ""
    plain_text = (
        f"Hi there,\n\n"
        f"Great news — your outbound email system in {ws.agency_name}{sender_note} is live and delivering beautifully!\n\n"
        f"Here is a live preview of how your prospect audit emails render:\n"
        f"- Delivery Provider ({cfg.provider.upper()}): Authenticated and verified on {sent_utc}.\n"
        f"- Branded Executive Design (White-Label): Your agency name, accent color, and real 4-pillar visual scorecards are automatically embedded.\n"
        f"- One-Click PDF Attachments (Ready): Every prospect email can attach your branded audit report PDF automatically.\n\n"
        f"You can now head to Lead CRM or Autopilot and reach prospects automatically with a single click.\n\n"
        f"Best,\n"
        f"{ws.agency_name}"
        f"{sig_site}"
    )
    logo_src = (
        f"cid:{EMAIL_LOGO_CID}"
        if (cfg.provider in ("smtp", "resend") and get_email_logo_bytes())
        else (f"{settings.APP_URL.rstrip('/')}/static/img/email-logo.png" if _is_public_url(settings.APP_URL) else "")
    )
    html_body = render_outreach_email_html(
        subject=subject,
        body=plain_text,
        company_name="Delivery Verification Test",
        domain="sample-prospect.com",
        niche=f"Test Dispatch to {recipient_email}",
        audit_data=sample_audit,
        agency_name=ws.agency_name,
        agency_tagline=ws.agency_tagline,
        agency_email=cfg.reply_to_email or cfg.from_email or ws.agency_email,
        agency_website=ws.agency_website,
        accent_color=ws.accent_color,
        attach_pdf=False,
        reply_to_email=cfg.reply_to_email,
        logo_src=logo_src,
    )
    return subject, plain_text, html_body


def _send_via_smtp(
    cfg: EffectiveEmailConfig,
    *,
    to_email: str,
    subject: str,
    plain_text: str,
    html_body: str,
    pdf_bytes: bytes | None = None,
    pdf_filename: str = "",
) -> str:
    # Gmail rejects / rewrites unverified dummy From addresses like hello@yourstudio.com
    effective_from = cfg.from_email
    if "gmail.com" in (cfg.smtp_host or "").lower() and is_valid_email(cfg.smtp_username):
        if not is_valid_email(effective_from) or effective_from.lower().endswith("@yourstudio.com"):
            effective_from = cfg.smtp_username

    # Google App Passwords are displayed with spaces (e.g. "abcd efgh ijkl mnop"); strip them cleanly
    smtp_password = cfg.smtp_password
    if "gmail.com" in (cfg.smtp_host or "").lower():
        smtp_password = smtp_password.replace(" ", "")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((cfg.from_name, effective_from))
    msg["To"] = to_email
    if cfg.reply_to_email and is_valid_email(cfg.reply_to_email) and not cfg.reply_to_email.lower().endswith("@yourstudio.com"):
        msg["Reply-To"] = cfg.reply_to_email
    else:
        msg["Reply-To"] = effective_from
    msg_id = make_msgid(domain=effective_from.split("@")[-1] if "@" in effective_from else "auditforge.local")
    msg["Message-ID"] = msg_id

    msg.set_content(plain_text or "Please view this email in an HTML-compatible email client.")
    msg.add_alternative(html_body, subtype="html")

    # Embed the crisp AuditForge PNG site logo inline via multipart/related CID so Gmail displays it directly
    if f"cid:{EMAIL_LOGO_CID}" in html_body:
        logo_bytes = get_email_logo_bytes()
        if logo_bytes:
            html_part = msg.get_body(preferencelist=("html",))
            if html_part is not None:
                html_part.add_related(
                    logo_bytes,
                    maintype="image",
                    subtype="png",
                    cid=f"<{EMAIL_LOGO_CID}>",
                    filename="auditforge-logo.png",
                    disposition="inline",
                )

    if pdf_bytes and pdf_filename:
        msg.add_attachment(
            pdf_bytes,
            maintype="application",
            subtype="pdf",
            filename=pdf_filename,
        )

    timeout = 12
    context = ssl.create_default_context()

    def _deliver_ssl(port: int) -> None:
        with smtplib.SMTP_SSL(cfg.smtp_host, port, timeout=timeout, context=context) as server:
            server.ehlo()
            if cfg.smtp_username:
                server.login(cfg.smtp_username, smtp_password)
            server.send_message(msg)

    def _deliver_starttls(port: int) -> None:
        with smtplib.SMTP(cfg.smtp_host, port, timeout=timeout) as server:
            server.ehlo()
            if cfg.smtp_use_tls:
                server.starttls(context=context)
                server.ehlo()
            if cfg.smtp_username:
                server.login(cfg.smtp_username, smtp_password)
            server.send_message(msg)

    try:
        if cfg.smtp_port == 465:
            _deliver_ssl(465)
        else:
            try:
                _deliver_starttls(cfg.smtp_port)
            except (TimeoutError, OSError, smtplib.SMTPConnectError):
                # Many ISP/campus/cloud firewalls block port 587 while keeping SSL port 465 open.
                if cfg.smtp_port == 587 and cfg.smtp_use_tls:
                    _deliver_ssl(465)
                else:
                    raise
    except smtplib.SMTPAuthenticationError as exc:
        raise RuntimeError(
            "SMTP authentication failed. Check your username and password (for Gmail, use a 16-character App Password)."
        ) from exc
    except smtplib.SMTPConnectError as exc:
        raise RuntimeError(
            f"Could not connect to SMTP server {cfg.smtp_host}:{cfg.smtp_port}. Check the host and port."
        ) from exc
    except TimeoutError as exc:
        raise RuntimeError(
            f"Connection to SMTP server {cfg.smtp_host}:{cfg.smtp_port} timed out. Try port 465 (SSL) or switch to Resend API."
        ) from exc
    except Exception as exc:
        raise RuntimeError(f"SMTP delivery failed: {exc}") from exc

    return msg_id


def _send_via_resend(
    cfg: EffectiveEmailConfig,
    *,
    to_email: str,
    subject: str,
    plain_text: str,
    html_body: str,
    pdf_bytes: bytes | None = None,
    pdf_filename: str = "",
) -> str:
    payload: dict[str, Any] = {
        "from": f"{cfg.from_name} <{cfg.from_email}>" if cfg.from_name else cfg.from_email,
        "to": [to_email],
        "subject": subject,
        "html": html_body,
        "text": plain_text,
    }
    if cfg.reply_to_email and is_valid_email(cfg.reply_to_email):
        payload["reply_to"] = cfg.reply_to_email

    resend_attachments: list[dict[str, Any]] = []
    if f"cid:{EMAIL_LOGO_CID}" in html_body:
        logo_bytes = get_email_logo_bytes()
        if logo_bytes:
            resend_attachments.append(
                {
                    "filename": "auditforge-logo.png",
                    "content": base64.b64encode(logo_bytes).decode("ascii"),
                    "content_id": EMAIL_LOGO_CID,
                }
            )
    if pdf_bytes and pdf_filename:
        resend_attachments.append(
            {
                "filename": pdf_filename,
                "content": base64.b64encode(pdf_bytes).decode("ascii"),
            }
        )
    if resend_attachments:
        payload["attachments"] = resend_attachments

    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {cfg.resend_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
    except Exception as exc:
        raise RuntimeError(f"Resend API request failed: {exc}") from exc

    if resp.status_code >= 400:
        detail = resp.text[:260]
        try:
            body = resp.json()
            detail = body.get("message") or body.get("error") or detail
        except Exception:
            pass
        raise RuntimeError(f"Resend API rejected the email ({resp.status_code}): {detail}")

    try:
        return str(resp.json().get("id", ""))
    except Exception:
        return ""


def _send_via_brevo(
    cfg: EffectiveEmailConfig,
    *,
    to_email: str,
    subject: str,
    plain_text: str,
    html_body: str,
    pdf_bytes: bytes | None = None,
    pdf_filename: str = "",
) -> str:
    """Deliver email via Brevo Transactional HTTP API v3 (300 free/day over HTTPS port 443)."""
    api_key = (cfg.brevo_api_key or cfg.resend_api_key or "").strip()
    payload: dict[str, Any] = {
        "sender": {"name": cfg.from_name or "AuditForge Studio", "email": cfg.from_email},
        "to": [{"email": to_email}],
        "subject": subject,
        "htmlContent": html_body,
        "textContent": plain_text,
    }
    if cfg.reply_to_email and is_valid_email(cfg.reply_to_email):
        payload["replyTo"] = {"name": cfg.from_name or "AuditForge Studio", "email": cfg.reply_to_email}
    if pdf_bytes and pdf_filename:
        payload["attachment"] = [
            {
                "name": pdf_filename,
                "content": base64.b64encode(pdf_bytes).decode("ascii"),
            }
        ]

    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                "https://api.brevo.com/v3/smtp/email",
                headers={
                    "api-key": api_key,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                json=payload,
            )
    except Exception as exc:
        raise RuntimeError(f"Brevo API request failed: {exc}") from exc

    if resp.status_code >= 400:
        detail = resp.text[:260]
        try:
            body = resp.json()
            detail = body.get("message") or body.get("code") or detail
        except Exception:
            pass
        raise RuntimeError(f"Brevo API rejected the email ({resp.status_code}): {detail}")

    try:
        return str(resp.json().get("messageId", ""))
    except Exception:
        return ""


def send_email_message(
    cfg: EffectiveEmailConfig,
    *,
    to_email: str,
    subject: str,
    plain_text: str,
    html_body: str,
    pdf_bytes: bytes | None = None,
    pdf_filename: str = "",
) -> str:
    """Deliver a styled multipart email via the configured provider (SMTP, Resend, or Brevo)."""
    if not is_valid_email(to_email):
        raise ValueError("Please enter a valid recipient email address (e.g. founder@company.com).")
    if not cfg.configured:
        missing = ", ".join(cfg.missing_fields) or "email sender settings"
        raise RuntimeError(
            f"Outbound email is not configured yet (missing: {missing}). "
            "Open White-Label & Plans -> Outbound Email Delivery to connect Gmail, SMTP, Brevo, or Resend."
        )

    if cfg.provider == "resend":
        return _send_via_resend(
            cfg,
            to_email=to_email.strip(),
            subject=subject.strip(),
            plain_text=plain_text,
            html_body=html_body,
            pdf_bytes=pdf_bytes,
            pdf_filename=pdf_filename,
        )
    if cfg.provider == "brevo":
        return _send_via_brevo(
            cfg,
            to_email=to_email.strip(),
            subject=subject.strip(),
            plain_text=plain_text,
            html_body=html_body,
            pdf_bytes=pdf_bytes,
            pdf_filename=pdf_filename,
        )
    return _send_via_smtp(
        cfg,
        to_email=to_email.strip(),
        subject=subject.strip(),
        plain_text=plain_text,
        html_body=html_body,
        pdf_bytes=pdf_bytes,
        pdf_filename=pdf_filename,
    )


# ============================================================================
# Multi-Sender Inbox Rotation Pool (Gmail x N, Custom SMTP, Brevo, Resend)
# ============================================================================


def sender_account_to_config(
    acc: SenderAccount,
    ws: WorkspaceSettings | None = None,
) -> EffectiveEmailConfig:
    """Convert a SenderAccount row into an EffectiveEmailConfig ready for delivery."""
    provider = (acc.provider or "smtp").strip().lower()
    if provider not in ("smtp", "resend", "brevo"):
        provider = "smtp"

    default_name = (ws.agency_name if ws else "") or settings.APP_NAME or "AuditForge Studio"
    from_name = (acc.from_name or "").strip() or default_name
    from_email = (acc.from_email or "").strip()
    if not is_valid_email(from_email) and is_valid_email(acc.smtp_username or ""):
        from_email = (acc.smtp_username or "").strip()
    reply_to = (acc.reply_to_email or "").strip() or from_email

    missing: list[str] = []
    if provider == "resend":
        if not (acc.api_key or "").strip():
            missing.append("Resend API Key")
        if not is_valid_email(from_email):
            missing.append("From Email")
    elif provider == "brevo":
        if not (acc.api_key or "").strip():
            missing.append("Brevo API Key")
        if not is_valid_email(from_email):
            missing.append("From Email")
    else:
        if not (acc.smtp_host or "").strip():
            missing.append("SMTP Host")
        if not (acc.smtp_username or "").strip():
            missing.append("SMTP Username")
        if not (acc.smtp_password or "").strip():
            missing.append("SMTP Password")
        if not is_valid_email(from_email):
            missing.append("From Email")

    return EffectiveEmailConfig(
        provider=provider,
        smtp_host=(acc.smtp_host or "").strip(),
        smtp_port=int(acc.smtp_port or 465),
        smtp_username=(acc.smtp_username or "").strip(),
        smtp_password=(acc.smtp_password or ""),
        smtp_use_tls=bool(acc.smtp_use_tls),
        resend_api_key=(acc.api_key or "").strip() if provider == "resend" else "",
        brevo_api_key=(acc.api_key or "").strip() if provider == "brevo" else "",
        from_name=from_name,
        from_email=from_email,
        reply_to_email=reply_to,
        attach_pdf_default=True,
        configured=len(missing) == 0,
        active_source="pool",
        missing_fields=missing,
        sender_id=acc.id,
        sender_label=acc.label or from_email,
    )


def ensure_sender_pool_seeded(db: Session, ws: WorkspaceSettings | None = None) -> list[SenderAccount]:
    """If the Sender Pool is empty and legacy EmailSettings is configured, auto-migrate it as Sender #1."""
    accounts = list(db.scalars(select(SenderAccount).order_by(SenderAccount.created_at)).all())
    if accounts:
        return accounts

    legacy = db.get(EmailSettings, 1)
    if legacy is None:
        return []
    cfg = resolve_email_config(legacy, ws)
    if not cfg.configured:
        return []

    label = "Primary Gmail" if "gmail.com" in cfg.smtp_host.lower() else f"Primary {cfg.provider.upper()}"
    seeded = SenderAccount(
        label=label,
        provider=cfg.provider,
        smtp_host=cfg.smtp_host or "smtp.gmail.com",
        smtp_port=cfg.smtp_port or 465,
        smtp_username=cfg.smtp_username,
        smtp_password=cfg.smtp_password,
        smtp_use_tls=cfg.smtp_use_tls,
        api_key=cfg.resend_api_key if cfg.provider == "resend" else "",
        from_name=cfg.from_name,
        from_email=cfg.from_email,
        reply_to_email=cfg.reply_to_email or cfg.from_email,
        daily_limit=12 if cfg.provider == "smtp" else 50,
        is_active=True,
    )
    db.add(seeded)
    db.commit()
    db.refresh(seeded)
    return [seeded]


def count_sender_sent_today(db: Session, sender_id: str) -> int:
    """Count real emails dispatched by a specific sender account in the last 24 hours."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    rows = db.scalars(
        select(SenderDispatch).where(
            SenderDispatch.sender_id == sender_id,
            SenderDispatch.status == "sent",
            SenderDispatch.sent_at >= cutoff,
        )
    ).all()
    return len(rows)


def lookup_lead_original_sender_id(db: Session, lead_id: str) -> str | None:
    """Return the sender_id that originally emailed this lead so Day-3 follow-ups stay on the same inbox."""
    row = db.scalars(
        select(SenderDispatch)
        .where(SenderDispatch.lead_id == lead_id, SenderDispatch.status == "sent")
        .order_by(SenderDispatch.sent_at)
    ).first()
    return row.sender_id if row else None


def record_sender_dispatch(
    db: Session,
    sender_acc: SenderAccount | None,
    *,
    lead_id: str | None,
    email_log_id: str | None,
    from_email: str,
    to_email: str,
    status: str,
    error_message: str = "",
) -> None:
    """Record dispatch event in sender_dispatches and update SenderAccount telemetry."""
    now = datetime.now(timezone.utc)
    if sender_acc is not None:
        if status == "sent":
            sender_acc.total_sent = int(sender_acc.total_sent or 0) + 1
            sender_acc.last_sent_at = now
            sender_acc.last_error = ""
        else:
            sender_acc.last_error = (error_message or "")[:400]
    db.add(
        SenderDispatch(
            sender_id=sender_acc.id if sender_acc else None,
            lead_id=lead_id,
            email_log_id=email_log_id,
            from_email=from_email,
            to_email=to_email,
            status=status,
            sent_at=now,
        )
    )
    db.commit()


def get_sender_pool_summary(db: Session, ws: WorkspaceSettings | None = None) -> dict[str, Any]:
    """Return full Multi-Sender Rotation Pool status with live per-inbox 24h usage."""
    accounts = ensure_sender_pool_seeded(db, ws)
    items: list[dict[str, Any]] = []
    active_count = 0
    total_capacity = 0
    total_sent_today = 0
    default_reply_to = (ws.agency_email if ws else "") or ""

    for acc in accounts:
        cfg = sender_account_to_config(acc, ws)
        sent_24h = count_sender_sent_today(db, acc.id)
        remaining = max(0, int(acc.daily_limit or 12) - sent_24h)
        is_ready = bool(acc.is_active and cfg.configured)
        if is_ready:
            active_count += 1
            total_capacity += int(acc.daily_limit or 12)
            total_sent_today += sent_24h
            if not default_reply_to and cfg.reply_to_email:
                default_reply_to = cfg.reply_to_email

        items.append(
            {
                "id": acc.id,
                "label": acc.label,
                "provider": cfg.provider,
                "smtp_host": cfg.smtp_host,
                "smtp_port": cfg.smtp_port,
                "smtp_username": cfg.smtp_username,
                "smtp_use_tls": cfg.smtp_use_tls,
                "has_secret": bool(acc.smtp_password if cfg.provider == "smtp" else acc.api_key),
                "from_name": cfg.from_name,
                "from_email": cfg.from_email,
                "reply_to_email": cfg.reply_to_email,
                "daily_limit": int(acc.daily_limit or 12),
                "sent_today": sent_24h,
                "remaining_today": remaining,
                "is_active": bool(acc.is_active),
                "configured": cfg.configured,
                "missing_fields": cfg.missing_fields,
                "total_sent": int(acc.total_sent or 0),
                "last_sent_at": acc.last_sent_at.isoformat() if acc.last_sent_at else "",
                "last_error": acc.last_error or "",
            }
        )

    return {
        "senders": items,
        "total_senders": len(items),
        "active_count": active_count,
        "total_daily_capacity": total_capacity,
        "total_sent_today": total_sent_today,
        "total_remaining_today": max(0, total_capacity - total_sent_today),
        "unified_reply_to": default_reply_to,
        "configured": active_count > 0,
    }


def select_next_sender(
    db: Session,
    ws: WorkspaceSettings | None = None,
    *,
    preferred_sender_id: str | None = None,
    enforce_per_sender_limit: bool = True,
) -> tuple[EffectiveEmailConfig, SenderAccount | None]:
    """Select the next eligible inbox using balanced Round-Robin rotation (with thread pinning support)."""
    accounts = ensure_sender_pool_seeded(db, ws)
    active_eligible: list[tuple[SenderAccount, EffectiveEmailConfig, int]] = []

    for acc in accounts:
        if not acc.is_active:
            continue
        cfg = sender_account_to_config(acc, ws)
        if not cfg.configured:
            continue
        sent_24h = count_sender_sent_today(db, acc.id)
        if enforce_per_sender_limit and sent_24h >= int(acc.daily_limit or 12):
            continue
        active_eligible.append((acc, cfg, sent_24h))

    if active_eligible:
        # 1) Pin to original sender inbox if requested (e.g. Day-3 Follow-Up or manual dropdown choice)
        if preferred_sender_id:
            for acc, cfg, _sent in active_eligible:
                if acc.id == preferred_sender_id:
                    return cfg, acc

        # 2) Balanced Round-Robin: pick least-recently-used sender (never-used first, then oldest last_sent_at)
        def _rr_key(item: tuple[SenderAccount, EffectiveEmailConfig, int]) -> tuple[int, float, int]:
            acc, _cfg, sent_24h = item
            if acc.last_sent_at is None:
                return (0, 0.0, sent_24h)
            dt = acc.last_sent_at
            ts = dt.replace(tzinfo=timezone.utc).timestamp() if dt.tzinfo is None else dt.timestamp()
            return (1, ts, sent_24h)

        active_eligible.sort(key=_rr_key)
        chosen_acc, chosen_cfg, _ = active_eligible[0]
        return chosen_cfg, chosen_acc

    # If accounts exist in the pool but all active ones exhausted their daily cap
    active_configured = [
        acc for acc in accounts if acc.is_active and sender_account_to_config(acc, ws).configured
    ]
    if active_configured and enforce_per_sender_limit:
        raise RuntimeError(
            f"All {len(active_configured)} active sender account(s) have reached their 24h safe daily limit. "
            "Add another Gmail/Brevo account or increase daily limits in White-Label & Plans."
        )

    # Graceful fallback to legacy EmailSettings / .env
    legacy_row = db.get(EmailSettings, 1)
    return resolve_email_config(legacy_row, ws), None
