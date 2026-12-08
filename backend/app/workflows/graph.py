"""LangGraph conditional workflow with bounded parallel modality branches and review gate."""

from __future__ import annotations

import asyncio
import time
from typing import Any
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.adapters.llm import SynthesisAdapter, validate_synthesis_claims
from backend.app.config import Settings
from backend.app.models import Document, ExtractedEvidence
from backend.app.schemas import RetrievedPassage, SynthesisOutput
from backend.app.services.rag import retrieve_authorized_passages
from backend.app.workflows.state import WorkflowState


def _trace_step(
    state: WorkflowState, node: str, status: str, started: float, detail: str
) -> list[dict[str, Any]]:
    elapsed = round((time.perf_counter() - started) * 1000, 2)
    trace = list(state.get("trace", []))
    trace.append(
        {
            "node": node,
            "status": status,
            "duration_ms": elapsed,
            "detail": detail,
        }
    )
    return trace


def build_medisense_graph(
    db: AsyncSession,
    settings: Settings,
    synthesis_adapter: SynthesisAdapter | None = None,
):
    """Build and compile the conditional LangGraph workflow for a request session."""
    adapter = synthesis_adapter or SynthesisAdapter(settings)

    async def validate_and_route(state: WorkflowState) -> WorkflowState:
        t0 = time.perf_counter()
        stmt = select(Document).where(Document.patient_id == state["patient_id"])
        doc_ids = state.get("input_document_ids") or []
        if doc_ids:
            stmt = stmt.where(Document.id.in_(doc_ids))
        docs = (await db.execute(stmt)).scalars().all()
        modalities = sorted({d.modality for d in docs})
        resolved_doc_ids = [d.id for d in docs]
        return {
            "input_document_ids": resolved_doc_ids,
            "supplied_modalities": modalities,
            "status": "routed",
            "trace": _trace_step(
                state,
                "validate_and_route",
                "ok",
                t0,
                f"routed modalities={modalities or ['none']}",
            ),
        }

    async def run_modality_branches(state: WorkflowState) -> WorkflowState:
        """Run checks concurrently ONLY for modalities actually supplied."""
        t0 = time.perf_counter()
        modalities = state.get("supplied_modalities", [])
        if not modalities:
            return {
                "modality_results": {},
                "trace": _trace_step(
                    state,
                    "run_modality_branches",
                    "skipped",
                    t0,
                    "no documents supplied; skipped modality branches",
                ),
            }

        semaphore = asyncio.Semaphore(settings.workflow_concurrency)

        async def inspect_modality(mod: str) -> tuple[str, dict[str, Any]]:
            async with semaphore:
                res = await db.execute(
                    select(Document.id, Document.processing_status).where(
                        Document.patient_id == state["patient_id"],
                        Document.modality == mod,
                    )
                )
                rows = res.all()
                return mod, {
                    "document_count": len(rows),
                    "statuses": [r[1] for r in rows],
                }

        results = await asyncio.gather(
            *(inspect_modality(m) for m in modalities),
            return_exceptions=True,
        )
        modality_results: dict[str, Any] = {}
        for mod, outcome in zip(modalities, results, strict=True):
            if isinstance(outcome, Exception):
                modality_results[mod] = {"error": type(outcome).__name__}
            else:
                modality_results[outcome[0]] = outcome[1]

        return {
            "modality_results": modality_results,
            "trace": _trace_step(
                state,
                "run_modality_branches",
                "ok",
                t0,
                f"executed branches={list(modality_results.keys())}",
            ),
        }

    async def normalize_evidence(state: WorkflowState) -> WorkflowState:
        """Load compact evidence metadata ordered into a patient timeline."""
        t0 = time.perf_counter()
        stmt = (
            select(ExtractedEvidence)
            .where(ExtractedEvidence.patient_id == state["patient_id"])
            .order_by(
                ExtractedEvidence.observed_at.asc().nulls_last(),
                ExtractedEvidence.extracted_at.asc(),
            )
        )
        doc_ids = state.get("input_document_ids") or []
        if doc_ids:
            stmt = stmt.where(ExtractedEvidence.document_id.in_(doc_ids))
        rows = (await db.execute(stmt)).scalars().all()
        summaries = [
            {
                "id": r.id,
                "document_id": r.document_id,
                "modality": r.modality,
                "kind": r.kind,
                "value": r.value_json,
                "source_locator": r.source_locator,
                "quality_flags": r.quality_flags,
                "review_status": r.review_status,
            }
            for r in rows
        ]
        return {
            "evidence_ids": [r.id for r in rows],
            "evidence_summaries": summaries,
            "trace": _trace_step(
                state,
                "normalize_evidence",
                "ok",
                t0,
                f"normalized {len(rows)} evidence items",
            ),
        }

    async def retrieve_evidence_node(state: WorkflowState) -> WorkflowState:
        t0 = time.perf_counter()
        passages = await retrieve_authorized_passages(
            db,
            patient_id=state["patient_id"],
            query=state["query"],
            settings=settings,
            include_reference=state.get("include_reference", True),
            mode="hybrid",
        )
        return {
            "retrieved_passages": [p.model_dump() for p in passages],
            "trace": _trace_step(
                state,
                "retrieve_authorized_evidence",
                "ok",
                t0,
                f"retrieved {len(passages)} passages",
            ),
        }

    async def synthesize_node(state: WorkflowState) -> WorkflowState:
        t0 = time.perf_counter()
        passages = [RetrievedPassage(**p) for p in state.get("retrieved_passages", [])]
        synthesis = await adapter.synthesize(
            query=state["query"],
            evidence_items=state.get("evidence_summaries", []),
            passages=passages,
        )
        return {
            "draft_summary": synthesis.model_dump(),
            "trace": _trace_step(
                state,
                "synthesize",
                "ok",
                t0,
                f"mode={synthesis.model_mode} claims={len(synthesis.claims)}",
            ),
        }

    async def validate_citations_node(state: WorkflowState) -> WorkflowState:
        t0 = time.perf_counter()
        draft_dict = state.get("draft_summary")
        if not draft_dict:
            return {
                "validation_errors": ["missing_synthesis_output"],
                "review_required": True,
                "trace": _trace_step(
                    state, "validate_schema_and_citations", "failed", t0, "missing synthesis"
                ),
            }
        synthesis = SynthesisOutput(**draft_dict)
        passages = [RetrievedPassage(**p) for p in state.get("retrieved_passages", [])]
        errors, review_required = validate_synthesis_claims(
            synthesis=synthesis,
            evidence_ids=set(state.get("evidence_ids", [])),
            passages=passages,
        )
        return {
            "draft_summary": synthesis.model_dump(),
            "validation_errors": errors,
            "review_required": review_required,
            "trace": _trace_step(
                state,
                "validate_schema_and_citations",
                "needs_review" if review_required else "ok",
                t0,
                f"errors={len(errors)} review_required={review_required}",
            ),
        }

    def route_after_validation(state: WorkflowState) -> str:
        return "human_review_gate" if state.get("review_required") else "finalize_response"

    async def finalize_response(state: WorkflowState) -> WorkflowState:
        t0 = time.perf_counter()
        return {
            "status": "completed",
            "trace": _trace_step(state, "finalize_response", "ok", t0, "approved automatically"),
        }

    async def human_review_gate(state: WorkflowState) -> WorkflowState:
        t0 = time.perf_counter()
        return {
            "status": "needs_review",
            "review_required": True,
            "trace": _trace_step(
                state,
                "human_review_gate",
                "paused_for_review",
                t0,
                "flagged uncertainties or unreviewed evidence for human verification",
            ),
        }

    graph = StateGraph(WorkflowState)
    graph.add_node("validate_and_route", validate_and_route)
    graph.add_node("run_modality_branches", run_modality_branches)
    graph.add_node("normalize_evidence", normalize_evidence)
    graph.add_node("retrieve_authorized_evidence", retrieve_evidence_node)
    graph.add_node("synthesize", synthesize_node)
    graph.add_node("validate_schema_and_citations", validate_citations_node)
    graph.add_node("finalize_response", finalize_response)
    graph.add_node("human_review_gate", human_review_gate)

    graph.add_edge(START, "validate_and_route")
    graph.add_edge("validate_and_route", "run_modality_branches")
    graph.add_edge("run_modality_branches", "normalize_evidence")
    graph.add_edge("normalize_evidence", "retrieve_authorized_evidence")
    graph.add_edge("retrieve_authorized_evidence", "synthesize")
    graph.add_edge("synthesize", "validate_schema_and_citations")
    graph.add_conditional_edges(
        "validate_schema_and_citations",
        route_after_validation,
        {
            "finalize_response": "finalize_response",
            "human_review_gate": "human_review_gate",
        },
    )
    graph.add_edge("finalize_response", END)
    graph.add_edge("human_review_gate", END)

    return graph.compile()


async def execute_patient_summary_workflow(
    db: AsyncSession,
    *,
    user_id: str,
    patient_id: str,
    query: str,
    document_ids: list[str],
    include_reference: bool,
    settings: Settings,
    synthesis_adapter: SynthesisAdapter | None = None,
) -> WorkflowState:
    """Invoke the compiled LangGraph workflow and return the final state."""
    compiled = build_medisense_graph(db, settings, synthesis_adapter=synthesis_adapter)
    initial_state: WorkflowState = {
        "request_id": str(uuid4()),
        "user_id": user_id,
        "patient_id": patient_id,
        "query": query,
        "include_reference": include_reference,
        "input_document_ids": document_ids,
        "trace": [],
    }
    return await compiled.ainvoke(initial_state)
