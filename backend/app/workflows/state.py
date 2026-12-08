"""Compact WorkflowState definition storing IDs and structured summaries only."""

from typing import Any, TypedDict


class WorkflowState(TypedDict, total=False):
    """Shared state passed between LangGraph workflow nodes."""

    request_id: str
    user_id: str
    patient_id: str
    query: str
    include_reference: bool
    input_document_ids: list[str]
    supplied_modalities: list[str]
    modality_results: dict[str, Any]
    evidence_ids: list[str]
    evidence_summaries: list[dict[str, Any]]
    retrieved_passages: list[dict[str, Any]]
    draft_summary: dict[str, Any] | None
    validation_errors: list[str]
    review_required: bool
    status: str
    trace: list[dict[str, Any]]
