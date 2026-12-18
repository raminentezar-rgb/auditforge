"""Production modular USD billing providers & cryptographic webhook verifiers.

Supported live providers (all over standard httpx without heavy SDK lock-in):
- Lemon Squeezy (Merchant of Record — global cards + automatic VAT/sales tax)
- Stripe Checkout (Subscriptions)
- Paddle Billing (Merchant of Record)
- Crypto / USDT (NOWPayments & Cryptomus)
- Mock / Sandbox (for instant local testing)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import PLANS, settings


@dataclass
class CheckoutSessionResult:
    """Normalized checkout response returned by any billing adapter."""

    provider: str
    plan_id: str
    amount_usd: int
    status: str  # ready | sandbox_activated | config_required | error
    checkout_url: str
    message: str
    external_id: str = ""
    currency: str = "USD"


class BillingProvider(ABC):
    """Abstract interface so payment providers can be swapped without touching core SaaS logic."""

    name: str
    label: str

    @abstractmethod
    def create_checkout(self, plan_id: str, customer_email: str) -> CheckoutSessionResult:
        """Create a subscription checkout session for the chosen plan."""

    @abstractmethod
    def missing_env_vars(self) -> list[str]:
        """Return list of missing environment variable names required for live mode."""


class MockBillingProvider(BillingProvider):
    """Local/sandbox billing provider for testing plan upgrades before plugging in live keys."""

    name = "mock"
    label = "Sandbox / Local Mock"

    def missing_env_vars(self) -> list[str]:
        return []

    def create_checkout(self, plan_id: str, customer_email: str) -> CheckoutSessionResult:
        plan = PLANS[plan_id]
        return CheckoutSessionResult(
            provider=self.name,
            plan_id=plan_id,
            amount_usd=plan.price_monthly_usd,
            status="sandbox_activated",
            checkout_url=f"{settings.APP_URL}/app?upgraded={plan_id}",
            external_id=f"mock_{uuid.uuid4().hex[:10]}",
            message=(
                f"Sandbox upgrade activated for {plan.name} (${plan.price_monthly_usd}/mo). "
                "Plug in Lemon Squeezy, Stripe, Paddle, or USDT credentials via .env when launching."
            ),
        )


class LemonSqueezyBillingProvider(BillingProvider):
    """Live Lemon Squeezy Merchant-of-Record checkout adapter (Hosted URL or REST API v1)."""

    name = "lemonsqueezy"
    label = "Lemon Squeezy (MoR)"

    def _hosted_url(self, plan_id: str) -> str:
        return (
            settings.LEMONSQUEEZY_CHECKOUT_URL_PRO
            if plan_id == "pro"
            else settings.LEMONSQUEEZY_CHECKOUT_URL_AGENCY
        )

    def _variant_id(self, plan_id: str) -> str:
        return (
            settings.LEMONSQUEEZY_VARIANT_PRO
            if plan_id == "pro"
            else settings.LEMONSQUEEZY_VARIANT_AGENCY
        )

    def missing_env_vars(self) -> list[str]:
        # Either direct hosted checkout URLs OR full API key + store + variants
        if settings.LEMONSQUEEZY_CHECKOUT_URL_PRO and settings.LEMONSQUEEZY_CHECKOUT_URL_AGENCY:
            return []
        missing = []
        if not settings.LEMONSQUEEZY_API_KEY:
            missing.append("LEMONSQUEEZY_API_KEY")
        if not settings.LEMONSQUEEZY_STORE_ID:
            missing.append("LEMONSQUEEZY_STORE_ID")
        if not settings.LEMONSQUEEZY_VARIANT_PRO:
            missing.append("LEMONSQUEEZY_VARIANT_PRO")
        if not settings.LEMONSQUEEZY_VARIANT_AGENCY:
            missing.append("LEMONSQUEEZY_VARIANT_AGENCY")
        return missing

    def create_checkout(self, plan_id: str, customer_email: str) -> CheckoutSessionResult:
        plan = PLANS[plan_id]
        hosted = self._hosted_url(plan_id)
        if hosted:
            sep = "&" if "?" in hosted else "?"
            params = urlencode(
                {
                    "checkout[email]": customer_email,
                    "checkout[custom][plan_id]": plan_id,
                }
            )
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="ready",
                checkout_url=f"{hosted}{sep}{params}",
                external_id=f"ls_hosted_{uuid.uuid4().hex[:10]}",
                message=f"Lemon Squeezy checkout link generated for {plan.name} (${plan.price_monthly_usd}/mo).",
            )

        variant_id = self._variant_id(plan_id)
        if not (settings.LEMONSQUEEZY_API_KEY and settings.LEMONSQUEEZY_STORE_ID and variant_id):
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="config_required",
                checkout_url="",
                message=(
                    "Set LEMONSQUEEZY_CHECKOUT_URL_PRO/AGENCY or LEMONSQUEEZY_API_KEY + "
                    "LEMONSQUEEZY_STORE_ID + LEMONSQUEEZY_VARIANT_* in .env."
                ),
            )

        payload = {
            "data": {
                "type": "checkouts",
                "attributes": {
                    "checkout_data": {
                        "email": customer_email,
                        "custom": {"plan_id": plan_id},
                    },
                    "product_options": {
                        "redirect_url": f"{settings.APP_URL}/app?upgraded={plan_id}&provider=lemonsqueezy",
                    },
                },
                "relationships": {
                    "store": {"data": {"type": "stores", "id": str(settings.LEMONSQUEEZY_STORE_ID)}},
                    "variant": {"data": {"type": "variants", "id": str(variant_id)}},
                },
            }
        }
        try:
            resp = httpx.post(
                "https://api.lemonsqueezy.com/v1/checkouts",
                headers={
                    "Authorization": f"Bearer {settings.LEMONSQUEEZY_API_KEY}",
                    "Accept": "application/vnd.api+json",
                    "Content-Type": "application/vnd.api+json",
                },
                json=payload,
                timeout=12.0,
            )
            resp.raise_for_status()
            data = resp.json().get("data", {})
            url = (data.get("attributes") or {}).get("url", "")
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="ready" if url else "error",
                checkout_url=url,
                external_id=str(data.get("id", "")),
                message="Lemon Squeezy live checkout session created.",
            )
        except Exception as exc:
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="error",
                checkout_url="",
                message=f"Lemon Squeezy API error: {exc}",
            )


class StripeBillingProvider(BillingProvider):
    """Live Stripe Checkout Subscriptions adapter over Stripe REST API."""

    name = "stripe"
    label = "Stripe Checkout"

    def _price_id(self, plan_id: str) -> str:
        return settings.STRIPE_PRICE_ID_PRO if plan_id == "pro" else settings.STRIPE_PRICE_ID_AGENCY

    def missing_env_vars(self) -> list[str]:
        missing = []
        if not settings.STRIPE_SECRET_KEY:
            missing.append("STRIPE_SECRET_KEY")
        if not settings.STRIPE_PRICE_ID_PRO:
            missing.append("STRIPE_PRICE_ID_PRO")
        if not settings.STRIPE_PRICE_ID_AGENCY:
            missing.append("STRIPE_PRICE_ID_AGENCY")
        return missing

    def create_checkout(self, plan_id: str, customer_email: str) -> CheckoutSessionResult:
        plan = PLANS[plan_id]
        price_id = self._price_id(plan_id)
        if not (settings.STRIPE_SECRET_KEY and price_id):
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="config_required",
                checkout_url="",
                message=(
                    "Set STRIPE_SECRET_KEY, STRIPE_PRICE_ID_PRO, and STRIPE_PRICE_ID_AGENCY in .env "
                    "to enable live Stripe Checkout."
                ),
            )

        form_data = {
            "mode": "subscription",
            "line_items[0][price]": price_id,
            "line_items[0][quantity]": "1",
            "customer_email": customer_email,
            "success_url": f"{settings.APP_URL}/app?upgraded={plan_id}&provider=stripe&session_id={{CHECKOUT_SESSION_ID}}",
            "cancel_url": f"{settings.APP_URL}/launch#pricing",
            "metadata[plan_id]": plan_id,
            "metadata[customer_email]": customer_email,
        }
        try:
            resp = httpx.post(
                "https://api.stripe.com/v1/checkout/sessions",
                auth=(settings.STRIPE_SECRET_KEY, ""),
                data=form_data,
                timeout=12.0,
            )
            resp.raise_for_status()
            data = resp.json()
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="ready",
                checkout_url=data.get("url", ""),
                external_id=data.get("id", ""),
                message=f"Stripe Checkout session created for {plan.name} (${plan.price_monthly_usd}/mo).",
            )
        except Exception as exc:
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="error",
                checkout_url="",
                message=f"Stripe Checkout API error: {exc}",
            )


class PaddleBillingProvider(BillingProvider):
    """Live Paddle Billing (Merchant of Record) adapter via Paddle API v1."""

    name = "paddle"
    label = "Paddle Billing (MoR)"

    def _price_id(self, plan_id: str) -> str:
        return settings.PADDLE_PRICE_ID_PRO if plan_id == "pro" else settings.PADDLE_PRICE_ID_AGENCY

    def missing_env_vars(self) -> list[str]:
        missing = []
        if not settings.PADDLE_API_KEY:
            missing.append("PADDLE_API_KEY")
        if not settings.PADDLE_PRICE_ID_PRO:
            missing.append("PADDLE_PRICE_ID_PRO")
        if not settings.PADDLE_PRICE_ID_AGENCY:
            missing.append("PADDLE_PRICE_ID_AGENCY")
        return missing

    def create_checkout(self, plan_id: str, customer_email: str) -> CheckoutSessionResult:
        plan = PLANS[plan_id]
        price_id = self._price_id(plan_id)
        if not (settings.PADDLE_API_KEY and price_id):
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="config_required",
                checkout_url="",
                message=(
                    f"Set PADDLE_API_KEY and PADDLE_PRICE_ID_{plan_id.upper()} in .env "
                    f"for {plan.name} (${plan.price_monthly_usd}/mo)."
                ),
            )

        api_base = (
            "https://sandbox-api.paddle.com"
            if settings.PADDLE_ENV == "sandbox"
            else "https://api.paddle.com"
        )
        try:
            resp = httpx.post(
                f"{api_base}/transactions",
                headers={
                    "Authorization": f"Bearer {settings.PADDLE_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "items": [{"price_id": price_id, "quantity": 1}],
                    "custom_data": {"plan_id": plan_id, "customer_email": customer_email},
                },
                timeout=12.0,
            )
            resp.raise_for_status()
            data = resp.json().get("data", {})
            checkout_url = (data.get("checkout") or {}).get("url", "")
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="ready" if checkout_url else "error",
                checkout_url=checkout_url,
                external_id=str(data.get("id", "")),
                message=f"Paddle checkout ready for {plan.name}.",
            )
        except Exception as exc:
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="error",
                checkout_url="",
                message=f"Paddle API error: {exc}",
            )


class CryptoBillingProvider(BillingProvider):
    """Live USDT / Crypto invoice adapter (NOWPayments or Cryptomus)."""

    name = "crypto"
    label = "USDT / Crypto (NOWPayments / Cryptomus)"

    def missing_env_vars(self) -> list[str]:
        if settings.CRYPTO_GATEWAY == "cryptomus":
            missing = []
            if not settings.CRYPTOMUS_MERCHANT_ID:
                missing.append("CRYPTOMUS_MERCHANT_ID")
            if not settings.CRYPTOMUS_API_KEY:
                missing.append("CRYPTOMUS_API_KEY")
            return missing
        return [] if settings.NOWPAYMENTS_API_KEY else ["NOWPAYMENTS_API_KEY"]

    def create_checkout(self, plan_id: str, customer_email: str) -> CheckoutSessionResult:
        plan = PLANS[plan_id]
        order_id = f"auditforge:{plan_id}:{uuid.uuid4().hex[:10]}"

        if settings.CRYPTO_GATEWAY == "cryptomus":
            if not (settings.CRYPTOMUS_MERCHANT_ID and settings.CRYPTOMUS_API_KEY):
                return CheckoutSessionResult(
                    provider=self.name,
                    plan_id=plan_id,
                    amount_usd=plan.price_monthly_usd,
                    status="config_required",
                    checkout_url="",
                    currency="USDT",
                    message="Set CRYPTOMUS_MERCHANT_ID and CRYPTOMUS_API_KEY in .env to issue USDT invoices.",
                )
            body_dict = {
                "amount": str(plan.price_monthly_usd),
                "currency": "USD",
                "order_id": order_id,
                "url_callback": f"{settings.APP_URL}/api/billing/webhooks/crypto",
                "url_return": f"{settings.APP_URL}/app?upgraded={plan_id}&provider=crypto",
                "additional_data": json.dumps({"plan_id": plan_id, "customer_email": customer_email}),
            }
            raw_json = json.dumps(body_dict, separators=(",", ":"))
            encoded = base64.b64encode(raw_json.encode("utf-8")).decode("utf-8")
            sign = hashlib.md5((encoded + settings.CRYPTOMUS_API_KEY).encode("utf-8")).hexdigest()
            try:
                resp = httpx.post(
                    "https://api.cryptomus.com/v1/payment",
                    headers={
                        "merchant": settings.CRYPTOMUS_MERCHANT_ID,
                        "sign": sign,
                        "Content-Type": "application/json",
                    },
                    content=raw_json,
                    timeout=12.0,
                )
                resp.raise_for_status()
                result = resp.json().get("result", {})
                return CheckoutSessionResult(
                    provider=self.name,
                    plan_id=plan_id,
                    amount_usd=plan.price_monthly_usd,
                    status="ready" if result.get("url") else "error",
                    checkout_url=result.get("url", ""),
                    external_id=str(result.get("uuid", order_id)),
                    currency="USDT",
                    message=f"Cryptomus USDT invoice created for {plan.name} (${plan.price_monthly_usd}).",
                )
            except Exception as exc:
                return CheckoutSessionResult(
                    provider=self.name,
                    plan_id=plan_id,
                    amount_usd=plan.price_monthly_usd,
                    status="error",
                    checkout_url="",
                    currency="USDT",
                    message=f"Cryptomus API error: {exc}",
                )

        # Default: NOWPayments hosted invoice (supports USDT TRC20/ERC20, USDC, BTC, ETH)
        if not settings.NOWPAYMENTS_API_KEY:
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="config_required",
                checkout_url="",
                currency="USDT",
                message=(
                    f"Set NOWPAYMENTS_API_KEY (or CRYPTO_GATEWAY=cryptomus) in .env to issue "
                    f"${plan.price_monthly_usd} USDT invoices."
                ),
            )

        try:
            resp = httpx.post(
                "https://api.nowpayments.io/v1/invoice",
                headers={
                    "x-api-key": settings.NOWPAYMENTS_API_KEY,
                    "Content-Type": "application/json",
                },
                json={
                    "price_amount": plan.price_monthly_usd,
                    "price_currency": "usd",
                    "order_id": order_id,
                    "order_description": f"AuditForge {plan.name} Monthly ({customer_email})",
                    "ipn_callback_url": f"{settings.APP_URL}/api/billing/webhooks/crypto",
                    "success_url": f"{settings.APP_URL}/app?upgraded={plan_id}&provider=crypto",
                    "cancel_url": f"{settings.APP_URL}/launch#pricing",
                },
                timeout=12.0,
            )
            resp.raise_for_status()
            data = resp.json()
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="ready" if data.get("invoice_url") else "error",
                checkout_url=data.get("invoice_url", ""),
                external_id=str(data.get("id", order_id)),
                currency="USDT",
                message=f"NOWPayments USDT invoice created for {plan.name} (${plan.price_monthly_usd}).",
            )
        except Exception as exc:
            return CheckoutSessionResult(
                provider=self.name,
                plan_id=plan_id,
                amount_usd=plan.price_monthly_usd,
                status="error",
                checkout_url="",
                currency="USDT",
                message=f"NOWPayments API error: {exc}",
            )


# --- Cryptographic Webhook Signature Verifiers ---

def verify_lemonsqueezy_signature(raw_body: bytes, signature_header: str, secret: str) -> bool:
    """Verify Lemon Squeezy HMAC-SHA256 X-Signature header."""
    if not secret or not signature_header:
        return False
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, signature_header.strip())


def verify_stripe_signature(raw_body: bytes, sig_header: str, secret: str) -> bool:
    """Verify Stripe-Signature header (t=<ts>,v1=<hex_hmac_sha256>)."""
    if not secret or not sig_header:
        return False
    parts: dict[str, list[str]] = {}
    for kv in sig_header.split(","):
        if "=" in kv:
            k, v = kv.strip().split("=", 1)
            parts.setdefault(k, []).append(v)
    timestamps = parts.get("t", [])
    v1_sigs = parts.get("v1", [])
    if not timestamps or not v1_sigs:
        return False
    signed_payload = f"{timestamps[0]}.".encode("utf-8") + raw_body
    expected = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, candidate) for candidate in v1_sigs)


def verify_paddle_signature(raw_body: bytes, sig_header: str, secret: str) -> bool:
    """Verify Paddle-Signature header (ts=<ts>;h1=<hex_hmac_sha256>)."""
    if not secret or not sig_header:
        return False
    parts: dict[str, str] = {}
    for kv in sig_header.split(";"):
        if "=" in kv:
            k, v = kv.strip().split("=", 1)
            parts[k] = v
    ts = parts.get("ts", "")
    h1 = parts.get("h1", "")
    if not ts or not h1:
        return False
    signed_payload = f"{ts}:".encode("utf-8") + raw_body
    expected = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, h1)


def verify_nowpayments_signature(payload: dict[str, Any], sig_header: str, ipn_secret: str) -> bool:
    """Verify NOWPayments x-nowpayments-sig (HMAC-SHA512 over sorted-keys JSON)."""
    if not ipn_secret or not sig_header:
        return False
    canonical = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    expected = hmac.new(ipn_secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, sig_header.strip())


def verify_cryptomus_signature(payload: dict[str, Any], api_key: str) -> bool:
    """Verify Cryptomus webhook payload MD5 signature."""
    if not api_key or "sign" not in payload:
        return False
    incoming_sign = str(payload.get("sign", ""))
    cleaned = {k: v for k, v in payload.items() if k != "sign"}
    raw_json = json.dumps(cleaned, separators=(",", ":"), ensure_ascii=False)
    encoded = base64.b64encode(raw_json.encode("utf-8")).decode("utf-8")
    expected = hashlib.md5((encoded + api_key).encode("utf-8")).hexdigest()
    return hmac.compare_digest(expected, incoming_sign)


PROVIDERS: dict[str, BillingProvider] = {
    "mock": MockBillingProvider(),
    "lemonsqueezy": LemonSqueezyBillingProvider(),
    "stripe": StripeBillingProvider(),
    "paddle": PaddleBillingProvider(),
    "crypto": CryptoBillingProvider(),
}


def get_billing_provider(provider_name: str | None = None) -> BillingProvider:
    key = (provider_name or settings.BILLING_PROVIDER or "mock").lower()
    return PROVIDERS.get(key, PROVIDERS["mock"])


def get_billing_readiness() -> list[dict[str, Any]]:
    """Inspect live readiness and webhook endpoints for all configured USD providers."""
    out: list[dict[str, Any]] = []
    for key, provider in PROVIDERS.items():
        missing = provider.missing_env_vars()
        webhook_url = (
            ""
            if key == "mock"
            else f"{settings.APP_URL}/api/billing/webhooks/{key}"
        )
        out.append(
            {
                "id": key,
                "label": provider.label,
                "configured": len(missing) == 0,
                "missing_env": missing,
                "webhook_url": webhook_url,
            }
        )
    return out
