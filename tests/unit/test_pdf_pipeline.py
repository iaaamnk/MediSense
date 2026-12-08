"""Unit tests for PDF validation, PyMuPDF extraction, OCR fallback, and lab parsing."""

import pymupdf
import pytest
from fastapi import HTTPException

from backend.app.config import Settings
from backend.app.services.pdf_pipeline import (
    check_finding_quality,
    extract_pdf_document,
    validate_pdf_upload,
)


def make_synthetic_pdf(pages_text: list[str]) -> bytes:
    """Create a real synthetic PDF in memory using PyMuPDF."""
    doc = pymupdf.open()
    for text in pages_text:
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), text, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


def test_extract_text_pdf_and_lab_findings(test_settings: Settings):
    pdf_bytes = make_synthetic_pdf(
        [
            (
                "Laboratory Results\n"
                "Hemoglobin A1c: 6.4 % (Ref: 4.0-5.6) [2026-10-14]\n"
                "Fasting Glucose: 118 mg/dL (Ref: 70-99) [2026-10-14]\n"
                "Potassium: 4.2 mEq/L (Ref: 3.5-5.1) [10/14/2026]\n"
            ),
            (
                "Vital Signs\n"
                "Systolic BP: 132 mmHg (Ref: 90-120) [2026-10-14]\n"
            ),
        ]
    )
    result = extract_pdf_document(
        payload=pdf_bytes,
        filename="synthetic_labs.pdf",
        content_type="application/pdf",
        settings=test_settings,
    )
    assert result.page_count == 2
    assert result.cache_hit is False
    assert len(result.findings) == 4

    hba1c = result.findings[0]
    assert hba1c.test_name == "Hemoglobin A1c"
    assert hba1c.numeric_value == 6.4
    assert hba1c.unit == "%"
    assert hba1c.source_page == 1
    assert hba1c.section == "laboratory_results"
    assert "out_of_reference_range" in check_finding_quality(hba1c)

    potassium = result.findings[2]
    assert potassium.observed_date_raw == "10/14/2026"
    assert "ambiguous_date" in check_finding_quality(potassium)

    bp = result.findings[3]
    assert bp.source_page == 2
    assert bp.section == "vital_signs"

    # Second call with identical bytes hits content-addressed cache
    cached_result = extract_pdf_document(
        payload=pdf_bytes,
        filename="synthetic_labs.pdf",
        content_type="application/pdf",
        settings=test_settings,
    )
    assert cached_result.cache_hit is True
    assert len(cached_result.findings) == 4


def test_ocr_fallback_triggered_for_low_text_page(test_settings: Settings):
    pdf_bytes = make_synthetic_pdf([""])  # blank/image-only page with <40 chars

    def fake_ocr(_page):
        return "Hemoglobin A1c: 5.9 % (Ref: 4.0-5.6) [2026-09-01]", False

    result = extract_pdf_document(
        payload=pdf_bytes,
        filename="scanned_lab.pdf",
        content_type="application/pdf",
        settings=test_settings,
        ocr_fn=fake_ocr,
    )
    assert "low_text_ocr_needed" in result.quality_flags
    assert result.pages[0].method == "ocr"
    assert len(result.findings) == 1
    assert result.findings[0].extraction_method == "ocr"
    assert "ocr_extracted" in check_finding_quality(result.findings[0])


def test_ocr_unavailable_flagged_gracefully(test_settings: Settings):
    pdf_bytes = make_synthetic_pdf([""])

    def missing_ocr(_page):
        return "", True

    result = extract_pdf_document(
        payload=pdf_bytes,
        filename="scanned_no_ocr.pdf",
        content_type="application/pdf",
        settings=test_settings,
        ocr_fn=missing_ocr,
    )
    assert "low_text_ocr_needed" in result.quality_flags
    assert "ocr_unavailable" in result.quality_flags


def test_invalid_pdf_uploads_rejected(test_settings: Settings):
    with pytest.raises(HTTPException) as exc1:
        validate_pdf_upload("bad.txt", "text/plain", b"%PDF-1.4", test_settings)
    assert exc1.value.status_code == 400

    with pytest.raises(HTTPException) as exc2:
        validate_pdf_upload("fake.pdf", "application/pdf", b"NOT_A_PDF", test_settings)
    assert exc2.value.status_code == 400

    tiny_settings = test_settings.model_copy(update={"max_pdf_pages": 1})
    two_page_pdf = make_synthetic_pdf(["Page one", "Page two"])
    with pytest.raises(HTTPException) as exc3:
        validate_pdf_upload("two_pages.pdf", "application/pdf", two_page_pdf, tiny_settings)
    assert exc3.value.status_code == 400
