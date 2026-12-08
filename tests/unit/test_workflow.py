"""Unit tests for synthesis citation validation, safety checks, and fallback."""

from backend.app.adapters.llm import build_demo_synthesis, validate_synthesis_claims
from backend.app.schemas import CitationClaim, RetrievedPassage, SynthesisOutput


def test_citation_validation_flags_unsupported_claim():
    passages = [
        RetrievedPassage(
            chunk_id="chunk-1",
            document_id="doc-1",
            patient_id="pat-1",
            source_type="patient_record",
            section="laboratory_results",
            locator="page:1",
            content="Hemoglobin A1c: 6.4 %",
            score=0.03,
            retrieval_channels=["dense", "bm25"],
        )
    ]
    synthesis = SynthesisOutput(
        summary_text="Summary with an unsupported statement.",
        claims=[
            CitationClaim(
                claim="Valid cited lab value.",
                source_id="doc-1",
                source_type="patient_record",
                locator="page:1",
                supported=True,
            ),
            CitationClaim(
                claim="Fabricated claim without valid source.",
                source_id="nonexistent-doc",
                source_type="patient_record",
                locator="page:99",
                supported=True,
            ),
        ],
        uncertainties=[],
        unsupported_claims=[],
        model_mode="demo",
        adapter_name="test",
    )
    errors, review_required = validate_synthesis_claims(
        synthesis, evidence_ids={"ev-1"}, passages=passages
    )
    assert "unsupported_claims_present" in errors
    assert review_required is True
    assert synthesis.claims[1].supported is False
    assert "Fabricated claim without valid source." in synthesis.unsupported_claims


def test_clinical_boundary_violation_flagged():
    synthesis = SynthesisOutput(
        summary_text="You have diabetes and should start medication immediately.",
        claims=[],
        uncertainties=[],
        unsupported_claims=[],
        model_mode="live",
        adapter_name="test",
    )
    errors, review_required = validate_synthesis_claims(synthesis, set(), [])
    assert "clinical_boundary_violation_detected" in errors
    assert review_required is True


def test_demo_synthesis_when_no_evidence():
    out = build_demo_synthesis(query="Check labs", evidence_items=[], passages=[])
    assert out.model_mode == "demo"
    assert out.uncertainties
