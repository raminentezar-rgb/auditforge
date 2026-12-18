"""Async Python website audit engine (SEO, Performance, Security, UX/CRO)."""

from __future__ import annotations

import ipaddress
import re
import socket
import time
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.config import settings


@dataclass
class AuditFinding:
    """Single actionable finding surfaced by the website auditor."""

    category: str  # seo | performance | security | ux
    severity: str  # critical | warning | passed
    title: str
    business_impact: str
    recommendation: str
    metric: str = ""


SAMPLE_PROFILES: dict[str, dict[str, Any]] = {
    "local_clinic": {
        "domain": "brightsmile-dental-demo.com",
        "url": "http://brightsmile-dental-demo.com",
        "http_status": 200,
        "ttfb_ms": 1480.0,
        "total_time_ms": 2340.0,
        "headers": {
            "content-type": "text/html; charset=utf-8",
            "server": "Apache/2.4.41",
        },
        "robots_ok": False,
        "sitemap_ok": False,
        "html": """<!DOCTYPE html>
<html>
<head>
  <title>Home</title>
  <script src="/assets/jquery-1.12.js"></script>
  <script src="/assets/slider-heavy.js"></script>
  <script src="/assets/tracking-bundle.js"></script>
  <link rel="stylesheet" href="/css/theme.css">
</head>
<body>
  <div class="header">
    <img src="http://brightsmile-dental-demo.com/img/logo.png">
    <a href="/services">Services</a>
    <a href="/about">About</a>
  </div>
  <div class="hero">
    <img src="/img/clinic-banner.jpg">
    <img src="/img/team.jpg">
    <img src="/img/office.jpg">
    <p>Welcome to BrightSmile Dental Clinic in Austin. We offer cleanings, implants, and family dental care for over 15 years.</p>
  </div>
</body>
</html>""",
    },
    "ecommerce_store": {
        "domain": "nordic-roast-coffee-demo.com",
        "url": "https://nordic-roast-coffee-demo.com",
        "http_status": 200,
        "ttfb_ms": 920.0,
        "total_time_ms": 1610.0,
        "headers": {
            "content-type": "text/html; charset=utf-8",
            "content-encoding": "gzip",
            "x-content-type-options": "nosniff",
        },
        "robots_ok": True,
        "sitemap_ok": False,
        "html": """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Nordic Roast Coffee | Specialty Single-Origin Beans</title>
  <meta name="description" content="Small batch coffee.">
  <script src="/js/app.js"></script>
  <script src="/js/analytics.js"></script>
  <link rel="icon" href="/favicon.ico">
</head>
<body>
  <h1>Fresh Specialty Coffee</h1>
  <h1>Shop Bestsellers</h1>
  <img src="/img/bag1.jpg" alt="Ethiopian roast">
  <img src="/img/bag2.jpg">
  <img src="/img/bag3.jpg">
  <a href="/shop" class="btn">Shop Now</a>
  <form action="/newsletter"><input type="email" name="email"><button>Subscribe</button></form>
  <p>Roasted weekly in Seattle and shipped worldwide. Discover bright, balanced single-origin coffee beans sourced directly from partner farms.</p>
</body>
</html>""",
    },
    "saas_startup": {
        "domain": "pulsemetrics-cloud-demo.io",
        "url": "https://pulsemetrics-cloud-demo.io",
        "http_status": 200,
        "ttfb_ms": 210.0,
        "total_time_ms": 390.0,
        "headers": {
            "content-type": "text/html; charset=utf-8",
            "content-encoding": "br",
            "strict-transport-security": "max-age=31536000; includeSubDomains",
            "x-content-type-options": "nosniff",
            "x-frame-options": "DENY",
            "referrer-policy": "strict-origin-when-cross-origin",
            "content-security-policy": "default-src 'self'",
        },
        "robots_ok": True,
        "sitemap_ok": True,
        "html": """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>PulseMetrics — Real-Time Revenue Analytics for B2B SaaS</title>
  <meta name="description" content="Monitor MRR, churn, expansion revenue, and cohort retention in real time. Built for modern SaaS finance and growth teams.">
  <link rel="canonical" href="https://pulsemetrics-cloud-demo.io/">
  <link rel="icon" href="/favicon.svg">
  <meta property="og:title" content="PulseMetrics — Real-Time Revenue Analytics">
  <meta property="og:description" content="Monitor MRR and churn in real time.">
  <meta property="og:image" content="https://pulsemetrics-cloud-demo.io/og.png">
  <script type="application/ld+json">{"@context":"https://schema.org","@type":"SoftwareApplication","name":"PulseMetrics"}</script>
  <script defer src="/assets/app.js"></script>
</head>
<body>
  <header>
    <a href="/pricing">Pricing</a>
    <a href="/contact">Contact</a>
    <a href="/signup" class="cta">Start Free Trial</a>
  </header>
  <main>
    <h1>Real-Time Revenue Analytics Built for High-Growth SaaS Teams</h1>
    <h2>Connect Stripe in 2 Minutes</h2>
    <p>Track net revenue retention, expansion MRR, trial conversion rates, and investor-ready metrics without spreadsheets or SQL bottlenecks. Trusted by over 400 founders and finance leaders across North America and Europe.</p>
    <img src="/img/dashboard.webp" alt="PulseMetrics MRR analytics dashboard" loading="lazy">
    <form action="/demo"><input type="email" placeholder="Work email"><button type="submit">Book a Demo</button></form>
  </main>
</body>
</html>""",
    },
}


