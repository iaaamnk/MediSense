"""PDF ingestion, validation, PyMuPDF text extraction, OCR fallback, and lab parsing."""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pymupdf
from fastapi import HTTPException, status
from PIL import Image

from backend.app.config import Settings
from backend.app.schemas import ParsedLabFinding

EXTRACTOR_NAME = "medisense_pdf_extractor"
EXTRACTOR_VERSION = "1.0.0"
MIN_EMBEDDED_CHARS_PER_PAGE = 40

_ALLOWED_UNITS = {
    "%",
    "g/dl",
    "mg/dl",
    "mmol/l",
    "u/l",
    "iu/l",
    "miu/l",
    "ng/ml",
    "pg/ml",
    "x10^9/l",
    "x10^12/l",
    "k/ul",
    "m/ul",
    "mmhg",
    "bpm",
    "c",
    "f",
    "kg",
    "cm",
    "meq/l",
    "fl",
    "pg",
}

_LAB_COLON_RE = re.compile(
    r"^(?P<name>[A-Za-z][A-Za-z0-9\s/\-()]{1,48}?)\s*[:=]\s*"
    r"(?P<value>-?\d+(?:\.\d+)?)\s*"
    r"(?P<unit>[A-Za-z%/^0-9]+)?\s*"
    r"(?:\((?:Ref|Reference|Normal)?\s*:?\s*(?P<ref>[^)]+)\))?\s*"
    r"(?:\[(?P<date>[^\]]+)\])?$",
    re.IGNORECASE,
)

_LAB_PIPE_RE = re.compile(
    r"^(?P<name>[A-Za-z][A-Za-z0-9\s/\-()]{1,48}?)\s*\|\s*"
    r"(?P<value>-?\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-z%/^0-9]+)?\s*"
    r"(?:\|\s*(?P<ref>[^|]+))?"
    r"(?:\|\s*(?P<date>[^|]+))?$"
)

_SECTION_RE = re.compile(
    r"^(laboratory\s+results|lab\s+panel|vital\s+signs|vitals|clinical\s+notes|assessment|"
    r"medications|imaging\s+summary|consultation\s+summary)\s*:?$",
    re.IGNORECASE,
)

_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_SLASH_DATE_RE = re.compile(r"\b(\d{1,2}/\d{1,2}/\d{2,4})\b")


@dataclass
class PageText:
    page_number: int
    text: str
    method: str  # pymupdf_text | ocr
    ocr_unavailable: bool = False


@dataclass
class PdfExtractionResult:
    content_hash: str
    storage_key: str
    size_bytes: int
    page_count: int
    pages: list[PageText]
    findings: list[ParsedLabFinding]
    quality_flags: list[str]
    cache_hit: bool
    duration_ms: float


def validate_pdf_upload(
    filename: str,
    content_type: str | None,
    payload: bytes,
    settings: Settings,
) -> None:
    """Validate file extension, MIME type, magic signature, byte size, and PDF page limit."""
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file extension; only .pdf is allowed for PDF uploads",
        )
    if content_type and content_type.lower() not in {
        "application/pdf",
        "application/octet-stream",
    }:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported MIME type: {content_type}",
        )
    if not payload:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty file uploaded")
    if len(payload) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds {settings.max_upload_mb} MB limit",
        )
    if not payload.lstrip().startswith(b"%PDF-"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid PDF file signature",
        )
    try:
        with pymupdf.open(stream=payload, filetype="pdf") as doc:
            if doc.page_count == 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="PDF contains zero pages",
                )
            if doc.page_count > settings.max_pdf_pages:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"PDF exceeds maximum allowed {settings.max_pdf_pages} pages",
                )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed or unreadable PDF document",
        ) from exc


def store_upload_bytes(payload: bytes, extension: str, settings: Settings) -> tuple[str, str]:
    """Store uploaded bytes outside web root with randomized key and return (key, sha256)."""
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    storage_key = f"{uuid4().hex}{extension.lower()}"
    target_path = settings.upload_dir / storage_key
    target_path.write_bytes(payload)
    content_hash = hashlib.sha256(payload).hexdigest()
    return storage_key, content_hash


def _try_ocr_page(page: pymupdf.Page) -> tuple[str, bool]:
    """Attempt OCR on a single rendered PDF page if pytesseract is available."""
    try:
        import pytesseract
    except ImportError:
        return "", True

    pix = page.get_pixmap(dpi=150)
    mode = "RGB" if pix.n < 4 else "RGBA"
    image = Image.frombytes(mode, [pix.width, pix.height], pix.samples)
    try:
        text = pytesseract.image_to_string(image)
        return text.strip(), False
    except Exception:
        return "", True


def parse_observed_date(raw_date: str | None) -> tuple[datetime | None, list[str]]:
    """Parse unambiguous ISO dates; flag slash/ambiguous dates without guessing."""
    if not raw_date:
        return None, []
    iso_match = _ISO_DATE_RE.search(raw_date)
    if iso_match:
        try:
            dt = datetime.strptime(iso_match.group(1), "%Y-%m-%d").replace(tzinfo=UTC)
            return dt, []
        except ValueError:
            return None, ["ambiguous_date"]
    if _SLASH_DATE_RE.search(raw_date):
        return None, ["ambiguous_date"]
    return None, ["ambiguous_date"]


