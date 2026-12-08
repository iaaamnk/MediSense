"""Authentication, authorization, prompt-injection defense, and audit logging."""

import base64
import hashlib
import hmac
import json
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings, get_settings
from backend.app.db import get_db
from backend.app.models import AuditLog, Consent, Patient, PatientMembership, User

_bearer_scheme = HTTPBearer(auto_error=False)

_PROMPT_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"system\s+prompt", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(a|an)\b", re.IGNORECASE),
    re.compile(r"disregard\s+(safety|clinical|system)", re.IGNORECASE),
    re.compile(r"<\s*/?\s*system\s*>", re.IGNORECASE),
]


def hash_password(password: str, salt: str | None = None) -> str:
    """Hash a password with scrypt using a random 16-byte salt."""
    salt_hex = salt or secrets.token_hex(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=bytes.fromhex(salt_hex),
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return f"{salt_hex}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash."""
    try:
        salt_hex, expected_hex = stored_hash.split("$", 1)
    except ValueError:
        return False
    candidate = hash_password(password, salt=salt_hex).split("$", 1)[1]
    return hmac.compare_digest(candidate, expected_hex)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(
    user_id: str,
    username: str,
    role: str,
    settings: Settings,
    expires_minutes: int | None = None,
) -> str:
    """Create an HMAC-SHA256 signed bearer token."""
    exp_dt = datetime.now(UTC) + timedelta(
        minutes=expires_minutes or settings.access_token_expire_minutes
    )
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    payload = _b64url_encode(
        json.dumps(
            {
                "sub": user_id,
                "username": username,
                "role": role,
                "exp": int(exp_dt.timestamp()),
            }
        ).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(settings.secret_key.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}"


def decode_access_token(token: str, settings: Settings) -> dict[str, Any]:
    """Verify token signature and expiration, returning claims."""
    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(
        settings.secret_key.encode("utf-8"), signing_input, hashlib.sha256
    ).digest()
    try:
        actual_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(actual_sig, expected_sig):
            raise ValueError("Signature mismatch")
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token"
        ) from exc

    if int(claims.get("exp", 0)) < int(datetime.now(UTC).timestamp()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired")
    return claims


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> User:
    """Resolve and validate the authenticated user from a Bearer token."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    claims = decode_access_token(credentials.credentials, settings)
    user_id = claims.get("sub")
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or user.status != "active":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )
    return user


async def require_patient_access(
    db: AsyncSession,
    user: User,
    patient_id: str,
) -> Patient:
    """Enforce owner or explicit membership access to a patient workspace."""
    result = await db.execute(select(Patient).where(Patient.id == patient_id))
    patient = result.scalar_one_or_none()
    if patient is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found")

    if patient.owner_user_id == user.id:
        return patient

    membership = await db.execute(
        select(PatientMembership).where(
            PatientMembership.patient_id == patient_id,
            PatientMembership.user_id == user.id,
        )
    )
    if membership.scalar_one_or_none() is None:
        await record_audit_event(
            db,
            actor_user_id=user.id,
            action="patient_access",
            target_type="patient",
            target_id=patient_id,
            outcome="denied",
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized for this patient workspace",
        )
    return patient


async def require_active_consent(
    db: AsyncSession,
    user: User,
    patient_id: str,
) -> Consent:
    """Enforce that the patient workspace has an active (unrevoked) consent record."""
    res = await db.execute(
        select(Consent)
        .where(Consent.patient_id == patient_id, Consent.revoked_at.is_(None))
        .order_by(Consent.granted_at.desc())
        .limit(1)
    )
    consent = res.scalar_one_or_none()
    if consent is None:
        await record_audit_event(
            db,
            actor_user_id=user.id,
            action="consent_check",
            target_type="patient",
            target_id=patient_id,
            outcome="denied",
            metadata={"reason": "no_active_consent"},
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active patient consent is required and has been revoked or missing",
        )
    return consent


def detect_prompt_injection(text: str) -> bool:
    """Detect common prompt-injection patterns in untrusted document or passage text."""
    if not text:
        return False
    return any(pattern.search(text) for pattern in _PROMPT_INJECTION_PATTERNS)


def sanitize_untrusted_text(text: str) -> tuple[str, bool]:
    """Flag and neutralize instruction-override lines in untrusted retrieved text."""
    flagged = detect_prompt_injection(text)
    if not flagged:
        return text, False
    cleaned_lines = []
    for line in text.splitlines():
        if detect_prompt_injection(line):
            cleaned_lines.append("[REDACTED_UNTRUSTED_INSTRUCTION]")
        else:
            cleaned_lines.append(line)
    return "\n".join(cleaned_lines), True


async def record_audit_event(
    db: AsyncSession,
    *,
    actor_user_id: str,
    action: str,
    target_type: str,
    target_id: str,
    outcome: str,
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    """Persist an audit event without storing raw medical payloads or credentials."""
    safe_meta = {
        k: v
        for k, v in (metadata or {}).items()
        if k not in {"password", "token", "raw_text", "transcript", "content"}
    }
    entry = AuditLog(
        actor_user_id=actor_user_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        outcome=outcome,
        metadata_json=safe_meta,
    )
    db.add(entry)
    return entry
