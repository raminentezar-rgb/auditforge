"""End-to-end tests for AuditForge API, scoring engine, PDF export, CRM, and billing."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import tempfile
import zipfile
from io import BytesIO

# Point database to an isolated temporary file before importing app modules
_tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp_db.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db.name}"

from fastapi.testclient import TestClient

from app.database import normalize_database_url
from app.main import app


def test_full_audit_lead_pdf_monitor_and_billing_flow() -> None:
    with TestClient(app) as client:
        # 1. Health & landing page
        assert client.get("/api/health").status_code == 200
        home = client.get("/")
        assert home.status_code == 200
        assert "AuditForge" in home.text

        # 2. Run single audit (low-score clinic vs high-score SaaS)
        clinic_res = client.post(
            "/api/audits/run",
            json={
                "url": "http://brightsmile-dental-demo.com",
                "demo_mode": True,
                "sample_profile": "local_clinic",
            },
        )
        assert clinic_res.status_code == 200
        clinic = clinic_res.json()
        assert clinic["overall_score"] < 55
        assert clinic["opportunity_score"] > 50
        assert clinic["critical_count"] >= 3

        saas_res = client.post(
            "/api/audits/run",
            json={
                "url": "https://pulsemetrics-cloud-demo.io",
                "demo_mode": True,
                "sample_profile": "saas_startup",
            },
        )
        assert saas_res.status_code == 200
        saas = saas_res.json()
        assert saas["overall_score"] >= 85
        assert saas["overall_score"] > clinic["overall_score"]

        # 3. White-label PDF download & shareable public link
        pdf_res = client.get(f"/api/audits/{clinic['id']}/pdf")
        assert pdf_res.status_code == 200
        assert pdf_res.headers["content-type"] == "application/pdf"
        assert pdf_res.content.startswith(b"%PDF")

        share_res = client.get(f"/report/{clinic['id']}")
        assert share_res.status_code == 200
        assert "brightsmile-dental-demo.com" in share_res.text

        # 3b. Tailored Implementation Fix Pack JSON & Markdown download
        fp_res = client.get(f"/api/audits/{clinic['id']}/fix-pack")
        assert fp_res.status_code == 200
        fp = fp_res.json()
        assert fp["total_fixes"] >= 5
        assert fp["projected_score"] > fp["current_score"]
        assert fp["schema_type_inferred"] == "Dentist"
        assert any(sn["label"].startswith("Cloudflare") for it in fp["items"] for sn in it["snippets"])

        fp_dl = client.get(f"/api/audits/{clinic['id']}/fix-pack/download")
        assert fp_dl.status_code == 200
        assert "text/markdown" in fp_dl.headers["content-type"]
        assert "# Implementation Fix Pack" in fp_dl.text
        assert "application/ld+json" in fp_dl.text

        # 4. Batch prospect scanner auto-creates CRM leads ranked by Opportunity Score
        batch_res = client.post(
            "/api/audits/batch",
            json={
                "urls": [
                    "https://pulsemetrics-cloud-demo.io",
                    "http://brightsmile-dental-demo.com",
                    "https://nordic-roast-coffee-demo.com",
                ],
                "niche": "Dental & Boutique Businesses",
                "auto_create_leads": True,
                "demo_mode": True,
            },
        )
        assert batch_res.status_code == 200
        batch = batch_res.json()
        assert batch["scanned_count"] == 3
        assert batch["leads_created"] == 3
        # Highest opportunity score should be ranked first
        scores = [r["audit"]["opportunity_score"] for r in batch["results"]]
        assert scores == sorted(scores, reverse=True)

        # 5. CRM Lead updates & revenue stats
        leads = client.get("/api/leads").json()
        assert len(leads) == 3
        first_lead = leads[0]
        assert first_lead["outreach_subject"]
        assert first_lead["outreach_body"]

        patch_res = client.patch(
            f"/api/leads/{first_lead['id']}",
            json={"stage": "won", "estimated_value_usd": 1800, "contact_email": "owner@clinic.com"},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["stage"] == "won"

        stats = client.get("/api/leads/stats").json()
        assert stats["won_revenue_usd"] == 1800
        assert stats["open_pipeline_usd"] == 2400

        # 6. Watchlist monitor & Retainer MRR
        mon_res = client.post(
            "/api/monitors?demo_mode=true",
            json={
                "label": "BrightSmile Client Retainer",
                "url": "http://brightsmile-dental-demo.com",
                "client_type": "client",
                "monthly_retainer_usd": 99,
            },
        )
        assert mon_res.status_code == 200
        mon = mon_res.json()
        assert mon["last_score"] > 0

        recheck = client.post(f"/api/monitors/{mon['id']}/check?demo_mode=true")
        assert recheck.status_code == 200
        assert recheck.json()["score_delta"] == 0

        overview = client.get("/api/overview").json()
        assert overview["won_revenue_usd"] == 1800
        assert overview["retainer_mrr_usd"] == 99

        # 7. White-label branding & modular billing provider check
        brand_res = client.put(
            "/api/billing/branding",
            json={
                "agency_name": "NovaWeb Studio",
                "agency_email": "founder@novaweb.io",
                "accent_color": "#0F766E",
                "default_offer_price_usd": 1500,
            },
        )
        assert brand_res.status_code == 200
        assert brand_res.json()["agency_name"] == "NovaWeb Studio"

        regen = client.post(f"/api/leads/{first_lead['id']}/regenerate-pitch")
        assert regen.status_code == 200
        assert "NovaWeb Studio" in regen.json()["outreach_body"]

        checkout_mock = client.post(
            "/api/billing/checkout",
            json={"plan_id": "pro", "provider": "mock", "customer_email": "buyer@agency.co"},
        )
        assert checkout_mock.status_code == 200
        assert checkout_mock.json()["status"] == "sandbox_activated"

        checkout_ls = client.post(
            "/api/billing/checkout",
            json={"plan_id": "agency", "provider": "lemonsqueezy", "customer_email": "buyer@agency.co"},
        )
        assert checkout_ls.status_code == 200
        assert checkout_ls.json()["status"] == "config_required"

        # 8. Multi-tenant Auth register + login
        reg = client.post(
            "/api/auth/register",
            json={"email": "founder@novaweb.io", "full_name": "Founder", "password": "strongpassword123"},
        )
        assert reg.status_code == 200
        assert reg.json()["api_token"].startswith("af_")

        log = client.post(
            "/api/auth/login",
            json={"email": "founder@novaweb.io", "password": "strongpassword123"},
        )
        assert log.status_code == 200
        assert log.json()["email"] == "founder@novaweb.io"


def test_prospect_finder_and_csv_export() -> None:
    with TestClient(app) as client:
        presets = client.get("/api/prospects/presets")
        assert presets.status_code == 200
        pdata = presets.json()
        assert len(pdata["niches"]) >= 6
        assert pdata["providers"]["osm"]["ready"] is True

        # Worldwide smart city autocomplete (2-letter English & Persian prefixes)
        pa_en = client.get("/api/prospects/cities?q=Pa&limit=8")
        assert pa_en.status_code == 200
        en_names = [c["name"] for c in pa_en.json()["cities"]]
        assert "Paris" in en_names

        pa_fa = client.get("/api/prospects/cities?q=پا&limit=8")
        assert pa_fa.status_code == 200
        fa_names = [c["name"] for c in pa_fa.json()["cities"]]
        assert "Paris" in fa_names

        disc = client.post(
            "/api/prospects/discover",
            json={
                "niche": "dental",
                "location": "Austin, TX",
                "limit": 3,
                "provider": "demo",
                "demo_mode": True,
            },
        )
        assert disc.status_code == 200
        ddata = disc.json()
        assert ddata["count"] == 3
        assert ddata["prospects"][0]["contact_email"]
        assert ddata["prospects"][0]["tech_stack"]

        imp = client.post(
            "/api/prospects/audit-and-import",
            json={
                "prospects": ddata["prospects"][:2],
                "niche": "Dental Clinics",
                "demo_mode": True,
            },
        )
        assert imp.status_code == 200
        idata = imp.json()
        assert idata["imported_count"] == 2
        assert idata["results"][0]["contact_email"]

        csv_res = client.get("/api/leads/export.csv")
        assert csv_res.status_code == 200
        assert "text/csv" in csv_res.headers["content-type"]
        assert "Company,Website,Contact Email" in csv_res.text
        assert "brightsmile-dental-demo.com" in csv_res.text


def test_sales_landing_page_and_home_toggle(monkeypatch) -> None:
    with TestClient(app) as client:
        launch = client.get("/launch")
        assert launch.status_code == 200
        assert "PRODUCT HUNT" in launch.text
        assert "ROI CALCULATOR" in launch.text
        assert 'id="site-footer"' in launch.text

        landing = client.get("/landing")
        assert landing.status_code == 200
        assert "AuditForge" in landing.text

        workspace = client.get("/app")
        assert workspace.status_code == 200
        assert "Prospect Finder" in workspace.text
        assert 'id="workspace-footer"' in workspace.text

        privacy = client.get("/privacy")
        assert privacy.status_code == 200
        assert "Privacy Policy" in privacy.text

        terms = client.get("/terms")
        assert terms.status_code == 200
        assert "Terms of Service" in terms.text

        monkeypatch.setenv("LANDING_AS_HOME", "true")
        home_as_landing = client.get("/")
        assert home_as_landing.status_code == 200
        assert "PRODUCT HUNT" in home_as_landing.text


def test_live_billing_readiness_webhooks_and_deploy_helpers(monkeypatch) -> None:
    assert normalize_database_url("postgres://u:p@host:5432/db") == "postgresql+psycopg://u:p@host:5432/db"
    assert normalize_database_url("postgresql://u:p@host:5432/db") == "postgresql+psycopg://u:p@host:5432/db"
    assert normalize_database_url("sqlite:///./test.db") == "sqlite:///./test.db"

    with TestClient(app) as client:
        status_res = client.get("/api/billing/status")
        assert status_res.status_code == 200
        providers = {p["id"]: p for p in status_res.json()["providers"]}
        assert providers["mock"]["configured"] is True
        assert providers["lemonsqueezy"]["webhook_url"].endswith("/api/billing/webhooks/lemonsqueezy")
        assert providers["stripe"]["webhook_url"].endswith("/api/billing/webhooks/stripe")
        assert providers["crypto"]["webhook_url"].endswith("/api/billing/webhooks/crypto")

        # 1. Hosted Lemon Squeezy URL checkout ready
        monkeypatch.setenv("LEMONSQUEEZY_CHECKOUT_URL_PRO", "https://store.lemonsqueezy.com/buy/pro123")
        monkeypatch.setenv("LEMONSQUEEZY_CHECKOUT_URL_AGENCY", "https://store.lemonsqueezy.com/buy/ag456")
        chk = client.post(
            "/api/billing/checkout",
            json={"plan_id": "pro", "provider": "lemonsqueezy", "customer_email": "agency@test.io"},
        )
        assert chk.status_code == 200
        assert chk.json()["status"] == "ready"
        assert "store.lemonsqueezy.com/buy/pro123" in chk.json()["checkout_url"]

        # 2. Lemon Squeezy HMAC-SHA256 webhook verification
        ls_secret = "whsec_ls_test_secret"
        monkeypatch.setenv("LEMONSQUEEZY_WEBHOOK_SECRET", ls_secret)
        ls_payload = json.dumps(
            {
                "meta": {"event_name": "subscription_created", "custom_data": {"plan_id": "agency"}},
                "data": {"id": "sub_ls_1", "attributes": {"user_email": "founder@novaweb.io", "total": 7900}},
            }
        ).encode("utf-8")
        bad_ls = client.post(
            "/api/billing/webhooks/lemonsqueezy",
            content=ls_payload,
            headers={"X-Signature": "deadbeef", "Content-Type": "application/json"},
        )
        assert bad_ls.status_code == 401

        ls_sig = hmac.new(ls_secret.encode("utf-8"), ls_payload, hashlib.sha256).hexdigest()
        good_ls = client.post(
            "/api/billing/webhooks/lemonsqueezy",
            content=ls_payload,
            headers={"X-Signature": ls_sig, "Content-Type": "application/json"},
        )
        assert good_ls.status_code == 200
        assert good_ls.json()["active_plan"] == "agency"

        # 3. Stripe HMAC-SHA256 webhook verification
        st_secret = "whsec_stripe_test_secret"
        monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", st_secret)
        st_payload = json.dumps(
            {
                "id": "evt_1",
                "type": "checkout.session.completed",
                "data": {
                    "object": {
                        "id": "cs_test_1",
                        "customer_email": "founder@novaweb.io",
                        "amount_total": 2900,
                        "metadata": {"plan_id": "pro"},
                    }
                },
            }
        ).encode("utf-8")
        ts = "1733730000"
        st_v1 = hmac.new(st_secret.encode("utf-8"), f"{ts}.".encode("utf-8") + st_payload, hashlib.sha256).hexdigest()
        good_st = client.post(
            "/api/billing/webhooks/stripe",
            content=st_payload,
            headers={"Stripe-Signature": f"t={ts},v1={st_v1}", "Content-Type": "application/json"},
        )
        assert good_st.status_code == 200
        assert good_st.json()["active_plan"] == "pro"

        # 4. Paddle HMAC-SHA256 webhook verification
        pd_secret = "pdl_ntfset_test"
        monkeypatch.setenv("PADDLE_WEBHOOK_SECRET", pd_secret)
        pd_payload = json.dumps(
            {
                "event_type": "transaction.completed",
                "data": {"id": "txn_pd_1", "custom_data": {"plan_id": "agency", "customer_email": "buyer@pd.co"}},
            }
        ).encode("utf-8")
        pd_h1 = hmac.new(pd_secret.encode("utf-8"), f"{ts}:".encode("utf-8") + pd_payload, hashlib.sha256).hexdigest()
        good_pd = client.post(
            "/api/billing/webhooks/paddle",
            content=pd_payload,
            headers={"Paddle-Signature": f"ts={ts};h1={pd_h1}", "Content-Type": "application/json"},
        )
        assert good_pd.status_code == 200
        assert good_pd.json()["active_plan"] == "agency"

        # 5. NOWPayments Crypto USDT HMAC-SHA512 webhook verification
        np_secret = "np_ipn_secret_123"
        monkeypatch.setenv("NOWPAYMENTS_IPN_SECRET", np_secret)
        np_body = {
            "payment_id": 998877,
            "payment_status": "finished",
            "order_id": "auditforge:pro:abc123",
            "price_amount": 29,
            "customer_email": "crypto@buyer.io",
        }
        canonical = json.dumps(np_body, separators=(",", ":"), sort_keys=True)
        np_sig = hmac.new(np_secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha512).hexdigest()
        good_np = client.post(
            "/api/billing/webhooks/crypto",
            content=canonical.encode("utf-8"),
            headers={"x-nowpayments-sig": np_sig, "Content-Type": "application/json"},
        )
        assert good_np.status_code == 200
        assert good_np.json()["active_plan"] == "pro"

        # Verify transactions recorded
        txns = client.get("/api/billing/transactions")
        assert txns.status_code == 200
        providers_seen = {t["provider"] for t in txns.json()}
        assert {"lemonsqueezy", "stripe", "paddle", "crypto"}.issubset(providers_seen)

        # Verify ZIP export excludes .env, .venv, and .mp4
        zip_res = client.get("/api/export/zip")
        assert zip_res.status_code == 200
        with zipfile.ZipFile(BytesIO(zip_res.content)) as zf:
            names = zf.namelist()
            assert not any(n.startswith(".venv") or n == ".env" or n.endswith(".mp4") for n in names)
            assert any("landing.html" in n for n in names)


def test_security_hardening_proposal_widget_and_multichannel(monkeypatch) -> None:
    with TestClient(app) as client:
        # 1. Security headers + robots.txt + sitemap.xml
        lp = client.get("/launch")
        assert lp.status_code == 200
        assert lp.headers.get("x-content-type-options") == "nosniff"
        assert lp.headers.get("x-frame-options") == "SAMEORIGIN"
        assert "application/ld+json" in lp.text

        rob = client.get("/robots.txt")
        assert rob.status_code == 200
        assert "Sitemap:" in rob.text

        smap = client.get("/sitemap.xml")
        assert smap.status_code == 200
        assert "<urlset" in smap.text

        # 2. SSRF guard blocks loopback & cloud metadata IPs on live audits
        ssrf_local = client.post("/api/audits/run", json={"url": "http://127.0.0.1:8000", "demo_mode": False})
        assert ssrf_local.status_code == 400
        ssrf_meta = client.post("/api/audits/run", json={"url": "http://169.254.169.254/latest/meta-data/", "demo_mode": False})
        assert ssrf_meta.status_code == 400

        # 3. Source ZIP export locked down in production (LANDING_AS_HOME=true)
        monkeypatch.setenv("LANDING_AS_HOME", "true")
        assert client.get("/api/export/zip").status_code == 403
        monkeypatch.delenv("LANDING_AS_HOME", raising=False)

        # 4. Embeddable Widget renders without X-Frame-Options and captures hot inbound CRM lead
        w_page = client.get("/widget")
        assert w_page.status_code == 200
        assert "x-frame-options" not in w_page.headers
        assert "frame-ancestors *" in (w_page.headers.get("content-security-policy") or "")

        w_res = client.post(
            "/api/widget/audit",
            json={
                "url": "http://brightsmile-dental-demo.com",
                "email": "director@brightsmile-clinic.com",
                "company_name": "BrightSmile Clinic",
                "demo_mode": True,
            },
        )
        assert w_res.status_code == 200
        wd = w_res.json()
        assert wd["lead_id"] and wd["audit_id"]

        # 5. 3-Tier Branded Client Proposal renders cleanly
        prop = client.get(f"/proposal/{wd['audit_id']}")
        assert prop.status_code == 200
        assert "Technical Quick-Fix Sprint" in prop.text
        assert "Full Growth &amp; Conversion Overhaul" in prop.text
        assert "Monthly Care &amp; Retainer" in prop.text

        # 6. Multi-channel CRM outreach (Cold Email + Day-3 Follow-Up + WhatsApp/LinkedIn DM)
        ch = client.get(f"/api/leads/{wd['lead_id']}/channels")
        assert ch.status_code == 200
        ch_data = ch.json()
        assert ch_data["cold_email"]["subject"]
        assert ch_data["followup_email"]["body"]
        assert ch_data["social_dm"]["body"]
        assert ch_data["proposal_url"] == f"/proposal/{wd['audit_id']}"

        # 7. Deleting an audit safely detaches linked leads instead of throwing FK errors
        del_res = client.delete(f"/api/audits/{wd['audit_id']}")
        assert del_res.status_code == 200
        assert del_res.json()["deleted"] is True

        # 8. Bulk delete demo audits cleanly
        bulk = client.post("/api/audits/bulk-delete", json={"only_demo": True})
        assert bulk.status_code == 200
        assert bulk.json()["deleted_count"] >= 0


def test_outbound_email_settings_preview_and_delivery(monkeypatch) -> None:
    """Verify SMTP/Resend settings, branded HTML email rendering, PDF attachment, and CRM stage update."""
    import smtplib

    from app.services import mailer

    sent_messages: list[Any] = []

    class DummySMTP:
        def __init__(self, host, port, timeout=20, context=None):
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            return (250, b"OK")

        def starttls(self, context=None):
            return (220, b"Ready")

        def login(self, user, password):
            assert user == "studio@example.com"
            assert password == "super-secret-app-pass"
            return (235, b"OK")

        def send_message(self, msg):
            sent_messages.append(msg)
            return {}

    monkeypatch.setattr(smtplib, "SMTP", DummySMTP)

    with TestClient(app) as client:
        # 1. Run demo audit & create a B2B lead
        audit_res = client.post(
            "/api/audits/run",
            json={"url": "http://brightsmile-dental-demo.com", "demo_mode": True, "sample_profile": "local_clinic"},
        )
        assert audit_res.status_code == 200
        audit_id = audit_res.json()["id"]

        lead_res = client.post(
            "/api/leads",
            json={
                "company_name": "BrightSmile Dental",
                "website_url": "http://brightsmile-dental-demo.com",
                "contact_email": "",
                "niche": "Dental Clinics",
                "estimated_value_usd": 1400,
                "audit_id": audit_id,
            },
        )
        assert lead_res.status_code == 200
        lead = lead_res.json()
        lead_id = lead["id"]
        assert lead["stage"] == "new"

        # 2. Preview styled HTML email before configuring SMTP
        prev = client.post(
            f"/api/leads/{lead_id}/email-preview",
            json={
                "to_email": "owner@brightsmile.com",
                "subject": lead["outreach_subject"],
                "body": lead["outreach_body"],
                "attach_pdf": True,
                "channel": "cold_email",
            },
        )
        assert prev.status_code == 200
        pdata = prev.json()
        assert pdata["attached_pdf"] is True
        assert pdata["pdf_filename"].endswith(".pdf")
        assert "OVERALL HEALTH" in pdata["html"]
        assert "PDF ATTACHED" in pdata["html"]
        assert "data:image/png;base64," in pdata["html"]
        assert "brightsmile-dental-demo" in pdata["html"]

        # 3. Sending without configuring SMTP returns clear actionable 400
        unconf = client.post(
            f"/api/leads/{lead_id}/send-email",
            json={
                "to_email": "owner@brightsmile.com",
                "subject": lead["outreach_subject"],
                "body": lead["outreach_body"],
                "attach_pdf": True,
            },
        )
        assert unconf.status_code == 400
        assert "not configured" in unconf.json()["detail"].lower()

        # 4. Save SMTP settings via API and verify password masking + preservation
        save_cfg = client.put(
            "/api/email/settings",
            json={
                "provider": "smtp",
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 587,
                "smtp_username": "studio@example.com",
                "smtp_password": "super-secret-app-pass",
                "smtp_use_tls": True,
                "from_name": "Nova Digital Studio",
                "from_email": "studio@example.com",
                "reply_to_email": "replies@example.com",
                "attach_pdf_default": True,
            },
        )
        assert save_cfg.status_code == 200
        cfg_data = save_cfg.json()
        assert cfg_data["configured"] is True
        assert cfg_data["has_smtp_password"] is True
        assert "smtp_password" not in cfg_data  # never leaks raw secret

        # Re-saving without password preserves previously saved secret
        resave_cfg = client.put(
            "/api/email/settings",
            json={
                "provider": "smtp",
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 587,
                "smtp_username": "studio@example.com",
                "smtp_password": None,
                "smtp_use_tls": True,
                "from_name": "Nova Digital Studio",
                "from_email": "studio@example.com",
                "reply_to_email": "replies@example.com",
                "attach_pdf_default": True,
            },
        )
        assert resave_cfg.status_code == 200
        assert resave_cfg.json()["configured"] is True

        # 5. Send styled email with attached White-Label PDF to the prospect
        send_res = client.post(
            f"/api/leads/{lead_id}/send-email",
            json={
                "to_email": "owner@brightsmile.com",
                "subject": lead["outreach_subject"],
                "body": lead["outreach_body"],
                "attach_pdf": True,
                "channel": "cold_email",
                "deal_value_usd": 1650,
            },
        )
        assert send_res.status_code == 200
        sdata = send_res.json()
        assert sdata["ok"] is True
        assert sdata["attached_pdf"] is True
        assert sdata["lead_stage"] == "audit_sent"
        assert len(sent_messages) == 1

        # Verify real multipart HTML + inline CID logo + PDF attachment bytes were generated
        dispatched = sent_messages[0]
        assert dispatched["To"] == "owner@brightsmile.com"
        assert dispatched["Reply-To"] == "replies@example.com"
        assert "cid:auditforge-logo" in dispatched.get_body(preferencelist=("html",)).get_content()
        raw_mime = dispatched.as_string()
        assert "Content-ID: <auditforge-logo>" in raw_mime
        attachments = list(dispatched.iter_attachments())
        assert len(attachments) == 1
        assert attachments[0].get_filename().endswith(".pdf")
        assert attachments[0].get_payload(decode=True).startswith(b"%PDF")

        # 6. Verify lead stage automatically advanced to audit_sent & email log was recorded
        leads_list = client.get("/api/leads").json()
        updated_lead = next(x for x in leads_list if x["id"] == lead_id)
        assert updated_lead["stage"] == "audit_sent"
        assert updated_lead["contact_email"] == "owner@brightsmile.com"
        assert updated_lead["estimated_value_usd"] == 1650

        logs = client.get(f"/api/email/logs?lead_id={lead_id}").json()
        assert len(logs) == 1
        assert logs[0]["status"] == "sent"
        assert logs[0]["attached_pdf"] is True

        # 7. Verify Send Test Email endpoint
        test_mail = client.post("/api/email/test", json={"to_email": "founder@nova.io"})
        assert test_mail.status_code == 200
        assert test_mail.json()["ok"] is True
        assert len(sent_messages) == 2

        # 8. Verify Resend API transport path with mocked httpx response
        resend_payloads: list[dict[str, Any]] = []

        class DummyResp:
            status_code = 200
            text = '{"id": "re_mock_123"}'

            def json(self):
                return {"id": "re_mock_123"}

        class DummyClient:
            def __init__(self, timeout=20.0):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def post(self, url, headers=None, json=None):
                assert url == "https://api.resend.com/emails"
                resend_payloads.append(json)
                return DummyResp()

        monkeypatch.setattr(mailer.httpx, "Client", DummyClient)
        client.put(
            "/api/email/settings",
            json={
                "provider": "resend",
                "resend_api_key": "re_live_mock_key",
                "from_name": "Nova Digital Studio",
                "from_email": "hello@novastudio.io",
                "attach_pdf_default": True,
            },
        )
        resend_send = client.post(
            f"/api/leads/{lead_id}/send-email",
            json={
                "to_email": "owner@brightsmile.com",
                "subject": "Follow-up audit",
                "body": "Quick follow-up on your website health report.",
                "attach_pdf": True,
                "channel": "followup_email",
            },
        )
        assert resend_send.status_code == 200
        assert resend_send.json()["provider"] == "resend"
        assert len(resend_payloads) == 1
        pdf_att = [a for a in resend_payloads[0]["attachments"] if a["filename"].endswith(".pdf")]
        logo_att = [a for a in resend_payloads[0]["attachments"] if a.get("content_id") == "auditforge-logo"]
        assert len(pdf_att) == 1
        assert len(logo_att) == 1


def test_autopilot_timezone_sending_followup_and_imap_replies(monkeypatch) -> None:
    """Verify Autopilot config, timezone windowing, dry-run, live send, Day-3 follow-up, and IMAP reply detection."""
    import smtplib
    from datetime import datetime, timedelta, timezone

    from app.database import SessionLocal
    from app.models import AuditReport, EmailLog, Lead
    from app.services import autopilot as ap_svc

    # 1. Verify Turkey vs USA/UK timezone business-hour routing deterministically
    mon_10_utc = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)  # Mon 11:00 London, 05:00 Austin, 14:00 Dubai
    london_w = ap_svc.evaluate_city_window("London, UK", start_hour=9, end_hour=17, now_utc=mon_10_utc)
    austin_w = ap_svc.evaluate_city_window("Austin, TX", start_hour=9, end_hour=17, now_utc=mon_10_utc)
    dubai_w = ap_svc.evaluate_city_window("Dubai, UAE", start_hour=9, end_hour=17, now_utc=mon_10_utc)
    assert london_w["is_open"] is True
    assert dubai_w["is_open"] is True
    assert austin_w["is_open"] is False

    mon_16_utc = datetime(2026, 6, 15, 16, 0, tzinfo=timezone.utc)  # Mon 11:00 Austin TX
    austin_open = ap_svc.evaluate_city_window("Austin, TX", start_hour=9, end_hour=17, now_utc=mon_16_utc)
    assert austin_open["is_open"] is True

    # Verify legacy niche ID alias normalization and business-domain email guard
    assert ap_svc.normalize_niche_id("auto_dealer") == "car_dealerships"
    assert ap_svc.normalize_niche_id("hotel_resort") == "hotels_resorts"
    assert "Auto_Dealer" not in ap_svc.format_niche_label("auto_dealer")
    assert ap_svc._email_belongs_to_business("info@clinic.co.uk", "www.clinic.co.uk") is True
    assert ap_svc._email_belongs_to_business("owner@gmail.com", "www.clinic.co.uk") is True
    assert ap_svc._email_belongs_to_business("random@unrelated-store.com", "www.clinic.co.uk") is False

    # Verify %20 mailto decoding, parked-domain detection, gov/chain filtering, and bogus localhost MX rejection
    from app.services.mailer import _extract_valid_mx_hosts, is_valid_email
    from app.services.prospect_finder import _extract_valid_emails, is_non_target_domain

    assert is_valid_email("%20info@erolcansiz.com") is False
    assert ap_svc.is_safe_outreach_email("%20info@erolcansiz.com") is False
    assert _extract_valid_emails("mailto:%20info@erolcansiz.com", "erolcansiz.com") == ["info@erolcansiz.com"]
    assert is_non_target_domain("phcc.gov.qa") is True
    assert is_non_target_domain("antalyaadsm.saglik.gov.tr") is True
    assert is_non_target_domain("all.accor.com") is True
    assert is_non_target_domain("sedo.com") is True
    assert is_non_target_domain("theskinart.qa") is False
    assert ap_svc.is_safe_outreach_email("info@phcc.gov.qa") is False
    assert ap_svc._is_parked_or_non_target_site("https://sedo.com/search/details/?domain=rga.ae&utm_medium=Parking") is True
    assert _extract_valid_mx_hosts([{"type": 15, "data": "10 localhost."}, {"type": 15, "data": "0 ."}]) == []
    assert _extract_valid_mx_hosts([{"type": 15, "data": "10 mail.sedoparking.com."}]) == []
    assert _extract_valid_mx_hosts([{"type": 15, "data": "10 aspmx.l.google.com."}]) == ["aspmx.l.google.com"]

    # Verify personal plain-style HTML (zero banner/logo) and natural human subject without www.
    from app.services.mailer import render_personal_outreach_html
    from app.services.outreach import generate_outreach_pitch

    pitch = generate_outreach_pitch(
        {"url": "https://www.theskinart.qa", "domain": "www.theskinart.qa", "overall_score": 58, "findings": []},
        company_name="The Skin Art",
        agency_name="AuditForge Studio",
        sender_name="Ramin Entezar",
    )
    assert pitch["subject"] == "quick note on theskinart.qa"
    assert "Ramin Entezar" in pitch["body"]
    assert "AuditForge Studio" in pitch["body"]
    personal_html = render_personal_outreach_html(pitch["body"])
    assert "cid:auditforge-logo" not in personal_html
    assert "OVERALL HEALTH" not in personal_html
    assert "The Skin Art" in personal_html

    # Avoid real outbound DNS queries during unit test
    monkeypatch.setattr(ap_svc, "verify_email_domain_mx", lambda _em: (True, "mock_ok"))

    sent_messages: list[Any] = []

    class DummySMTPSSL:
        def __init__(self, host, port, timeout=12, context=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            return (250, b"OK")

        def login(self, user, password):
            return (235, b"OK")

        def send_message(self, msg):
            sent_messages.append(msg)
            return {}

    monkeypatch.setattr(smtplib, "SMTP_SSL", DummySMTPSSL)

    with TestClient(app) as client:
        # Configure SMTP (SSL 465)
        cfg_res = client.put(
            "/api/email/settings",
            json={
                "provider": "smtp",
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 465,
                "smtp_username": "studio@gmail.com",
                "smtp_password": "abcd efgh ijkl mnop",
                "smtp_use_tls": True,
                "from_name": "AuditForge Studio",
                "from_email": "studio@gmail.com",
            },
        )
        assert cfg_res.status_code == 200
        assert cfg_res.json()["configured"] is True

        # Save Autopilot rules & activate
        ap_upd = client.put(
            "/api/autopilot/config",
            json={
                "mode": "full_auto",
                "daily_email_limit": 12,
                "min_delay_minutes": 5,
                "max_site_score": 78,
                "respect_business_hours": False,
                "auto_followup_enabled": True,
                "followup_after_days": 3,
                "imap_reply_check_enabled": False,
                "target_niches": ["dental", "law_firm"],
                "target_cities": ["London, UK", "Austin, TX"],
            },
        )
        assert ap_upd.status_code == 200
        assert ap_upd.json()["daily_email_limit"] == 12
        assert len(ap_upd.json()["markets"]) == 2

        tog = client.post("/api/autopilot/toggle", json={"enabled": True})
        assert tog.status_code == 200
        assert tog.json()["enabled"] is True

        # Insert 1 qualified HTTP 200 lead + 1 HTTP 403 WAF-blocked lead (must be skipped!)
        db = SessionLocal()
        try:
            a_ok = AuditReport(
                url="https://weak-london-dental.co.uk",
                domain="weak-london-dental.co.uk",
                mode="live",
                http_status=200,
                overall_score=58,
                seo_score=50,
                performance_score=55,
                security_score=45,
                ux_score=82,
                opportunity_score=64,
                report_json=json.dumps(
                    {
                        "url": "https://weak-london-dental.co.uk",
                        "domain": "weak-london-dental.co.uk",
                        "overall_score": 58,
                        "seo_score": 50,
                        "performance_score": 55,
                        "security_score": 45,
                        "ux_score": 82,
                        "findings": [],
                    }
                ),
            )
            a_403 = AuditReport(
                url="https://blocked-clinic.co.uk",
                domain="blocked-clinic.co.uk",
                mode="live",
                http_status=403,
                overall_score=36,
                opportunity_score=90,
                report_json="{}",
            )
            db.add_all([a_ok, a_403])
            db.flush()

            l_403 = Lead(
                company_name="Blocked WAF Clinic",
                website_url="https://blocked-clinic.co.uk",
                contact_email="info@blocked-clinic.co.uk",
                niche="Dental Clinics",
                stage="new",
                estimated_value_usd=450,
                opportunity_score=90,
                overall_site_score=36,
                audit_id=a_403.id,
                outreach_subject="Quick fix",
                outreach_body="Hello",
                notes="Location: London, UK",
            )
            l_ok = Lead(
                company_name="Weak London Dental",
                website_url="https://weak-london-dental.co.uk",
                contact_email="reception@weak-london-dental.co.uk",
                niche="Dental Clinics",
                stage="new",
                estimated_value_usd=450,
                opportunity_score=64,
                overall_site_score=58,
                audit_id=a_ok.id,
                outreach_subject="Quick fix list for weak-london-dental.co.uk (scored 58/100)",
                outreach_body="Hi Weak London Dental team,\n\nWe spotted 3 quick fixes.",
                notes="Location: London, UK",
            )
            db.add_all([l_403, l_ok])
            db.commit()
            ok_lead_id = l_ok.id
        finally:
            db.close()

        # 2. Dry Run picks Weak London Dental (skips higher-opp HTTP 403 Blocked WAF Clinic!) without sending
        dry = client.post("/api/autopilot/run-now", json={"dry_run": True, "ignore_business_hours": True})
        assert dry.status_code == 200
        assert dry.json()["cycle"]["action"] == "dry_run_send"
        assert dry.json()["cycle"]["company_name"] == "Weak London Dental"
        assert len(sent_messages) == 0

        # 3. Real cycle sends styled HTML email + PDF to Weak London Dental and advances stage -> audit_sent
        run1 = client.post("/api/autopilot/run-now", json={"dry_run": False, "ignore_business_hours": True})
        assert run1.status_code == 200
        assert run1.json()["cycle"]["action"] == "email_sent"
        assert run1.json()["cycle"]["company_name"] == "Weak London Dental"
        assert len(sent_messages) == 1

        # 4. Backdate the first EmailLog by 4 days -> next cycle auto-sends Day-3 Follow-Up!
        db = SessionLocal()
        try:
            log_row = db.query(EmailLog).filter(EmailLog.lead_id == ok_lead_id).first()
            assert log_row is not None
            log_row.sent_at = datetime.now(timezone.utc) - timedelta(days=4)
            db.commit()
        finally:
            db.close()

        run2 = client.post("/api/autopilot/run-now", json={"dry_run": False, "ignore_business_hours": True})
        assert run2.status_code == 200
        assert run2.json()["cycle"]["action"] == "followup_sent"
        assert len(sent_messages) == 2

        # 5. Mock IMAP reply detection -> marks lead 'replied' automatically!
        monkeypatch.setattr(
            ap_svc,
            "_imap_scan_sync",
            lambda *args, **kwargs: {
                "ok": True,
                "reachable": True,
                "matches": {
                    ok_lead_id: {
                        "from": "reception@weak-london-dental.co.uk",
                        "subject": "Re: Quick fix list for weak-london-dental.co.uk",
                    }
                },
            },
        )
        rep = client.post("/api/autopilot/check-replies")
        assert rep.status_code == 200
        assert rep.json()["reply_check"]["replies_found"] == 1
        assert rep.json()["status"]["totals"]["replies_detected"] == 1

        db = SessionLocal()
        try:
            refreshed = db.get(Lead, ok_lead_id)
            assert refreshed is not None
            assert refreshed.stage == "replied"
        finally:
            db.close()


def test_multi_sender_rotation_thread_pinning_and_brevo_api(monkeypatch) -> None:
    """Verify Multi-Sender Round-Robin across Gmail #1, Gmail #2, and Brevo API + Unified Reply-To."""
    import smtplib

    from app.services import mailer

    smtp_froms: list[str] = []
    smtp_replies: list[str] = []
    brevo_payloads: list[dict[str, Any]] = []

    class DummySSL:
        def __init__(self, host, port, timeout=12, context=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            return (250, b"OK")

        def login(self, user, password):
            return (235, b"OK")

        def send_message(self, msg):
            smtp_froms.append(str(msg["From"]))
            smtp_replies.append(str(msg["Reply-To"]))
            return {}

    class DummyBrevoResp:
        status_code = 201
        text = '{"messageId": "<brevo-1@smtp-relay.mailin.fr>"}'

        def json(self):
            return {"messageId": "<brevo-1@smtp-relay.mailin.fr>"}

    class DummyBrevoClient:
        def __init__(self, timeout=20.0):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            assert url == "https://api.brevo.com/v3/smtp/email"
            assert headers and headers.get("api-key") == "xkeysib-mock-brevo-key"
            brevo_payloads.append(json)
            return DummyBrevoResp()

    monkeypatch.setattr(smtplib, "SMTP_SSL", DummySSL)
    monkeypatch.setattr(mailer.httpx, "Client", DummyBrevoClient)

    with TestClient(app) as client:
        # Clean sender tables for isolated rotation check
        from app.database import SessionLocal
        from app.models import EmailSettings, SenderAccount, SenderDispatch

        db = SessionLocal()
        try:
            db.query(SenderDispatch).delete()
            db.query(SenderAccount).delete()
            db.query(EmailSettings).delete()
            db.commit()
        finally:
            db.close()

        # Add 3 distinct senders: Gmail #1 (cap 12), Gmail #2 (cap 12), Brevo API (cap 50)
        s1 = client.post(
            "/api/email/senders",
            json={
                "label": "Gmail #1",
                "provider": "smtp",
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 465,
                "smtp_username": "acct1@gmail.com",
                "smtp_password": "aaaa bbbb cccc dddd",
                "from_name": "AuditForge Studio",
                "from_email": "acct1@gmail.com",
                "reply_to_email": "main-inbox@gmail.com",
                "daily_limit": 12,
            },
        )
        assert s1.status_code == 200
        s2 = client.post(
            "/api/email/senders",
            json={
                "label": "Gmail #2",
                "provider": "smtp",
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 465,
                "smtp_username": "acct2@gmail.com",
                "smtp_password": "eeee ffff gggg hhhh",
                "from_name": "AuditForge Studio",
                "from_email": "acct2@gmail.com",
                "reply_to_email": "main-inbox@gmail.com",
                "daily_limit": 12,
            },
        )
        assert s2.status_code == 200
        s3 = client.post(
            "/api/email/senders",
            json={
                "label": "Brevo Relay",
                "provider": "brevo",
                "api_key": "xkeysib-mock-brevo-key",
                "from_name": "AuditForge Studio",
                "from_email": "hello@mydomain.com",
                "reply_to_email": "main-inbox@gmail.com",
                "daily_limit": 50,
            },
        )
        assert s3.status_code == 200
        pool = s3.json()["pool"]
        assert pool["active_count"] == 3
        assert pool["total_daily_capacity"] == 74  # 12 + 12 + 50

        # Create 3 leads and send to each -> must rotate cleanly across all 3 senders!
        lead_ids = []
        used_senders = []
        for idx in range(3):
            aud = client.post(
                "/api/audits/run",
                json={"url": f"http://clinic-{idx}.demo.test", "demo_mode": True, "sample_profile": "local_clinic"},
            ).json()
            ld = client.post(
                "/api/leads",
                json={
                    "company_name": f"Clinic {idx}",
                    "website_url": f"http://clinic-{idx}.demo.test",
                    "contact_email": f"info@clinic-{idx}.com",
                    "niche": "Dental Clinics",
                    "estimated_value_usd": 450,
                    "audit_id": aud["id"],
                },
            ).json()
            lead_ids.append(ld["id"])

            sent = client.post(
                f"/api/leads/{ld['id']}/send-email",
                json={
                    "to_email": f"info@clinic-{idx}.com",
                    "subject": ld["outreach_subject"],
                    "body": ld["outreach_body"],
                    "attach_pdf": True,
                    "channel": "cold_email",
                },
            )
            assert sent.status_code == 200
            used_senders.append(sent.json()["from_email"])

        # All 3 unique senders were rotated fairly (Round-Robin)
        assert set(used_senders) == {"acct1@gmail.com", "acct2@gmail.com", "hello@mydomain.com"}
        assert len(brevo_payloads) == 1
        assert brevo_payloads[0]["replyTo"]["email"] == "main-inbox@gmail.com"
        assert brevo_payloads[0]["attachment"][0]["name"].endswith(".pdf")
        assert all(r == "main-inbox@gmail.com" for r in smtp_replies)

        # Follow-up on Lead #0 stays pinned to the exact same sender that emailed Lead #0!
        fu = client.post(
            f"/api/leads/{lead_ids[0]}/send-email",
            json={
                "to_email": "info@clinic-0.com",
                "subject": "Re: Quick fix",
                "body": "Quick bump!",
                "attach_pdf": False,
                "channel": "followup_email",
            },
        )
        assert fu.status_code == 200
        assert fu.json()["from_email"] == used_senders[0]

        # Test per-sender Test button works
        sender_id_brevo = s3.json()["created_id"]
        t_res = client.post(
            f"/api/email/senders/{sender_id_brevo}/test",
            json={"to_email": "main-inbox@gmail.com"},
        )
        assert t_res.status_code == 200
        assert t_res.json()["ok"] is True
