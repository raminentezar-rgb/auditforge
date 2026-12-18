"""Branded 3-tier interactive Client Proposal & Quote HTML generator (Print-to-PDF ready)."""

from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote


def render_client_proposal_html(
    audit_data: dict[str, Any],
    *,
    audit_id: str,
    white_label: bool = True,
    agency_name: str = "AuditForge Studio",
    agency_tagline: str = "High-Converting Web Engineering & Technical SEO",
    agency_email: str = "hello@yourstudio.com",
    agency_website: str = "https://yourstudio.com",
    accent_color: str = "#0F766E",
    offer_price_usd: int = 1200,
) -> str:
    """Build an executive, white-label 3-tier Good/Better/Best proposal grounded in real audit findings."""
    brand = agency_name if white_label else "AuditForge"
    tagline = agency_tagline if white_label else "Website Performance, SEO & Conversion Optimization"
    accent = accent_color if (white_label and accent_color.startswith("#") and len(accent_color) in (4, 7)) else "#0F766E"
    domain = str(audit_data.get("domain") or "client-website.com")
    url = str(audit_data.get("url") or f"https://{domain}")
    overall = int(audit_data.get("overall_score", 0))
    seo = int(audit_data.get("seo_score", 0))
    speed = int(audit_data.get("performance_score", 0))
    sec = int(audit_data.get("security_score", 0))
    ux = int(audit_data.get("ux_score", 0))
    target_score = 96 if overall < 92 else 99

    findings = audit_data.get("findings") or []
    actionable = [f for f in findings if str(f.get("severity", "")).lower() in ("critical", "warning")]

    # Calculate crisp rounded Good / Better / Best pricing anchored on agency default offer
    raw_offer = max(250, int(offer_price_usd or 1200))
    if raw_offer <= 600:
        sprint_price = raw_offer
        growth_price = max(raw_offer + 350, int(round((raw_offer * 1.9) / 50) * 50))
        retainer_price = 79
    else:
        growth_price = raw_offer
        sprint_price = max(350, int(round((growth_price * 0.5) / 50) * 50))
        retainer_price = 99 if growth_price < 1600 else 149

    now = datetime.now(timezone.utc)
    valid_until = (now + timedelta(days=14)).strftime("%B %d, %Y")
    today_str = now.strftime("%B %d, %Y")

    scope_items_html = []
    for f in actionable[:8]:
        sev = str(f.get("severity", "warning")).lower()
        pill_cls = "sev-crit" if sev == "critical" else "sev-warn"
        cat = str(f.get("category", "seo")).upper()
        title = html.escape(str(f.get("title", "")))
        rec = html.escape(str(f.get("recommendation", "")))
        metric = html.escape(str(f.get("metric", "")))
        scope_items_html.append(
            f"""<li>
              <div class="scope-top">
                <span class="sev {pill_cls}">{html.escape(sev.upper())}</span>
                <span class="cat">{html.escape(cat)}</span>
                {f'<span class="metric">{metric}</span>' if metric else ''}
              </div>
              <strong>{title}</strong>
              <p>{rec}</p>
            </li>"""
        )
    if not scope_items_html:
        scope_items_html.append(
            "<li><strong>Continuous Performance, Core Web Vitals &amp; Conversion Polish</strong>"
            "<p>Keep technical health above 95/100 while optimizing above-the-fold conversion rates.</p></li>"
        )

    def _approve_mailto(tier_label: str, price_label: str) -> str:
        subj = quote(f"Proposal Approved ({tier_label} - {price_label}) — {domain}")
        body = quote(
            f"Hi {brand} team,\n\n"
            f"We'd like to move forward with the {tier_label} ({price_label}) for {domain}.\n"
            f"Please share the kickoff checklist and next available slot for a quick 15-minute call.\n"
        )
        return f"mailto:{html.escape(agency_email)}?subject={subj}&body={body}"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Optimization Proposal for {html.escape(domain)} — {html.escape(brand)}</title>
  <link rel="icon" type="image/svg+xml" href="/static/img/favicon.svg?v=1.3.0">
  <style>
    :root {{
      --bg:#F7F6F2; --card:#FFFFFF; --ink:#0F172A; --sub:#475569; --muted:#64748B;
      --accent:{html.escape(accent)}; --border:rgba(15,23,42,0.1);
    }}
    * {{ box-sizing:border-box; }}
    body {{
      margin:0; font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
      background:var(--bg); color:var(--ink); line-height:1.6;
    }}
    .topbar {{
      background:#0B1220; color:#F8FAFC; padding:12px 24px;
      display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap;
    }}
    .topbar-left {{ display:flex; align-items:center; gap:10px; font-size:0.88rem; color:#CBD5E1; }}
    .topbar-actions {{ display:flex; gap:10px; flex-wrap:wrap; }}
    .btn {{
      display:inline-flex; align-items:center; justify-content:center; gap:6px;
      padding:9px 16px; border-radius:9px; text-decoration:none; border:none; cursor:pointer;
      font-weight:700; font-size:0.86rem; transition:opacity 140ms ease;
    }}
    .btn:hover {{ opacity:0.9; }}
    .btn-primary {{ background:var(--accent); color:#FFFFFF; }}
    .btn-ghost {{ background:rgba(255,255,255,0.1); color:#FFFFFF; border:1px solid rgba(255,255,255,0.18); }}
    .btn-outline {{ background:#FFFFFF; color:var(--ink); border:1px solid var(--border); }}
    .wrap {{ max-width:980px; margin:30px auto 64px; padding:0 20px; }}
    .sheet {{
      background:var(--card); border:1px solid var(--border); border-radius:18px;
      padding:38px 40px; box-shadow:0 12px 34px rgba(15,23,42,0.06);
    }}
    .prop-head {{
      display:flex; justify-content:space-between; align-items:flex-start; gap:18px; flex-wrap:wrap;
      padding-bottom:22px; border-bottom:2px solid var(--accent); margin-bottom:26px;
    }}
    .brand-row {{ display:flex; align-items:center; gap:12px; }}
    .brand-name {{ font-size:1.3rem; font-weight:800; color:var(--accent); letter-spacing:-0.025em; }}
    .brand-tag {{ font-size:0.84rem; color:var(--muted); }}
    .meta-right {{ text-align:right; font-size:0.84rem; color:var(--muted); }}
    .eyebrow {{
      font-size:0.74rem; font-weight:800; letter-spacing:0.08em; text-transform:uppercase;
      color:var(--accent); margin-bottom:6px;
    }}
    h1 {{ margin:0 0 8px; font-size:2rem; letter-spacing:-0.03em; line-height:1.18; }}
    .lead {{ margin:0 0 24px; color:var(--sub); font-size:0.98rem; max-width:740px; }}
    .lift-banner {{
      display:grid; grid-template-columns: 1.4fr 1fr; gap:18px; align-items:center;
      background:#0B1220; color:#F8FAFC; border-radius:14px; padding:22px 26px; margin-bottom:28px;
    }}
    .lift-scores {{ display:flex; align-items:center; gap:18px; flex-wrap:wrap; }}
    .score-pill {{
      background:rgba(255,255,255,0.07); border:1px solid rgba(255,255,255,0.14);
      border-radius:12px; padding:12px 18px; min-width:130px; text-align:center;
    }}
    .score-pill small {{ display:block; font-size:0.7rem; letter-spacing:0.06em; color:#94A3B8; text-transform:uppercase; }}
    .score-pill strong {{ font-size:1.85rem; font-weight:800; }}
    .score-pill.after {{ border-color:rgba(45,212,191,0.45); background:rgba(15,118,110,0.28); }}
    .score-pill.after strong {{ color:#5EEAD4; }}
    .mini-bars {{ display:grid; grid-template-columns:repeat(2, 1fr); gap:8px 14px; font-size:0.82rem; color:#CBD5E1; }}
    .mini-bars b {{ color:#FFFFFF; }}
    h2 {{ margin:30px 0 12px; font-size:1.24rem; letter-spacing:-0.02em; }}
    .scope-list {{
      list-style:none; padding:0; margin:0; display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:12px;
    }}
    .scope-list li {{
      background:var(--bg); border:1px solid var(--border); border-radius:12px; padding:14px 16px;
    }}
    .scope-top {{ display:flex; align-items:center; gap:7px; margin-bottom:6px; flex-wrap:wrap; }}
    .sev {{ font-size:0.68rem; font-weight:800; padding:2px 7px; border-radius:999px; }}
    .sev-crit {{ background:#FDECEC; color:#B91C1C; }}
    .sev-warn {{ background:#FEF4E2; color:#B45309; }}
    .cat {{ font-size:0.7rem; font-weight:700; color:var(--muted); }}
    .metric {{ margin-left:auto; font-family:monospace; font-size:0.74rem; color:var(--sub); }}
    .scope-list li strong {{ display:block; font-size:0.92rem; margin-bottom:4px; }}
    .scope-list li p {{ margin:0; font-size:0.82rem; color:var(--sub); }}
    .tiers {{ display:grid; grid-template-columns:repeat(3, minmax(0, 1fr)); gap:16px; margin-top:14px; }}
    .tier {{
      border:1px solid var(--border); border-radius:14px; padding:22px 20px; background:var(--bg);
      display:flex; flex-direction:column; gap:10px; position:relative;
    }}
    .tier.recommended {{
      background:#FFFFFF; border:2px solid var(--accent);
      box-shadow:0 12px 28px rgba(15,118,110,0.12);
    }}
    .rec-tag {{
      position:absolute; top:-11px; right:16px; background:var(--accent); color:#FFFFFF;
      font-size:0.68rem; font-weight:800; letter-spacing:0.06em; padding:3px 10px; border-radius:999px;
      text-transform:uppercase;
    }}
    .tier-name {{ font-size:1.05rem; font-weight:800; }}
    .tier-time {{ font-size:0.78rem; color:var(--muted); }}
    .tier-price {{ font-size:1.95rem; font-weight:800; letter-spacing:-0.03em; color:var(--ink); }}
    .tier-price span {{ font-size:0.84rem; font-weight:500; color:var(--muted); }}
    .tier ul {{ list-style:none; padding:0; margin:4px 0 auto; display:grid; gap:7px; font-size:0.83rem; color:var(--sub); }}
    .tier ul li::before {{ content:"✓ "; color:var(--accent); font-weight:800; }}
    .timeline {{ display:grid; grid-template-columns:repeat(4, minmax(0, 1fr)); gap:12px; margin-top:12px; }}
    .step {{ background:var(--bg); border:1px solid var(--border); border-radius:12px; padding:14px; }}
    .step small {{ display:block; font-weight:800; font-size:0.72rem; color:var(--accent); margin-bottom:4px; }}
    .step strong {{ display:block; font-size:0.88rem; margin-bottom:4px; }}
    .step p {{ margin:0; font-size:0.78rem; color:var(--sub); }}
    .signoff {{
      margin-top:30px; padding:22px 24px; border-radius:14px;
      background:#F0FAF7; border:1px solid rgba(15,118,110,0.28);
      display:flex; justify-content:space-between; align-items:center; gap:16px; flex-wrap:wrap;
    }}
    @media (max-width:860px) {{
      .lift-banner, .scope-list, .tiers, .timeline {{ grid-template-columns:1fr; }}
      .sheet {{ padding:24px 20px; }}
      .meta-right {{ text-align:left; }}
    }}
    @media print {{
      .topbar, .no-print {{ display:none !important; }}
      body {{ background:#FFFFFF; }}
      .wrap {{ margin:0; max-width:none; padding:0; }}
      .sheet {{ border:none; box-shadow:none; padding:14px; }}
    }}
  </style>
</head>
<body>
  <div class="topbar no-print">
    <div class="topbar-left">
      <strong>Client Proposal Ready</strong> · Prepared for <strong>{html.escape(domain)}</strong>
    </div>
    <div class="topbar-actions">
      <a class="btn btn-ghost" href="/report/{html.escape(audit_id)}" target="_blank" rel="noopener">View Audit Report</a>
      <a class="btn btn-ghost" href="/api/audits/{html.escape(audit_id)}/pdf">Download Audit PDF</a>
      <button type="button" class="btn btn-primary" onclick="window.print()">Print / Save Proposal PDF</button>
    </div>
  </div>

  <main class="wrap">
    <article class="sheet">
      <div class="prop-head">
        <div class="brand-row">
          <img src="/static/img/logo-mark.svg?v=1.3.0" alt="" width="40" height="40" style="border-radius:10px; display:block;">
          <div>
            <div class="brand-name">{html.escape(brand)}</div>
            <div class="brand-tag">{html.escape(tagline)}</div>
          </div>
        </div>
        <div class="meta-right">
          <div><strong>Prepared:</strong> {today_str}</div>
          <div><strong>Valid Until:</strong> {valid_until}</div>
          <div>{html.escape(agency_email)} · {html.escape(agency_website)}</div>
        </div>
      </div>

      <div class="eyebrow">WEBSITE OPTIMIZATION &amp; CONVERSION PROPOSAL</div>
      <h1>Performance, Security &amp; SEO Roadmap for {html.escape(domain)}</h1>
      <p class="lead">
        Based on our live technical inspection of <strong>{html.escape(url)}</strong>, we identified
        <strong>{len(actionable)} actionable improvement(s)</strong> impacting search rankings, security trust signals,
        and visitor-to-lead conversion rate. Below is a clear, fixed-price plan to bring your site above <strong>{target_score}/100</strong>.
      </p>

      <div class="lift-banner">
        <div class="lift-scores">
          <div class="score-pill">
            <small>Current Health</small>
            <strong>{overall}/100</strong>
          </div>
          <div style="font-size:1.6rem; color:#5EEAD4; font-weight:800;">&rarr;</div>
          <div class="score-pill after">
            <small>Target After Fixes</small>
            <strong>{target_score}+/100</strong>
          </div>
        </div>
        <div class="mini-bars">
          <div>SEO Score: <b>{seo}/100</b></div>
          <div>Speed Score: <b>{speed}/100</b></div>
          <div>Security Score: <b>{sec}/100</b></div>
          <div>UX &amp; CRO Score: <b>{ux}/100</b></div>
        </div>
      </div>

      <h2>1. Exact Technical Scope Detected on {html.escape(domain)}</h2>
      <ul class="scope-list">
        {''.join(scope_items_html)}
      </ul>

      <h2>2. Investment Options (Fixed Transparent Pricing)</h2>
      <div class="tiers">
        <div class="tier">
          <div class="tier-name">Technical Quick-Fix Sprint</div>
          <div class="tier-time">Delivery: 3–5 Business Days</div>
          <div class="tier-price">${sprint_price:,} <span>one-time</span></div>
          <ul>
            <li>Resolve all {len(actionable)} detected SEO, Speed &amp; Security findings</li>
            <li>Harden HTTP security headers (HSTS, CSP, X-Frame, Referrer)</li>
            <li>Deploy Schema.org JSON-LD + optimized Title &amp; Meta tags</li>
            <li>Edge caching &amp; compression setup to slash TTFB</li>
            <li>Before &amp; After White-Label PDF verification proof</li>
          </ul>
          <a class="btn btn-outline no-print" href="{_approve_mailto('Technical Quick-Fix Sprint', f'${sprint_price:,}')}">Choose Quick-Fix Sprint</a>
        </div>

        <div class="tier recommended">
          <span class="rec-tag">Recommended</span>
          <div class="tier-name">Full Growth &amp; Conversion Overhaul</div>
          <div class="tier-time">Delivery: 7–10 Business Days</div>
          <div class="tier-price">${growth_price:,} <span>one-time</span></div>
          <ul>
            <li>Everything included in the Technical Quick-Fix Sprint</li>
            <li>High-converting above-the-fold hero &amp; mobile UX refresh</li>
            <li>Optimized lead-capture forms &amp; click-to-call / WhatsApp CTAs</li>
            <li>WebP image optimization &amp; Core Web Vitals tuning</li>
            <li>30 days post-launch warranty &amp; priority engineering support</li>
          </ul>
          <a class="btn btn-primary no-print" href="{_approve_mailto('Full Growth Overhaul', f'${growth_price:,}')}">Approve Recommended Plan</a>
        </div>

        <div class="tier">
          <div class="tier-name">Monthly Care &amp; Retainer</div>
          <div class="tier-time">Optional Add-On · Cancel Anytime</div>
          <div class="tier-price">${retainer_price:,} <span>/month</span></div>
          <ul>
            <li>Automated weekly health, speed &amp; SSL Watchlist monitoring</li>
            <li>Instant regression alerts if site score or uptime drops</li>
            <li>Monthly plugin, security header &amp; backup hygiene</li>
            <li>Monthly executive PDF health report sent to your inbox</li>
            <li>2 hours/month of minor copy or landing-page updates</li>
          </ul>
          <a class="btn btn-outline no-print" href="{_approve_mailto('Monthly Care Retainer', f'${retainer_price:,}/mo')}">Add Monthly Care</a>
        </div>
      </div>

      <h2>3. 7-Day Zero-Downtime Delivery Process</h2>
      <div class="timeline">
        <div class="step"><small>DAY 1</small><strong>Backup &amp; Access</strong><p>Full site &amp; DNS backup plus baseline staging snapshot.</p></div>
        <div class="step"><small>DAYS 2–4</small><strong>Security &amp; SEO</strong><p>Deploy hardened headers, Schema JSON-LD, meta tags &amp; alt fixes.</p></div>
        <div class="step"><small>DAYS 5–6</small><strong>Speed &amp; CRO</strong><p>Configure Cloudflare/caching, WebP media &amp; mobile CTA polish.</p></div>
        <div class="step"><small>DAY 7</small><strong>Re-Audit Proof</strong><p>Deliver verified {overall} &rarr; {target_score}+/100 PDF report &amp; walkthrough.</p></div>
      </div>

      <div class="signoff">
        <div>
          <strong style="font-size:1.02rem;">Ready to kick off {html.escape(domain)} this week?</strong>
          <div style="font-size:0.86rem; color:var(--sub);">Reply to <strong>{html.escape(agency_email)}</strong>{f' or visit <strong>{html.escape(agency_website)}</strong>' if (agency_website or '').strip() else ''} to confirm your preferred option.</div>
        </div>
        <a class="btn btn-primary no-print" href="{_approve_mailto('Full Growth Overhaul', f'${growth_price:,}')}">Approve &amp; Book Kickoff &rarr;</a>
      </div>
    </article>
  </main>
</body>
</html>"""