def check_finding_quality(finding: ParsedLabFinding) -> list[str]:
    """Validate unit, reference range, and date without mutating raw source values."""
    flags: list[str] = []
    if finding.extraction_method == "ocr":
        flags.append("ocr_extracted")
    if not finding.unit:
        flags.append("missing_unit")
    elif finding.unit.lower() not in _ALLOWED_UNITS:
        flags.append("unrecognized_unit")

    _, date_flags = parse_observed_date(finding.observed_date_raw)
    flags.extend(date_flags)

    if finding.numeric_value is not None and finding.reference_range:
        range_match = re.match(
            r"^\s*(-?\d+(?:\.\d+)?)\s*[-–to]+\s*(-?\d+(?:\.\d+)?)",
            finding.reference_range.strip(),
        )
        if range_match:
            low = float(range_match.group(1))
            high = float(range_match.group(2))
            if finding.numeric_value < low or finding.numeric_value > high:
                flags.append("out_of_reference_range")
    return sorted(set(flags))


def parse_findings_from_pages(pages: list[PageText]) -> list[ParsedLabFinding]:
    """Deterministically parse lab values and clinical rows from extracted page text."""
    findings: list[ParsedLabFinding] = []
    for page in pages:
        current_section = "general"
        page_date_match = _ISO_DATE_RE.search(page.text)
        default_page_date = page_date_match.group(1) if page_date_match else None

        for raw_line in page.text.splitlines():
            line = " ".join(raw_line.split())
            if not line:
                continue
            if _SECTION_RE.match(line):
                current_section = line.rstrip(":").strip().lower().replace(" ", "_")
                continue

            match = _LAB_COLON_RE.match(line) or _LAB_PIPE_RE.match(line)
            if not match:
                continue

            name = match.group("name").strip()
            if name.lower() in {"age", "patient age", "sex", "gender"}:
                continue
            raw_val = match.group("value").strip()
            unit = match.group("unit").strip() if match.group("unit") else None
            ref = match.group("ref").strip() if match.group("ref") else None
            date_raw = match.group("date").strip() if match.group("date") else default_page_date

            try:
                numeric_val = float(raw_val)
            except ValueError:
                numeric_val = None

            findings.append(
                ParsedLabFinding(
                    test_name=name,
                    raw_value=raw_val,
                    numeric_value=numeric_val,
                    unit=unit,
                    observed_date_raw=date_raw,
                    reference_range=ref,
                    extraction_method=(
                        "ocr" if page.method == "ocr" else "pymupdf_text"
                    ),
                    source_page=page.page_number,
                    section=current_section,
                )
            )
    return findings


def _cache_path(content_hash: str, settings: Settings) -> Path:
    return settings.cache_dir / f"pdf_{content_hash}_{EXTRACTOR_VERSION}.json"


def _load_cached_extraction(content_hash: str, settings: Settings) -> dict[str, Any] | None:
    path = _cache_path(content_hash, settings)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _save_cached_extraction(
    content_hash: str, data: dict[str, Any], settings: Settings
) -> None:
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    _cache_path(content_hash, settings).write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )


def extract_pdf_document(
    payload: bytes,
    filename: str,
    content_type: str | None,
    settings: Settings,
    *,
    ocr_fn: Any = None,
) -> PdfExtractionResult:
    """Validate, store, extract text/OCR per page, parse findings, and cache by content hash."""
    start = time.perf_counter()
    validate_pdf_upload(filename, content_type, payload, settings)
    storage_key, content_hash = store_upload_bytes(payload, ".pdf", settings)

    cached = _load_cached_extraction(content_hash, settings)
    if cached is not None:
        pages = [PageText(**p) for p in cached["pages"]]
        findings = [ParsedLabFinding(**f) for f in cached["findings"]]
        elapsed = round((time.perf_counter() - start) * 1000, 2)
        return PdfExtractionResult(
            content_hash=content_hash,
            storage_key=storage_key,
            size_bytes=len(payload),
            page_count=cached["page_count"],
            pages=pages,
            findings=findings,
            quality_flags=cached["quality_flags"],
            cache_hit=True,
            duration_ms=elapsed,
        )

    ocr_callable = ocr_fn or _try_ocr_page
    pages: list[PageText] = []
    doc_flags: set[str] = set()

    with pymupdf.open(stream=payload, filetype="pdf") as doc:
        page_count = doc.page_count
        for idx, page in enumerate(doc, start=1):
            raw_text = (page.get_text("text") or "").strip()
            non_ws = len(re.sub(r"\s+", "", raw_text))
            if non_ws >= MIN_EMBEDDED_CHARS_PER_PAGE:
                pages.append(PageText(page_number=idx, text=raw_text, method="pymupdf_text"))
            else:
                doc_flags.add("low_text_ocr_needed")
                ocr_text, unavailable = ocr_callable(page)
                if unavailable:
                    doc_flags.add("ocr_unavailable")
                pages.append(
                    PageText(
                        page_number=idx,
                        text=ocr_text or raw_text,
                        method="ocr",
                        ocr_unavailable=unavailable,
                    )
                )

    findings = parse_findings_from_pages(pages)
    if not findings:
        doc_flags.add("no_structured_lab_findings_detected")

    quality_flags = sorted(doc_flags)
    _save_cached_extraction(
        content_hash,
        {
            "page_count": page_count,
            "pages": [
                {
                    "page_number": p.page_number,
                    "text": p.text,
                    "method": p.method,
                    "ocr_unavailable": p.ocr_unavailable,
                }
                for p in pages
            ],
            "findings": [f.model_dump() for f in findings],
            "quality_flags": quality_flags,
        },
        settings,
    )

    elapsed = round((time.perf_counter() - start) * 1000, 2)
    return PdfExtractionResult(
        content_hash=content_hash,
        storage_key=storage_key,
        size_bytes=len(payload),
        page_count=page_count,
        pages=pages,
        findings=findings,
        quality_flags=quality_flags,
        cache_hit=False,
        duration_ms=elapsed,
    )