def normalize_url(raw_url: str) -> str:
    """Normalize a user-provided URL or bare domain."""
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError("URL cannot be empty.")
    if not re.match(r"^https?://", cleaned, flags=re.IGNORECASE):
        cleaned = f"https://{cleaned}"
    parsed = urlparse(cleaned)
    if not parsed.netloc or "." not in parsed.netloc and parsed.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError(f"Invalid website URL: {raw_url}")
    return cleaned


def _clamp(value: float, low: int = 0, high: int = 100) -> int:
    return max(low, min(high, int(round(value))))


def analyze_html_snapshot(
    *,
    url: str,
    html: str,
    headers: dict[str, str],
    http_status: int,
    ttfb_ms: float,
    total_time_ms: float,
    robots_ok: bool | None = None,
    sitemap_ok: bool | None = None,
    mode: str = "live",
    note: str = "",
) -> dict[str, Any]:
    """Run deterministic SEO, performance, security, and UX/CRO scoring on an HTML snapshot."""
    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    lower_headers = {k.lower(): v for k, v in headers.items()}
    soup = BeautifulSoup(html or "", "html.parser")
    page_size_kb = round(len((html or "").encode("utf-8")) / 1024.0, 2)

    findings: list[AuditFinding] = []

    # ------------------------------------------------------------------
    # 1. SEO & DISCOVERABILITY (100 pts)
    # ------------------------------------------------------------------
    seo_score = 100

    title_tag = soup.find("title")
    title_text = title_tag.get_text(strip=True) if title_tag else ""
    if not title_text:
        seo_score -= 22
        findings.append(
            AuditFinding(
                category="seo",
                severity="critical",
                title="Missing <title> tag",
                business_impact="Search engines and browser tabs cannot describe your business, severely hurting Google click-through rate.",
                recommendation="Add a unique 45–60 character <title> tag targeting your primary keyword and brand name.",
                metric="0 chars",
            )
        )
    elif len(title_text) < 25 or len(title_text) > 65:
        seo_score -= 10
        findings.append(
            AuditFinding(
                category="seo",
                severity="warning",
                title="Suboptimal page title length",
                business_impact="Titles that are too generic ('Home') or too long get truncated or ignored in search results.",
                recommendation="Rewrite the <title> tag to 40–60 characters with clear service + value proposition.",
                metric=f"{len(title_text)} chars",
            )
        )
    else:
        findings.append(
            AuditFinding(
                category="seo",
                severity="passed",
                title="Well-sized <title> tag",
                business_impact="Strong title length helps maximize search visibility and click-through rates.",
                recommendation="Keep page titles unique across all landing pages.",
                metric=f"{len(title_text)} chars",
            )
        )

    meta_desc = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    desc_text = (meta_desc.get("content") or "").strip() if meta_desc else ""
    if not desc_text:
        seo_score -= 18
        findings.append(
            AuditFinding(
                category="seo",
                severity="critical",
                title="Missing meta description",
                business_impact="Google auto-generates random snippets, lowering organic CTR from high-intent buyers.",
                recommendation="Add a compelling 130–155 character meta description with a clear call to action.",
                metric="Missing",
            )
        )
    elif len(desc_text) < 90 or len(desc_text) > 165:
        seo_score -= 8
        findings.append(
            AuditFinding(
                category="seo",
                severity="warning",
                title="Meta description outside ideal length",
                business_impact="Short descriptions waste SERP real estate; overly long ones get cut off mid-sentence.",
                recommendation="Aim for 125–155 characters summarizing your core offer and differentiator.",
                metric=f"{len(desc_text)} chars",
            )
        )
    else:
        findings.append(
            AuditFinding(
                category="seo",
                severity="passed",
                title="Optimized meta description",
                business_impact="Clear search snippet encourages higher organic click-through rate.",
                recommendation="A/B test benefit-driven copy on top-traffic pages.",
                metric=f"{len(desc_text)} chars",
            )
        )

    h1_tags = [h.get_text(strip=True) for h in soup.find_all("h1") if h.get_text(strip=True)]
    if len(h1_tags) == 0:
        seo_score -= 16
        findings.append(
            AuditFinding(
                category="seo",
                severity="critical",
                title="Missing primary <h1> headline",
                business_impact="Both visitors and search crawlers lack a clear primary topic signal on the page.",
                recommendation="Add a single, clear <h1> headline above the fold stating who you help and what outcome you deliver.",
                metric="0 H1 tags",
            )
        )
    elif len(h1_tags) > 1:
        seo_score -= 8
        findings.append(
            AuditFinding(
                category="seo",
                severity="warning",
                title="Multiple <h1> tags detected",
                business_impact="Dilutes semantic heading hierarchy and accessibility screen-reader navigation.",
                recommendation="Keep one primary <h1> per page and convert secondary headlines to <h2> or <h3>.",
                metric=f"{len(h1_tags)} H1 tags",
            )
        )
    else:
        findings.append(
            AuditFinding(
                category="seo",
                severity="passed",
                title="Clean single <h1> structure",
                business_impact="Clear topical focus for both visitors and search engines.",
                recommendation="Maintain descending H1 → H2 → H3 structure.",
                metric="1 H1 tag",
            )
        )

    canonical = soup.find("link", attrs={"rel": lambda v: v and "canonical" in (v if isinstance(v, list) else [v])})
    if not canonical or not canonical.get("href"):
        seo_score -= 8
        findings.append(
            AuditFinding(
                category="seo",
                severity="warning",
                title="Missing canonical link tag",
                business_impact="URL parameters or www/non-www duplicates can split ranking equity across duplicate URLs.",
                recommendation='Add <link rel="canonical" href="https://yourdomain.com/..."> inside <head>.',
                metric="Missing",
            )
        )

    og_title = soup.find("meta", attrs={"property": "og:title"})
    og_image = soup.find("meta", attrs={"property": "og:image"})
    if not og_title or not og_image:
        seo_score -= 8
        findings.append(
            AuditFinding(
                category="seo",
                severity="warning",
                title="Incomplete Open Graph social preview tags",
                business_impact="Links shared on LinkedIn, X, Slack, or WhatsApp appear bare without rich preview cards.",
                recommendation="Add og:title, og:description, and a 1200×630 og:image meta tag.",
                metric="Incomplete",
            )
        )

    images = soup.find_all("img")
    missing_alt = [img for img in images if not (img.get("alt") or "").strip()]
    if images and missing_alt:
        ratio = len(missing_alt) / len(images)
        seo_score -= 10 if ratio > 0.4 else 5
        findings.append(
            AuditFinding(
                category="seo",
                severity="warning" if ratio <= 0.5 else "critical",
                title=f"{len(missing_alt)} of {len(images)} images missing alt text",
                business_impact="Reduces accessibility compliance and forfeits Google Image search discovery.",
                recommendation="Add concise, descriptive alt attributes to every meaningful image.",
                metric=f"{len(missing_alt)}/{len(images)} missing",
            )
        )

    json_ld = soup.find("script", attrs={"type": "application/ld+json"})
    if not json_ld:
        seo_score -= 6
        findings.append(
            AuditFinding(
                category="seo",
                severity="warning",
                title="No structured data (Schema.org JSON-LD)",
                business_impact="Misses rich search enhancements like star ratings, FAQ dropdowns, and LocalBusiness panels.",
                recommendation="Embed Organization / LocalBusiness / Product JSON-LD markup in the page head.",
                metric="Not found",
            )
        )

    if robots_ok is False:
        seo_score -= 6
        findings.append(
            AuditFinding(
                category="seo",
                severity="warning",
                title="robots.txt unavailable",
                business_impact="Crawlers have no explicit crawl directives or sitemap reference.",
                recommendation="Publish a clean /robots.txt file referencing your XML sitemap.",
                metric="Missing",
            )
        )
    if sitemap_ok is False:
        seo_score -= 6
        findings.append(
            AuditFinding(
                category="seo",
                severity="warning",
                title="sitemap.xml not found at default path",
                business_impact="New service pages or blog posts take longer for Google to discover and index.",
                recommendation="Generate /sitemap.xml automatically and submit it in Google Search Console.",
                metric="Missing",
            )
        )

    # ------------------------------------------------------------------
    # 2. PERFORMANCE & SPEED (100 pts)
    # ------------------------------------------------------------------
    perf_score = 100

    if ttfb_ms > 1200:
        perf_score -= 32
        findings.append(
            AuditFinding(
                category="performance",
                severity="critical",
                title="Slow server response time (TTFB)",
                business_impact="Slow Time-to-First-Byte causes mobile bounce rates to spike above 40% before the page even starts rendering.",
                recommendation="Enable full-page caching, place a CDN (Cloudflare) in front of the origin, and optimize backend queries.",
                metric=f"{int(ttfb_ms)} ms",
            )
        )
    elif ttfb_ms > 600:
        perf_score -= 14
        findings.append(
            AuditFinding(
                category="performance",
                severity="warning",
                title="Moderate server latency (TTFB)",
                business_impact="Noticeable delay on mobile networks lowers Core Web Vitals scores.",
                recommendation="Add edge caching and HTTP/2+ compression to bring TTFB under 350 ms.",
                metric=f"{int(ttfb_ms)} ms",
            )
        )
    else:
        findings.append(
            AuditFinding(
                category="performance",
                severity="passed",
                title="Fast server response (TTFB)",
                business_impact="Snappy server response builds instant trust and supports strong Core Web Vitals.",
                recommendation="Maintain origin caching and monitor latency weekly.",
                metric=f"{int(ttfb_ms)} ms",
            )
        )

    encoding = lower_headers.get("content-encoding", "")
    if not any(enc in encoding.lower() for enc in ("gzip", "br", "zstd")):
        perf_score -= 16
        findings.append(
            AuditFinding(
                category="performance",
                severity="critical",
                title="HTTP compression (Brotli / Gzip) not detected",
                business_impact="Uncompressed HTML/CSS/JS transfers 3×–5× more bytes, slowing mobile visitors down.",
                recommendation="Enable Brotli or Gzip compression in Nginx, Caddy, or Cloudflare.",
                metric="Uncompressed",
            )
        )
    else:
        findings.append(
            AuditFinding(
                category="performance",
                severity="passed",
                title=f"HTTP compression active ({encoding})",
                business_impact="Significantly reduces payload transfer time over mobile connections.",
                recommendation="Prefer Brotli (br) for text assets where supported.",
                metric=encoding,
            )
        )

    head_tag = soup.find("head")
    blocking_scripts = []
    if head_tag:
        for script in head_tag.find_all("script", src=True):
            if not script.has_attr("defer") and not script.has_attr("async") and script.get("type") != "module":
                blocking_scripts.append(script.get("src"))
    if len(blocking_scripts) >= 2:
        perf_score -= 18
        findings.append(
            AuditFinding(
                category="performance",
                severity="critical",
                title=f"{len(blocking_scripts)} render-blocking scripts in <head>",
                business_impact="Browser halts visual painting until every blocking JS file downloads and executes.",
                recommendation="Add `defer` or `async` to non-critical scripts or move them to the end of <body>.",
                metric=f"{len(blocking_scripts)} scripts",
            )
        )
    elif len(blocking_scripts) == 1:
        perf_score -= 8
        findings.append(
            AuditFinding(
                category="performance",
                severity="warning",
                title="1 render-blocking script in <head>",
                business_impact="Delays First Contentful Paint slightly on slower devices.",
                recommendation="Add the `defer` attribute so HTML parsing can finish uninterrupted.",
                metric="1 script",
            )
        )

    non_lazy_images = [img for img in images if (img.get("loading") or "").lower() != "lazy"]
    if len(images) >= 3 and len(non_lazy_images) == len(images):
        perf_score -= 10
        findings.append(
            AuditFinding(
                category="performance",
                severity="warning",
                title="Images lack native lazy loading",
                business_impact="Below-the-fold images compete for bandwidth with hero assets on initial load.",
                recommendation='Add `loading="lazy"` to below-the-fold images and serve WebP/AVIF formats.',
                metric=f"{len(images)} eager imgs",
            )
        )

    if page_size_kb > 250:
        perf_score -= 12
        findings.append(
            AuditFinding(
                category="performance",
                severity="warning",
                title="Heavy HTML document payload",
                business_impact="Large DOM trees slow mobile parsing, hydration, and interaction responsiveness.",
                recommendation="Trim inline SVGs/scripts and remove unused CMS page-builder markup.",
                metric=f"{page_size_kb} KB",
            )
        )

    # ------------------------------------------------------------------
    # 3. SECURITY & TRUST SIGNALS (100 pts)
    # ------------------------------------------------------------------
    sec_score = 100
    is_https = parsed.scheme.lower() == "https"

    if not is_https:
        sec_score -= 40
        findings.append(
            AuditFinding(
                category="security",
                severity="critical",
                title="Site served over insecure HTTP (No HTTPS)",
                business_impact="Chrome displays a 'Not Secure' warning next to your URL, immediately destroying buyer trust and hurting Google rankings.",
                recommendation="Provision a free TLS certificate (Let's Encrypt / Cloudflare) and enforce 301 HTTP → HTTPS redirects.",
                metric="HTTP",
            )
        )
    else:
        findings.append(
            AuditFinding(
                category="security",
                severity="passed",
                title="HTTPS encryption enabled",
                business_impact="Protects visitor form submissions and removes browser security warnings.",
                recommendation="Ensure automatic certificate renewal is monitored.",
                metric="HTTPS",
            )
        )

    sec_headers_spec = [
        ("strict-transport-security", "HSTS Header", 14, "Enforce HTTPS strictly on repeat visits to prevent downgrade attacks."),
        ("content-security-policy", "Content-Security-Policy (CSP)", 14, "Restricts unauthorized script injection (XSS)."),
        ("x-content-type-options", "X-Content-Type-Options", 10, "Prevents MIME-type sniffing attacks (`nosniff`)."),
        ("x-frame-options", "X-Frame-Options", 10, "Protects against clickjacking in hidden iframes."),
        ("referrer-policy", "Referrer-Policy", 6, "Controls what URL information leaks on outbound clicks."),
    ]
    missing_sec_headers = []
    for header_key, label, penalty, rec in sec_headers_spec:
        if header_key not in lower_headers:
            sec_score -= penalty
            missing_sec_headers.append(label)

    if len(missing_sec_headers) >= 3:
        findings.append(
            AuditFinding(
                category="security",
                severity="critical" if not is_https else "warning",
                title=f"Missing {len(missing_sec_headers)} essential security headers",
                business_impact="Enterprise buyers, security scanners, and browsers flag sites without hardened HTTP headers.",
                recommendation=f"Configure {', '.join(missing_sec_headers)} at your reverse proxy or CDN edge.",
                metric=f"{5 - len(missing_sec_headers)}/5 headers",
            )
        )
    elif missing_sec_headers:
        findings.append(
            AuditFinding(
                category="security",
                severity="warning",
                title=f"Missing security header(s): {', '.join(missing_sec_headers)}",
                business_impact="Minor hardening gap that is quick to close in web server config.",
                recommendation=f"Add {', '.join(missing_sec_headers)} to your HTTP response headers.",
                metric=f"{5 - len(missing_sec_headers)}/5 headers",
            )
        )
    else:
        findings.append(
            AuditFinding(
                category="security",
                severity="passed",
                title="All core HTTP security headers present",
                business_impact="Strong technical hygiene signals professionalism and protects users.",
                recommendation="Keep CSP rules tight as new scripts are added.",
                metric="5/5 headers",
            )
        )

    mixed_assets = []
    if is_https:
        for tag, attr in (("img", "src"), ("script", "src"), ("link", "href")):
            for node in soup.find_all(tag):
                val = (node.get(attr) or "").strip()
                if val.startswith("http://"):
                    mixed_assets.append(val)
    if mixed_assets:
        sec_score -= 12
        findings.append(
            AuditFinding(
                category="security",
                severity="critical",
                title="Mixed content (HTTP assets on HTTPS page)",
                business_impact="Browsers block insecure sub-resources or show broken padlock warnings.",
                recommendation="Update all image, script, and stylesheet URLs to HTTPS or relative paths.",
                metric=f"{len(mixed_assets)} insecure URLs",
            )
        )

    # ------------------------------------------------------------------
    # 4. UX, MOBILE & CONVERSION READINESS (100 pts)
    # ------------------------------------------------------------------
    ux_score = 100

    viewport = soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)})
    if not viewport:
        ux_score -= 30
        findings.append(
            AuditFinding(
                category="ux",
                severity="critical",
                title="Not mobile-responsive (missing viewport meta tag)",
                business_impact="Over 60% of visitors browse on phones; desktop-scaled pages cause instant abandonment and Google mobile ranking penalties.",
                recommendation='Add <meta name="viewport" content="width=device-width, initial-scale=1"> and build responsive CSS breakpoints.',
                metric="Desktop-only",
            )
        )
    else:
        findings.append(
            AuditFinding(
                category="ux",
                severity="passed",
                title="Mobile viewport configured",
                business_impact="Signals mobile-friendly layout scaling across phones and tablets.",
                recommendation="Verify tap targets and font legibility on 375px screens.",
                metric="Configured",
            )
        )

    favicon = soup.find("link", attrs={"rel": lambda v: v and any("icon" in str(x).lower() for x in (v if isinstance(v, list) else [v]))})
    if not favicon:
        ux_score -= 10
        findings.append(
            AuditFinding(
                category="ux",
                severity="warning",
                title="No favicon linked in <head>",
                business_impact="Makes browser tabs and Google mobile results look unfinished or amateur.",
                recommendation="Add SVG and PNG favicons plus an Apple Touch Icon.",
                metric="Missing",
            )
        )

    cta_keywords = ("book", "contact", "quote", "start", "trial", "demo", "buy", "shop", "call", "schedule", "get started", "sign up", "pricing")
    interactive_nodes = soup.find_all(["a", "button"])
    cta_matches = [
        node.get_text(" ", strip=True)
        for node in interactive_nodes
        if any(kw in node.get_text(" ", strip=True).lower() for kw in cta_keywords)
    ]
    forms = soup.find_all("form")
    if not cta_matches and not forms:
        ux_score -= 26
        findings.append(
            AuditFinding(
                category="ux",
                severity="critical",
                title="No clear conversion CTA or lead capture form detected",
                business_impact="Visitors interested in buying have no obvious next step (Book a Call, Get Quote, Contact Form), leaking revenue daily.",
                recommendation="Place a high-contrast primary CTA button above the fold and a simple 3-field lead capture form.",
                metric="0 CTAs / 0 forms",
            )
        )
    else:
        findings.append(
            AuditFinding(
                category="ux",
                severity="passed",
                title="Conversion pathways detected",
                business_impact="Actionable buttons and/or lead forms guide visitors toward becoming paying customers.",
                recommendation="Ensure your primary CTA stands out visually above the fold.",
                metric=f"{len(cta_matches)} CTAs · {len(forms)} forms",
            )
        )

    html_tag = soup.find("html")
    if not html_tag or not html_tag.get("lang"):
        ux_score -= 8
        findings.append(
            AuditFinding(
                category="ux",
                severity="warning",
                title="Missing HTML lang attribute",
                business_impact="Screen readers and translation tools cannot reliably detect the page language.",
                recommendation='Set <html lang="en"> (or the appropriate ISO language code).',
                metric="Missing",
            )
        )

    visible_text = " ".join(soup.stripped_strings)
    word_count = len(visible_text.split())
    if word_count < 80:
        ux_score -= 14
        findings.append(
            AuditFinding(
                category="ux",
                severity="warning",
                title="Thin on-page copy",
                business_impact="Insufficient service explanation reduces buyer confidence and gives Google little topical context to rank.",
                recommendation="Expand core value proposition, social proof, FAQ, and service breakdown to 300+ focused words.",
                metric=f"{word_count} words",
            )
        )

    # ------------------------------------------------------------------
    # AGGREGATE SCORES & BUSINESS OPPORTUNITY SCORE
    # ------------------------------------------------------------------
    seo_score = _clamp(seo_score)
    perf_score = _clamp(perf_score)
    sec_score = _clamp(sec_score)
    ux_score = _clamp(ux_score)

    overall_score = _clamp(
        seo_score * 0.30 + perf_score * 0.25 + sec_score * 0.20 + ux_score * 0.25
    )

    critical_findings = [f for f in findings if f.severity == "critical"]
    warning_findings = [f for f in findings if f.severity == "warning"]
    passed_findings = [f for f in findings if f.severity == "passed"]

    # Opportunity Score: Higher when a live business website has severe, fixable gaps
    # (ideal prospect for web redesign / SEO optimization pitch).
    opportunity_score = _clamp((100 - overall_score) * 0.85 + len(critical_findings) * 6)

    severity_rank = {"critical": 0, "warning": 1, "passed": 2}
    findings_sorted = sorted(findings, key=lambda item: severity_rank.get(item.severity, 3))

    return {
        "url": url,
        "domain": domain,
        "mode": mode,
        "note": note,
        "http_status": http_status,
        "ttfb_ms": round(ttfb_ms, 1),
        "total_time_ms": round(total_time_ms, 1),
        "page_size_kb": page_size_kb,
        "page_title": title_text[:280],
        "overall_score": overall_score,
        "seo_score": seo_score,
        "performance_score": perf_score,
        "security_score": sec_score,
        "ux_score": ux_score,
        "opportunity_score": opportunity_score,
        "critical_count": len(critical_findings),
        "warning_count": len(warning_findings),
        "passed_count": len(passed_findings),
        "metadata": {
            "meta_description": desc_text[:240],
            "h1_count": len(h1_tags),
            "h1_preview": h1_tags[0][:140] if h1_tags else "",
            "image_count": len(images),
            "images_missing_alt": len(missing_alt),
            "missing_alt_srcs": [
                str(img.get("src") or img.get("data-src") or "").strip()[:180]
                for img in missing_alt
                if (img.get("src") or img.get("data-src"))
            ][:10],
            "missing_security_headers": missing_sec_headers,
            "blocking_scripts": len(blocking_scripts),
            "form_count": len(forms),
            "cta_count": len(cta_matches),
            "word_count": word_count,
            "https": is_https,
            "robots_ok": robots_ok,
            "sitemap_ok": sitemap_ok,
            "server": lower_headers.get("server", "Unknown"),
        },
        "findings": [asdict(f) for f in findings_sorted],
    }


