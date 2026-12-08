"""Agent workflow execution, run inspection, and synthetic demo routes."""

import time
from typing import Annotated

import pymupdf
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings, get_settings
from backend.app.db import get_db
from backend.app.models import (
    AgentRun,
    Citation,
    Consent,
    Document,
    ExtractedEvidence,
    Patient,
    PatientMembership,
    ProcessingJob,
    User,
)
from backend.app.schemas import (
    DemoScenarioResponse,
    RunStatusResponse,
    SummaryRequest,
    SynthesisOutput,
    WorkflowTraceEvent,
)
from backend.app.security import (
    get_current_user,
    hash_password,
    record_audit_event,
    require_active_consent,
    require_patient_access,
)
from backend.app.services.pdf_pipeline import (
    EXTRACTOR_NAME,
    EXTRACTOR_VERSION,
    check_finding_quality,
    extract_pdf_document,
    parse_observed_date,
)
from backend.app.services.rag import index_patient_chunks
from backend.app.workflows.graph import execute_patient_summary_workflow

router = APIRouter(prefix="/api/v1", tags=["workflows"])


def _run_to_response(run: AgentRun) -> RunStatusResponse:
    draft = run.state_json.get("draft_summary")
    synthesis = SynthesisOutput(**draft) if draft else None
    trace = [WorkflowTraceEvent(**t) for t in run.trace_json]
    return RunStatusResponse(
        run_id=run.id,
        patient_id=run.patient_id,
        status=run.status,
        model_mode=run.model_mode,
        model_adapter=run.model_adapter,
        review_required=run.review_required,
        validation_errors=run.state_json.get("validation_errors", []),
        synthesis=synthesis,
        trace=trace,
        duration_ms=run.duration_ms,
        created_at=run.created_at,
    )


