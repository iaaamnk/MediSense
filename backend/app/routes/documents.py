"""Document upload (PDF, image, audio), job status, and authorized download routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings, get_settings
from backend.app.db import get_db
from backend.app.models import Document, ExtractedEvidence, ProcessingJob, User
from backend.app.routes.patients import evidence_to_schema
from backend.app.schemas import (
    DocumentUploadResponse,
    JobStatusResponse,
    ModalityType,
)
from backend.app.security import (
    get_current_user,
    record_audit_event,
    require_active_consent,
    require_patient_access,
)
from backend.app.services.audio_pipeline import (
    AUDIO_EXTRACTOR_NAME,
    AUDIO_EXTRACTOR_VERSION,
    process_audio_upload,
)
from backend.app.services.image_pipeline import (
    IMAGE_EXTRACTOR_NAME,
    IMAGE_EXTRACTOR_VERSION,
    process_image_upload,
)
from backend.app.services.pdf_pipeline import (
    EXTRACTOR_NAME,
    EXTRACTOR_VERSION,
    PageText,
    check_finding_quality,
    extract_pdf_document,
    parse_observed_date,
)
from backend.app.services.rag import index_patient_chunks

router = APIRouter(prefix="/api/v1", tags=["documents"])


@router.post(
    "/documents",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    patient_id: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    modality: Annotated[ModalityType, Form()] = "pdf",
) -> DocumentUploadResponse:
    """Validate upload, persist document and job, and run modality-specific extraction."""
    await require_patient_access(db, user, patient_id)
    await require_active_consent(db, user, patient_id)
    payload = await file.read()
    filename = file.filename or "upload.bin"

    evidence_rows: list[ExtractedEvidence] = []
    pages_for_rag: list[PageText] = []
    doc_quality_flags: list[str] = []
    job_metrics: dict[str, object] = {}

    if modality == "pdf":
        ext = extract_pdf_document(
            payload=payload,
            filename=filename,
            content_type=file.content_type,
            settings=settings,
        )
        doc = Document(
            user_id=user.id,
            patient_id=patient_id,
            modality="pdf",
            original_filename=filename,
            storage_key=ext.storage_key,
            mime_type=file.content_type or "application/pdf",
            content_hash=ext.content_hash,
            size_bytes=ext.size_bytes,
            page_count=ext.page_count,
            processing_status="completed",
            metadata_json={
                "quality_flags": ext.quality_flags,
                "cache_hit": ext.cache_hit,
                "page_methods": {str(p.page_number): p.method for p in ext.pages},
            },
        )
        db.add(doc)
        await db.flush()

        for finding in ext.findings:
            observed_at, _ = parse_observed_date(finding.observed_date_raw)
            evidence_rows.append(
                ExtractedEvidence(
                    user_id=user.id,
                    patient_id=patient_id,
                    document_id=doc.id,
                    modality="pdf",
                    kind="lab_finding",
                    value_json={
                        "test_name": finding.test_name,
                        "raw_value": finding.raw_value,
                        "numeric_value": finding.numeric_value,
                        "unit": finding.unit,
                        "observed_date_raw": finding.observed_date_raw,
                        "reference_range": finding.reference_range,
                        "section": finding.section,
                    },
                    source_locator={
                        "page": finding.source_page,
                        "section": finding.section,
                        "extraction_method": finding.extraction_method,
                    },
                    observed_at=observed_at,
                    extractor_name=EXTRACTOR_NAME,
                    extractor_version=EXTRACTOR_VERSION,
                    quality_flags=check_finding_quality(finding),
                    review_status="unreviewed",
                    version=1,
                )
            )
        pages_for_rag = ext.pages
        doc_quality_flags = ext.quality_flags
        job_metrics = {
            "duration_ms": ext.duration_ms,
            "cache_hit": ext.cache_hit,
            "page_count": ext.page_count,
            "findings_count": len(ext.findings),
        }

    elif modality == "image":
        img_res = process_image_upload(
            payload=payload,
            filename=filename,
            content_type=file.content_type,
            settings=settings,
        )
        doc = Document(
            user_id=user.id,
            patient_id=patient_id,
            modality="image",
            original_filename=filename,
            storage_key=img_res.storage_key,
            mime_type=img_res.mime_type,
            content_hash=img_res.content_hash,
            size_bytes=img_res.size_bytes,
            page_count=1,
            processing_status="completed",
            metadata_json={
                "preview_key": img_res.preview_key,
                "width": img_res.width,
                "height": img_res.height,
                "image_format": img_res.image_format,
                "quality_flags": img_res.quality_flags,
            },
        )
        db.add(doc)
        await db.flush()

        evidence_rows.append(
            ExtractedEvidence(
                user_id=user.id,
                patient_id=patient_id,
                document_id=doc.id,
                modality="image",
                kind="image_observation",
                value_json={
                    "description": img_res.description,
                    "width": img_res.width,
                    "height": img_res.height,
                    "image_format": img_res.image_format,
                    "mean_luminance": img_res.mean_luminance,
                    "model_name": img_res.model_name,
                    "model_version": img_res.model_version,
                    "limitations": img_res.limitations,
                },
                source_locator={
                    "region": "full_image",
                    "width": img_res.width,
                    "height": img_res.height,
                    "preview_key": img_res.preview_key,
                },
                observed_at=None,
                extractor_name=IMAGE_EXTRACTOR_NAME,
                extractor_version=IMAGE_EXTRACTOR_VERSION,
                quality_flags=img_res.quality_flags,
                review_status="unreviewed",
                version=1,
            )
        )
        pages_for_rag = [
            PageText(page_number=1, text=img_res.description, method="image_adapter")
        ]
        doc_quality_flags = img_res.quality_flags
        job_metrics = {
            "duration_ms": img_res.duration_ms,
            "width": img_res.width,
            "height": img_res.height,
        }

    else:  # audio
        aud_res = process_audio_upload(
            payload=payload,
            filename=filename,
            content_type=file.content_type,
            settings=settings,
        )
        doc = Document(
            user_id=user.id,
            patient_id=patient_id,
            modality="audio",
            original_filename=filename,
            storage_key=aud_res.storage_key,
            mime_type=aud_res.mime_type,
            content_hash=aud_res.content_hash,
            size_bytes=aud_res.size_bytes,
            page_count=None,
            processing_status="completed",
            metadata_json={
                "audio_format": aud_res.audio_format,
                "duration_seconds": aud_res.duration_seconds,
                "sample_rate": aud_res.sample_rate,
                "channels": aud_res.channels,
                "quality_flags": aud_res.quality_flags,
            },
        )
        db.add(doc)
        await db.flush()

        evidence_rows.append(
            ExtractedEvidence(
                user_id=user.id,
                patient_id=patient_id,
                document_id=doc.id,
                modality="audio",
                kind="audio_consultation",
                value_json={
                    "transcript_summary": aud_res.transcript_summary,
                    "duration_seconds": aud_res.duration_seconds,
                    "segments": [
                        {
                            "start_sec": s.start_sec,
                            "end_sec": s.end_sec,
                            "text": s.text,
                            "confidence": s.confidence,
                        }
                        for s in aud_res.segments
                    ],
                    "low_confidence_segments": aud_res.low_confidence_segments,
                    "model_name": aud_res.model_name,
                    "model_version": aud_res.model_version,
                },
                source_locator={
                    "timestamp_start": 0.0,
                    "timestamp_end": aud_res.duration_seconds,
                },
                observed_at=None,
                extractor_name=AUDIO_EXTRACTOR_NAME,
                extractor_version=AUDIO_EXTRACTOR_VERSION,
                quality_flags=aud_res.quality_flags,
                review_status="unreviewed",
                version=1,
            )
        )
        pages_for_rag = [
            PageText(page_number=1, text=aud_res.transcript_summary, method="audio_adapter")
        ]
        doc_quality_flags = aud_res.quality_flags
        job_metrics = {
            "duration_ms": aud_res.duration_ms,
            "duration_seconds": aud_res.duration_seconds,
            "segment_count": len(aud_res.segments),
        }

    for ev in evidence_rows:
        db.add(ev)

    indexed_chunks = await index_patient_chunks(
        db,
        user_id=user.id,
        patient_id=patient_id,
        document_id=doc.id,
        pages=pages_for_rag,
        settings=settings,
    )
    job_metrics["indexed_chunks"] = indexed_chunks

    job = ProcessingJob(
        user_id=user.id,
        patient_id=patient_id,
        document_id=doc.id,
        stage="extracted",
        status="completed",
        attempts=1,
        metrics_json=job_metrics,
    )
    db.add(job)
    await db.flush()

    await record_audit_event(
        db,
        actor_user_id=user.id,
        action="document_upload",
        target_type="document",
        target_id=doc.id,
        outcome="success",
        metadata={
            "modality": modality,
            "evidence_count": len(evidence_rows),
            "indexed_chunks": indexed_chunks,
        },
    )
    await db.commit()
    for ev in evidence_rows:
        await db.refresh(ev)

    return DocumentUploadResponse(
        document_id=doc.id,
        job_id=job.id,
        patient_id=patient_id,
        modality=modality,
        status=job.status,
        stage=job.stage,
        evidence_count=len(evidence_rows),
        evidence=[evidence_to_schema(ev) for ev in evidence_rows],
        quality_flags=doc_quality_flags,
    )


@router.get("/jobs/{job_id}", response_model=JobStatusResponse)
async def get_job_status(
    job_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> JobStatusResponse:
    """Return job stage and status for authorized owner."""
    result = await db.execute(select(ProcessingJob).where(ProcessingJob.id == job_id))
    job = result.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    await require_patient_access(db, user, job.patient_id)
    return JobStatusResponse(
        job_id=job.id,
        document_id=job.document_id,
        patient_id=job.patient_id,
        stage=job.stage,
        status=job.status,
        attempts=job.attempts,
        error_code=job.error_code,
        error_detail=job.error_detail,
        metrics=job.metrics_json,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


@router.get("/documents/{document_id}/download")
async def download_document(
    document_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    """Authenticated download endpoint enforcing patient ownership."""
    result = await db.execute(select(Document).where(Document.id == document_id))
    doc = result.scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    await require_patient_access(db, user, doc.patient_id)

    file_path = settings.upload_dir / doc.storage_key
    if not file_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file missing")

    await record_audit_event(
        db,
        actor_user_id=user.id,
        action="document_download",
        target_type="document",
        target_id=doc.id,
        outcome="success",
    )
    await db.commit()
    return FileResponse(
        path=file_path,
        media_type=doc.mime_type,
        filename=doc.original_filename,
    )