def _select_demo_profile(url: str, requested_profile: str = "local_clinic") -> dict[str, Any]:
    """Select a realistic sample profile for offline/demo testing."""
    lower = url.lower()
    if requested_profile in SAMPLE_PROFILES and (
        "demo" in lower or requested_profile != "local_clinic"
    ):
        base = SAMPLE_PROFILES[requested_profile]
    elif any(k in lower for k in ("shop", "store", "coffee", "market", "boutique")):
        base = SAMPLE_PROFILES["ecommerce_store"]
    elif any(k in lower for k in ("saas", "cloud", "app", "ai", "io", "dev")):
        base = SAMPLE_PROFILES["saas_startup"]
    else:
        base = SAMPLE_PROFILES.get(requested_profile, SAMPLE_PROFILES["local_clinic"])

    parsed = urlparse(url)
    return {
        **base,
        "url": url,
        "domain": parsed.netloc.lower() or base["domain"],
    }


def _assert_public_target(url: str) -> None:
    """Block SSRF against loopback, private LAN, and cloud metadata IPs (169.254.169.254)."""
    if settings.ALLOW_PRIVATE_NETWORK_AUDITS:
        return
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith((".local", ".internal")):
        raise ValueError("Auditing local or internal network hosts is blocked for security.")

    # Direct IP literal check
    try:
        ip_obj = ipaddress.ip_address(host)
        if not ip_obj.is_global:
            raise ValueError("Auditing private, loopback, or cloud-metadata IP addresses is blocked.")
        return
    except ValueError as exc:
        if "blocked" in str(exc):
            raise

    # DNS resolution check (if resolvable locally)
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return
    for info in infos:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
            if not ip_obj.is_global:
                raise ValueError("Target domain resolves to a private or non-public IP address.")
        except ValueError as exc:
            if "private" in str(exc):
                raise