@router.post(
    "/patients/{patient_id}/summaries",
    response_model=RunStatusResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_patient_summary(
    patient_id: str,
    payload: SummaryRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RunStatusResponse:
    """Execute the LangGraph workflow to generate an evidence-linked summary."""
    await require_patient_access(db, user, patient_id)
    await require_active_consent(db, user, patient_id)
    t0 = time.perf_counter()

    final_state = await execute_patient_summary_workflow(
        db,
        user_id=user.id,
        patient_id=patient_id,
        query=payload.query,
        document_ids=payload.document_ids,
        include_reference=payload.include_reference,
        settings=settings,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

    draft = final_state.get("draft_summary") or {}
    model_mode = draft.get("model_mode", settings.model_mode)
    adapter_name = draft.get("adapter_name", "deterministic_demo_synthesizer")

    # Persist only compact state & safe trace metadata (never raw medical documents)
    safe_state = {
        "input_document_ids": final_state.get("input_document_ids", []),
        "supplied_modalities": final_state.get("supplied_modalities", []),
        "modality_results": final_state.get("modality_results", {}),
        "evidence_ids": final_state.get("evidence_ids", []),
        "validation_errors": final_state.get("validation_errors", []),
        "draft_summary": draft,
    }

    run = AgentRun(
        user_id=user.id,
        patient_id=patient_id,
        workflow_version="v1",
        status=final_state.get("status", "needs_review"),
        model_mode=model_mode,
        model_adapter=adapter_name,
        review_required=bool(final_state.get("review_required", True)),
        state_json=safe_state,
        trace_json=final_state.get("trace", []),
        duration_ms=elapsed_ms,
    )
    db.add(run)
    await db.flush()

    for claim in draft.get("claims", []):
        db.add(
            Citation(
                run_id=run.id,
                source_id=str(claim.get("source_id") or "unverified"),
                source_type=str(claim.get("source_type") or "patient_record"),
                locator=str(claim.get("locator") or "unknown"),
                claim_text=str(claim.get("claim") or ""),
                supported=bool(claim.get("supported", False)),
            )
        )

    await record_audit_event(
        db,
        actor_user_id=user.id,
        action="workflow_summary_run",
        target_type="agent_run",
        target_id=run.id,
        outcome="success",
        metadata={
            "patient_id": patient_id,
            "status": run.status,
            "review_required": run.review_required,
            "duration_ms": elapsed_ms,
        },
    )
    await db.commit()
    await db.refresh(run)
    return _run_to_response(run)


@router.get("/runs/{run_id}", response_model=RunStatusResponse)
async def get_run_status(
    run_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> RunStatusResponse:
    """Return authorized workflow status, synthesis output, and safe trace."""
    result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
    run = result.scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    await require_patient_access(db, user, run.patient_id)
    return _run_to_response(run)


def _build_demo_pdf_bytes() -> bytes:
    """Generate a synthetic outpatient laboratory & vitals PDF for demo exploration."""
    doc = pymupdf.open()
    page1 = doc.new_page()
    page1.insert_text(
        (72, 72),
        (
            "MediSense AI — SYNTHETIC DEMO REPORT (Not Real Patient Data)\n"
            "Date: 2026-10-14\n\n"
            "Laboratory Results\n"
            "Hemoglobin A1c: 6.4 % (Ref: 4.0-5.6) [2026-10-14]\n"
            "Fasting Glucose: 118 mg/dL (Ref: 70-99) [2026-10-14]\n"
            "LDL Cholesterol: 132 mg/dL (Ref: 0-99) [2026-10-14]\n"
            "Serum Potassium: 4.3 mEq/L (Ref: 3.5-5.1) [2026-10-14]\n"
        ),
        fontsize=11,
    )
    page2 = doc.new_page()
    page2.insert_text(
        (72, 72),
        (
            "Demographics (Synthetic)\n"
            "Age: 54 years\n"
            "Sex: Female\n\n"
            "Vital Signs\n"
            "Systolic BP: 134 mmHg (Ref: 90-120) [2026-10-14]\n"
            "Diastolic BP: 84 mmHg (Ref: 60-80) [2026-10-14]\n"
            "Heart Rate: 74 bpm (Ref: 60-100) [2026-10-14]\n"
        ),
        fontsize=11,
    )
    data = doc.tobytes()
    doc.close()
    return data


@router.get("/demo", response_model=DemoScenarioResponse)
async def get_demo_scenario(
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> DemoScenarioResponse:
    """Return a ready-to-explore synthetic demo scenario (no paid AI credentials needed)."""
    user_res = await db.execute(select(User).where(User.username == "demo_reviewer"))
    user = user_res.scalar_one_or_none()
    if user is None:
        user = User(
            username="demo_reviewer",
            hashed_password=hash_password("demo-synthetic-only"),
            role="demo_reviewer",
        )
        db.add(user)
        await db.flush()

    pat_res = await db.execute(
        select(Patient).where(Patient.owner_user_id == user.id, Patient.is_demo.is_(True)).limit(1)
    )
    patient = pat_res.scalar_one_or_none()
    if patient is None:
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
        await db.flush()

    doc_res = await db.execute(select(Document).where(Document.patient_id == patient.id))
    docs = list(doc_res.scalars().all())
    if not docs:
        pdf_bytes = _build_demo_pdf_bytes()
        extraction = extract_pdf_document(
            payload=pdf_bytes,
            filename="synthetic_case_a_labs.pdf",
            content_type="application/pdf",
            settings=settings,
        )
        doc = Document(
            user_id=user.id,
            patient_id=patient.id,
            modality="pdf",
            original_filename="synthetic_case_a_labs.pdf",
            storage_key=extraction.storage_key,
            mime_type="application/pdf",
            content_hash=extraction.content_hash,
            size_bytes=extraction.size_bytes,
            page_count=extraction.page_count,
            processing_status="completed",
            metadata_json={"quality_flags": extraction.quality_flags, "demo_seeded": True},
        )
        db.add(doc)
        await db.flush()

        db.add(
            ProcessingJob(
                user_id=user.id,
                patient_id=patient.id,
                document_id=doc.id,
                stage="extracted",
                status="completed",
                attempts=1,
                metrics_json={"findings_count": len(extraction.findings)},
            )
        )
        for finding in extraction.findings:
            observed_at, _ = parse_observed_date(finding.observed_date_raw)
            db.add(
                ExtractedEvidence(
                    user_id=user.id,
                    patient_id=patient.id,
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
        await index_patient_chunks(
            db,
            user_id=user.id,
            patient_id=patient.id,
            document_id=doc.id,
            pages=extraction.pages,
            settings=settings,
        )
        await db.commit()
        docs = [doc]

    return DemoScenarioResponse(
        patient_id=patient.id,
        synthetic_label=patient.synthetic_label,
        sample_documents=[
            {
                "document_id": d.id,
                "filename": d.original_filename,
                "modality": d.modality,
                "page_count": d.page_count,
                "status": d.processing_status,
            }
            for d in docs
        ],
        sample_queries=[
            "Summarize Hemoglobin A1c, fasting glucose, and blood pressure trends with citations.",
            "Which extracted laboratory measurements fall outside the laboratory reference range?",
        ],
    )
