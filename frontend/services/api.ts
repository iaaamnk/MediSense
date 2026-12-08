const API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ?? "http://localhost:8000";

export type Modality = "pdf" | "image" | "audio";
export type RetrievalMode = "hybrid" | "dense" | "bm25";

export interface HealthResponse {
  status: "ok" | "degraded";
  app_name: string;
  environment: string;
  model_mode: string;
  database: "ok" | "error";
  disclaimer: string;
}

export interface EvidenceItem {
  id: string;
  patient_id: string;
  document_id: string;
  modality: Modality;
  kind: string;
  value: Record<string, unknown>;
  source_locator: Record<string, unknown>;
  observed_at: string | null;
  extracted_at: string;
  extractor_name: string;
  quality_flags: string[];
  review_status: "unreviewed" | "approved" | "corrected" | "rejected";
  version: number;
}

export interface RetrievedPassage {
  chunk_id: string;
  document_id: string;
  patient_id: string | null;
  source_type: "patient_record" | "medical_reference";
  section: string;
  locator: string;
  content: string;
  score: number;
  retrieval_channels: string[];
  prompt_injection_flagged: boolean;
}

export interface CitationClaim {
  claim: string;
  source_id: string | null;
  source_type: "patient_record" | "medical_reference" | null;
  locator: string | null;
  supported: boolean;
}

export interface WorkflowTraceEvent {
  node: string;
  status: string;
  duration_ms: number;
  detail: string;
}

export interface RunStatusResponse {
  run_id: string;
  patient_id: string;
  status: string;
  model_mode: string;
  model_adapter: string;
  review_required: boolean;
  validation_errors: string[];
  synthesis: {
    summary_text: string;
    claims: CitationClaim[];
    uncertainties: string[];
    unsupported_claims: string[];
    model_mode: string;
    adapter_name: string;
  } | null;
  trace: WorkflowTraceEvent[];
  duration_ms: number;
}

export interface DemoScenario {
  patient_id: string;
  synthetic_label: string;
  sample_documents: Array<{
    document_id: string;
    filename: string;
    modality: string;
    page_count: number | null;
    status: string;
  }>;
  sample_queries: string[];
  disclaimer: string;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, init);
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(`HTTP ${res.status}: ${errText}`);
  }
  return res.json() as Promise<T>;
}

export async function fetchHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/health");
}

export async function fetchDemoScenario(): Promise<DemoScenario> {
  return requestJson<DemoScenario>("/api/v1/demo");
}

export async function issueDemoToken(): Promise<{ access_token: string; username: string }> {
  return requestJson("/api/v1/auth/demo-token", { method: "POST" });
}

export async function listPatientEvidence(
  patientId: string,
  token: string
): Promise<EvidenceItem[]> {
  return requestJson<EvidenceItem[]>(`/api/v1/patients/${patientId}/evidence`, {
    headers: { Authorization: `Bearer ${token}` },
  });
}

export async function uploadDocument(
  patientId: string,
  modality: Modality,
  file: File,
  token: string
): Promise<{ document_id: string; job_id: string; evidence_count: number; quality_flags: string[] }> {
  const form = new FormData();
  form.append("patient_id", patientId);
  form.append("modality", modality);
  form.append("file", file);
  return requestJson("/api/v1/documents", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body: form,
  });
}

export async function reviewEvidence(
  evidenceId: string,
  decision: "approved" | "corrected" | "rejected",
  token: string,
  correctedValue?: Record<string, unknown>,
  reason?: string
): Promise<{ evidence: EvidenceItem }> {
  return requestJson(`/api/v1/evidence/${evidenceId}/review`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      decision,
      corrected_value: correctedValue ?? null,
      reason: reason ?? null,
    }),
  });
}

export async function retrievePassages(
  patientId: string,
  query: string,
  mode: RetrievalMode,
  token: string
): Promise<{ passages: RetrievedPassage[] }> {
  return requestJson(`/api/v1/patients/${patientId}/retrieve`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ query, mode, top_k: 5, include_reference: true }),
  });
}

export async function runSummaryWorkflow(
  patientId: string,
  query: string,
  token: string
): Promise<RunStatusResponse> {
  return requestJson(`/api/v1/patients/${patientId}/summaries`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ query, include_reference: true }),
  });
}

export interface CriterionEvaluation {
  criterion_id: string;
  criterion_type: "inclusion" | "exclusion";
  original_text: string;
  patient_attribute_used: string | null;
  evidence_source_id: string | null;
  state: "PASS" | "FAIL" | "UNKNOWN" | "REVIEW";
  explanation: string;
  unknown_or_review_reason: string | null;
}

export interface TrialMatchResult {
  nct_id: string;
  title: string;
  recruitment_status: string;
  phase: string | null;
  study_type: string | null;
  conditions: string[];
  interventions: string[];
  locations: Array<{ facility?: string; city?: string; state?: string; country?: string }>;
  registry_updated_at: string | null;
  source_url: string;
  rank_position: number;
  relevance_score: number;
  relevance_note: string;
  eligibility_status: "Potentially eligible" | "Needs review" | "Not eligible";
  matched_criteria: CriterionEvaluation[];
  failed_criteria: CriterionEvaluation[];
  unknown_criteria: CriterionEvaluation[];
  review_criteria: CriterionEvaluation[];
  explanation: string;
}

export interface TrialMatchResponse {
  match_id: string;
  patient_id: string;
  job_id: string | null;
  status: string;
  profile_version: string;
  retrieved_studies_count: number;
  potentially_eligible_count: number;
  needs_review_count: number;
  not_eligible_count: number;
  results: TrialMatchResult[];
  trace: WorkflowTraceEvent[];
}

export async function startClinicalTrialMatch(
  patientId: string,
  token: string,
  options: {
    max_results?: number;
    location_preference?: string;
    include_non_recruiting?: boolean;
  } = {}
): Promise<TrialMatchResponse> {
  return requestJson(`/api/v1/clinical-trials/match/${patientId}`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      max_results: options.max_results ?? 20,
      location_preference: options.location_preference || null,
      include_non_recruiting: options.include_non_recruiting ?? false,
    }),
  });
}

export async function getClinicalTrialMatch(
  matchId: string,
  token: string
): Promise<TrialMatchResponse> {
  return requestJson(`/api/v1/clinical-trials/matches/${matchId}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
}
