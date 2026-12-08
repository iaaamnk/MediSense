"""Shared Pydantic schemas and core contracts defined once across the backend."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

CLINICAL_DISCLAIMER = (
    "MediSense AI is an educational and research-oriented clinical-information support "
    "prototype using synthetic/de-identified data. It does not diagnose, prescribe, "
    "triage emergencies, or replace a qualified healthcare professional."
)

ModalityType = Literal["pdf", "image", "audio"]
ReviewStatusType = Literal["unreviewed", "approved", "corrected", "rejected"]
SourceType = Literal["patient_record", "medical_reference", "clinical_trial"]


class HealthResponse(BaseModel):
    """Liveness and readiness response without exposing secrets."""

    status: Literal["ok", "degraded"]
    app_name: str
    environment: str
    model_mode: str
    database: Literal["ok", "error"]
    disclaimer: str = Field(default=CLINICAL_DISCLAIMER)
    timestamp: datetime


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    user_id: str
    username: str
    role: str


class PatientCreateRequest(BaseModel):
    synthetic_label: str = Field(min_length=2, max_length=128)
    is_demo: bool = False


class PatientResponse(BaseModel):
    id: str
    owner_user_id: str
    synthetic_label: str
    is_demo: bool
    created_at: datetime


class ParsedLabFinding(BaseModel):
    """Structured clinical/lab finding parsed deterministically from document text."""

    test_name: str
    raw_value: str
    numeric_value: float | None = None
    unit: str | None = None
    observed_date_raw: str | None = None
    reference_range: str | None = None
    extraction_method: Literal["pymupdf_text", "ocr", "text_section"]
    source_page: int = Field(ge=1)
    section: str = "general"


class EvidenceItemSchema(BaseModel):
    """Shared evidence contract across PDF, image, and audio pipelines."""

    id: str
    user_id: str
    patient_id: str
    document_id: str
    modality: ModalityType
    kind: str
    value: dict[str, Any]
    source_locator: dict[str, Any]
    observed_at: datetime | None = None
    extracted_at: datetime
    extractor_name: str
    extractor_version: str
    quality_flags: list[str] = Field(default_factory=list)
    review_status: ReviewStatusType = "unreviewed"
    version: int = 1


class DocumentUploadResponse(BaseModel):
    document_id: str
    job_id: str
    patient_id: str
    modality: ModalityType
    status: str
    stage: str
    evidence_count: int = 0
    evidence: list[EvidenceItemSchema] = Field(default_factory=list)
    quality_flags: list[str] = Field(default_factory=list)
    disclaimer: str = Field(default=CLINICAL_DISCLAIMER)


class JobStatusResponse(BaseModel):
    job_id: str
    document_id: str | None
    patient_id: str
    stage: str
    status: str
    attempts: int
    error_code: str | None = None
    error_detail: str | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class EvidenceReviewRequest(BaseModel):
    decision: Literal["approved", "corrected", "rejected"]
    corrected_value: dict[str, Any] | None = None
    reason: str | None = Field(default=None, max_length=500)


class EvidenceReviewResponse(BaseModel):
    evidence: EvidenceItemSchema
    feedback_id: str


class RetrievalQueryRequest(BaseModel):
    query: str = Field(min_length=2, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)
    include_reference: bool = True
    mode: Literal["hybrid", "dense", "bm25"] = "hybrid"


class RetrievedPassage(BaseModel):
    chunk_id: str
    document_id: str
    patient_id: str | None
    source_type: SourceType
    section: str
    locator: str
    content: str
    score: float
    retrieval_channels: list[str] = Field(default_factory=list)
    prompt_injection_flagged: bool = False


class RetrievalQueryResponse(BaseModel):
    query: str
    mode: str
    patient_id: str
    passages: list[RetrievedPassage]
    disclaimer: str = Field(default=CLINICAL_DISCLAIMER)


class SummaryRequest(BaseModel):
    query: str = Field(
        default=(
            "Summarize key laboratory findings, timeline observations, "
            "and items needing review."
        ),
        min_length=3,
        max_length=1000,
    )
    document_ids: list[str] = Field(default_factory=list)
    include_reference: bool = True


class CitationClaim(BaseModel):
    claim: str
    source_id: str | None = None
    source_type: SourceType | None = None
    locator: str | None = None
    supported: bool


class SynthesisOutput(BaseModel):
    summary_text: str
    claims: list[CitationClaim]
    uncertainties: list[str] = Field(default_factory=list)
    unsupported_claims: list[str] = Field(default_factory=list)
    model_mode: str
    adapter_name: str


class WorkflowTraceEvent(BaseModel):
    node: str
    status: str
    duration_ms: float
    detail: str


class RunStatusResponse(BaseModel):
    run_id: str
    patient_id: str
    status: str
    model_mode: str
    model_adapter: str
    review_required: bool
    validation_errors: list[str] = Field(default_factory=list)
    synthesis: SynthesisOutput | None = None
    trace: list[WorkflowTraceEvent] = Field(default_factory=list)
    duration_ms: float
    disclaimer: str = Field(default=CLINICAL_DISCLAIMER)
    created_at: datetime


class DemoScenarioResponse(BaseModel):
    patient_id: str
    synthetic_label: str
    sample_documents: list[dict[str, Any]]
    sample_queries: list[str]
    disclaimer: str = Field(default=CLINICAL_DISCLAIMER)


# --- Clinical Trial Discovery & Eligibility Matching Schemas ---

CriterionStateType = Literal["PASS", "FAIL", "UNKNOWN", "REVIEW"]
OverallEligibilityType = Literal["Potentially eligible", "Needs review", "Not eligible"]


class ConsentRequest(BaseModel):
    purpose: str = Field(default="clinical_trial_matching", min_length=2, max_length=128)
    scope: str = Field(default="synthetic_trial_discovery", min_length=2, max_length=64)


class ConsentResponse(BaseModel):
    id: str
    patient_id: str
    purpose: str
    scope: str
    granted_at: datetime
    revoked_at: datetime | None = None
    version: int


class PatientAttributeSchema(BaseModel):
    name: str
    extracted_value: Any
    normalized_value: Any
    unit: str | None = None
    source_evidence_id: str
    source_document_id: str
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    observed_at: datetime | None = None
    verification_status: str = "unreviewed"


class PatientProfileSchema(BaseModel):
    patient_id: str
    profile_version: str
    age_years: PatientAttributeSchema | None = None
    sex: PatientAttributeSchema | None = None
    documented_conditions: list[PatientAttributeSchema] = Field(default_factory=list)
    laboratory_findings: list[PatientAttributeSchema] = Field(default_factory=list)
    medications: list[PatientAttributeSchema] = Field(default_factory=list)
    treatments: list[PatientAttributeSchema] = Field(default_factory=list)
    comorbidities: list[PatientAttributeSchema] = Field(default_factory=list)
    procedures: list[PatientAttributeSchema] = Field(default_factory=list)
    evidence_source_ids: list[str] = Field(default_factory=list)
    evidence_timestamps: list[datetime] = Field(default_factory=list)
    missing_indicators: list[str] = Field(default_factory=list)


class NormalizedTrialSchema(BaseModel):
    nct_id: str
    brief_title: str
    official_title: str | None = None
    brief_summary: str = ""
    conditions: list[str] = Field(default_factory=list)
    interventions: list[str] = Field(default_factory=list)
    phase: str | None = None
    study_type: str | None = None
    recruitment_status: str = "UNKNOWN"
    minimum_age: str | None = None
    maximum_age: str | None = None
    sex: str | None = None
    healthy_volunteers: bool | None = None
    inclusion_criteria: str = ""
    exclusion_criteria: str = ""
    eligibility_text: str = ""
    locations: list[dict[str, Any]] = Field(default_factory=list)
    sponsor: str | None = None
    registry_updated_at: str | None = None
    source_url: str


class ParsedEligibilityRuleSchema(BaseModel):
    criterion_id: str
    criterion_type: Literal["inclusion", "exclusion"]
    field: str
    operator: Literal[
        ">=",
        "<=",
        "==",
        "!=",
        "in",
        "contains",
        "not_contains",
        "between",
        "within_days",
        "manual_review",
    ]
    value: Any
    unit: str | None = None
    original_text: str
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)


class CriterionEvaluationSchema(BaseModel):
    criterion_id: str
    criterion_type: Literal["inclusion", "exclusion"]
    original_text: str
    normalized_rule: dict[str, Any]
    patient_attribute_used: str | None = None
    evidence_source_id: str | None = None
    evidence_document_id: str | None = None
    state: CriterionStateType
    explanation: str
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    unknown_or_review_reason: str | None = None


class TrialMatchRequest(BaseModel):
    max_results: int = Field(default=20, ge=1, le=20)
    location_preference: str | None = Field(default=None, max_length=128)
    recruitment_statuses: list[str] = Field(default_factory=lambda: ["RECRUITING"])
    prioritize_conditions: list[str] = Field(default_factory=list)
    include_non_recruiting: bool = False


class TrialMatchResultSchema(BaseModel):
    nct_id: str
    title: str
    recruitment_status: str
    phase: str | None = None
    study_type: str | None = None
    conditions: list[str] = Field(default_factory=list)
    interventions: list[str] = Field(default_factory=list)
    locations: list[dict[str, Any]] = Field(default_factory=list)
    registry_updated_at: str | None = None
    source_url: str
    rank_position: int
    relevance_score: float
    relevance_note: str = (
        "Relevance indicates textual/clinical context alignment only, "
        "not probability of enrollment or treatment benefit."
    )
    eligibility_status: OverallEligibilityType
    matched_criteria: list[CriterionEvaluationSchema] = Field(default_factory=list)
    failed_criteria: list[CriterionEvaluationSchema] = Field(default_factory=list)
    unknown_criteria: list[CriterionEvaluationSchema] = Field(default_factory=list)
    review_criteria: list[CriterionEvaluationSchema] = Field(default_factory=list)
    explanation: str


class TrialMatchResponse(BaseModel):
    match_id: str
    patient_id: str
    job_id: str | None = None
    status: str
    profile_version: str
    matching_version: str
    retrieved_studies_count: int = 0
    potentially_eligible_count: int = 0
    needs_review_count: int = 0
    not_eligible_count: int = 0
    results: list[TrialMatchResultSchema] = Field(default_factory=list)
    trace: list[WorkflowTraceEvent] = Field(default_factory=list)
    requested_at: datetime
    completed_at: datetime | None = None
    disclaimer: str = Field(default=CLINICAL_DISCLAIMER)
