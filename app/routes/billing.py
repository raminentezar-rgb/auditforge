"""SaaS plans, modular USD billing checkouts, verified webhooks, and white-label branding routes."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.auth import get_or_create_workspace_settings
from app.config import PLANS, settings
from app.database import get_db
from app.models import PaymentTransaction, User
from app.schemas import BrandingUpdate, CheckoutRequest, PlanSwitchRequest
from app.services.billing import (
    PROVIDERS,
    get_billing_provider,
    get_billing_readiness,
    verify_cryptomus_signature,
    verify_lemonsqueezy_signature,
    verify_nowpayments_signature,
    verify_paddle_signature,
    verify_stripe_signature,
)

router = APIRouter(prefix="/api/billing", tags=["billing"])


def _activate_plan_from_payment(
    db: Session,
    *,
    provider: str,
    plan_id: str,
    customer_email: str,
    amount_usd: int,
    currency: str,
    external_id: str,
    raw_payload: dict[str, Any],
    status: str = "paid",
) -> PaymentTransaction:
    """Persist verified payment idempotently and upgrade workspace + matching user account."""
    valid_plan = plan_id if plan_id in PLANS else "pro"
    if external_id:
        existing_txn = db.scalar(
            select(PaymentTransaction).where(
                PaymentTransaction.provider == provider,
                PaymentTransaction.external_id == external_id,
                PaymentTransaction.status == status,
            )
        )
        if existing_txn is not None:
            return existing_txn

    ws = get_or_create_workspace_settings(db)
    if status == "paid":
        ws.plan_id = valid_plan
        ws.billing_provider = provider
    elif status == "cancelled":
        ws.plan_id = "free"

    if customer_email:
        user = db.scalar(select(User).where(User.email == customer_email.lower().strip()))
        if user is not None:
            user.plan_id = valid_plan if status == "paid" else "free"

    txn = PaymentTransaction(
        provider=provider,
        plan_id=valid_plan,
        customer_email=customer_email,
        amount_usd=amount_usd,
        currency=currency,
        status=status,
        external_id=external_id,
        raw_payload=json.dumps(raw_payload)[:4000],
    )
    db.add(txn)
    db.commit()
    db.refresh(txn)
    return txn


@router.get("/plans")
def get_plans(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return available SaaS pricing plans, active workspace tier, and billing providers."""
    ws = get_or_create_workspace_settings(db)
    return {
        "active_plan_id": ws.plan_id,
        "active_provider": ws.billing_provider,
        "available_providers": list(PROVIDERS.keys()),
        "plans": [asdict(p) for p in PLANS.values()],
    }


@router.get("/status")
def billing_readiness() -> dict[str, Any]:
    """Inspect which live USD payment gateways are configured and return webhook URLs."""
    return {
        "default_provider": settings.BILLING_PROVIDER,
        "app_url": settings.APP_URL,
        "providers": get_billing_readiness(),
    }


