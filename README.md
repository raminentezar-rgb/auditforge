# AuditForge — Website Audit Micro-SaaS & Autonomous B2B Client Engine

AuditForge is a FastAPI + SQLAlchemy micro-SaaS platform for running live technical website audits (SEO, Speed, Security, UX/CRO), generating white-label PDF reports and copy-paste Implementation Fix Packs, discovering local B2B prospects worldwide, and running timezone-aware multi-inbox outreach on Autopilot.

## Key Modules
- **Instant Technical Auditor** (`app/services/auditor.py`) — Live SSRF-hardened inspection across SEO, performance, security headers, and conversion signals.
- **White-Label PDF & 3-Tier Proposals** (`app/services/reporter.py`, `app/services/proposal.py`) — Branded executive PDF exports and printable client quote pages.
- **Implementation Fix Pack** (`app/services/fix_pack.py`) — Copy-paste fixes for Cloudflare, Nginx, Apache `.htaccess`, Schema.org JSON-LD, and SEO meta tags.
- **Global Prospect Finder** (`app/services/prospect_finder.py`, `app/services/city_search.py`) — 30 categorized high-ticket industries + worldwide smart city autocomplete + multilingual Contact page email extraction.
- **Multi-Sender Email & 24/7 Autopilot** (`app/services/mailer.py`, `app/services/autopilot.py`) — Branded HTML email templates with inline logo & PDF attachments, Round-Robin Multi-Sender Pool (SMTP/Gmail, Brevo HTTP API, Resend API), DNS MX bounce protection, timezone-aware business-hour routing, balanced per-city daily quotas, automatic Day-3 follow-ups, and IMAP reply detection.
- **Retainer Watchlist & Modular Billing** (`app/routes/monitors.py`, `app/services/billing.py`) — Recurring client monitoring + Lemon Squeezy, Stripe, Paddle, and USDT/Crypto gateway adapters.

## Quick Start (Local)
```bash
python -m venv .venv
.venv/Scripts/activate   # Windows (or: source .venv/bin/activate on Linux/macOS)
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload
```

- Workspace: `http://127.0.0.1:8001/app`
- English Sales Landing Page: `http://127.0.0.1:8001/launch`
- Embeddable Lead-Capture Widget: `http://127.0.0.1:8001/widget`
- OpenAPI Docs: `http://127.0.0.1:8001/docs`

## Deploy with Docker / Coolify / VPS
```bash
docker compose up -d --build
```
See `DEPLOY_AND_BILLING_GUIDE.md` for production environment variables (`DATABASE_URL`, `LANDING_AS_HOME=true`, `APP_URL`, payment webhooks, and Caddy HTTPS).

## Run Tests
```bash
pytest -v
```
