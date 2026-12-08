"""Patient workspace, evidence listing, and human-in-the-loop review routes."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings, get_settings
from backend.app.db import get_db
from backend.app.models import (
    Consent,
    Document,
    DocumentChunk,
    ExtractedEvidence,
    Feedback,
    Patient,
    PatientMembership,
    User,
)
from backend.app.schemas import (
    ConsentRequest,
    ConsentResponse,
    EvidenceItemSchema,
    EvidenceReviewRequest,
    EvidenceReviewResponse,
    PatientCreateRequest,
    PatientResponse,
    RetrievalQueryRequest,
    RetrievalQueryResponse,
)
from backend.app.security import (
    get_current_user,
    record_audit_event,
    require_active_consent,
    require_patient_access,
)
from backend.app.services.rag import retrieve_authorized_passages

router = APIRouter(prefix="/api/v1", tags=["patients"])


def evidence_to_schema(row: ExtractedEvidence) -> EvidenceItemSchema:
    """Single shared mapper from ORM ExtractedEvidence to EvidenceItemSchema."""
    return EvidenceItemSchema(
        id=row.id,
        user_id=row.user_id,
        patient_id=row.patient_id,
        document_id=row.document_id,
        modality=row.modality,  # type: ignore[arg-type]
        kind=row.kind,
        value=row.value_json,
        source_locator=row.source_locator,
        observed_at=row.observed_at,
        extracted_at=row.extracted_at,
        extractor_name=row.extractor_name,
        extractor_version=row.extractor_version,
        quality_flags=row.quality_flags,
        review_status=row.review_status,  # type: ignore[arg-type]
        version=row.version,
    )


@router.post("/patients", response_model=PatientResponse, status_code=status.HTTP_201_CREATED)
async def create_patient(
    payload: PatientCreateRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PatientResponse:
    """Create a synthetic patient workspace owned by the current user."""
    patient = Patient(
        owner_user_id=user.id,
        synthetic_label=payload.synthetic_label,
        is_demo=payload.is_demo,
    )
    db.add(patient)
    await db.flush()
    db.add(PatientMembership(patient_id=patient.id, user_id=user.id, role="owner"))
    db.add(
        Consent(
            patient_id=patient.id,
            actor_user_id=user.id,
            purpose="synthetic_workspace",
            scope="owner_authorized",
        )
    )
    await record_audit_event(
        db,
        actor_user_id=user.id,
        action="patient_create",
        target_type="patient",
        target_id=patient.id,
        outcome="success",
    )
    await db.commit()
    await db.refresh(patient)
    return PatientResponse(
        id=patient.id,
        owner_user_id=patient.owner_user_id,
        synthetic_label=patient.synthetic_label,
        is_demo=patient.is_demo,
        created_at=patient.created_at,
    )


@router.get("/patients", response_model=list[PatientResponse])
async def list_patients(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[PatientResponse]:
    """List synthetic patient workspaces authorized for the current user."""
    result = await db.execute(
        select(Patient)
        .join(PatientMembership, PatientMembership.patient_id == Patient.id)
        .where(PatientMembership.user_id == user.id)
        .order_by(Patient.created_at.desc())
    )
    patients = result.scalars().unique().all()
    return [
        PatientResponse(
            id=p.id,
            owner_user_id=p.owner_user_id,
            synthetic_label=p.synthetic_label,
            is_demo=p.is_demo,
            created_at=p.created_at,
        )
        for p in patients
    ]


@router.get("/patients/{patient_id}/evidence", response_model=list[EvidenceItemSchema])
async def list_patient_evidence(
    patient_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[EvidenceItemSchema]:
    """List authorized evidence records ordered chronologically/extraction time."""
    await require_patient_access(db, user, patient_id)
    result = await db.execute(
        select(ExtractedEvidence)
        .where(ExtractedEvidence.patient_id == patient_id)
        .order_by(
            ExtractedEvidence.observed_at.asc().nulls_last(),
            ExtractedEvidence.extracted_at.asc(),
        )
    )
    rows = result.scalars().all()
    return [evidence_to_schema(r) for r in rows]


@router.post("/evidence/{evidence_id}/review", response_model=EvidenceReviewResponse)
async def review_evidence(
    evidence_id: str,
    payload: EvidenceReviewRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> EvidenceReviewResponse:
    """Approve, correct, or reject an extracted evidence item with versioned feedback."""
    result = await db.execute(select(ExtractedEvidence).where(ExtractedEvidence.id == evidence_id))
    row = result.scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence not found")

    await require_patient_access(db, user, row.patient_id)

    if payload.decision == "corrected" and not payload.corrected_value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="corrected_value is required when decision is 'corrected'",
        )

    row.review_status = payload.decision
    row.version += 1
    if payload.decision == "corrected" and payload.corrected_value is not None:
        updated_val = dict(row.value_json)
        updated_val.update(payload.corrected_value)
        row.value_json = updated_val

    feedback = Feedback(
        evidence_id=row.id,
        reviewer_user_id=user.id,
        decision=payload.decision,
        corrected_value_json=payload.corrected_value,
        reason=payload.reason,
        version=row.version,
    )
    db.add(feedback)
    await db.flush()
    await record_audit_event(
        db,
        actor_user_id=user.id,
        action="evidence_review",
        target_type="extracted_evidence",
        target_id=row.id,
        outcome="success",
        metadata={"decision": payload.decision, "version": row.version},
    )
    await db.commit()
    await db.refresh(row)
    return EvidenceReviewResponse(evidence=evidence_to_schema(row), feedback_id=feedback.id)


@router.post("/patients/{patient_id}/retrieve", response_model=RetrievalQueryResponse)
async def retrieve_patient_evidence(
    patient_id: str,
    payload: RetrievalQueryRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RetrievalQueryResponse:
    """Retrieve authorized patient passages and labeled reference passages via Hybrid RAG."""
    await require_patient_access(db, user, patient_id)
    await require_active_consent(db, user, patient_id)
    passages = await retrieve_authorized_passages(
        db,
        patient_id=patient_id,
        query=payload.query,
        settings=settings,
        top_k=payload.top_k,
        include_reference=payload.include_reference,
        mode=payload.mode,
    )
    await record_audit_event(
        db,
        actor_user_id=user.id,
        action="rag_retrieve",
        target_type="patient",
        target_id=patient_id,
        outcome="success",
        metadata={"mode": payload.mode, "result_count": len(passages)},
    )
    await db.commit()
    return RetrievalQueryResponse(
        query=payload.query,
        mode=payload.mode,
        patient_id=patient_id,
        passages=passages,
    )


@router.delete("/patients/{patient_id}", status_code=status.HTTP_200_OK)
async def delete_patient_workspace(
    patient_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, str]:
    """Delete a synthetic patient workspace, stored files, derived chunks, and evidence."""
    patient = await require_patient_access(db, user, patient_id)
    if patient.owner_user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only workspace owner may delete patient data",
        )

    docs = (
        await db.execute(select(Document).where(Document.patient_id == patient_id))
    ).scalars().all()
    for doc in docs:
        file_path = settings.upload_dir / doc.storage_key
        if file_path.exists():
            file_path.unlink()
        preview_key = (doc.metadata_json or {}).get("preview_key")
        if preview_key:
            preview_path = settings.upload_dir / str(preview_key)
            if preview_path.exists():
                preview_path.unlink()

    await db.execute(delete(DocumentChunk).where(DocumentChunk.patient_id == patient_id))
    await db.delete(patient)
    await record_audit_event(
        db,
        actor_user_id=user.id,
        action="patient_delete",
        target_type="patient",
        target_id=patient_id,
        outcome="success",
    )
    await db.commit()
    return {"status": "deleted", "patient_id": patient_id}


@router.post("/patients/{patient_id}/consent", response_model=ConsentResponse)
async def grant_patient_consent(
    patient_id: str,
    payload: ConsentRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ConsentResponse:
    """Grant a new active consent version for a patient workspace."""
    await require_patient_access(db, user, patient_id)
    existing = (
        await db.execute(
            select(Consent)
            .where(Consent.patient_id == patient_id)
            .order_by(Consent.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    next_version = (existing.version + 1) if existing else 1
    consent = Consent(
        patient_id=patient_id,
        actor_user_id=user.id,
        purpose=payload.purpose,
        scope=payload.scope,
        version=next_version,
    )
    db.add(consent)
    await db.flush()
    await record_audit_event(
        db,
        actor_user_id=user.id,
        action="consent_grant",
        target_type="patient",
        target_id=patient_id,
        outcome="success",
        metadata={"version": next_version},
    )
    await db.commit()
    await db.refresh(consent)
    return ConsentResponse(
        id=consent.id,
        patient_id=consent.patient_id,
        purpose=consent.purpose,
        scope=consent.scope,
        granted_at=consent.granted_at,
        revoked_at=consent.revoked_at,
        version=consent.version,
    )


@router.post("/patients/{patient_id}/consent/revoke", response_model=dict)
async def revoke_patient_consent(
    patient_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    """Revoke all active consents on a patient workspace."""
    await require_patient_access(db, user, patient_id)
    active = (
        await db.execute(
            select(Consent).where(Consent.patient_id == patient_id, Consent.revoked_at.is_(None))
        )
    ).scalars().all()
    now = datetime.now(UTC)
    for c in active:
        c.revoked_at = now
    await record_audit_event(
        db,
        actor_user_id=user.id,
        action="consent_revoke",
        target_type="patient",
        target_id=patient_id,
        outcome="success",
        metadata={"revoked_count": len(active)},
    )
    await db.commit()
    return {"status": "revoked", "patient_id": patient_id}