@router.get("/transactions")
def list_transactions(limit: int = 30, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Return recent checkout sessions and verified webhook transactions."""
    rows = db.scalars(
        select(PaymentTransaction)
        .order_by(desc(PaymentTransaction.created_at))
        .limit(min(limit, 100))
    ).all()
    return [
        {
            "id": r.id,
            "provider": r.provider,
            "plan_id": r.plan_id,
            "customer_email": r.customer_email,
            "amount_usd": r.amount_usd,
            "currency": r.currency,
            "status": r.status,
            "external_id": r.external_id,
            "checkout_url": r.checkout_url,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/branding")
def get_branding(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return current white-label agency branding and active offer defaults."""
    ws = get_or_create_workspace_settings(db)
    return {
        "plan_id": ws.plan_id,
        "billing_provider": ws.billing_provider,
        "agency_name": ws.agency_name,
        "agency_tagline": ws.agency_tagline,
        "agency_email": ws.agency_email,
        "agency_website": ws.agency_website,
        "accent_color": ws.accent_color,
        "default_offer_price_usd": ws.default_offer_price_usd,
    }


@router.put("/branding")
def update_branding(payload: BrandingUpdate, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Update white-label PDF branding and cold-outreach offer settings."""
    ws = get_or_create_workspace_settings(db)
    for key, val in payload.model_dump(exclude_unset=True).items():
        setattr(ws, key, val)
    db.commit()
    db.refresh(ws)
    return get_branding(db)


@router.post("/switch-plan")
def switch_plan(payload: PlanSwitchRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Switch active workspace tier (for local testing & admin override before live checkout)."""
    ws = get_or_create_workspace_settings(db)
    ws.plan_id = payload.plan_id
    if payload.billing_provider:
        ws.billing_provider = payload.billing_provider
    db.commit()
    db.refresh(ws)
    return {
        "active_plan_id": ws.plan_id,
        "billing_provider": ws.billing_provider,
        "plan": asdict(PLANS[ws.plan_id]),
    }


@router.post("/checkout")
def create_checkout(payload: CheckoutRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Create a live or sandbox checkout session via Lemon Squeezy, Stripe, Paddle, Crypto, or Mock."""
    provider = get_billing_provider(payload.provider)
    result = provider.create_checkout(payload.plan_id, payload.customer_email)

    if result.status == "sandbox_activated":
        ws = get_or_create_workspace_settings(db)
        ws.plan_id = payload.plan_id
        ws.billing_provider = payload.provider
        txn = PaymentTransaction(
            provider=result.provider,
            plan_id=result.plan_id,
            customer_email=payload.customer_email,
            amount_usd=result.amount_usd,
            currency=result.currency,
            status="sandbox_activated",
            external_id=result.external_id,
            checkout_url=result.checkout_url,
        )
        db.add(txn)
        db.commit()
    elif result.status == "ready":
        txn = PaymentTransaction(
            provider=result.provider,
            plan_id=result.plan_id,
            customer_email=payload.customer_email,
            amount_usd=result.amount_usd,
            currency=result.currency,
            status="pending",
            external_id=result.external_id,
            checkout_url=result.checkout_url,
        )
        db.add(txn)
        db.commit()

    return asdict(result)


# --- Verified Live Payment Webhooks ---

@router.post("/webhooks/lemonsqueezy")
async def webhook_lemonsqueezy(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Handle verified Lemon Squeezy subscription & order webhooks."""
    raw = await request.body()
    sig = request.headers.get("X-Signature", "")
    secret = settings.LEMONSQUEEZY_WEBHOOK_SECRET
    if not secret:
        raise HTTPException(status_code=503, detail="LEMONSQUEEZY_WEBHOOK_SECRET is not configured.")
    if not verify_lemonsqueezy_signature(raw, sig, secret):
        raise HTTPException(status_code=401, detail="Invalid Lemon Squeezy webhook signature.")

    body = json.loads(raw.decode("utf-8"))
    meta = body.get("meta") or {}
    event_name = meta.get("event_name", "")
    custom = meta.get("custom_data") or {}
    data = body.get("data") or {}
    attrs = data.get("attributes") or {}

    plan_id = str(custom.get("plan_id") or "pro").lower()
    email = str(attrs.get("user_email") or "")
    total_cents = int(attrs.get("total") or attrs.get("subtotal") or 0)
    amount_usd = round(total_cents / 100) if total_cents else PLANS.get(plan_id, PLANS["pro"]).price_monthly_usd
    ext_id = str(data.get("id") or "")

    if event_name in ("order_created", "subscription_created", "subscription_payment_success"):
        txn = _activate_plan_from_payment(
            db,
            provider="lemonsqueezy",
            plan_id=plan_id,
            customer_email=email,
            amount_usd=amount_usd,
            currency="USD",
            external_id=ext_id,
            raw_payload=body,
            status="paid",
        )
        return {"received": True, "event": event_name, "active_plan": txn.plan_id, "transaction_id": txn.id}

    if event_name in ("subscription_cancelled", "subscription_expired"):
        txn = _activate_plan_from_payment(
            db,
            provider="lemonsqueezy",
            plan_id="free",
            customer_email=email,
            amount_usd=0,
            currency="USD",
            external_id=ext_id,
            raw_payload=body,
            status="cancelled",
        )
        return {"received": True, "event": event_name, "active_plan": "free", "transaction_id": txn.id}

    return {"received": True, "event": event_name, "ignored": True}


@router.post("/webhooks/stripe")
async def webhook_stripe(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Handle verified Stripe Checkout & subscription webhooks."""
    raw = await request.body()
    sig = request.headers.get("Stripe-Signature", "")
    secret = settings.STRIPE_WEBHOOK_SECRET
    if not secret:
        raise HTTPException(status_code=503, detail="STRIPE_WEBHOOK_SECRET is not configured.")
    if not verify_stripe_signature(raw, sig, secret):
        raise HTTPException(status_code=401, detail="Invalid Stripe webhook signature.")

    body = json.loads(raw.decode("utf-8"))
    event_type = body.get("type", "")
    obj = (body.get("data") or {}).get("object") or {}
    metadata = obj.get("metadata") or {}
    plan_id = str(metadata.get("plan_id") or "pro").lower()
    email = str(obj.get("customer_email") or (obj.get("customer_details") or {}).get("email") or metadata.get("customer_email") or "")
    amount_total = int(obj.get("amount_total") or obj.get("amount_paid") or 0)
    amount_usd = round(amount_total / 100) if amount_total else PLANS.get(plan_id, PLANS["pro"]).price_monthly_usd
    ext_id = str(obj.get("id") or body.get("id") or "")

    if event_type in ("checkout.session.completed", "invoice.paid"):
        txn = _activate_plan_from_payment(
            db,
            provider="stripe",
            plan_id=plan_id,
            customer_email=email,
            amount_usd=amount_usd,
            currency="USD",
            external_id=ext_id,
            raw_payload=body,
            status="paid",
        )
        return {"received": True, "event": event_type, "active_plan": txn.plan_id, "transaction_id": txn.id}

    if event_type == "customer.subscription.deleted":
        txn = _activate_plan_from_payment(
            db,
            provider="stripe",
            plan_id="free",
            customer_email=email,
            amount_usd=0,
            currency="USD",
            external_id=ext_id,
            raw_payload=body,
            status="cancelled",
        )
        return {"received": True, "event": event_type, "active_plan": "free", "transaction_id": txn.id}

    return {"received": True, "event": event_type, "ignored": True}


@router.post("/webhooks/paddle")
async def webhook_paddle(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Handle verified Paddle Billing webhooks."""
    raw = await request.body()
    sig = request.headers.get("Paddle-Signature", "")
    secret = settings.PADDLE_WEBHOOK_SECRET
    if not secret:
        raise HTTPException(status_code=503, detail="PADDLE_WEBHOOK_SECRET is not configured.")
    if not verify_paddle_signature(raw, sig, secret):
        raise HTTPException(status_code=401, detail="Invalid Paddle webhook signature.")

    body = json.loads(raw.decode("utf-8"))
    event_type = body.get("event_type", "")
    data = body.get("data") or {}
    custom = data.get("custom_data") or {}
    plan_id = str(custom.get("plan_id") or "pro").lower()
    email = str(custom.get("customer_email") or "")
    ext_id = str(data.get("id") or "")

    if event_type in ("transaction.completed", "subscription.activated"):
        txn = _activate_plan_from_payment(
            db,
            provider="paddle",
            plan_id=plan_id,
            customer_email=email,
            amount_usd=PLANS.get(plan_id, PLANS["pro"]).price_monthly_usd,
            currency="USD",
            external_id=ext_id,
            raw_payload=body,
            status="paid",
        )
        return {"received": True, "event": event_type, "active_plan": txn.plan_id, "transaction_id": txn.id}

    if event_type == "subscription.canceled":
        txn = _activate_plan_from_payment(
            db,
            provider="paddle",
            plan_id="free",
            customer_email=email,
            amount_usd=0,
            currency="USD",
            external_id=ext_id,
            raw_payload=body,
            status="cancelled",
        )
        return {"received": True, "event": event_type, "active_plan": "free", "transaction_id": txn.id}

    return {"received": True, "event": event_type, "ignored": True}


@router.post("/webhooks/crypto")
async def webhook_crypto(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Handle verified NOWPayments (HMAC-SHA512) or Cryptomus (MD5) USDT/Crypto webhooks."""
    raw = await request.body()
    body = json.loads(raw.decode("utf-8"))

    # Cryptomus format carries a "sign" field in JSON body; NOWPayments sends x-nowpayments-sig header
    if "sign" in body and settings.CRYPTOMUS_API_KEY:
        if not verify_cryptomus_signature(body, settings.CRYPTOMUS_API_KEY):
            raise HTTPException(status_code=401, detail="Invalid Cryptomus webhook signature.")
        payment_status = str(body.get("status", "")).lower()
        order_id = str(body.get("order_id", ""))
        extra = {}
        try:
            extra = json.loads(body.get("additional_data") or "{}")
        except Exception:
            pass
        plan_id = str(extra.get("plan_id") or (order_id.split(":")[1] if ":" in order_id else "pro")).lower()
        email = str(extra.get("customer_email") or "")
        amount_usd = int(round(float(body.get("amount") or PLANS.get(plan_id, PLANS["pro"]).price_monthly_usd)))
        ext_id = str(body.get("uuid") or order_id)
        is_paid = payment_status in ("paid", "paid_over")
    else:
        sig = request.headers.get("x-nowpayments-sig", "")
        secret = settings.NOWPAYMENTS_IPN_SECRET
        if not secret:
            raise HTTPException(status_code=503, detail="NOWPAYMENTS_IPN_SECRET is not configured.")
        if not verify_nowpayments_signature(body, sig, secret):
            raise HTTPException(status_code=401, detail="Invalid NOWPayments IPN signature.")
        payment_status = str(body.get("payment_status", "")).lower()
        order_id = str(body.get("order_id", ""))
        plan_id = (order_id.split(":")[1] if len(order_id.split(":")) >= 2 else "pro").lower()
        email = str(body.get("customer_email") or "")
        amount_usd = int(round(float(body.get("price_amount") or PLANS.get(plan_id, PLANS["pro"]).price_monthly_usd)))
        ext_id = str(body.get("payment_id") or body.get("invoice_id") or order_id)
        is_paid = payment_status in ("finished", "confirmed")

    if is_paid:
        txn = _activate_plan_from_payment(
            db,
            provider="crypto",
            plan_id=plan_id,
            customer_email=email,
            amount_usd=amount_usd,
            currency="USDT",
            external_id=ext_id,
            raw_payload=body,
            status="paid",
        )
        return {"received": True, "status": payment_status, "active_plan": txn.plan_id, "transaction_id": txn.id}

    return {"received": True, "status": payment_status, "ignored": True}
