# MediSense AI

**Multimodal Healthcare Intelligence & Agentic AI Platform** (educational & research-oriented prototype)

> **Clinical Safety Boundary:** MediSense AI is an educational and research-oriented clinical-information support prototype using synthetic/de-identified data. It must **not** be used to diagnose, prescribe, triage emergencies, or replace a qualified healthcare professional.

## Key Implemented Capabilities

- **PDF & OCR Pipeline:** Validates file extensions, MIME types, `%PDF-` magic bytes, byte size, and page counts; extracts text with PyMuPDF (`pymupdf`), triggers per-page OCR fallback (`pytesseract` when available) only on low-text pages, deterministically parses lab/vital findings into typed `EvidenceItemSchema` records with page provenance, flags ambiguous dates or out-of-range values without mutating raw source values, and caches extractions by SHA-256 content hash.
- **Image & Audio Adapters (Experimental in Demo Mode):**
  - Images: validates PNG/JPEG/WEBP signatures & pixel limits, normalizes EXIF orientation, stores immutable originals + safe resized previews outside web root, and flags `requires_human_review`.
  - Audio: validates WAV/MP3/OGG/FLAC/M4A magic headers and WAV sample rate/duration limits via `wave`, flags low-confidence segments, and avoids fabricating transcripts when ASR weights are unavailable.
- **Hybrid RAG:** Section/lab-row aware chunking, content-hash cached embeddings (`hash` default with optional `sentence-transformers`), strict SQL pre-filtering by authorized `patient_id` vs versioned `medical_reference` corpus, independent Dense + `BM25Okapi` scoring fused with Reciprocal Rank Fusion (RRF), and prompt-injection sanitization.
- **LangGraph Conditional Workflow:** `validate_and_route` -> bounded concurrent `run_modality_branches` (runs only supplied modalities) -> `normalize_evidence` -> `retrieve_authorized_evidence` -> `synthesize` (deterministic demo fallback or optional OpenAI-compatible HTTP adapter) -> `validate_schema_and_citations` -> conditional routing to `finalize_response` or `human_review_gate`.
- **Clinical Trial Discovery & Eligibility Matching:** Queries ClinicalTrials.gov API v2 (with offline synthetic registry fallback in `offline_demo` mode), chunks & indexes trials into the existing Hybrid RAG layer, builds a normalized `PatientProfileSchema` without inferring diagnoses from isolated labs, deterministically evaluates inclusion/exclusion criteria (`PASS`, `FAIL`, `UNKNOWN`, `REVIEW`) with validated unit conversions, and ranks up to 20 candidate studies via LangGraph without allowing relevance scores to override hard eligibility failures.
- **Security, Consent & Observability:** HMAC-SHA256 bearer auth, scrypt password hashing, patient-level ownership and active-consent enforcement (`POST /consent`, `POST /consent/revoke`), audit logs without sensitive payloads, `X-Request-ID` + `X-Process-Time-Ms` headers, sliding-window rate limiter, Alembic database migrations, and `/api/v1/metrics`.
- **Frontend (Flutter Web & Mobile):** Material 3 Flutter client (`frontend/`) supporting Web, Android, and iOS with one-click synthetic demo loader, consent grant/revoke toggle, multimodal upload, human review actions (Approve / Correct / Reject), Hybrid RAG mode switcher, LangGraph trace viewer, and expandable Clinical Trials eligibility breakdown.

## Architecture & Evaluation Docs

- [docs/architecture.md](docs/architecture.md)
- [docs/evaluation.md](docs/evaluation.md)

## Quick Start (Local Backend)

```bash
uv venv .venv --python 3.12
.venv\Scripts\activate      # or source .venv/bin/activate on Linux/macOS
uv pip install -e ".[dev]"
uvicorn backend.app.main:app --reload --port 8000
```

Open Swagger UI at `http://localhost:8000/docs` or inspect `GET /health` and `GET /api/v1/demo`.

### Run Tests & Benchmark

```bash
ruff check backend tests
pytest -v
python -m backend.app.evaluation.benchmark
```

### Run Flutter Frontend (Requires Flutter 3.24+ SDK)

```bash
cd frontend
flutter create --platforms=web,android,ios .   # generates native runner files once
flutter pub get
flutter test
flutter run -d chrome --dart-define=API_BASE_URL=http://localhost:8000
```

### Run Full Stack with Docker Compose

```bash
docker compose up --build
```

### Deploy on Render (Zero-Mandatory-Spend Blueprint)

1. Push the repository to GitHub (`.gitignore` excludes `.venv/`, `data/`, `*.db`, and local caches).
2. In Render, choose **New -> Blueprint** and select this repository; [render.yaml](render.yaml) provisions:
   - `medisense-db` (Render PostgreSQL Free)
   - `medisense-api` (FastAPI + Alembic `upgrade head` on `$PORT`, `MODEL_MODE=demo`, `CLINICAL_TRIALS_MODE=offline_demo` or `live`)
   - `medisense-web` (Flutter Web Docker service in `frontend/` pointing to `https://medisense-1-dnbo.onrender.com`)
3. Set `API_BASE_URL` on `medisense-web` to your `medisense-api` URL (and optionally narrow `CORS_ORIGINS` on `medisense-api` to the `medisense-web` URL).

## API Overview

- `GET /health` — Liveness & DB readiness
- `GET /api/v1/demo` — Synthetic demo scenario (auto-seeds sample outpatient lab PDF)
- `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/auth/demo-token`
- `POST /api/v1/patients`, `GET /api/v1/patients`, `DELETE /api/v1/patients/{patient_id}`
- `POST /api/v1/documents`, `GET /api/v1/jobs/{job_id}`, `GET /api/v1/documents/{document_id}/download`
- `GET /api/v1/patients/{patient_id}/evidence`, `POST /api/v1/evidence/{evidence_id}/review`
- `POST /api/v1/patients/{patient_id}/retrieve`
- `POST /api/v1/patients/{patient_id}/summaries`, `GET /api/v1/runs/{run_id}`
- `POST /api/v1/patients/{patient_id}/consent`, `POST /api/v1/patients/{patient_id}/consent/revoke`
- `POST /api/v1/clinical-trials/match/{patient_id}`, `GET /api/v1/clinical-trials/matches/{match_id}`, `GET /api/v1/clinical-trials/{nct_id}`
- `GET /api/v1/metrics`
