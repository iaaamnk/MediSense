# MediSense AI — Project Weight, Implemented Features, Gaps & Improvements

> **Scope & Accuracy Note:** Every file count, byte size, line count, endpoint count, table count, test count, and benchmark metric in this document was directly measured from the current workspace. No speculative scale claims or unverified runtime results are included.

---

## 1. What the Overall Project Weighs (Codebase, Runtime & Dependency Footprint)

MediSense AI is structured as a **CPU-friendly, zero-mandatory-spend modular monolith** combining multimodal clinical evidence extraction, Hybrid RAG, LangGraph orchestration, and Clinical Trial Discovery & Eligibility Matching.

### 1.1 Source & Disk Footprint

| Layer | Files | Disk Size | Lines of Code | Notes |
| --- | ---: | ---: | ---: | --- |
| Backend (`backend/`) | 36 | 272,442 B (266.1 KB) | 7,515 | FastAPI routes, pipelines, RAG, LangGraph, trials engine, security, eval |
| Frontend (`frontend/`) | 11 | 35,470 B (34.6 KB) | 1,011 | Next.js 15 + React 19 + TypeScript + Tailwind CSS dashboard + Trials UI |
| Test Suite (`tests/`) | 16 | 47,268 B (46.2 KB) | 1,286 | Unit, integration, security, and evaluation tests (**31 passing tests**) |
| Database Migrations (`alembic/` + `alembic.ini`) | 4 | 24,049 B (23.5 KB) | 464 | Alembic env + `714f49074454_initial_and_clinical_trials.py` |
| Markdown Docs (`README.md`, `docs/*.md`) | 4 | 25,845 B (25.2 KB) | 293 | Architecture, evaluation report, README, project assessment |
| Infra & Config | 6 | 5,765 B (5.6 KB) | 260 | `Dockerfile`, `docker-compose.yml`, CI workflow, `pyproject.toml`, `.env.example` |
| **Total Code + Migrations + Markdown** | **77** | **410,839 B (401.2 KB)** | **10,829** | Compact single-repository footprint |
| Specification Inputs (`.docx` + `additional`) | 3 | 123,293 B (120.4 KB) | 987 (text) | Blueprint `.docx`, Antigravity Spec `.docx`, Clinical Trials `additional` |
| Python `.venv` (75 installed packages) | — | ~318.9 MB | — | Includes `pymupdf`, `numpy`, `onnxruntime`, `sqlalchemy`, `alembic`, `fastapi`, `langgraph` |

### 1.2 Runtime & Schema Weight

- **API Startup Weight:** Heavy ML weights (LLMs, `sentence-transformers`, Whisper ASR) are **not** loaded at FastAPI startup.
- **Measured Process RSS Memory:** **111.45 MB** during core extraction + Hybrid RAG + demo synthesis benchmark execution (`python -m backend.app.evaluation.benchmark`).
- **Database Schema Weight:** **16 SQLAlchemy ORM tables** managed via Alembic (`users`, `patients`, `patient_memberships`, `consents`, `documents`, `processing_jobs`, `extracted_evidence`, `document_chunks`, `agent_runs`, `citations`, `audit_logs`, `feedback`, `clinical_trials`, `trial_eligibility_rules`, `trial_matches`, `trial_match_results`).
- **HTTP API Surface:** **22 HTTP endpoints** across health, auth, patients, consent, documents/jobs, retrieval, LangGraph synthesis runs, clinical trial matching/lookup, demo seeding, and metrics.
- **Measured Benchmark Latencies & Quality:**
  - Core PDF extraction (`synthetic_eval_v1`): `1.0000` field F1, `3.30 ms` cold P50 vs `1.40 ms` cached P50; Hybrid RAG P50 `2.10 ms` / P95 `2.31 ms` (`Recall@3=1.0000`, `MRR=0.5833`).
  - Clinical Trial Discovery (`offline_demo_trials_v1`, 22 studies): Hybrid RRF `Recall@20=1.0000`, `MRR=1.0000`, `nDCG@20=0.8901`; deterministic eligibility accuracy `1.0000` (`6/6`), **false-eligible rate `0.0000`**.

---

## 2. Implemented Features

