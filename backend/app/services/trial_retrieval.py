"""Trial-specific chunking and Hybrid RAG retrieval reusing MediSense RAG primitives."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings
from backend.app.models import ClinicalTrial, DocumentChunk
from backend.app.services.embeddings import EmbeddingAdapter
from backend.app.services.rag import rank_candidates_hybrid


@dataclass
class TrialCandidateScore:
    trial: ClinicalTrial
    relevance_score: float
    channels: list[str]
    matched_sections: list[str]


def chunk_trial_record(trial: ClinicalTrial) -> list[tuple[str, str]]:
    """Build intact section chunks (section_type, text) for a ClinicalTrial."""
    chunks: list[tuple[str, str]] = []

    overview = (
        f"NCT ID: {trial.nct_id}\n"
        f"Title: {trial.title}\n"
        f"Status: {trial.recruitment_status} | Phase: {trial.phase or 'N/A'} | "
        f"Type: {trial.study_type or 'N/A'}\n"
        f"Updated: {trial.registry_updated_at or 'unknown'}\n"
        f"Summary: {trial.brief_summary}"
    ).strip()
    chunks.append(("trial_overview", overview))

    cond_int = (
        f"NCT ID: {trial.nct_id} | Title: {trial.title}\n"
        f"Conditions: {', '.join(trial.conditions)}\n"
        f"Interventions: {', '.join(trial.interventions)}"
    ).strip()
    chunks.append(("conditions_interventions", cond_int))

    if trial.inclusion_criteria_text.strip():
        chunks.append(
            (
                "inclusion_criteria",
                (
                    f"NCT ID: {trial.nct_id} Inclusion Criteria:\n"
                    f"{trial.inclusion_criteria_text.strip()}"
                ),
            )
        )
    if trial.exclusion_criteria_text.strip():
        chunks.append(
            (
                "exclusion_criteria",
                (
                    f"NCT ID: {trial.nct_id} Exclusion Criteria:\n"
                    f"{trial.exclusion_criteria_text.strip()}"
                ),
            )
        )

    age_sex = (
        f"NCT ID: {trial.nct_id} Demographics: "
        f"Minimum Age={trial.minimum_age or 'N/A'}, "
        f"Maximum Age={trial.maximum_age or 'N/A'}, "
        f"Sex={trial.sex or 'ALL'}, "
        f"Healthy Volunteers={trial.healthy_volunteers}"
    )
    chunks.append(("age_sex_requirements", age_sex))

    if trial.locations:
        loc_lines = [
            ", ".join(
                str(x)
                for x in (
                    loc.get("facility"),
                    loc.get("city"),
                    loc.get("state"),
                    loc.get("country"),
                )
                if x
            )
            for loc in trial.locations
        ]
        chunks.append(
            (
                "locations",
                f"NCT ID: {trial.nct_id} Locations: " + " ; ".join(loc_lines),
            )
        )

    return chunks


async def index_trial_chunks(
    db: AsyncSession,
    trials: list[ClinicalTrial],
    settings: Settings,
) -> int:
    """Index chunks for newly inserted/updated trials only (reuses DocumentChunk + cache)."""
    if not trials:
        return 0
    adapter = EmbeddingAdapter(settings)
    nct_ids = [t.nct_id for t in trials]
    await db.execute(
        delete(DocumentChunk).where(
            DocumentChunk.source_type == "clinical_trial",
            DocumentChunk.document_id.in_(nct_ids),
        )
    )

    inserted = 0
    for trial in trials:
        for section, text in chunk_trial_record(trial):
            c_hash = hashlib.sha256(
                f"{trial.nct_id}:{trial.registry_updated_at or 'v1'}:{section}:{text}".encode()
            ).hexdigest()
            vec, _ = adapter.embed_text(text, c_hash)
            db.add(
                DocumentChunk(
                    user_id="registry",
                    patient_id=None,
                    document_id=trial.nct_id,
                    source_type="clinical_trial",
                    section=section,
                    page_or_locator=f"{trial.nct_id}:{section}",
                    content=text,
                    content_hash=c_hash,
                    embedding_model=adapter.model_identifier,
                    embedding_json=vec,
                    version=1,
                )
            )
            inserted += 1
    await db.flush()
    return inserted


async def retrieve_candidate_trials(
    db: AsyncSession,
    *,
    query: str,
    candidate_nct_ids: list[str],
    settings: Settings,
    mode: Literal["hybrid", "dense", "bm25"] = "hybrid",
    top_k_trials: int = 40,
) -> list[TrialCandidateScore]:
    """Run Hybrid RAG (BM25 + Dense + RRF) over trial chunks and aggregate per trial."""
    if not candidate_nct_ids:
        return []

    trials_res = await db.execute(
        select(ClinicalTrial).where(ClinicalTrial.nct_id.in_(candidate_nct_ids))
    )
    trials_by_nct = {t.nct_id: t for t in trials_res.scalars().all()}

    chunks_res = await db.execute(
        select(DocumentChunk).where(
            DocumentChunk.source_type == "clinical_trial",
            DocumentChunk.patient_id.is_(None),
            DocumentChunk.document_id.in_(candidate_nct_ids),
        )
    )
    chunks = list(chunks_res.scalars().all())
    if not chunks:
        return []

    adapter = EmbeddingAdapter(settings)
    query_vec, _ = adapter.embed_text(query)
    ranked_passages = rank_candidates_hybrid(
        query=query,
        candidates=chunks,
        query_vec=query_vec,
        top_k=len(chunks),
        rrf_k=settings.rrf_k,
        mode=mode,
    )

    best_score: dict[str, float] = {}
    channels_map: dict[str, set[str]] = {}
    sections_map: dict[str, list[str]] = {}

    for p in ranked_passages:
        nct = p.document_id
        # Combine best section score with modest multi-section coverage bonus
        if nct not in best_score:
            best_score[nct] = p.score
        else:
            best_score[nct] = round(best_score[nct] + 0.15 * p.score, 6)
        channels_map.setdefault(nct, set()).update(p.retrieval_channels)
        secs = sections_map.setdefault(nct, [])
        if p.section not in secs:
            secs.append(p.section)

    ordered_ncts = sorted(best_score.keys(), key=lambda n: best_score[n], reverse=True)[
        :top_k_trials
    ]
    return [
        TrialCandidateScore(
            trial=trials_by_nct[nct],
            relevance_score=best_score[nct],
            channels=sorted(channels_map[nct]),
            matched_sections=sections_map[nct],
        )
        for nct in ordered_ncts
        if nct in trials_by_nct
    ]
