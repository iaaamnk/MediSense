# MediSense AI — Evaluation Report

All metrics below were measured directly by executing `python -m backend.app.evaluation.benchmark` on the repository's synthetic evaluation set (`synthetic_eval_v1`).

## Test Environment & Dataset

- **Python:** `3.12.10` on `Windows-11-10.0.26200-SP0`
- **Dataset (`synthetic_eval_v1`):** 3 synthetic multi-section PDFs (8 structured lab/vital findings) and 6 targeted clinical queries.
- **Mode:** `MODEL_MODE=demo`, `EMBEDDING_BACKEND=hash` (128-dim deterministic feature-hashing n-gram embeddings), `RRF_K=60`, `RAG_TOP_K=3`.

## Measured Results

### 1. Document Extraction & Content-Addressed Caching

| Metric | Measured Value |
| --- | --- |
| Field-level Precision | `1.0000` (8 / 8) |
| Field-level Recall | `1.0000` (8 / 8) |
| Field-level F1 | `1.0000` |
| Exact Unit & Value Match Rate | `1.0000` |
| Cold PDF Extraction Latency (P50) | `3.30 ms` |
| Cached Repeat Extraction Latency (P50) | `1.40 ms` |

### 2. Hybrid RAG Comparative Experiment (Dense vs BM25 vs Hybrid RRF)

| Retrieval Mode | Recall@3 | MRR | P50 Latency | P95 Latency |
| --- | --- | --- | --- | --- |
| Dense Only (`hash`) | `0.8333` | `0.5000` | `2.48 ms` | `7.96 ms` |
| BM25 Only (`BM25Okapi`) | `1.0000` | `0.6667` | `2.81 ms` | `3.26 ms` |
| **Hybrid RRF (`rrf_k=60`)** | **`1.0000`** | `0.5833` | **`2.10 ms`** | **`2.31 ms`** |

**Observation:** On exact medical biomarker terminology (e.g., `Hemoglobin A1c`, `Serum Potassium`), sparse BM25 outperformed hash-based dense vectors in MRR (`0.6667` vs `0.5000`), while Hybrid RRF recovered the missed dense query to reach `1.0000` Recall@3 without adding a separate neural reranker.

### 3. Citations & Process Footprint

- **Demo Synthesis Claims Generated:** `2`
- **Unsupported Claims:** `0`
- **Citation Validation Errors:** `[]` (none)
- **Measured Process RSS Memory:** `111.45 MB`

## Known Limitations

1. **Small Synthetic Benchmark:** `synthetic_eval_v1` contains 3 clean text-based PDFs and 6 queries; it does not measure real-world scanned OCR noise or clinical paraphrase variation.
2. **Hash Embeddings Baseline:** The default `hash` embedding backend captures lexical/trigram overlap rather than deep semantic synonyms; benchmarking `sentence-transformers/all-MiniLM-L6-v2` on paraphrased queries is recommended before enabling semantic reranking.
3. **Experimental Image/Audio Paths:** In zero-budget demo mode, `VisionAdapter` and `AudioAdapter` perform file/header/dimension/duration validation and preprocessing without running live VLM or Whisper weights.

---

## 4. Clinical Trial Discovery & Eligibility Benchmark (`offline_demo_trials_v1`)

Measured via `python -m backend.app.evaluation.trial_benchmark` across 22 normalized synthetic clinical trials, 3 clinical queries, and 6 ground-truth eligibility test cases:

| Retrieval Mode | Recall@20 | Precision@20 | MRR | nDCG@20 |
| --- | ---: | ---: | ---: | ---: |
| BM25 Only | `1.0000` | `0.4431` | `1.0000` | `0.8881` |
| Dense Only (`hash`) | `1.0000` | `0.2500` | `1.0000` | `0.9225` |
| **Hybrid RRF** | **`1.0000`** | `0.2500` | **`1.0000`** | **`0.8901`** |
| Hybrid + Eligibility Rerank (sample) | `1.0000` | — | — | `0.8891` |

- **Eligibility Classification Accuracy:** `1.0000` (6 / 6)
- **False-Eligible Rate:** `0.0000` (0 ineligible trials promoted to `Potentially eligible`)

