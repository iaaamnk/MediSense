"""Section/lab-row aware chunking, indexing, and Hybrid RAG (Dense + BM25 + RRF)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Literal

import numpy as np
from rank_bm25 import BM25Okapi
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings
from backend.app.models import DocumentChunk
from backend.app.schemas import RetrievedPassage, SourceType
from backend.app.security import sanitize_untrusted_text
from backend.app.services.embeddings import EmbeddingAdapter, tokenize_for_rag
from backend.app.services.pdf_pipeline import PageText
from backend.app.services.reference_corpus import (
    MEDICAL_REFERENCE_PASSAGES,
    REFERENCE_CORPUS_VERSION,
)

_HEADING_RE = re.compile(
    r"^(laboratory\s+results|lab\s+panel|vital\s+signs|vitals|clinical\s+notes|assessment|"
    r"medications|imaging\s+summary|consultation\s+summary)\s*:?$",
    re.IGNORECASE,
)


@dataclass
class TextChunk:
    section: str
    page_or_locator: str
    content: str
    content_hash: str


def chunk_pages_preserving_rows(pages: list[PageText], max_chars: int = 500) -> list[TextChunk]:
    """Chunk pages by section headings while keeping individual lab/table lines intact."""
    chunks: list[TextChunk] = []
    for page in pages:
        current_section = "general"
        buffer: list[str] = []
        buffer_len = 0

        def flush_buffer(section_name: str, page_num: int) -> None:
            nonlocal buffer, buffer_len
            if not buffer:
                return
            text = "\n".join(buffer).strip()
            if text:
                chunks.append(
                    TextChunk(
                        section=section_name,
                        page_or_locator=f"page:{page_num}",
                        content=text,
                        content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    )
                )
            buffer = []
            buffer_len = 0

        for raw_line in page.text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if _HEADING_RE.match(line):
                flush_buffer(current_section, page.page_number)
                current_section = line.rstrip(":").strip().lower().replace(" ", "_")
                buffer.append(line)
                buffer_len += len(line)
                continue

            if buffer and buffer_len + len(line) + 1 > max_chars:
                flush_buffer(current_section, page.page_number)
            buffer.append(line)
            buffer_len += len(line) + 1

        flush_buffer(current_section, page.page_number)
    return chunks


async def index_patient_chunks(
    db: AsyncSession,
    *,
    user_id: str,
    patient_id: str,
    document_id: str,
    pages: list[PageText],
    settings: Settings,
) -> int:
    """Chunk extracted pages, embed with cache, and persist authorized patient chunks."""
    chunks = chunk_pages_preserving_rows(pages)
    if not chunks:
        return 0
    adapter = EmbeddingAdapter(settings)
    for chunk in chunks:
        vec, _ = adapter.embed_text(chunk.content, chunk.content_hash)
        db.add(
            DocumentChunk(
                user_id=user_id,
                patient_id=patient_id,
                document_id=document_id,
                source_type="patient_record",
                section=chunk.section,
                page_or_locator=chunk.page_or_locator,
                content=chunk.content,
                content_hash=chunk.content_hash,
                embedding_model=adapter.model_identifier,
                embedding_json=vec,
                version=1,
            )
        )
    await db.flush()
    return len(chunks)


async def ensure_reference_corpus_indexed(db: AsyncSession, settings: Settings) -> None:
    """Seed the approved versioned medical-reference corpus if not yet indexed."""
    existing = await db.execute(
        select(DocumentChunk.id).where(DocumentChunk.source_type == "medical_reference").limit(1)
    )
    if existing.scalar_one_or_none() is not None:
        return

    adapter = EmbeddingAdapter(settings)
    for item in MEDICAL_REFERENCE_PASSAGES:
        content = item["content"]
        c_hash = hashlib.sha256(
            f"{REFERENCE_CORPUS_VERSION}:{content}".encode()
        ).hexdigest()
        vec, _ = adapter.embed_text(content, c_hash)
        db.add(
            DocumentChunk(
                user_id="system",
                patient_id=None,
                document_id=item["document_id"],
                source_type="medical_reference",
                section=item["section"],
                page_or_locator=item["locator"],
                content=content,
                content_hash=c_hash,
                embedding_model=adapter.model_identifier,
                embedding_json=vec,
                version=1,
            )
        )
    await db.flush()


def reciprocal_rank_fusion(
    dense_ranked_ids: list[str],
    bm25_ranked_ids: list[str],
    *,
    rrf_k: int = 60,
    mode: Literal["hybrid", "dense", "bm25"] = "hybrid",
) -> dict[str, tuple[float, list[str]]]:
    """Combine dense and sparse rank lists using Reciprocal Rank Fusion."""
    scores: dict[str, float] = {}
    channels: dict[str, list[str]] = {}

    if mode in ("hybrid", "dense"):
        for rank, chunk_id in enumerate(dense_ranked_ids, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + (1.0 / (rrf_k + rank))
            channels.setdefault(chunk_id, []).append("dense")

    if mode in ("hybrid", "bm25"):
        for rank, chunk_id in enumerate(bm25_ranked_ids, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + (1.0 / (rrf_k + rank))
            channels.setdefault(chunk_id, []).append("bm25")

    return {cid: (round(score, 6), channels[cid]) for cid, score in scores.items()}


def rank_candidates_hybrid(
    query: str,
    candidates: list[DocumentChunk],
    query_vec: list[float],
    *,
    top_k: int,
    rrf_k: int,
    mode: Literal["hybrid", "dense", "bm25"] = "hybrid",
) -> list[RetrievedPassage]:
    """Run dense cosine similarity + BM25 independently over pre-filtered chunks and fuse."""
    if not candidates:
        return []

    q_arr = np.array(query_vec, dtype=np.float32)
    q_norm = float(np.linalg.norm(q_arr))
    dense_scores: list[tuple[str, float]] = []
    for chunk in candidates:
        c_arr = np.array(chunk.embedding_json, dtype=np.float32)
        c_norm = float(np.linalg.norm(c_arr))
        if q_norm > 0 and c_norm > 0 and len(c_arr) == len(q_arr):
            sim = float(np.dot(q_arr, c_arr) / (q_norm * c_norm))
        else:
            sim = 0.0
        dense_scores.append((chunk.id, sim))
    dense_scores.sort(key=lambda pair: pair[1], reverse=True)
    dense_ranked = [cid for cid, _ in dense_scores]

    tokenized_corpus = [tokenize_for_rag(c.content) or ["empty"] for c in candidates]
    bm25 = BM25Okapi(tokenized_corpus)
    q_tokens = tokenize_for_rag(query) or ["empty"]
    bm25_raw = bm25.get_scores(q_tokens)
    bm25_pairs = sorted(
        [(candidates[i].id, float(bm25_raw[i])) for i in range(len(candidates))],
        key=lambda pair: pair[1],
        reverse=True,
    )
    bm25_ranked = [cid for cid, score in bm25_pairs if score > 0.0] or [
        cid for cid, _ in bm25_pairs
    ]

    fused = reciprocal_rank_fusion(dense_ranked, bm25_ranked, rrf_k=rrf_k, mode=mode)
    by_id = {c.id: c for c in candidates}
    ordered_ids = sorted(fused.keys(), key=lambda cid: fused[cid][0], reverse=True)[:top_k]

    passages: list[RetrievedPassage] = []
    for cid in ordered_ids:
        chunk = by_id[cid]
        score, chans = fused[cid]
        safe_text, inj_flagged = sanitize_untrusted_text(chunk.content)
        source_type: SourceType = (
            "medical_reference"
            if chunk.source_type == "medical_reference"
            else "patient_record"
        )
        passages.append(
            RetrievedPassage(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                patient_id=chunk.patient_id,
                source_type=source_type,
                section=chunk.section,
                locator=chunk.page_or_locator,
                content=safe_text,
                score=score,
                retrieval_channels=chans,
                prompt_injection_flagged=inj_flagged,
            )
        )
    return passages


async def retrieve_authorized_passages(
    db: AsyncSession,
    *,
    patient_id: str,
    query: str,
    settings: Settings,
    top_k: int | None = None,
    include_reference: bool = True,
    mode: Literal["hybrid", "dense", "bm25"] = "hybrid",
) -> list[RetrievedPassage]:
    """Retrieve passages with strict pre-retrieval patient isolation and labeled sources."""
    if include_reference:
        await ensure_reference_corpus_indexed(db, settings)

    # Pre-filter strictly by patient_id BEFORE scoring/ranking so cross-patient data never enters
    patient_res = await db.execute(
        select(DocumentChunk).where(
            DocumentChunk.source_type == "patient_record",
            DocumentChunk.patient_id == patient_id,
        )
    )
    candidates = list(patient_res.scalars().all())

    if include_reference:
        ref_res = await db.execute(
            select(DocumentChunk).where(
                DocumentChunk.source_type == "medical_reference",
                DocumentChunk.patient_id.is_(None),
            )
        )
        candidates.extend(ref_res.scalars().all())

    if not candidates:
        return []

    adapter = EmbeddingAdapter(settings)
    query_vec, _ = adapter.embed_text(query)
    return rank_candidates_hybrid(
        query=query,
        candidates=candidates,
        query_vec=query_vec,
        top_k=top_k or settings.rag_top_k,
        rrf_k=settings.rrf_k,
        mode=mode,
    )
