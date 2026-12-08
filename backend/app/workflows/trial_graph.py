"""LangGraph workflow for Clinical Trial Discovery & Deterministic Eligibility Matching."""

from __future__ import annotations

import time
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings
from backend.app.models import ClinicalTrial, User
from backend.app.schemas import PatientProfileSchema, TrialMatchRequest, TrialMatchResultSchema
from backend.app.security import require_active_consent, require_patient_access
from backend.app.services.clinical_trials_client import (
    ClinicalTrialsClient,
    upsert_normalized_trials,
)
from backend.app.services.eligibility_engine import (
    evaluate_trial_against_profile,
    get_or_parse_trial_rules,
    rerank_trial_candidates,
)
from backend.app.services.patient_profile import build_normalized_patient_profile
from backend.app.services.trial_retrieval import (
    TrialCandidateScore,
    index_trial_chunks,
    retrieve_candidate_trials,
)


class TrialWorkflowState(TypedDict, total=False):
    """Compact state storing identifiers and summaries across trial-matching nodes."""

    match_id: str
    user_id: str
    patient_id: str
    request_params: dict[str, Any]
    profile_dict: dict[str, Any]
    profile_version: str
    search_terms: list[str]
    raw_trials: list[dict[str, Any]]
    registry_source_mode: str
    candidate_nct_ids: list[str]
    retrieved_candidates: list[dict[str, Any]]
    parsed_rules_count: int
    evaluated_payloads: list[dict[str, Any]]
    final_results: list[dict[str, Any]]
    validation_errors: list[str]
    review_required: bool
    status: str
    trace: list[dict[str, Any]]


def _trace(
    state: TrialWorkflowState, node: str, status: str, t0: float, detail: str
) -> list[dict[str, Any]]:
    trace = list(state.get("trace", []))
    trace.append(
        {
            "node": node,
            "status": status,
            "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
            "detail": detail,
        }
    )
    return trace


