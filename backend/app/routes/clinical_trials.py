"""Clinical Trial Discovery & Eligibility Matching API routes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings, get_settings
from backend.app.db import get_db, get_session_factory
from backend.app.models import (
    ClinicalTrial,
    ProcessingJob,
    TrialMatch,
    TrialMatchResult,
    User,
)
from backend.app.schemas import (
    CriterionEvaluationSchema,
    NormalizedTrialSchema,
    TrialMatchRequest,
    TrialMatchResponse,
    TrialMatchResultSchema,
    WorkflowTraceEvent,
)
from backend.app.security import (
    get_current_user,
    record_audit_event,
    require_active_consent,
    require_patient_access,
)
from backend.app.services.clinical_trials_client import (
    ClinicalTrialsClient,
    upsert_normalized_trials,
)
from backend.app.workflows.trial_graph import TrialWorkflowState, build_trial_matching_graph

router = APIRouter(prefix="/api/v1/clinical-trials", tags=["clinical-trials"])


async def _execute_trial_match_background(
    match_id: str,
    job_id: str,
    user_id: str,
    patient_id: str,
    request_params: dict,
    settings: Settings,
) -> None:
    """Run the clinical trial LangGraph workflow asynchronously and persist results."""
    factory = get_session_factory(settings)
    async with factory() as db:
        match = (await db.execute(select(TrialMatch).where(TrialMatch.id == match_id))).scalar_one()
        job = (
            await db.execute(select(ProcessingJob).where(ProcessingJob.id == job_id))
        ).scalar_one()
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one()

        match.status = "processing"
        job.status = "processing"
        job.stage = "trial_matching"
        job.attempts += 1
        await db.commit()

        try:
            compiled = build_trial_matching_graph(db, user, settings)
            initial: TrialWorkflowState = {
                "match_id": match_id,
                "user_id": user_id,
                "patient_id": patient_id,
                "request_params": request_params,
                "trace": [],
            }
            final_state = await compiled.ainvoke(initial)

            results = [TrialMatchResultSchema(**r) for r in final_state.get("final_results", [])]
            trials_res = await db.execute(
                select(ClinicalTrial).where(
                    ClinicalTrial.nct_id.in_([r.nct_id for r in results])
                )
            )
            trial_id_by_nct = {t.nct_id: t.id for t in trials_res.scalars().all()}

            for item in results:
                t_id = trial_id_by_nct.get(item.nct_id)
                if t_id is None:
                    continue
                db.add(
                    TrialMatchResult(
                        match_id=match.id,
                        trial_id=t_id,
                        rank_position=item.rank_position,
                        relevance_score=item.relevance_score,
                        eligibility_status=item.eligibility_status,
                        matched_criteria=[c.model_dump() for c in item.matched_criteria],
                        failed_criteria=[c.model_dump() for c in item.failed_criteria],
                        unknown_criteria=[c.model_dump() for c in item.unknown_criteria],
                        review_criteria=[c.model_dump() for c in item.review_criteria],
                        explanation=item.explanation,
                    )
                )

            pot_cnt = sum(1 for r in results if r.eligibility_status == "Potentially eligible")
            rev_cnt = sum(1 for r in results if r.eligibility_status == "Needs review")
            not_cnt = sum(1 for r in results if r.eligibility_status == "Not eligible")

            match.status = str(final_state.get("status") or "completed")
            match.profile_version = str(final_state.get("profile_version") or "v1")
            match.result_count = len(results)
            match.completed_at = datetime.now(UTC)
            match.summary_json = {
                "retrieved_studies_count": len(final_state.get("candidate_nct_ids", [])),
                "potentially_eligible_count": pot_cnt,
                "needs_review_count": rev_cnt,
                "not_eligible_count": not_cnt,
                "registry_source_mode": final_state.get("registry_source_mode"),
            }
            match.trace_json = final_state.get("trace", [])

            job.status = "completed"
            job.stage = "completed"
            job.metrics_json = match.summary_json

            await record_audit_event(
                db,
                actor_user_id=user_id,
                action="clinical_trial_match_completed",
                target_type="trial_match",
                target_id=match.id,
                outcome="success",
                metadata={"patient_id": patient_id, "result_count": len(results)},
            )
            await db.commit()
        except Exception as exc:
            await db.rollback()
            match = (
                await db.execute(select(TrialMatch).where(TrialMatch.id == match_id))
            ).scalar_one()
            job = (
                await db.execute(select(ProcessingJob).where(ProcessingJob.id == job_id))
            ).scalar_one()
            match.status = "failed"
            match.completed_at = datetime.now(UTC)
            job.status = "failed"
            job.stage = "failed"
            job.error_code = type(exc).__name__
            job.error_detail = str(exc)[:240]
            await db.commit()


@router.post(
    "/match/{patient_id}",
    response_model=TrialMatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_clinical_trial_match(
    patient_id: str,
    payload: TrialMatchRequest,
    background_tasks: BackgroundTasks,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TrialMatchResponse:
    """Queue an asynchronous clinical trial discovery and eligibility matching workflow."""
    await require_patient_access(db, user, patient_id)
    await require_active_consent(db, user, patient_id)

    job = ProcessingJob(
        user_id=user.id,
        patient_id=patient_id,
        document_id=None,
        stage="queued",
        status="queued",
        attempts=0,
    )
    db.add(job)
    await db.flush()

    match = TrialMatch(
        user_id=user.id,
        patient_id=patient_id,
        job_id=job.id,
        status="queued",
        profile_version="pending",
        matching_version="v1.0.0",
        result_count=0,
    )
    db.add(match)
    await db.flush()

    await record_audit_event(
        db,
        actor_user_id=user.id,
        action="clinical_trial_match_queued",
        target_type="trial_match",
        target_id=match.id,
        outcome="success",
        metadata={"patient_id": patient_id},
    )
    await db.commit()
    await db.refresh(match)

    background_tasks.add_task(
        _execute_trial_match_background,
        match.id,
        job.id,
        user.id,
        patient_id,
        payload.model_dump(),
        settings,
    )

    return TrialMatchResponse(
        match_id=match.id,
        patient_id=patient_id,
        job_id=job.id,
        status=match.status,
        profile_version=match.profile_version,
        matching_version=match.matching_version,
        requested_at=match.requested_at,
    )


@router.get("/matches/{match_id}", response_model=TrialMatchResponse)
async def get_clinical_trial_match(
    match_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TrialMatchResponse:
    """Return clinical trial matching status, ranked trials, and criterion explanations."""
    match = (
        await db.execute(select(TrialMatch).where(TrialMatch.id == match_id))
    ).scalar_one_or_none()
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match session not found")

    await require_patient_access(db, user, match.patient_id)

    rows = (
        await db.execute(
            select(TrialMatchResult, ClinicalTrial)
            .join(ClinicalTrial, ClinicalTrial.id == TrialMatchResult.trial_id)
            .where(TrialMatchResult.match_id == match.id)
            .order_by(TrialMatchResult.rank_position.asc())
        )
    ).all()

    results = [
        TrialMatchResultSchema(
            nct_id=trial.nct_id,
            title=trial.title,
            recruitment_status=trial.recruitment_status,
            phase=trial.phase,
            study_type=trial.study_type,
            conditions=trial.conditions,
            interventions=trial.interventions,
            locations=trial.locations,
            registry_updated_at=trial.registry_updated_at,
            source_url=trial.source_url,
            rank_position=res.rank_position,
            relevance_score=res.relevance_score,
            eligibility_status=res.eligibility_status,  # type: ignore[arg-type]
            matched_criteria=[CriterionEvaluationSchema(**c) for c in res.matched_criteria],
            failed_criteria=[CriterionEvaluationSchema(**c) for c in res.failed_criteria],
            unknown_criteria=[CriterionEvaluationSchema(**c) for c in res.unknown_criteria],
            review_criteria=[CriterionEvaluationSchema(**c) for c in res.review_criteria],
            explanation=res.explanation,
        )
        for res, trial in rows
    ]

    summary = match.summary_json or {}
    return TrialMatchResponse(
        match_id=match.id,
        patient_id=match.patient_id,
        job_id=match.job_id,
        status=match.status,
        profile_version=match.profile_version,
        matching_version=match.matching_version,
        retrieved_studies_count=summary.get("retrieved_studies_count", 0),
        potentially_eligible_count=summary.get("potentially_eligible_count", 0),
        needs_review_count=summary.get("needs_review_count", 0),
        not_eligible_count=summary.get("not_eligible_count", 0),
        results=results,
        trace=[WorkflowTraceEvent(**t) for t in (match.trace_json or [])],
        requested_at=match.requested_at,
        completed_at=match.completed_at,
    )


@router.get("/{nct_id}", response_model=NormalizedTrialSchema)
async def get_clinical_trial_detail(
    nct_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> NormalizedTrialSchema:
    """Return latest normalized trial metadata from local cache or ClinicalTrials.gov v2."""
    _ = user
    clean_nct = nct_id.strip().upper()
    row = (
        await db.execute(select(ClinicalTrial).where(ClinicalTrial.nct_id == clean_nct))
    ).scalar_one_or_none()

    if row is None:
        client = ClinicalTrialsClient(settings)
        norm = await client.get_study_by_nct(clean_nct)
        if norm is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Clinical trial {clean_nct} not found",
            )
        persisted, _ = await upsert_normalized_trials(db, [norm])
        await db.commit()
        row = persisted[0]

    return NormalizedTrialSchema(
        nct_id=row.nct_id,
        brief_title=row.title,
        official_title=row.official_title,
        brief_summary=row.brief_summary,
        conditions=row.conditions,
        interventions=row.interventions,
        phase=row.phase,
        study_type=row.study_type,
        recruitment_status=row.recruitment_status,
        minimum_age=row.minimum_age,
        maximum_age=row.maximum_age,
        sex=row.sex,
        healthy_volunteers=row.healthy_volunteers,
        inclusion_criteria=row.inclusion_criteria_text,
        exclusion_criteria=row.exclusion_criteria_text,
        eligibility_text=row.eligibility_text,
        locations=row.locations,
        sponsor=row.sponsor,
        registry_updated_at=row.registry_updated_at,
        source_url=row.source_url,
    )