### 2.1 Multimodal Ingestion & Normalization
- **PDF & OCR Fallback (`backend/app/services/pdf_pipeline.py`):**
  - Validates `.pdf` extension, MIME type, `%PDF-` magic signature, max upload size (`15 MB`), and max page count (`40`).
  - Extracts embedded text per page via `pymupdf`; triggers OCR (`pytesseract`) only on low-text pages (`< 40` non-whitespace chars) and flags `ocr_unavailable` cleanly if Tesseract is absent.
  - Deterministically parses lab/vital rows into strict Pydantic schemas (`EvidenceItemSchema`) without mutating raw source values, flags quality issues (`out_of_reference_range`, `ambiguous_date`, `missing_unit`, `unrecognized_unit`), and caches extraction by SHA-256 + extractor version.
- **Image & Audio Adapters (`image_pipeline.py`, `audio_pipeline.py`):**
  - Images: validates `.png`/`.jpg`/`.jpeg`/`.webp` format & pixel limits (`25M`), normalizes EXIF orientation, stores immutable original + 512px PNG preview outside web root, and emits `EvidenceItemSchema` via replaceable `VisionAdapter`.
  - Audio: validates `.wav`/`.mp3`/`.m4a`/`.ogg`/`.flac` magic headers and byte size; parses WAV sample rate, channels, and duration (`<= 600s`) via stdlib `wave`; flags low-confidence segments (`< 0.75`); never fabricates transcripts when live ASR is unavailable.

### 2.2 Hybrid RAG & Provenance (`rag.py`, `embeddings.py`, `reference_corpus.py`)
- Section- and lab-row-aware chunking (`chunk_pages_preserving_rows`) that avoids splitting structured lab rows.
- Replaceable `EmbeddingAdapter` (`hash` n-gram dense baseline by default; optional lazy `sentence-transformers/all-MiniLM-L6-v2`) with content-hash + model-version disk caching.
- **Pre-retrieval tenant isolation:** SQL filters `patient_record` chunks strictly by `patient_id` before scoring, kept separate from `medical_reference` and `clinical_trial` chunks.
- Independent dense cosine similarity + sparse `BM25Okapi` scoring fused with **Reciprocal Rank Fusion (RRF)** (`rrf_k=60`), supporting `hybrid`, `dense`, and `bm25` modes.
- Prompt-injection detection and redaction (`sanitize_untrusted_text`).

### 2.3 LangGraph Synthesis & Citation Validation (`workflows/graph.py`, `adapters/llm.py`)
- Stateful LangGraph `StateGraph` storing compact IDs and structured summaries across 8 nodes (`validate_and_route`, bounded concurrent `run_modality_branches`, `normalize_evidence`, `retrieve_authorized_evidence`, `synthesize`, `validate_schema_and_citations`, and conditional `finalize_response` / `human_review_gate`).
- Deterministic `[DEMO MODE]` non-diagnostic synthesis or optional OpenAI-compatible HTTP adapter with bounded retries and automatic fallback.

### 2.4 Clinical Trial Discovery & Eligibility Matching (`additional` Feature)
- **ClinicalTrials.gov API v2 Integration (`clinical_trials_client.py`):**
  - Queries `/api/v2/studies` and `/api/v2/studies/{NCT_ID}` with selective `fields`, `pageToken` pagination, timeout, exponential backoff retries, `429` `Retry-After` handling, duplicate `nct_id` prevention, `(nct_id, registry_updated_at)` caching, and a 22-trial synthetic offline mirror (`offline_demo`) / graceful fallback.
- **Normalized Patient Profile (`patient_profile.py`):**
  - Aggregates authorized `ExtractedEvidence` and explicit demographic/diagnosis/medication lines without ever inferring diagnoses from isolated lab values and without converting missing attributes into negative findings.
- **Trial Chunking & Hybrid Retrieval (`trial_retrieval.py`):**
  - Indexes trial overview, conditions/interventions, inclusion criteria, exclusion criteria, age/sex requirements, and locations into `DocumentChunk` (`source_type="clinical_trial"`), reusing the existing BM25 + Dense + RRF pipeline.
