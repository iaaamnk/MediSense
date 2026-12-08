"""Evaluation benchmark for Clinical Trial Retrieval (Recall@20/MRR/nDCG) & Eligibility."""

from __future__ import annotations

import asyncio
import json
import math
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from backend.app.config import Settings
from backend.app.db import dispose_db, get_session_factory, init_db
from backend.app.schemas import PatientAttributeSchema, PatientProfileSchema
from backend.app.services.clinical_trials_client import (
    OFFLINE_DEMO_TRIALS,
    upsert_normalized_trials,
)
from backend.app.services.eligibility_engine import (
    evaluate_trial_against_profile,
    get_or_parse_trial_rules,
    rerank_trial_candidates,
)
from backend.app.services.trial_retrieval import index_trial_chunks, retrieve_candidate_trials

TRIAL_EVAL_CASES = [
    {
        "query": "Hemoglobin A1c 6.4 % Fasting Glucose 118 mg/dL Prediabetes",
        "relevant_ncts": {
            "NCT09000101",
            "NCT09000102",
            "NCT09000106",
            "NCT09000118",
            "NCT09000121",
        },
    },
    {
        "query": "Systolic BP 134 mmHg Diastolic BP 84 mmHg Hypertension",
        "relevant_ncts": {
            "NCT09000104",
            "NCT09000105",
            "NCT09000107",
            "NCT09000120",
            "NCT09000121",
        },
    },
    {
        "query": "LDL Cholesterol 132 mg/dL Hyperlipidemia Dyslipidemia",
        "relevant_ncts": {
            "NCT09000102",
            "NCT09000105",
            "NCT09000109",
            "NCT09000119",
            "NCT09000121",
        },
    },
]


def _ndcg_at_k(ranked_ids: list[str], relevant: set[str], k: int = 20) -> float:
    dcg = 0.0
    for idx, nid in enumerate(ranked_ids[:k], start=1):
        if nid in relevant:
            dcg += 1.0 / math.log2(idx + 1)
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, ideal_hits + 1))
    return round(dcg / idcg, 4) if idcg > 0 else 0.0


