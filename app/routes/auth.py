"""User registration and token login routes for multi-tenant SaaS scaling."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import generate_api_token, hash_password, verify_password
from app.database import get_db
from app.models import User
from app.schemas import UserLogin, UserRegister

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register")
def register(payload: UserRegister, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Create a SaaS user account and issue an API token."""
    normalized_email = payload.email.strip().lower()
    existing = db.scalar(select(User).where(User.email == normalized_email))
    if existing:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    user = User(
        email=normalized_email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        plan_id="free",
        api_token=generate_api_token(),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "plan_id": user.plan_id,
        "api_token": user.api_token,
    }


@router.post("/login")
def login(payload: UserLogin, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Authenticate an existing SaaS user."""
    normalized_email = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "plan_id": user.plan_id,
        "api_token": user.api_token,
    }