- **Deterministic Eligibility Engine & Reranker (`eligibility_engine.py`):**
  - Extracts structured rules (`TrialEligibilityRule`) for age, sex, lab thresholds, conditions, pregnancy/smoking, and temporal/complex text.
  - Validated clinical unit conversions (`mmol/L` ↔ `mg/dL`, `mEq/L` ↔ `mmol/L`, age units), conflict detection (`REVIEW`), missing-data handling (`UNKNOWN`, never `PASS`), and independent exclusion evaluation (`PASS`, `FAIL`, `UNKNOWN`, `REVIEW`).
  - Two-stage reranker returns up to 20 trials separated by `Potentially eligible`, `Needs review`, and `Not eligible`, guaranteeing hard failures are never overridden by high relevance scores.
- **11-Node LangGraph Workflow & Async API (`trial_graph.py`, `routes/clinical_trials.py`):**
  - `POST /api/v1/clinical-trials/match/{patient_id}` (`202 Accepted` background execution), `GET /api/v1/clinical-trials/matches/{match_id}`, and `GET /api/v1/clinical-trials/{nct_id}`.

### 2.5 Security, Consent, Observability & Frontend
- **AuthN/AuthZ & Active Consent (`security.py`, `routes/patients.py`):** `scrypt` password hashing, HMAC-SHA256 bearer tokens, `PatientMembership` checks on every patient/trial/job/download/delete route, active `Consent` enforcement (`POST /consent`, `POST /consent/revoke` blocking clinical processing with `403`), and `DELETE /api/v1/patients/{patient_id}` data cleanup.
- **Observability & Guardrails (`middleware.py`):** `X-Request-ID`, `X-Process-Time-Ms`, sliding-window rate limiter, non-PII logging, and `GET /api/v1/metrics`.
- **Frontend (`frontend/`):** Next.js + TypeScript + Tailwind dashboard with synthetic demo loader, multimodal upload, inline evidence review, Hybrid RAG comparison, LangGraph trace viewer, and expandable Clinical Trials breakdown (`ClinicalTrialsPanel.tsx`).

---

## 3. Previously Identified Gaps Now Closed

Since the initial baseline assessment:
- **Alembic Migrations Added:** Replaced `create_all`-only workflow with Alembic (`alembic.ini`, `alembic/env.py`, initial revision `714f49074454`), verified via `alembic upgrade head`.
- **Active Consent Enforcement Wired:** `require_active_consent` now blocks document uploads, retrieval, synthesis, and clinical trial matching when a patient's consent is missing or revoked (`403 Forbidden`), with grant/revoke API routes and integration tests.

---

## 4. Where the Project Still Lacks (Remaining Gaps)

### 4.1 Environment & Integration Verification Gaps
1. **Frontend Not Built or Tested Locally:** Node.js / npm is unavailable on this Windows host, so `frontend/` (`tsc --noEmit`, `npm run build`, and Playwright/Vitest UI tests) has not been executed locally (only wired in `.github/workflows/ci.yml`).
2. **Docker Compose & Live PostgreSQL + `pgvector` Untested Locally:** `docker` is unavailable on the host, so `Dockerfile`, `frontend/Dockerfile`, and `pgvector/pgvector:pg16` have not been verified via an actual `docker compose up --build`, and `rag.py` still scores vectors in Python memory rather than executing native SQL `pgvector` HNSW/IVFFlat queries.
3. **Live ClinicalTrials.gov v2 HTTP End-to-End Unverified Against Production API:** The v2 HTTP client, pagination, `429` handling, and JSON normalization are verified with `httpx.MockTransport` unit tests, while integration tests run in `offline_demo` mode; live queries against `https://clinicaltrials.gov/api/v2/studies` have not yet been benchmarked for real-world schema edge cases.