def build_trial_matching_graph(
    db: AsyncSession,
    user: User,
    settings: Settings,
    trials_client: ClinicalTrialsClient | None = None,
):
    """Build and compile the 11-node LangGraph workflow for clinical trial matching."""
    client = trials_client or ClinicalTrialsClient(settings)

    async def validate_patient_access_node(state: TrialWorkflowState) -> TrialWorkflowState:
        t0 = time.perf_counter()
        await require_patient_access(db, user, state["patient_id"])
        await require_active_consent(db, user, state["patient_id"])
        return {
            "status": "authorized",
            "trace": _trace(state, "validate_patient_access", "ok", t0, "ownership+consent ok"),
        }

    async def build_patient_profile_node(state: TrialWorkflowState) -> TrialWorkflowState:
        t0 = time.perf_counter()
        profile = await build_normalized_patient_profile(db, patient_id=state["patient_id"])
        params = TrialMatchRequest(**state.get("request_params", {}))
        terms = list(params.prioritize_conditions)
        terms.extend(c.name for c in profile.documented_conditions)
        terms.extend(lab.name for lab in profile.laboratory_findings)
        if not terms:
            terms = ["metabolic", "hypertension"]
        return {
            "profile_dict": profile.model_dump(),
            "profile_version": profile.profile_version,
            "search_terms": list(dict.fromkeys(terms))[:12],
            "trace": _trace(
                state,
                "build_patient_profile",
                "ok",
                t0,
                (
                    f"labs={len(profile.laboratory_findings)} "
                    f"conds={len(profile.documented_conditions)}"
                ),
            ),
        }

    async def retrieve_registry_candidates_node(state: TrialWorkflowState) -> TrialWorkflowState:
        t0 = time.perf_counter()
        params = TrialMatchRequest(**state.get("request_params", {}))
        statuses = None if params.include_non_recruiting else params.recruitment_statuses
        trials, source_mode = await client.search_studies(
            query_terms=state.get("search_terms", []),
            recruitment_statuses=statuses,
            max_studies=settings.trial_candidate_pool_size,
        )
        if not params.include_non_recruiting and params.recruitment_statuses:
            allowed = {s.upper() for s in params.recruitment_statuses}
            trials = [t for t in trials if t.recruitment_status.upper() in allowed]
        return {
            "raw_trials": [t.model_dump() for t in trials],
            "registry_source_mode": source_mode,
            "trace": _trace(
                state,
                "retrieve_registry_candidates",
                "ok",
                t0,
                f"fetched={len(trials)} mode={source_mode}",
            ),
        }

    async def normalize_trial_records_node(state: TrialWorkflowState) -> TrialWorkflowState:
        t0 = time.perf_counter()
        from backend.app.schemas import NormalizedTrialSchema

        norms = [NormalizedTrialSchema(**t) for t in state.get("raw_trials", [])]
        all_rows, changed_rows = await upsert_normalized_trials(db, norms)
        chunks_indexed = await index_trial_chunks(db, changed_rows, settings)
        return {
            "candidate_nct_ids": [r.nct_id for r in all_rows],
            "trace": _trace(
                state,
                "normalize_trial_records",
                "ok",
                t0,
                f"total={len(all_rows)} updated={len(changed_rows)} chunks={chunks_indexed}",
            ),
        }

    async def hybrid_trial_retrieval_node(state: TrialWorkflowState) -> TrialWorkflowState:
        t0 = time.perf_counter()
        profile = PatientProfileSchema(**state["profile_dict"])
        query_parts = [
            *(c.name for c in profile.documented_conditions),
            *(
                f"{lab.name} {lab.extracted_value} {lab.unit or ''}"
                for lab in profile.laboratory_findings
            ),
            *(m.name for m in profile.medications),
            *(state.get("search_terms") or []),
        ]
        query = " ".join(query_parts).strip() or "clinical trial"
        candidates = await retrieve_candidate_trials(
            db,
            query=query,
            candidate_nct_ids=state.get("candidate_nct_ids", []),
            settings=settings,
            mode="hybrid",
            top_k_trials=40,
        )
        serialized = [
            {
                "nct_id": c.trial.nct_id,
                "trial_id": c.trial.id,
                "relevance_score": c.relevance_score,
                "channels": c.channels,
                "matched_sections": c.matched_sections,
            }
            for c in candidates
        ]
        return {
            "retrieved_candidates": serialized,
            "trace": _trace(
                state,
                "hybrid_trial_retrieval",
                "ok",
                t0,
                f"ranked={len(serialized)} candidates",
            ),
        }

    async def parse_eligibility_criteria_node(state: TrialWorkflowState) -> TrialWorkflowState:
        t0 = time.perf_counter()
        from sqlalchemy import select

        ncts = [c["nct_id"] for c in state.get("retrieved_candidates", [])]
        total_rules = 0
        if ncts:
            trials = (
                await db.execute(select(ClinicalTrial).where(ClinicalTrial.nct_id.in_(ncts)))
            ).scalars().all()
            for trial in trials:
                rules = await get_or_parse_trial_rules(db, trial)
                total_rules += len(rules)
        return {
            "parsed_rules_count": total_rules,
            "trace": _trace(
                state,
                "parse_eligibility_criteria",
                "ok",
                t0,
                f"parsed_rules={total_rules}",
            ),
        }

    async def evaluate_eligibility_node(state: TrialWorkflowState) -> TrialWorkflowState:
        t0 = time.perf_counter()
        from sqlalchemy import select

        profile = PatientProfileSchema(**state["profile_dict"])
        cands = state.get("retrieved_candidates", [])
        ncts = [c["nct_id"] for c in cands]
        trials_by_nct: dict[str, ClinicalTrial] = {}
        if ncts:
            rows = (
                await db.execute(select(ClinicalTrial).where(ClinicalTrial.nct_id.in_(ncts)))
            ).scalars().all()
            trials_by_nct = {r.nct_id: r for r in rows}

        payloads: list[dict[str, Any]] = []
        for c in cands:
            trial = trials_by_nct.get(c["nct_id"])
            if trial is None:
                continue
            rules = await get_or_parse_trial_rules(db, trial)
            status, matched, failed, unknown, review, summary = evaluate_trial_against_profile(
                rules, profile
            )
            payloads.append(
                {
                    "nct_id": trial.nct_id,
                    "relevance_score": c["relevance_score"],
                    "channels": c["channels"],
                    "matched_sections": c["matched_sections"],
                    "eligibility_status": status,
                    "matched": [m.model_dump() for m in matched],
                    "failed": [f.model_dump() for f in failed],
                    "unknown": [u.model_dump() for u in unknown],
                    "review": [r.model_dump() for r in review],
                    "summary": summary,
                }
            )
        return {
            "evaluated_payloads": payloads,
            "trace": _trace(
                state,
                "evaluate_eligibility",
                "ok",
                t0,
                f"evaluated={len(payloads)} trials",
            ),
        }

    async def rerank_candidates_node(state: TrialWorkflowState) -> TrialWorkflowState:
        t0 = time.perf_counter()
        from sqlalchemy import select

        from backend.app.schemas import CriterionEvaluationSchema

        params = TrialMatchRequest(**state.get("request_params", {}))
        profile = PatientProfileSchema(**state["profile_dict"])
        payloads = state.get("evaluated_payloads", [])
        ncts = [p["nct_id"] for p in payloads]
        trials_by_nct: dict[str, ClinicalTrial] = {}
        if ncts:
            rows = (
                await db.execute(select(ClinicalTrial).where(ClinicalTrial.nct_id.in_(ncts)))
            ).scalars().all()
            trials_by_nct = {r.nct_id: r for r in rows}

        to_rerank = []
        for p in payloads:
            trial = trials_by_nct.get(p["nct_id"])
            if trial is None:
                continue
            cand_score = TrialCandidateScore(
                trial=trial,
                relevance_score=p["relevance_score"],
                channels=p["channels"],
                matched_sections=p["matched_sections"],
            )
            eval_dict = {
                "matched": [CriterionEvaluationSchema(**x) for x in p["matched"]],
                "failed": [CriterionEvaluationSchema(**x) for x in p["failed"]],
                "unknown": [CriterionEvaluationSchema(**x) for x in p["unknown"]],
                "review": [CriterionEvaluationSchema(**x) for x in p["review"]],
                "summary": p["summary"],
            }
            to_rerank.append((cand_score, p["eligibility_status"], eval_dict))

        ranked = rerank_trial_candidates(
            to_rerank,
            profile=profile,
            location_preference=params.location_preference,
            recruitment_statuses=params.recruitment_statuses,
            max_results=min(params.max_results, settings.trial_max_results),
        )
        return {
            "final_results": [r.model_dump() for r in ranked],
            "trace": _trace(
                state,
                "rerank_candidates",
                "ok",
                t0,
                f"top_k={len(ranked)}",
            ),
        }

    async def validate_evidence_and_results_node(state: TrialWorkflowState) -> TrialWorkflowState:
        t0 = time.perf_counter()
        errors: list[str] = []
        results = [TrialMatchResultSchema(**r) for r in state.get("final_results", [])]
        review_needed = False
        for r in results:
            if not r.source_url.startswith("https://clinicaltrials.gov/study/"):
                errors.append(f"missing_official_url:{r.nct_id}")
            if r.eligibility_status == "Needs review":
                review_needed = True
            for crit in r.matched_criteria + r.failed_criteria:
                if crit.patient_attribute_used and not crit.evidence_source_id:
                    errors.append(f"missing_provenance:{r.nct_id}:{crit.criterion_id}")
        if errors:
            review_needed = True
        return {
            "validation_errors": errors,
            "review_required": review_needed,
            "trace": _trace(
                state,
                "validate_evidence_and_results",
                "needs_review" if review_needed else "ok",
                t0,
                f"errors={len(errors)} review_required={review_needed}",
            ),
        }

    async def human_review_if_required_node(state: TrialWorkflowState) -> TrialWorkflowState:
        t0 = time.perf_counter()
        review_req = bool(state.get("review_required"))
        return {
            "status": "needs_review" if review_req else "completed",
            "trace": _trace(
                state,
                "human_review_if_required",
                "paused_for_review" if review_req else "ok",
                t0,
                "routed_to_review" if review_req else "no_review_blockers",
            ),
        }

    async def finalize_trial_matches_node(state: TrialWorkflowState) -> TrialWorkflowState:
        t0 = time.perf_counter()
        return {
            "trace": _trace(
                state,
                "finalize_trial_matches",
                "ok",
                t0,
                f"final_count={len(state.get('final_results', []))}",
            ),
        }

    graph = StateGraph(TrialWorkflowState)
    graph.add_node("validate_patient_access", validate_patient_access_node)
    graph.add_node("build_patient_profile", build_patient_profile_node)
    graph.add_node("retrieve_registry_candidates", retrieve_registry_candidates_node)
    graph.add_node("normalize_trial_records", normalize_trial_records_node)
    graph.add_node("hybrid_trial_retrieval", hybrid_trial_retrieval_node)
    graph.add_node("parse_eligibility_criteria", parse_eligibility_criteria_node)
    graph.add_node("evaluate_eligibility", evaluate_eligibility_node)
    graph.add_node("rerank_candidates", rerank_candidates_node)
    graph.add_node("validate_evidence_and_results", validate_evidence_and_results_node)
    graph.add_node("human_review_if_required", human_review_if_required_node)
    graph.add_node("finalize_trial_matches", finalize_trial_matches_node)

    graph.add_edge(START, "validate_patient_access")
    graph.add_edge("validate_patient_access", "build_patient_profile")
    graph.add_edge("build_patient_profile", "retrieve_registry_candidates")
    graph.add_edge("retrieve_registry_candidates", "normalize_trial_records")
    graph.add_edge("normalize_trial_records", "hybrid_trial_retrieval")
    graph.add_edge("hybrid_trial_retrieval", "parse_eligibility_criteria")
    graph.add_edge("parse_eligibility_criteria", "evaluate_eligibility")
    graph.add_edge("evaluate_eligibility", "rerank_candidates")
    graph.add_edge("rerank_candidates", "validate_evidence_and_results")
    graph.add_edge("validate_evidence_and_results", "human_review_if_required")
    graph.add_edge("human_review_if_required", "finalize_trial_matches")
    graph.add_edge("finalize_trial_matches", END)

    return graph.compile()
