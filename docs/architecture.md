# MediSense AI — Architecture

> **Clinical Boundary:** MediSense AI is an educational and research-oriented clinical-information support prototype using synthetic/de-identified data. It does not diagnose, prescribe, triage emergencies, or replace a qualified healthcare professional.

## System Overview

MediSense AI is structured as a **modular monolith** backed by FastAPI, SQLAlchemy (SQLite for zero-setup local development; PostgreSQL/pgvector via Docker Compose), LangGraph for stateful conditional orchestration, and a cross-platform Flutter (Web + Android/iOS) frontend.

```
Flutter Web / Mobile UI (frontend/)
        |
        v
FastAPI Gateway (backend/app/main.py)
  |-- AuthN / Patient AuthZ / Audit Log (security.py)
  |-- Observability & Rate Limiter (middleware.py)
  |-- Routes: /health, /api/v1/auth/*, /patients/*, /documents/*, /runs/*, /demo
        |
        +--> Modality Pipelines
        |      |-- PDF: PyMuPDF text + per-page OCR fallback + lab parser (pdf_pipeline.py)
        |      |-- Image: Pillow validation + EXIF normalize + VisionAdapter (image_pipeline.py)
        |      |-- Audio: Header/WAV duration validation + AudioAdapter (audio_pipeline.py)
        |
        +--> Hybrid RAG (rag.py + embeddings.py)
        |      |-- Strict pre-retrieval filter: patient_id OR medical_reference
        |      |-- Dense cosine similarity + BM25Okapi + Reciprocal Rank Fusion (RRF)
        |      |-- Prompt-injection detection & sanitization
        |
        +--> LangGraph Workflow (workflows/graph.py)
               START -> validate_and_route -> run_modality_branches (bounded asyncio)
                     -> normalize_evidence -> retrieve_authorized_evidence
                     -> synthesize (Demo or Live HTTP adapter)
                     -> validate_schema_and_citations
                     -> [valid: finalize_response | uncertain/invalid: human_review_gate]
```

## Key Architecture Decision Record (ADR-001)

1. **Modular monolith over microservices:** Keeps zero-mandatory-spend deployment simple on free-tier hosts while maintaining strict module boundaries (`routes/`, `services/`, `workflows/`, `adapters/`).
2. **Deterministic-first extraction:** Uses PyMuPDF, regular-expression lab parsers, Pillow, and `wave` before optional model calls, avoiding unnecessary LLM latency and cost.
3. **No model weights at API startup:** Embeddings default to a lightweight deterministic feature-hashing adapter (`hash` backend) with content-hash disk caching; `sentence-transformers` and external LLM endpoints are lazy-loaded only when explicitly enabled.
4. **Pre-retrieval tenant isolation:** Patient chunks (`source_type='patient_record'`) are filtered by authorized `patient_id` in SQL before dense/BM25 scoring, separate from versioned `medical_reference` passages.