### 4.2 AI / Parsing / Retrieval Limitations
4. **No LLM-Assisted Complex Eligibility Criteria Parser Active Yet:** `parse_trial_rules_deterministic` handles numeric thresholds, age, sex, pregnancy/smoking, and short condition strings well, while multi-clause nested `AND`/`OR` or temporal criteria (e.g., *"HbA1c >= 7.0% within 90 days despite stable metformin >= 1000 mg/day for 3 months"*) fall back to `manual_review` (`REVIEW`). Adding the Pydantic-validated LLM criteria parser path (for `MODEL_MODE=live`) would unlock complex real-world trials.
5. **Default `hash` Embeddings Lack Semantic Synonym Recall:** The zero-dependency `hash` backend cannot match clinical paraphrases (e.g., *"elevated blood sugar"* ↔ *"hyperglycemia"* or *"high blood pressure"* ↔ *"hypertension"*) without enabling `sentence-transformers/all-MiniLM-L6-v2` (or a biomedical encoder like PubMedBERT/SapBERT).
6. **Image & Audio Adapters Remain Stubbed in Demo Mode:** `VisionAdapter` and `AudioAdapter` validate, preprocess, and emit the shared evidence contract, but do not yet run MedGemma or Whisper weights.
7. **Rule-Based PDF Parser & Small Evaluation Sets:** `pdf_pipeline.py` relies on colon/pipe regex patterns rather than table/layout parsing; both evaluation benchmarks (`synthetic_eval_v1` with 3 PDFs and `offline_demo_trials_v1` with 22 synthetic trials) are small synthetic datasets rather than large paraphrased or scanned OCR test suites.

### 4.3 Production Hardening & Scalability Gaps
8. **In-Process `BackgroundTasks` Instead of Persistent Worker Queue:** Clinical trial matching runs via FastAPI `BackgroundTasks` (and document upload extraction runs inline). Under process restarts or heavy OCR/ASR/200-trial workloads, in-flight `BackgroundTasks` are not durable; a persistent worker (e.g., ARQ/Dramatiq/Celery or a DB-polled worker loop) is needed for crash recovery.
9. **In-Memory Rate Limiter & Metrics:** `SlidingWindowRateLimiter` and `MetricsRegistry` are per-process and reset on restart.
10. **Token Lifecycle & Interoperability:** Bearer tokens lack refresh rotation/revocation lists, and there is no HL7 FHIR (`Patient`, `Observation`, `ResearchStudy`) or DICOM support.

---

## 5. Concrete Improvements That Can Be Made Next

### High-Impact / Near-Term Improvements
1. **Verify Frontend & Docker Stack on a Node + Docker Host:** Run `cd frontend && npm install && npx tsc --noEmit && npm run build` and `docker compose up --build`, and add Playwright smoke tests covering demo loading, PDF upload, and clinical trial breakdown expansion.
2. **Test Live ClinicalTrials.gov v2 Mode & Expand Criterion Parsing:**
   - Run an integration smoke test against live `CLINICAL_TRIALS_MODE=live` for 3–5 real condition queries (`type 2 diabetes`, `hypertension`, `asthma`) and log real criterion parsing coverage (`parsed` vs `manual_review` rate).
   - Add a Pydantic-validated LLM criteria-extraction adapter (`MODEL_MODE=live`) for nested `AND`/`OR` and temporal rules, plus deterministic medication/temporal matching (checking `Medication` history and `observed_at` dates against `within_days` windows).
3. **Upgrade Retrieval Semantics & Scale:**
   - Benchmark `EMBEDDING_BACKEND=sentence_transformers` (`all-MiniLM-L6-v2`) vs `hash` on a larger 50-trial / 30-query paraphrased benchmark, and measure whether a lightweight cross-encoder reranker improves `nDCG@20`.
   - Implement native SQL `pgvector` similarity queries when `VECTOR_BACKEND=pgvector` so retrieval does not load all `DocumentChunk` rows into Python memory.
4. **Durable Background Worker & True Async Document Ingestion:** Move both heavy PDF OCR/audio processing and `POST /api/v1/clinical-trials/match/{patient_id}` execution to a standalone DB-backed worker process (`backend/app/workers/runner.py`) with heartbeat/retry recovery.
5. **Clinical Interoperability & Enhanced Security:**
   - Add HL7 FHIR `Bundle` / `Observation` import/export mappers so structured lab/condition records align with healthcare standards.
   - Add `Consent` audit-view & `TrialMatch` history endpoints (`GET /api/v1/patients/{patient_id}/trial-matches`), refresh-token revocation, and Redis-backed distributed rate limiting for multi-worker deployments.
