"""Reproducible benchmark measuring extraction, RAG (dense vs BM25 vs RRF), and latency."""

from __future__ import annotations

import asyncio
import json
import platform
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np
import psutil
import pymupdf

from backend.app.adapters.llm import build_demo_synthesis, validate_synthesis_claims
from backend.app.config import Settings
from backend.app.db import dispose_db, get_session_factory, init_db
from backend.app.models import Patient
from backend.app.services.pdf_pipeline import extract_pdf_document
from backend.app.services.rag import index_patient_chunks, retrieve_authorized_passages


def _make_pdf(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


SYNTHETIC_EVAL_DOCS = [
    {
        "doc_key": "glycemic_panel",
        "text": (
            "Laboratory Results\n"
            "Hemoglobin A1c: 6.4 % (Ref: 4.0-5.6) [2026-10-14]\n"
            "Fasting Glucose: 118 mg/dL (Ref: 70-99) [2026-10-14]\n"
        ),
        "expected_findings": [
            {"test_name": "Hemoglobin A1c", "raw_value": "6.4", "unit": "%"},
            {"test_name": "Fasting Glucose", "raw_value": "118", "unit": "mg/dL"},
        ],
    },
    {
        "doc_key": "lipid_panel",
        "text": (
            "Laboratory Results\n"
            "LDL Cholesterol: 132 mg/dL (Ref: 0-99) [2026-10-14]\n"
            "HDL Cholesterol: 48 mg/dL (Ref: 40-60) [2026-10-14]\n"
            "Triglycerides: 165 mg/dL (Ref: 0-149) [2026-10-14]\n"
        ),
        "expected_findings": [
            {"test_name": "LDL Cholesterol", "raw_value": "132", "unit": "mg/dL"},
            {"test_name": "HDL Cholesterol", "raw_value": "48", "unit": "mg/dL"},
            {"test_name": "Triglycerides", "raw_value": "165", "unit": "mg/dL"},
        ],
    },
    {
        "doc_key": "vitals_renal",
        "text": (
            "Vital Signs\n"
            "Systolic BP: 134 mmHg (Ref: 90-120) [2026-10-15]\n"
            "Diastolic BP: 84 mmHg (Ref: 60-80) [2026-10-15]\n"
            "Laboratory Results\n"
            "Serum Potassium: 4.3 mEq/L (Ref: 3.5-5.1) [2026-10-15]\n"
        ),
        "expected_findings": [
            {"test_name": "Systolic BP", "raw_value": "134", "unit": "mmHg"},
            {"test_name": "Diastolic BP", "raw_value": "84", "unit": "mmHg"},
            {"test_name": "Serum Potassium", "raw_value": "4.3", "unit": "mEq/L"},
        ],
    },
]

SYNTHETIC_RAG_QUERIES = [
    {"query": "Hemoglobin A1c glycemic exposure", "expected_doc_key": "glycemic_panel"},
    {"query": "Fasting Glucose mg/dL", "expected_doc_key": "glycemic_panel"},
    {"query": "LDL Cholesterol and Triglycerides lipid panel", "expected_doc_key": "lipid_panel"},
    {"query": "HDL Cholesterol reference interval", "expected_doc_key": "lipid_panel"},
    {"query": "Systolic BP blood pressure mmHg", "expected_doc_key": "vitals_renal"},
    {"query": "Serum Potassium electrolyte mEq/L", "expected_doc_key": "vitals_renal"},
]


async def run_benchmark() -> dict[str, Any]:
    """Execute extraction, retrieval, citation, and cold/warm latency benchmarks."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        settings = Settings(
            app_env="test",
            database_url=f"sqlite+aiosqlite:///{(tmp_path / 'eval.db').as_posix()}",
            upload_dir=tmp_path / "uploads",
            cache_dir=tmp_path / "cache",
            model_mode="demo",
            rag_top_k=3,
        )
        await dispose_db()
        await init_db(settings)

        # 1. Extraction accuracy + cold vs cached latency
        tp = 0
        fp = 0
        fn = 0
        exact_unit_value = 0
        total_expected = 0
        cold_latencies: list[float] = []
        warm_latencies: list[float] = []
        doc_key_to_id: dict[str, str] = {}
        doc_pages: dict[str, list[Any]] = {}

        for idx, item in enumerate(SYNTHETIC_EVAL_DOCS):
            pdf_bytes = _make_pdf(item["text"])
            cold_res = extract_pdf_document(
                pdf_bytes, f"{item['doc_key']}.pdf", "application/pdf", settings
            )
            warm_res = extract_pdf_document(
                pdf_bytes, f"{item['doc_key']}.pdf", "application/pdf", settings
            )
            cold_latencies.append(cold_res.duration_ms)
            warm_latencies.append(warm_res.duration_ms)
            doc_id = f"eval-doc-{idx}"
            doc_key_to_id[item["doc_key"]] = doc_id
            doc_pages[doc_id] = cold_res.pages

            expected = {
                (e["test_name"], e["raw_value"], e["unit"]) for e in item["expected_findings"]
            }
            predicted = {(f.test_name, f.raw_value, f.unit) for f in cold_res.findings}
            tp += len(expected & predicted)
            fp += len(predicted - expected)
            fn += len(expected - predicted)
            exact_unit_value += len(expected & predicted)
            total_expected += len(expected)

        precision = round(tp / (tp + fp), 4) if (tp + fp) else 0.0
        recall = round(tp / (tp + fn), 4) if (tp + fn) else 0.0
        f1 = (
            round(2 * precision * recall / (precision + recall), 4)
            if (precision + recall)
            else 0.0
        )

        # 2. Index and compare Dense vs BM25 vs Hybrid RRF
        factory = get_session_factory(settings)
        rag_metrics: dict[str, dict[str, float]] = {}
        async with factory() as db:
            db.add(Patient(id="eval-patient", owner_user_id="eval-user", synthetic_label="Eval"))
            for doc_id, pages in doc_pages.items():
                await index_patient_chunks(
                    db,
                    user_id="eval-user",
                    patient_id="eval-patient",
                    document_id=doc_id,
                    pages=pages,
                    settings=settings,
                )
            await db.commit()

            for mode in ("dense", "bm25", "hybrid"):
                recalls: list[float] = []
                mrrs: list[float] = []
                latencies: list[float] = []
                for q in SYNTHETIC_RAG_QUERIES:
                    expected_id = doc_key_to_id[q["expected_doc_key"]]
                    t0 = time.perf_counter()
                    passages = await retrieve_authorized_passages(
                        db,
                        patient_id="eval-patient",
                        query=q["query"],
                        settings=settings,
                        top_k=3,
                        include_reference=True,
                        mode=mode,  # type: ignore[arg-type]
                    )
                    latencies.append((time.perf_counter() - t0) * 1000)
                    doc_ranks = [p.document_id for p in passages]
                    hit = 1.0 if expected_id in doc_ranks else 0.0
                    recalls.append(hit)
                    mrrs.append(1.0 / (doc_ranks.index(expected_id) + 1) if hit else 0.0)

                rag_metrics[mode] = {
                    "recall_at_3": round(float(np.mean(recalls)), 4),
                    "mrr": round(float(np.mean(mrrs)), 4),
                    "p50_ms": round(float(np.percentile(latencies, 50)), 2),
                    "p95_ms": round(float(np.percentile(latencies, 95)), 2),
                }

            # 3. Citation validation check on demo synthesis
            sample_passages = await retrieve_authorized_passages(
                db,
                patient_id="eval-patient",
                query="Hemoglobin A1c",
                settings=settings,
                top_k=3,
                include_reference=True,
                mode="hybrid",
            )
            syn = build_demo_synthesis(
                query="Hemoglobin A1c",
                evidence_items=[],
                passages=sample_passages,
            )
            val_errors, _ = validate_synthesis_claims(syn, set(), sample_passages)

        await dispose_db()
        rss_mb = round(psutil.Process().memory_info().rss / (1024 * 1024), 2)
        return {
            "environment": {
                "python": platform.python_version(),
                "platform": platform.platform(),
                "dataset": "synthetic_eval_v1 (3 synthetic PDFs, 8 findings, 6 queries)",
                "embedding_backend": settings.embedding_backend,
                "model_mode": settings.model_mode,
            },
            "extraction": {
                "field_precision": precision,
                "field_recall": recall,
                "field_f1": f1,
                "exact_match_rate": round(exact_unit_value / total_expected, 4),
                "cold_p50_ms": round(float(np.percentile(cold_latencies, 50)), 2),
                "cached_p50_ms": round(float(np.percentile(warm_latencies, 50)), 2),
            },
            "retrieval_comparison": rag_metrics,
            "citations": {
                "demo_claims_count": len(syn.claims),
                "unsupported_claims_count": len(syn.unsupported_claims),
                "validation_errors": val_errors,
            },
            "process_rss_mb": rss_mb,
        }


if __name__ == "__main__":
    report = asyncio.run(run_benchmark())
    print(json.dumps(report, indent=2))
