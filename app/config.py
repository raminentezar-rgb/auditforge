"""Application configuration and SaaS plan definitions."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# Load .env file if present without overriding explicit process environment variables.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_PROJECT_ROOT / ".env", override=False)


@dataclass(frozen=True)
class PlanTier:
    """Subscription plan definition for modular SaaS billing."""

    id: str
    name: str
    price_monthly_usd: int
    audits_per_month: int
    batch_limit: int
    monitored_sites_limit: int
    white_label_pdf: bool
    outreach_engine: bool
    tagline: str
    features: tuple[str, ...] = field(default_factory=tuple)


PLANS: dict[str, PlanTier] = {
    "free": PlanTier(
        id="free",
        name="Starter Free",
        price_monthly_usd=0,
        audits_per_month=10,
        batch_limit=3,
        monitored_sites_limit=2,
        white_label_pdf=False,
        outreach_engine=True,
        tagline="Try instant website audits and sample lead insights.",
        features=(
            "10 single website audits / month",
            "SEO, Performance, Security & CRO breakdown",
            "Auto-generated Implementation Fix Pack & copy-paste code",
            "Up to 3 domains per batch scan",
            "2 monitored websites in Watchlist",
            "Standard AuditForge PDF export",
        ),
    ),
    "pro": PlanTier(
        id="pro",
        name="Pro Freelancer",
        price_monthly_usd=29,
        audits_per_month=250,
        batch_limit=25,
        monitored_sites_limit=25,
        white_label_pdf=True,
        outreach_engine=True,
        tagline="Built for web designers & consultants closing USD clients.",
        features=(
            "250 website audits / month",
            "Automated Prospect Finder & email enrichment",
            "White-label PDF reports with your brand & logo",
            "Implementation Fix Pack (Cloudflare / Nginx / JSON-LD / .md)",
            "Batch prospect scanner (up to 25 domains/run)",
            "Personalized cold email & proposal pitch generator",
            "25 monitored client/competitor websites",
        ),
    ),
    "agency": PlanTier(
        id="agency",
        name="Agency Growth",
        price_monthly_usd=79,
        audits_per_month=2000,
        batch_limit=100,
        monitored_sites_limit=150,
        white_label_pdf=True,
        outreach_engine=True,
        tagline="Scale outbound client acquisition and recurring retainers.",
        features=(
            "2,000 website audits / month",
            "Unlimited Prospect Finder runs & CSV CRM export",
            "Full white-label PDF & shareable client report links",
            "Implementation Fix Pack & downloadable .md dev handoff guides",
            "Batch prospect scanner (up to 100 domains/run)",
            "Full B2B Lead Pipeline CRM & revenue tracking",
            "150 monitored websites with regression alerts",
        ),
    ),
}


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


class Settings:
    """Environment-driven application settings (reads dynamic secrets from env)."""

    APP_NAME: str = os.getenv("APP_NAME", "AuditForge")
    APP_URL: str = os.getenv("APP_URL", "http://localhost:8000").rstrip("/")
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL",
        f"sqlite:///{os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'auditforge.db'))}",
    )
    SECRET_KEY: str = os.getenv("SECRET_KEY", "auditforge-dev-change-in-production")
    HTTP_TIMEOUT_SECONDS: float = float(os.getenv("HTTP_TIMEOUT_SECONDS", "12.0"))
    ALLOW_DEMO_FALLBACK: bool = os.getenv("ALLOW_DEMO_FALLBACK", "true").lower() == "true"

    @property
    def LANDING_AS_HOME(self) -> bool:
        return _env("LANDING_AS_HOME", "false").lower() == "true"

    @property
    def ALLOW_SOURCE_ZIP_EXPORT(self) -> bool:
        raw = _env("ALLOW_SOURCE_ZIP_EXPORT", "")
        if raw:
            return raw.lower() == "true"
        # Safe by default: enabled on local workspace, disabled automatically when LANDING_AS_HOME=true in prod
        return not self.LANDING_AS_HOME

    @property
    def ALLOW_PRIVATE_NETWORK_AUDITS(self) -> bool:
        return _env("ALLOW_PRIVATE_NETWORK_AUDITS", "false").lower() == "true"

    @property
    def CORS_ORIGINS(self) -> list[str]:
        raw = _env("CORS_ORIGINS", "")
        if not raw:
            return []
        return [origin.strip() for origin in raw.split(",") if origin.strip()]

    # --- Prospect Finder API keys (optional; OpenStreetMap works free without keys) ---
    @property
    def SERPER_API_KEY(self) -> str:
        return _env("SERPER_API_KEY")

    @property
    def GOOGLE_PLACES_API_KEY(self) -> str:
        return _env("GOOGLE_PLACES_API_KEY")

    # --- Modular USD Billing Gateway Credentials ---
    @property
    def BILLING_PROVIDER(self) -> str:
        return _env("BILLING_PROVIDER", "mock").lower()

    # Lemon Squeezy (Merchant of Record)
    @property
    def LEMONSQUEEZY_API_KEY(self) -> str:
        return _env("LEMONSQUEEZY_API_KEY")

    @property
    def LEMONSQUEEZY_STORE_ID(self) -> str:
        return _env("LEMONSQUEEZY_STORE_ID")

    @property
    def LEMONSQUEEZY_VARIANT_PRO(self) -> str:
        return _env("LEMONSQUEEZY_VARIANT_PRO")

    @property
    def LEMONSQUEEZY_VARIANT_AGENCY(self) -> str:
        return _env("LEMONSQUEEZY_VARIANT_AGENCY")

    @property
    def LEMONSQUEEZY_CHECKOUT_URL_PRO(self) -> str:
        return _env("LEMONSQUEEZY_CHECKOUT_URL_PRO")

    @property
    def LEMONSQUEEZY_CHECKOUT_URL_AGENCY(self) -> str:
        return _env("LEMONSQUEEZY_CHECKOUT_URL_AGENCY")

    @property
    def LEMONSQUEEZY_WEBHOOK_SECRET(self) -> str:
        return _env("LEMONSQUEEZY_WEBHOOK_SECRET")

    # Stripe Checkout
    @property
    def STRIPE_SECRET_KEY(self) -> str:
        return _env("STRIPE_SECRET_KEY")

    @property
    def STRIPE_PRICE_ID_PRO(self) -> str:
        return _env("STRIPE_PRICE_ID_PRO")

    @property
    def STRIPE_PRICE_ID_AGENCY(self) -> str:
        return _env("STRIPE_PRICE_ID_AGENCY")

    @property
    def STRIPE_WEBHOOK_SECRET(self) -> str:
        return _env("STRIPE_WEBHOOK_SECRET")

    # Paddle Billing (Merchant of Record)
    @property
    def PADDLE_API_KEY(self) -> str:
        return _env("PADDLE_API_KEY")

    @property
    def PADDLE_ENV(self) -> str:
        return _env("PADDLE_ENV", "live").lower()

    @property
    def PADDLE_PRICE_ID_PRO(self) -> str:
        return _env("PADDLE_PRICE_ID_PRO")

    @property
    def PADDLE_PRICE_ID_AGENCY(self) -> str:
        return _env("PADDLE_PRICE_ID_AGENCY")

    @property
    def PADDLE_WEBHOOK_SECRET(self) -> str:
        return _env("PADDLE_WEBHOOK_SECRET")

    # Crypto / USDT (NOWPayments or Cryptomus)
    @property
    def CRYPTO_GATEWAY(self) -> str:
        return _env("CRYPTO_GATEWAY", "nowpayments").lower()

    @property
    def NOWPAYMENTS_API_KEY(self) -> str:
        return _env("NOWPAYMENTS_API_KEY")

    @property
    def NOWPAYMENTS_IPN_SECRET(self) -> str:
        return _env("NOWPAYMENTS_IPN_SECRET")

    @property
    def CRYPTOMUS_MERCHANT_ID(self) -> str:
        return _env("CRYPTOMUS_MERCHANT_ID")

    @property
    def CRYPTOMUS_API_KEY(self) -> str:
        return _env("CRYPTOMUS_API_KEY")

    # --- Outbound Email Delivery (SMTP or Resend API; UI settings override .env when saved) ---
    @property
    def MAIL_PROVIDER(self) -> str:
        return _env("MAIL_PROVIDER", "smtp").lower()

    @property
    def SMTP_HOST(self) -> str:
        return _env("SMTP_HOST")

    @property
    def SMTP_PORT(self) -> int:
        raw = _env("SMTP_PORT", "587")
        try:
            return int(raw)
        except ValueError:
            return 587

    @property
    def SMTP_USERNAME(self) -> str:
        return _env("SMTP_USERNAME")

    @property
    def SMTP_PASSWORD(self) -> str:
        return _env("SMTP_PASSWORD")

    @property
    def SMTP_USE_TLS(self) -> bool:
        return _env("SMTP_USE_TLS", "true").lower() != "false"

    @property
    def RESEND_API_KEY(self) -> str:
        return _env("RESEND_API_KEY")

    @property
    def MAIL_FROM_NAME(self) -> str:
        return _env("MAIL_FROM_NAME")

    @property
    def MAIL_FROM_EMAIL(self) -> str:
        return _env("MAIL_FROM_EMAIL")

    @property
    def MAIL_REPLY_TO(self) -> str:
        return _env("MAIL_REPLY_TO")


settings = Settings()
