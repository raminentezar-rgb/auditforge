"""Tailored technical Fix Pack & ready-to-paste implementation guide generator.

Given any stored AuditForge audit report JSON, builds customized step-by-step
remediation instructions and copy-paste snippets (HTML, JSON-LD, Cloudflare,
Nginx, Apache .htaccess, robots.txt, sitemap.xml) grounded in the target site's
actual findings, domain, title, and missing headers.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse


def _infer_brand_name(domain: str, page_title: str) -> str:
    clean_domain = (domain or "example.com").lower().removeprefix("www.")
    if page_title:
        # Take left segment before common title separators if concise
        head = re.split(r"\s*[\|\-–—:]\s*", page_title.strip())[0].strip()
        if 3 <= len(head) <= 44 and head.lower() not in ("home", "welcome", "index"):
            return head
    stem = clean_domain.split(".")[0].replace("-", " ").replace("_", " ").strip()
    return stem.title() or "Your Business"


def _infer_schema_type(domain: str, page_title: str, meta_desc: str) -> str:
    hay = f"{domain} {page_title} {meta_desc}".lower()
    if any(k in hay for k in ("hotel", "resort", "inn", "suites", "boutique stay")):
        return "Hotel"
    if any(k in hay for k in ("travel", "tour", "holiday", "vacation", "tourism")):
        return "TravelAgency"
    if any(k in hay for k in ("car dealer", "motors", "auto sales", "dealership", "showroom")):
        return "AutoDealer"
    if any(k in hay for k in ("dental", "dentist", "ortho", "implant", "smile")):
        return "Dentist"
    if any(k in hay for k in ("clinic", "medical", "doctor", "physio", "hospital")):
        return "MedicalClinic"
    if any(k in hay for k in ("law", "attorney", "legal", "counsel", "solicitor")):
        return "LegalService"
    if any(k in hay for k in ("accountant", "cpa", "tax", "bookkeeping")):
        return "AccountingService"
    if any(k in hay for k in ("insurance", "broker")):
        return "InsuranceAgency"
    if any(k in hay for k in ("coffee", "cafe", "roast", "bakery", "restaurant", "bistro")):
        return "Restaurant"
    if any(k in hay for k in ("roof", "hvac", "plumb", "electric", "solar", "contractor", "remodel")):
        return "HomeAndConstructionBusiness"
    if any(k in hay for k in ("auto", "car", "mechanic", "garage", "detailing")):
        return "AutoRepair"
    if any(k in hay for k in ("vet", "animal", "pet")):
        return "VeterinaryCare"
    if any(k in hay for k in ("realty", "real estate", "estate", "property", "homes")):
        return "RealEstateAgent"
    if any(k in hay for k in ("jewelry", "jeweler", "diamond", "watch")):
        return "JewelryStore"
    if any(k in hay for k in ("furniture", "decor")):
        return "FurnitureStore"
    if any(k in hay for k in ("gym", "fitness", "yoga", "pilates", "crossfit")):
        return "ExerciseGym"
    if any(k in hay for k in ("spa", "medspa", "aesthetic", "beauty", "salon", "barber")):
        return "HealthAndBeautyBusiness"
    return "LocalBusiness"


def _strip_dangling_tail(text: str) -> str:
    cleaned = text.rstrip(" |–—-:,.;&+/")
    stop_tails = {"and", "or", "with", "for", "in", "of", "the", "a", "an", "to", "at", "by"}
    parts = cleaned.split()
    while len(parts) > 3 and parts[-1].lower().strip("&,-") in stop_tails:
        parts.pop()
    return " ".join(parts).rstrip(" |–—-:,.;&+/")


def _suggest_title(brand: str, current_title: str) -> str:
    cleaned = " ".join((current_title or "").split())
    if 40 <= len(cleaned) <= 60:
        return cleaned
    if len(cleaned) > 60:
        # Trim neatly at word boundary near 56 chars without dangling connectors
        cut = _strip_dangling_tail(cleaned[:57].rsplit(" ", 1)[0])
        if len(cut) >= 35:
            return cut
    suggestion = f"{brand} | Trusted Services & Free Consultation"
    if len(suggestion) > 60:
        suggestion = f"{brand} | Official Website & Services"
    return suggestion[:60]


def _suggest_meta_description(brand: str, current_desc: str) -> str:
    cleaned = " ".join((current_desc or "").split())
    if 125 <= len(cleaned) <= 155:
        return cleaned
    if len(cleaned) > 155:
        cut = _strip_dangling_tail(cleaned[:152].rsplit(" ", 1)[0])
        if not cut.endswith("."):
            cut += "."
        return cut
    return (
        f"Discover {brand}: fast, reliable service backed by experienced specialists. "
        f"Explore our services and book your consultation online today."
    )[:155]


def _build_security_headers_snippets(domain: str, missing_labels: list[str]) -> list[dict[str, str]]:
    want_all = not missing_labels
    joined = " ".join(missing_labels).lower()
    include_hsts = want_all or "hsts" in joined or "strict-transport" in joined
    include_csp = want_all or "csp" in joined or "content-security" in joined
    include_nosniff = want_all or "content-type" in joined
    include_frame = want_all or "x-frame" in joined
    include_ref = want_all or "referrer" in joined

    csp_val = (
        "default-src 'self' https:; "
        "img-src 'self' data: https:; "
        "script-src 'self' 'unsafe-inline' https:; "
        "style-src 'self' 'unsafe-inline' https:; "
        "font-src 'self' data: https:; "
        "upgrade-insecure-requests"
    )

    headers: list[tuple[str, str]] = []
    if include_hsts:
        headers.append(("Strict-Transport-Security", "max-age=31536000; includeSubDomains; preload"))
    if include_nosniff:
        headers.append(("X-Content-Type-Options", "nosniff"))
    if include_frame:
        headers.append(("X-Frame-Options", "SAMEORIGIN"))
    if include_ref:
        headers.append(("Referrer-Policy", "strict-origin-when-cross-origin"))
    if include_csp:
        headers.append(("Content-Security-Policy", csp_val))

    cf_lines = [
        f"# Cloudflare Dashboard -> {domain} -> Rules -> Transform Rules -> Modify Response Header",
        "# Create one rule matching 'All incoming requests' and set these static headers:",
        "",
    ] + [f"{k}: {v}" for k, v in headers]

    nginx_lines = [
        "# Add inside your Nginx `server { ... }` block, then run: sudo nginx -t && sudo systemctl reload nginx",
    ] + [f'add_header {k} "{v}" always;' for k, v in headers]

    apache_lines = [
        "# Add to the top of your site's .htaccess file (Apache / LiteSpeed / cPanel WordPress):",
        "<IfModule mod_headers.c>",
    ] + [f'  Header always set {k} "{v}"' for k, v in headers] + ["</IfModule>"]

    return [
        {"label": "Cloudflare (No-Code)", "language": "text", "code": "\n".join(cf_lines)},
        {"label": "Nginx", "language": "nginx", "code": "\n".join(nginx_lines)},
        {"label": "Apache / .htaccess", "language": "apache", "code": "\n".join(apache_lines)},
    ]


def _extract_missing_headers_from_finding(finding: dict[str, Any], metadata: dict[str, Any]) -> list[str]:
    if isinstance(metadata.get("missing_security_headers"), list) and metadata["missing_security_headers"]:
        return [str(x) for x in metadata["missing_security_headers"]]
    rec = str(finding.get("recommendation", ""))
    found: list[str] = []
    for key in (
        "HSTS Header",
        "Content-Security-Policy (CSP)",
        "X-Content-Type-Options",
        "X-Frame-Options",
        "Referrer-Policy",
    ):
        if key.lower() in rec.lower() or key.lower() in str(finding.get("title", "")).lower():
            found.append(key)
    return found


def generate_fix_pack(
    audit_data: dict[str, Any],
    *,
    agency_name: str = "AuditForge Studio",
    agency_email: str = "hello@yourstudio.com",
) -> dict[str, Any]:
    """Generate a tailored Fix Pack containing ready-to-paste snippets for every detected issue."""
    url = str(audit_data.get("url") or "https://example.com/")
    parsed = urlparse(url)
    domain = str(audit_data.get("domain") or parsed.netloc or "example.com").lower()
    canonical_url = f"https://{domain}/"
    page_title = str(audit_data.get("page_title") or "")
    metadata = audit_data.get("metadata") or {}
    meta_desc = str(metadata.get("meta_description") or "")
    h1_preview = str(metadata.get("h1_preview") or "")
    server_banner = str(metadata.get("server") or "Unknown")

    brand = _infer_brand_name(domain, page_title)
    schema_type = _infer_schema_type(domain, page_title, meta_desc)
    suggested_title = _suggest_title(brand, page_title)
    suggested_desc = _suggest_meta_description(brand, meta_desc)

    findings = audit_data.get("findings") or []
    actionable = [f for f in findings if str(f.get("severity", "")).lower() in ("critical", "warning")]

    items: list[dict[str, Any]] = []
    total_minutes = 0

    for idx, f in enumerate(actionable, start=1):
        title = str(f.get("title") or "")
        low_title = title.lower()
        cat = str(f.get("category") or "seo").lower()
        sev = str(f.get("severity") or "warning").lower()
        metric = str(f.get("metric") or "")

        fix_item: dict[str, Any] = {
            "id": f"fix-{idx}",
            "severity": sev,
            "category": cat,
            "title": title,
            "metric": metric,
            "estimated_minutes": 15,
            "where_to_apply": "HTML <head> / CMS Settings",
            "steps": [],
            "snippets": [],
        }

        # --- SEO FIXES ---
        if "<title>" in low_title or "page title" in low_title:
            fix_item["estimated_minutes"] = 10
            fix_item["where_to_apply"] = "HTML <head> · WordPress (Yoast SEO / Rank Math)"
            fix_item["steps"] = [
                f"Current title is {len(page_title)} chars. Keep homepage titles strictly between 40 and 60 characters.",
                "In WordPress, open the Homepage editor → scroll to Yoast SEO / Rank Math → edit the 'SEO Title' field.",
                "For custom HTML/Next.js sites, replace the <title> tag inside <head> with the snippet below.",
            ]
            fix_item["snippets"] = [
                {
                    "label": f"HTML <title> ({len(suggested_title)} chars)",
                    "language": "html",
                    "code": f"<title>{suggested_title}</title>",
                }
            ]

        elif "meta description" in low_title:
            fix_item["estimated_minutes"] = 10
            fix_item["where_to_apply"] = "HTML <head> · WordPress (Yoast SEO / Rank Math)"
            fix_item["steps"] = [
                f"Current description is {len(meta_desc)} chars. Aim for 125–155 characters with one clear value proposition + CTA.",
                "In WordPress, edit the Homepage → Yoast SEO / Rank Math → update 'Meta Description'.",
                "In custom HTML, place or replace this <meta> tag inside <head>.",
            ]
            fix_item["snippets"] = [
                {
                    "label": f"HTML Meta Description ({len(suggested_desc)} chars)",
                    "language": "html",
                    "code": f'<meta name="description" content="{suggested_desc}">',
                }
            ]

        elif "<h1>" in low_title:
            fix_item["estimated_minutes"] = 15
            fix_item["where_to_apply"] = "Homepage Hero Section (HTML / Elementor / Theme)"
            fix_item["steps"] = [
                "Ensure the page has exactly ONE <h1> tag representing the main hero headline above the fold.",
                "Change any secondary logo or section headings currently using <h1> into <h2> or <span>.",
                "Maintain clean heading order: H1 (hero) → H2 (sections) → H3 (cards/items).",
            ]
            fix_item["snippets"] = [
                {
                    "label": "Semantic Heading Hierarchy",
                    "language": "html",
                    "code": (
                        f"<h1>{h1_preview or f'{brand} — Specialist Services You Can Trust'}</h1>\n"
                        f"<h2>Our Core Services</h2>\n"
                        f"<h2>Why Clients Choose {brand}</h2>"
                    ),
                }
            ]

        elif "canonical" in low_title:
            fix_item["estimated_minutes"] = 5
            fix_item["where_to_apply"] = "HTML <head> · WordPress SEO Plugin"
            fix_item["steps"] = [
                "Add a self-referencing canonical URL inside <head> so Google consolidates www/non-www and UTM parameters.",
                "Verify Yoast SEO / Rank Math outputs canonical tags automatically on WordPress.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "Canonical Tag",
                    "language": "html",
                    "code": f'<link rel="canonical" href="{canonical_url}">',
                }
            ]

        elif "open graph" in low_title:
            fix_item["estimated_minutes"] = 10
            fix_item["where_to_apply"] = "HTML <head> · Social Preview Settings"
            fix_item["steps"] = [
                "Create a 1200×630 px branded preview image and upload it to /assets/og-preview.jpg (or Media Library).",
                "Paste the Open Graph + Twitter Card tags below inside <head>.",
                "Validate using Facebook Sharing Debugger or opengraph.xyz.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "Open Graph & Twitter Card",
                    "language": "html",
                    "code": (
                        f'<meta property="og:type" content="website">\n'
                        f'<meta property="og:url" content="{canonical_url}">\n'
                        f'<meta property="og:title" content="{suggested_title}">\n'
                        f'<meta property="og:description" content="{suggested_desc}">\n'
                        f'<meta property="og:image" content="{canonical_url}og-preview.jpg">\n'
                        f'<meta name="twitter:card" content="summary_large_image">'
                    ),
                }
            ]

        elif "alt text" in low_title:
            missing_srcs = metadata.get("missing_alt_srcs") or []
            fix_item["estimated_minutes"] = 20
            fix_item["where_to_apply"] = "WordPress Media Library · HTML <img> tags"
            fix_item["steps"] = [
                "Open the live page in Chrome DevTools Console and run the quick finder snippet below to list every image missing alt text.",
                "For meaningful photos (team, clinic, products), write a short 4–8 word description in the 'Alt Text' field.",
                "For purely decorative icons/dividers, explicitly set alt=\"\" so screen readers skip them cleanly.",
            ]
            sample_img = missing_srcs[0] if missing_srcs else "/images/hero-service.webp"
            missing_list_comment = ""
            if missing_srcs:
                missing_list_comment = (
                    "<!-- Detected image URLs missing alt text on this page:\n"
                    + "\n".join(f"  - {s}" for s in missing_srcs[:8])
                    + "\n-->\n"
                )
            fix_item["snippets"] = [
                {
                    "label": "Accessible <img> Pattern",
                    "language": "html",
                    "code": (
                        f"{missing_list_comment}"
                        f'<img src="{sample_img}" alt="{brand} featured service photo" loading="lazy" decoding="async">\n'
                        f'<!-- Decorative icon example: -->\n'
                        f'<img src="/images/divider-icon.svg" alt="" aria-hidden="true">'
                    ),
                },
                {
                    "label": "DevTools Audit One-Liner",
                    "language": "javascript",
                    "code": (
                        "// Paste in Chrome DevTools Console on the live site to highlight images missing alt:\n"
                        "[...document.querySelectorAll('img')]\n"
                        "  .filter(img => !img.getAttribute('alt') || !img.getAttribute('alt').trim())\n"
                        "  .map(img => ({ src: img.currentSrc || img.src, width: img.naturalWidth }))"
                    ),
                },
            ]

        elif "schema.org" in low_title or "json-ld" in low_title:
            fix_item["estimated_minutes"] = 15
            fix_item["where_to_apply"] = "HTML <head> · WordPress (Rank Math Local SEO / WPCode)"
            fix_item["steps"] = [
                "Customize the placeholder telephone, street address, and logo URL in the JSON-LD snippet below.",
                "Paste it before the closing </head> tag (or via Rank Math → Local SEO / WPCode Header script in WordPress).",
                "Test the live page in Google Rich Results Test (search.google.com/test/rich-results).",
            ]
            schema_obj = {
                "@context": "https://schema.org",
                "@type": schema_type,
                "name": brand,
                "url": canonical_url,
                "logo": f"{canonical_url}logo.png",
                "description": suggested_desc,
                "telephone": "+1-555-0100",
                "address": {
                    "@type": "PostalAddress",
                    "streetAddress": "123 Main Street",
                    "addressLocality": "Your City",
                    "addressCountry": "US",
                },
                "openingHours": "Mo-Fr 09:00-18:00",
            }
            fix_item["snippets"] = [
                {
                    "label": f"Schema.org JSON-LD ({schema_type})",
                    "language": "html",
                    "code": (
                        '<script type="application/ld+json">\n'
                        + json.dumps(schema_obj, indent=2)
                        + "\n</script>"
                    ),
                }
            ]

        elif "robots.txt" in low_title:
            fix_item["estimated_minutes"] = 5
            fix_item["where_to_apply"] = "Website Root (/robots.txt)"
            fix_item["steps"] = [
                "Upload the file below to your website root so it loads at /robots.txt with HTTP 200.",
                "Ensure you do not accidentally block CSS/JS assets needed by Googlebot.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "/robots.txt",
                    "language": "text",
                    "code": f"User-agent: *\nAllow: /\nDisallow: /wp-admin/\nAllow: /wp-admin/admin-ajax.php\n\nSitemap: {canonical_url}sitemap.xml",
                }
            ]

        elif "sitemap.xml" in low_title:
            fix_item["estimated_minutes"] = 10
            fix_item["where_to_apply"] = "Website Root (/sitemap.xml) + Google Search Console"
            fix_item["steps"] = [
                "If using WordPress, enable XML Sitemaps in Yoast SEO or Rank Math (auto-publishes /sitemap_index.xml).",
                "For static/custom sites, publish the XML sitemap template below at /sitemap.xml.",
                "Submit the sitemap URL inside Google Search Console → Sitemaps.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "/sitemap.xml",
                    "language": "xml",
                    "code": (
                        '<?xml version="1.0" encoding="UTF-8"?>\n'
                        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                        f"  <url><loc>{canonical_url}</loc><priority>1.0</priority></url>\n"
                        f"  <url><loc>{canonical_url}services</loc><priority>0.8</priority></url>\n"
                        f"  <url><loc>{canonical_url}contact</loc><priority>0.8</priority></url>\n"
                        "</urlset>"
                    ),
                }
            ]

        # --- PERFORMANCE FIXES ---
        elif "ttfb" in low_title or "server response" in low_title or "server latency" in low_title:
            fix_item["estimated_minutes"] = 30
            fix_item["where_to_apply"] = f"CDN (Cloudflare) + Origin Caching (Detected server: {server_banner})"
            fix_item["steps"] = [
                f"Current TTFB is {audit_data.get('ttfb_ms', 0)} ms (target: < 350 ms). Put Cloudflare (Free plan) in front of {domain} with Proxy (orange cloud) enabled.",
                "On WordPress, install LiteSpeed Cache (on LiteSpeed hosts) or WP Rocket / FlyingPress and enable Full-Page Cache + Object Cache.",
                "Add cache headers for static assets and HTML edge caching using the snippet below.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "Nginx Cache & Compression",
                    "language": "nginx",
                    "code": (
                        "# Static asset browser caching (1 year for fingerprinted assets)\n"
                        "location ~* \\.(?:css|js|jpg|jpeg|png|webp|avif|svg|woff2)$ {\n"
                        "  expires 1y;\n"
                        '  add_header Cache-Control "public, immutable";\n'
                        "}\n"
                        "# Enable Gzip / Brotli compression\n"
                        "gzip on;\n"
                        "gzip_comp_level 5;\n"
                        "gzip_types text/plain text/css application/json application/javascript text/xml image/svg+xml;"
                    ),
                },
                {
                    "label": "Apache / .htaccess Cache",
                    "language": "apache",
                    "code": (
                        "<IfModule mod_expires.c>\n"
                        "  ExpiresActive On\n"
                        '  ExpiresByType text/css "access plus 1 year"\n'
                        '  ExpiresByType application/javascript "access plus 1 year"\n'
                        '  ExpiresByType image/webp "access plus 1 year"\n'
                        '  ExpiresByType image/svg+xml "access plus 1 year"\n'
                        "</IfModule>"
                    ),
                },
            ]

        elif "compression" in low_title:
            fix_item["estimated_minutes"] = 10
            fix_item["where_to_apply"] = "Cloudflare · Nginx · Apache .htaccess"
            fix_item["steps"] = [
                "In Cloudflare Dashboard → Speed → Optimization → enable Brotli compression (1 click).",
                "Or enable Gzip directly on your origin web server using the config below.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "Apache .htaccess (Gzip)",
                    "language": "apache",
                    "code": (
                        "<IfModule mod_deflate.c>\n"
                        "  AddOutputFilterByType DEFLATE text/html text/plain text/xml text/css\n"
                        "  AddOutputFilterByType DEFLATE application/javascript application/json image/svg+xml\n"
                        "</IfModule>"
                    ),
                },
                {
                    "label": "Nginx (Gzip)",
                    "language": "nginx",
                    "code": (
                        "gzip on;\n"
                        "gzip_vary on;\n"
                        "gzip_min_length 1024;\n"
                        "gzip_types text/plain text/css application/json application/javascript text/xml image/svg+xml;"
                    ),
                },
            ]

        elif "render-blocking" in low_title:
            fix_item["estimated_minutes"] = 20
            fix_item["where_to_apply"] = "HTML <head> · WordPress (WP Rocket / FlyingPress / Async JS)"
            fix_item["steps"] = [
                "Add the `defer` attribute to non-critical <script src='...'> tags in <head> so HTML renders immediately.",
                "Use `async` for independent third-party analytics/chat scripts.",
                "On WordPress, enable 'Load JavaScript Deferred' inside WP Rocket or LiteSpeed Cache → Page Optimization.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "Defer Blocking Scripts",
                    "language": "html",
                    "code": (
                        "<!-- Before (blocks first paint): -->\n"
                        '<script src="/assets/bundle.js"></script>\n\n'
                        "<!-- After (non-blocking, preserves execution order): -->\n"
                        '<script defer src="/assets/bundle.js"></script>\n'
                        '<script async src="https://www.googletagmanager.com/gtag/js?id=G-XXXXXXXX"></script>'
                    ),
                }
            ]

        elif "lazy loading" in low_title:
            fix_item["estimated_minutes"] = 15
            fix_item["where_to_apply"] = "HTML <img> tags · WordPress Media Settings"
            fix_item["steps"] = [
                "Keep the single above-the-fold hero image eager (fetchpriority='high') so LCP stays fast.",
                "Add `loading='lazy' decoding='async'` plus explicit `width` and `height` attributes to all below-the-fold images.",
                "Convert large PNG/JPEG banners to WebP (saves 40–70% payload).",
            ]
            fix_item["snippets"] = [
                {
                    "label": "Hero + Below-the-Fold Images",
                    "language": "html",
                    "code": (
                        '<!-- Above-the-fold Hero Image (load immediately): -->\n'
                        '<img src="/images/hero.webp" alt="Hero banner" width="1200" height="680" fetchpriority="high">\n\n'
                        '<!-- Below-the-fold Images (lazy load): -->\n'
                        '<img src="/images/gallery-1.webp" alt="Gallery photo" width="800" height="533" loading="lazy" decoding="async">'
                    ),
                }
            ]

        elif "heavy html" in low_title:
            fix_item["estimated_minutes"] = 35
            fix_item["where_to_apply"] = "Theme / Page Builder (Elementor, Divi, Next.js)"
            fix_item["steps"] = [
                "Move large inline <svg> icons and base64 images into external cached .svg / .webp files.",
                "Remove unused page-builder wrapper sections and inline CSS blocks.",
                "Enable HTML minification in Cloudflare or your caching plugin.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "Replace Base64 / Heavy Inline Assets",
                    "language": "html",
                    "code": (
                        "<!-- Replace multi-KB inline data:image/png;base64 with a cached external WebP file: -->\n"
                        '<img src="/assets/clinic-hero.webp" alt="Clinic preview" width="960" height="540" loading="lazy">'
                    ),
                }
            ]

        # --- SECURITY FIXES ---
        elif "no https" in low_title or "insecure http" in low_title:
            fix_item["estimated_minutes"] = 15
            fix_item["where_to_apply"] = "Cloudflare SSL/TLS · Hosting Panel (Let's Encrypt) · .htaccess"
            fix_item["steps"] = [
                "Issue a free Let's Encrypt TLS certificate in cPanel/Plesk/Cloudflare (set SSL/TLS mode to 'Full (strict)').",
                "Enable 'Always Use HTTPS' in Cloudflare → SSL/TLS → Edge Certificates.",
                "Add a 301 HTTP → HTTPS redirect rule on the origin server using the snippet below.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "Apache .htaccess 301 Redirect",
                    "language": "apache",
                    "code": (
                        "RewriteEngine On\n"
                        "RewriteCond %{HTTPS} !=on\n"
                        f"RewriteRule ^(.*)$ https://{domain}/$1 [L,R=301]"
                    ),
                },
                {
                    "label": "Nginx 301 Redirect",
                    "language": "nginx",
                    "code": (
                        "server {\n"
                        "  listen 80;\n"
                        f"  server_name {domain} www.{domain};\n"
                        f"  return 301 https://{domain}$request_uri;\n"
                        "}"
                    ),
                },
            ]

        elif "security header" in low_title:
            missing_hdrs = _extract_missing_headers_from_finding(f, metadata)
            fix_item["estimated_minutes"] = 15
            fix_item["where_to_apply"] = "Cloudflare Transform Rules (Fastest) · Nginx · Apache .htaccess"
            fix_item["steps"] = [
                "Fastest zero-code option: open Cloudflare Dashboard → Rules → Transform Rules → Modify Response Header and paste the headers below.",
                "If not using Cloudflare, add the Nginx or Apache .htaccess block directly to your hosting server.",
                "Re-scan the URL in AuditForge to verify Security score jumps toward 100/100 (and check browser console to ensure CSP does not block legitimate embeds).",
            ]
            fix_item["snippets"] = _build_security_headers_snippets(domain, missing_hdrs)

        elif "mixed content" in low_title:
            fix_item["estimated_minutes"] = 15
            fix_item["where_to_apply"] = "HTML / WordPress Database + CSP Header"
            fix_item["steps"] = [
                "Update hardcoded `http://` image/script links in your theme or database (on WordPress, use the 'Better Search Replace' plugin).",
                "Enable 'Automatic HTTPS Rewrites' in Cloudflare → SSL/TLS → Edge Certificates.",
                "Add the CSP directive below to automatically upgrade insecure asset requests.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "Auto-Upgrade Insecure Assets",
                    "language": "html",
                    "code": '<meta http-equiv="Content-Security-Policy" content="upgrade-insecure-requests">',
                }
            ]

        # --- UX & CRO FIXES ---
        elif "viewport" in low_title:
            fix_item["estimated_minutes"] = 20
            fix_item["where_to_apply"] = "HTML <head> + Main Stylesheet"
            fix_item["steps"] = [
                "Add the mobile viewport meta tag inside <head>.",
                "Add fluid image and container CSS rules so no element overflows on 375px mobile screens.",
                "Verify mobile layout in Chrome DevTools Device Toolbar (iPhone 14 / 375px).",
            ]
            fix_item["snippets"] = [
                {
                    "label": "Viewport Meta + Fluid CSS",
                    "language": "html",
                    "code": (
                        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
                        "<style>\n"
                        "  img, video, iframe { max-width: 100%; height: auto; }\n"
                        "  .container { width: 100%; max-width: 1200px; margin: 0 auto; padding: 0 16px; }\n"
                        "</style>"
                    ),
                }
            ]

        elif "favicon" in low_title:
            fix_item["estimated_minutes"] = 10
            fix_item["where_to_apply"] = "HTML <head> + Site Root"
            fix_item["steps"] = [
                "Export a crisp square SVG/PNG logo icon (512×512) and 180×180 Apple Touch Icon.",
                "Paste these tags inside <head> (or upload via WordPress → Appearance → Customize → Site Identity → Site Icon).",
            ]
            fix_item["snippets"] = [
                {
                    "label": "Modern Favicon Tags",
                    "language": "html",
                    "code": (
                        '<link rel="icon" type="image/svg+xml" href="/favicon.svg">\n'
                        '<link rel="icon" href="/favicon.ico" sizes="any">\n'
                        '<link rel="apple-touch-icon" href="/apple-touch-icon.png">'
                    ),
                }
            ]

        elif "conversion cta" in low_title or "lead capture" in low_title:
            fix_item["estimated_minutes"] = 30
            fix_item["where_to_apply"] = "Homepage Hero + Contact Section"
            fix_item["steps"] = [
                "Place one primary high-contrast CTA button above the fold (e.g., 'Book Free Consultation' or 'Get Instant Quote').",
                "Add a frictionless 3-field lead capture form (Name, Email/Phone, Needed Service) connected to your CRM or email.",
                "Add a clickable phone link (`tel:`) or WhatsApp button for mobile visitors.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "High-Converting Hero CTA + 3-Field Form",
                    "language": "html",
                    "code": (
                        '<section class="hero-cta">\n'
                        f'  <a href="#book-now" class="cta-btn">Book a Free Consultation with {brand} &rarr;</a>\n'
                        '  <form id="book-now" action="/contact" method="POST">\n'
                        '    <input type="text" name="name" placeholder="Your Full Name" required>\n'
                        '    <input type="email" name="email" placeholder="Email or WhatsApp" required>\n'
                        '    <button type="submit">Request Free Quote</button>\n'
                        "  </form>\n"
                        "</section>"
                    ),
                }
            ]

        elif "lang attribute" in low_title:
            fix_item["estimated_minutes"] = 5
            fix_item["where_to_apply"] = "Root <html> tag (Theme header.php / layout.html)"
            fix_item["steps"] = [
                "Add the ISO language code matching your site's primary language (e.g., `en`, `tr`, `de`, `fa`) to the opening <html> tag.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "HTML Lang Attribute",
                    "language": "html",
                    "code": '<html lang="en">',
                }
            ]

        elif "thin on-page copy" in low_title:
            fix_item["estimated_minutes"] = 45
            fix_item["where_to_apply"] = "Homepage Content Sections"
            fix_item["steps"] = [
                "Expand homepage copy to 350–600 concise, scannable words covering who you serve, core treatments/services, and proof.",
                "Add 3 verified client testimonials and a 4-question FAQ section targeting buyer objections.",
            ]
            fix_item["snippets"] = [
                {
                    "label": "High-Converting Local Business Section Outline",
                    "language": "markdown",
                    "code": (
                        f"# {brand} — [Core Outcome] in [City]\n"
                        "- 1-sentence value proposition + primary CTA button\n\n"
                        "## Our Core Services (3–4 focused cards)\n"
                        "- Service 1: Who it's for + turnaround time\n"
                        "- Service 2: Key differentiator + transparent next step\n\n"
                        "## Verified Client Reviews & Credentials\n"
                        "- 3 real customer quotes with ratings + trust badges\n\n"
                        "## Frequently Asked Questions (4 Q&As)\n"
                        "- Pricing / timeline / guarantee / how to book"
                    ),
                }
            ]

        else:
            fix_item["estimated_minutes"] = 15
            fix_item["steps"] = [
                str(f.get("recommendation") or "Apply the recommended technical fix and re-audit to verify."),
                "Re-run the website in AuditForge after deployment to confirm the finding moves to Passed.",
            ]

        total_minutes += int(fix_item["estimated_minutes"])
        items.append(fix_item)

    current_score = int(audit_data.get("overall_score", 0))
    # Conservative realistic estimate of score after resolving every surfaced issue
    projected_score = 98 if items else max(current_score, 96)
    if current_score >= 95:
        projected_score = max(current_score, 98)

    if total_minutes == 0:
        effort_label = "No urgent fixes needed"
    elif total_minutes <= 60:
        effort_label = f"~{total_minutes} min"
    else:
        hrs_low = max(1, round(total_minutes / 60, 1))
        hrs_high = round((total_minutes * 1.35) / 60, 1)
        effort_label = f"~{hrs_low:g}–{hrs_high:g} hrs"

    return {
        "domain": domain,
        "url": url,
        "brand_inferred": brand,
        "schema_type_inferred": schema_type,
        "detected_server": server_banner,
        "current_score": current_score,
        "projected_score": projected_score,
        "total_fixes": len(items),
        "estimated_effort": effort_label,
        "prepared_by": agency_name,
        "contact_email": agency_email,
        "items": items,
    }


def render_fix_pack_markdown(pack: dict[str, Any]) -> str:
    """Render a Fix Pack dictionary into a clean, developer-ready Markdown handoff document."""
    lines = [
        f"# Implementation Fix Pack — {pack['domain']}",
        "",
        f"- **Target URL:** {pack['url']}",
        f"- **Current Health Score:** {pack['current_score']}/100 → **Projected After Fixes:** {pack['projected_score']}/100",
        f"- **Total Action Items:** {pack['total_fixes']} · **Estimated Effort:** {pack['estimated_effort']}",
        f"- **Prepared By:** {pack['prepared_by']} ({pack['contact_email']})",
        "",
        "---",
        "",
    ]

    if not pack["items"]:
        lines.append("All core technical checks passed! Continue weekly Watchlist monitoring to prevent regressions.")
        return "\n".join(lines)

    for idx, item in enumerate(pack["items"], start=1):
        lines.append(
            f"## {idx}. [{item['severity'].upper()}] {item['title']}"
            + (f" (`{item['metric']}`)" if item.get("metric") else "")
        )
        lines.append(
            f"- **Category:** {item['category'].upper()} · **Where to apply:** {item['where_to_apply']} · **Est. Time:** ~{item['estimated_minutes']} min"
        )
        lines.append("")
        lines.append("### Step-by-Step Instructions")
        for s_idx, step in enumerate(item.get("steps", []), start=1):
            lines.append(f"{s_idx}. {step}")
        lines.append("")
        for snip in item.get("snippets", []):
            lines.append(f"### Ready Snippet — {snip['label']}")
            lines.append(f"```{snip.get('language', 'text')}")
            lines.append(snip["code"])
            lines.append("```")
            lines.append("")
        lines.append("---")
        lines.append("")

    lines.append(
        f"> **Verification:** After applying these fixes, re-scan `{pack['url']}` in {pack['prepared_by']} "
        f"to generate a Before/After White-Label PDF report proving the score lift."
    )
    return "\n".join(lines)
