"""Authentication routes including demo token helper for synthetic exploration."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings, get_settings
from backend.app.db import get_db
from backend.app.models import Consent, Patient, PatientMembership, User
from backend.app.schemas import LoginRequest, RegisterRequest, TokenResponse
from backend.app.security import (
    create_access_token,
    hash_password,
    record_audit_event,
    verify_password,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenResponse:
    """Register a new user account and return an access token."""
    existing = await db.execute(select(User).where(User.username == payload.username))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username already exists",
        )

    user = User(
        username=payload.username,
        hashed_password=hash_password(payload.password),
        role="clinician_reviewer",
    )
    db.add(user)
    await db.flush()
    await record_audit_event(
        db,
        actor_user_id=user.id,
        action="user_register",
        target_type="user",
        target_id=user.id,
        outcome="success",
    )
    await db.commit()

    token = create_access_token(user.id, user.username, user.role, settings)
    return TokenResponse(
        access_token=token,
        user_id=user.id,
        username=user.username,
        role=user.role,
    )


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenResponse:
    """Authenticate an existing user and return a bearer token."""
    result = await db.execute(select(User).where(User.username == payload.username))
    user = result.scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    await record_audit_event(
        db,
        actor_user_id=user.id,
        action="user_login",
        target_type="user",
        target_id=user.id,
        outcome="success",
    )
    await db.commit()

    token = create_access_token(user.id, user.username, user.role, settings)
    return TokenResponse(
        access_token=token,
        user_id=user.id,
        username=user.username,
        role=user.role,
    )


@router.post("/demo-token", response_model=TokenResponse)
async def issue_demo_token(
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenResponse:
    """Ensure a synthetic demo user and patient exist and return a demo bearer token."""
    if settings.app_env == "production" and settings.model_mode != "demo":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo token endpoint disabled in non-demo production mode",
        )

    result = await db.execute(select(User).where(User.username == "demo_reviewer"))
    user = result.scalar_one_or_none()
    if user is None:
        user = User(
            username="demo_reviewer",
            hashed_password=hash_password("demo-synthetic-only"),
            role="demo_reviewer",
        )
        db.add(user)
        await db.flush()

        patient = Patient(
            owner_user_id=user.id,
            synthetic_label="Synthetic Case A — Metabolic & BP Follow-up",
            is_demo=True,
        )
        db.add(patient)
        await db.flush()

        db.add(PatientMembership(patient_id=patient.id, user_id=user.id, role="owner"))
        db.add(
            Consent(
                patient_id=patient.id,
                actor_user_id=user.id,
                purpose="educational_synthetic_demo",
                scope="synthetic_demo",
            )
        )
        await record_audit_event(
            db,
            actor_user_id=user.id,
            action="demo_seed",
            target_type="patient",
            target_id=patient.id,
            outcome="success",
        )
        await db.commit()

    token = create_access_token(user.id, user.username, user.role, settings)
    return TokenResponse(
        access_token=token,
        user_id=user.id,
        username=user.username,
        role=user.role,
    )