async def run_website_audit(
    raw_url: str,
    *,
    demo_mode: bool = False,
    sample_profile: str = "local_clinic",
) -> dict[str, Any]:
    """Fetch a live website asynchronously and return a structured audit report."""
    url = normalize_url(raw_url)

    if demo_mode:
        sample = _select_demo_profile(url, sample_profile)
        return analyze_html_snapshot(
            url=sample["url"],
            html=sample["html"],
            headers=sample["headers"],
            http_status=sample["http_status"],
            ttfb_ms=sample["ttfb_ms"],
            total_time_ms=sample["total_time_ms"],
            robots_ok=sample["robots_ok"],
            sitemap_ok=sample["sitemap_ok"],
            mode="demo",
            note="Analyzed via instant benchmark profile (demo mode).",
        )

    _assert_public_target(url)

    headers = {
        "User-Agent": "AuditForgeBot/1.1 (+https://auditforge.io; Website Performance & SEO Auditor)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(settings.HTTP_TIMEOUT_SECONDS),
            verify=True,
        ) as client:
            start = time.perf_counter()
            response = await client.get(url, headers=headers)
            ttfb_ms = (time.perf_counter() - start) * 1000.0
            final_url = str(response.url)
            _assert_public_target(final_url)
            # Clamp HTML payload read to 1.5 MB to protect cloud worker RAM
            html = response.text[:1_500_000]
            total_time_ms = (time.perf_counter() - start) * 1000.0

            # Quick parallel-safe check for robots.txt and sitemap.xml / sitemap_index.xml
            base_origin = f"{urlparse(final_url).scheme}://{urlparse(final_url).netloc}"
            robots_ok = False
            sitemap_ok = False
            robots_text = ""
            try:
                r_rob = await client.get(urljoin(base_origin, "/robots.txt"), timeout=4.0)
                robots_text = r_rob.text[:50_000] if r_rob.status_code == 200 else ""
                robots_ok = r_rob.status_code == 200 and len(robots_text.strip()) > 0
            except Exception:
                robots_ok = False

            sitemap_candidates = ["/sitemap.xml", "/sitemap_index.xml"]
            if robots_text:
                m_sm = re.search(r"(?im)^sitemap:\s*(\S+)", robots_text)
                if m_sm:
                    sitemap_candidates.insert(0, m_sm.group(1).strip())
            for sm_cand in sitemap_candidates:
                try:
                    sm_url = sm_cand if sm_cand.startswith(("http://", "https://")) else urljoin(base_origin, sm_cand)
                    r_map = await client.get(sm_url, timeout=4.0)
                    body_low = r_map.text[:120_000].lower()
                    if r_map.status_code == 200 and ("urlset" in body_low or "sitemapindex" in body_low):
                        sitemap_ok = True
                        break
                except Exception:
                    continue

            return analyze_html_snapshot(
                url=final_url,
                html=html,
                headers=dict(response.headers),
                http_status=response.status_code,
                ttfb_ms=ttfb_ms,
                total_time_ms=total_time_ms,
                robots_ok=robots_ok,
                sitemap_ok=sitemap_ok,
                mode="live",
                note="Live HTTP crawl completed.",
            )
    except Exception as exc:
        if settings.ALLOW_DEMO_FALLBACK:
            sample = _select_demo_profile(url, sample_profile)
            return analyze_html_snapshot(
                url=sample["url"],
                html=sample["html"],
                headers=sample["headers"],
                http_status=sample["http_status"],
                ttfb_ms=sample["ttfb_ms"],
                total_time_ms=sample["total_time_ms"],
                robots_ok=sample["robots_ok"],
                sitemap_ok=sample["sitemap_ok"],
                mode="fallback_demo",
                note=f"Target was unreachable from this server ({type(exc).__name__}); generated benchmark preview so you can inspect the full workflow.",
            )
        raise RuntimeError(f"Could not reach {url}: {exc}") from exc