async def run_trial_benchmark() -> dict[str, Any]:
    """Measure retrieval (BM25 vs Dense vs Hybrid vs Reranked) and eligibility safety metrics."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        settings = Settings(
            app_env="test",
            database_url=f"sqlite+aiosqlite:///{(tmp_path / 'trial_eval.db').as_posix()}",
            upload_dir=tmp_path / "uploads",
            cache_dir=tmp_path / "cache",
            model_mode="demo",
        )
        await dispose_db()
        await init_db(settings)
        factory = get_session_factory(settings)

        sample_profile = PatientProfileSchema(
            patient_id="eval-trial-pat",
            profile_version="eval-v1",
            age_years=PatientAttributeSchema(
                name="age",
                extracted_value=54,
                normalized_value=54.0,
                unit="years",
                source_evidence_id="ev-age",
                source_document_id="doc-1",
            ),
            sex=PatientAttributeSchema(
                name="sex",
                extracted_value="Female",
                normalized_value="FEMALE",
                source_evidence_id="ev-sex",
                source_document_id="doc-1",
            ),
            laboratory_findings=[
                PatientAttributeSchema(
                    name="Hemoglobin A1c",
                    extracted_value="6.4",
                    normalized_value=6.4,
                    unit="%",
                    source_evidence_id="ev-a1c",
                    source_document_id="doc-1",
                ),
                PatientAttributeSchema(
                    name="Fasting Glucose",
                    extracted_value="118",
                    normalized_value=118.0,
                    unit="mg/dL",
                    source_evidence_id="ev-glu",
                    source_document_id="doc-1",
                ),
                PatientAttributeSchema(
                    name="LDL Cholesterol",
                    extracted_value="132",
                    normalized_value=132.0,
                    unit="mg/dL",
                    source_evidence_id="ev-ldl",
                    source_document_id="doc-1",
                ),
                PatientAttributeSchema(
                    name="Systolic BP",
                    extracted_value="134",
                    normalized_value=134.0,
                    unit="mmHg",
                    source_evidence_id="ev-sbp",
                    source_document_id="doc-1",
                ),
                PatientAttributeSchema(
                    name="Diastolic BP",
                    extracted_value="84",
                    normalized_value=84.0,
                    unit="mmHg",
                    source_evidence_id="ev-dbp",
                    source_document_id="doc-1",
                ),
                PatientAttributeSchema(
                    name="Serum Potassium",
                    extracted_value="4.3",
                    normalized_value=4.3,
                    unit="mEq/L",
                    source_evidence_id="ev-k",
                    source_document_id="doc-1",
                ),
            ],
        )

        retrieval_metrics: dict[str, dict[str, float]] = {}
        async with factory() as db:
            trials, changed = await upsert_normalized_trials(db, OFFLINE_DEMO_TRIALS)
            await index_trial_chunks(db, changed, settings)
            await db.commit()

            ncts = [t.nct_id for t in trials]
            for mode in ("bm25", "dense", "hybrid"):
                recalls, precs, mrrs, ndcgs = [], [], [], []
                for case in TRIAL_EVAL_CASES:
                    rel = case["relevant_ncts"]
                    cands = await retrieve_candidate_trials(
                        db,
                        query=case["query"],
                        candidate_nct_ids=ncts,
                        settings=settings,
                        mode=mode,  # type: ignore[arg-type]
                        top_k_trials=20,
                    )
                    ranked = [c.trial.nct_id for c in cands[:20]]
                    hits = sum(1 for n in ranked if n in rel)
                    recalls.append(hits / len(rel))
                    precs.append(hits / len(ranked) if ranked else 0.0)
                    first_rank = next((i for i, n in enumerate(ranked, 1) if n in rel), None)
                    mrrs.append(1.0 / first_rank if first_rank else 0.0)
                    ndcgs.append(_ndcg_at_k(ranked, rel, 20))
                retrieval_metrics[mode] = {
                    "recall_at_20": round(float(np.mean(recalls)), 4),
                    "precision_at_20": round(float(np.mean(precs)), 4),
                    "mrr": round(float(np.mean(mrrs)), 4),
                    "ndcg_at_20": round(float(np.mean(ndcgs)), 4),
                }

            # Evaluate eligibility accuracy & false-eligible rate on known ground truth cases
            expected_status = {
                "NCT09000103": "Not eligible",  # HbA1c 6.4 < 8.0
                "NCT09000110": "Not eligible",  # Male only vs Female
                "NCT09000111": "Not eligible",  # Pediatric 8-17 vs 54
                "NCT09000118": "Potentially eligible",  # Glu >= 100, A1c <= 6.8, Exc Glu >= 126
                "NCT09000120": "Potentially eligible",  # Age 21-80, DBP>=80, SBP>=120, Exc K>=5.5
                "NCT09000101": "Needs review",  # Pregnant exclusion is UNKNOWN
            }
            correct = 0
            false_eligible = 0
            ineligible_total = 0
            cands = await retrieve_candidate_trials(
                db,
                query="Hemoglobin A1c Fasting Glucose Systolic BP LDL Cholesterol",
                candidate_nct_ids=ncts,
                settings=settings,
                mode="hybrid",
                top_k_trials=22,
            )
            evaluated_list = []
            for c in cands:
                rules = await get_or_parse_trial_rules(db, c.trial)
                st, m, f, u, r, summ = evaluate_trial_against_profile(rules, sample_profile)
                evaluated_list.append(
                    (c, st, {"matched": m, "failed": f, "unknown": u, "review": r, "summary": summ})
                )
                if c.trial.nct_id in expected_status:
                    exp = expected_status[c.trial.nct_id]
                    if st == exp:
                        correct += 1
                    if exp == "Not eligible":
                        ineligible_total += 1
                        if st == "Potentially eligible":
                            false_eligible += 1

            reranked = rerank_trial_candidates(
                evaluated_list, profile=sample_profile, max_results=20
            )
            # Check Recall@20 after rerank for first case
            rel0 = TRIAL_EVAL_CASES[0]["relevant_ncts"]
            ranked0 = [r.nct_id for r in reranked]
            retrieval_metrics["hybrid_reranked_sample"] = {
                "recall_at_20": round(sum(1 for n in ranked0 if n in rel0) / len(rel0), 4),
                "ndcg_at_20": _ndcg_at_k(ranked0, rel0, 20),
            }

        await dispose_db()
        return {
            "dataset": (
                "offline_demo_trials_v1 (22 trials, 3 retrieval queries, 6 eligibility checks)"
            ),
            "retrieval_comparison": retrieval_metrics,
            "eligibility": {
                "classification_accuracy": round(correct / len(expected_status), 4),
                "false_eligible_rate": round(false_eligible / ineligible_total, 4),
                "cases_checked": len(expected_status),
            },
        }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run_trial_benchmark()), indent=2))
