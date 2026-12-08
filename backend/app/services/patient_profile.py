"""Normalized PatientProfile construction from authorized MediSense evidence."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import DocumentChunk, ExtractedEvidence
from backend.app.schemas import PatientAttributeSchema, PatientProfileSchema

_AGE_RE = re.compile(r"\b(?:age|patient\s+age)\s*[:=]\s*(\d{1,3})\s*(?:years?|yrs?|y)?\b", re.I)
_SEX_RE = re.compile(r"\b(?:sex|gender)\s*[:=]\s*(male|female|man|woman)\b", re.I)
_DIAG_RE = re.compile(
    r"^(?:diagnosis|documented\s+diagnosis|condition|medical\s+history|comorbidity)\s*[:=]\s*(.+)$",
    re.I,
)
_MED_RE = re.compile(r"^(?:medication|medications|current\s+medications?)\s*[:=]\s*(.+)$", re.I)
_PROC_RE = re.compile(r"^(?:procedure|procedures|prior\s+procedures?)\s*[:=]\s*(.+)$", re.I)
_TREAT_RE = re.compile(r"^(?:treatment|prior\s+treatment|therapy)\s*[:=]\s*(.+)$", re.I)
_SMOKING_RE = re.compile(r"^(?:smoking|smoking\s+history|tobacco)\s*[:=]\s*(.+)$", re.I)
_PREG_RE = re.compile(r"^(?:pregnancy|pregnant)\s*[:=]\s*(.+)$", re.I)


def _normalize_sex(raw: str) -> str:
    low = raw.strip().lower()
    if low in {"male", "man", "m"}:
        return "MALE"
    if low in {"female", "woman", "f"}:
        return "FEMALE"
    return raw.strip().upper()


async def build_normalized_patient_profile(
    db: AsyncSession,
    *,
    patient_id: str,
) -> PatientProfileSchema:
    """Build a normalized PatientProfileSchema strictly from authorized patient records.

    Safety invariants:
    - Never infer diagnoses from isolated laboratory values.
    - Never convert missing information into negative findings.
    """
    ev_rows = (
        await db.execute(
            select(ExtractedEvidence)
            .where(
                ExtractedEvidence.patient_id == patient_id,
                ExtractedEvidence.review_status != "rejected",
            )
            .order_by(
                ExtractedEvidence.observed_at.asc().nulls_last(),
                ExtractedEvidence.extracted_at.asc(),
            )
        )
    ).scalars().all()

    chunk_rows = (
        await db.execute(
            select(DocumentChunk).where(
                DocumentChunk.source_type == "patient_record",
                DocumentChunk.patient_id == patient_id,
            )
        )
    ).scalars().all()

    age_attr: PatientAttributeSchema | None = None
    sex_attr: PatientAttributeSchema | None = None
    conditions: list[PatientAttributeSchema] = []
    labs: list[PatientAttributeSchema] = []
    medications: list[PatientAttributeSchema] = []
    treatments: list[PatientAttributeSchema] = []
    comorbidities: list[PatientAttributeSchema] = []
    procedures: list[PatientAttributeSchema] = []
    source_ids: list[str] = []
    timestamps: list[datetime] = []
    explicit_flags: set[str] = set()

    for ev in ev_rows:
        source_ids.append(ev.id)
        if ev.observed_at is not None:
            timestamps.append(ev.observed_at)
        val = ev.value_json or {}
        conf = 0.95 if ev.review_status in {"approved", "corrected"} else 0.8

        if ev.kind == "lab_finding" and "test_name" in val:
            norm_val = val.get("numeric_value")
            if norm_val is None:
                norm_val = val.get("raw_value")
            labs.append(
                PatientAttributeSchema(
                    name=str(val["test_name"]),
                    extracted_value=val.get("raw_value"),
                    normalized_value=norm_val,
                    unit=val.get("unit"),
                    source_evidence_id=ev.id,
                    source_document_id=ev.document_id,
                    confidence=conf,
                    observed_at=ev.observed_at,
                    verification_status=ev.review_status,
                )
            )
        elif ev.kind == "demographics":
            if val.get("age_years") is not None:
                age_attr = PatientAttributeSchema(
                    name="age",
                    extracted_value=val["age_years"],
                    normalized_value=float(val["age_years"]),
                    unit="years",
                    source_evidence_id=ev.id,
                    source_document_id=ev.document_id,
                    confidence=conf,
                    observed_at=ev.observed_at,
                    verification_status=ev.review_status,
                )
            if val.get("sex"):
                sex_attr = PatientAttributeSchema(
                    name="sex",
                    extracted_value=val["sex"],
                    normalized_value=_normalize_sex(str(val["sex"])),
                    unit=None,
                    source_evidence_id=ev.id,
                    source_document_id=ev.document_id,
                    confidence=conf,
                    observed_at=ev.observed_at,
                    verification_status=ev.review_status,
                )
        elif ev.kind in {"diagnosis", "condition"} and val.get("name"):
            conditions.append(
                PatientAttributeSchema(
                    name=str(val["name"]),
                    extracted_value=val["name"],
                    normalized_value=str(val["name"]).strip().lower(),
                    source_evidence_id=ev.id,
                    source_document_id=ev.document_id,
                    confidence=conf,
                    observed_at=ev.observed_at,
                    verification_status=ev.review_status,
                )
            )

    # Extract only explicitly documented demographics/diagnoses/medications from patient chunks
    seen_conds = {str(c.normalized_value) for c in conditions}
    seen_meds: set[str] = set()
    for ch in chunk_rows:
        for raw_line in ch.content.splitlines():
            line = " ".join(raw_line.split())
            if not line:
                continue
            if age_attr is None:
                m_age = _AGE_RE.search(line)
                if m_age:
                    age_val = int(m_age.group(1))
                    age_attr = PatientAttributeSchema(
                        name="age",
                        extracted_value=m_age.group(1),
                        normalized_value=float(age_val),
                        unit="years",
                        source_evidence_id=ch.id,
                        source_document_id=ch.document_id,
                        confidence=0.85,
                        verification_status="unreviewed",
                    )
            if sex_attr is None:
                m_sex = _SEX_RE.search(line)
                if m_sex:
                    sex_attr = PatientAttributeSchema(
                        name="sex",
                        extracted_value=m_sex.group(1),
                        normalized_value=_normalize_sex(m_sex.group(1)),
                        source_evidence_id=ch.id,
                        source_document_id=ch.document_id,
                        confidence=0.85,
                        verification_status="unreviewed",
                    )
            m_diag = _DIAG_RE.match(line)
            if m_diag:
                for part in re.split(r"[,;]", m_diag.group(1)):
                    clean = part.strip()
                    if clean and clean.lower() not in seen_conds:
                        seen_conds.add(clean.lower())
                        conditions.append(
                            PatientAttributeSchema(
                                name=clean,
                                extracted_value=clean,
                                normalized_value=clean.lower(),
                                source_evidence_id=ch.id,
                                source_document_id=ch.document_id,
                                confidence=0.85,
                                verification_status="unreviewed",
                            )
                        )
            m_med = _MED_RE.match(line)
            if m_med:
                for part in re.split(r"[,;]", m_med.group(1)):
                    clean = part.strip()
                    if clean and clean.lower() not in seen_meds:
                        seen_meds.add(clean.lower())
                        medications.append(
                            PatientAttributeSchema(
                                name=clean,
                                extracted_value=clean,
                                normalized_value=clean.lower(),
                                source_evidence_id=ch.id,
                                source_document_id=ch.document_id,
                                confidence=0.85,
                                verification_status="unreviewed",
                            )
                        )
            m_proc = _PROC_RE.match(line)
            if m_proc:
                clean = m_proc.group(1).strip()
                if clean:
                    procedures.append(
                        PatientAttributeSchema(
                            name=clean,
                            extracted_value=clean,
                            normalized_value=clean.lower(),
                            source_evidence_id=ch.id,
                            source_document_id=ch.document_id,
                            confidence=0.8,
                            verification_status="unreviewed",
                        )
                    )
            m_treat = _TREAT_RE.match(line)
            if m_treat:
                clean = m_treat.group(1).strip()
                if clean:
                    treatments.append(
                        PatientAttributeSchema(
                            name=clean,
                            extracted_value=clean,
                            normalized_value=clean.lower(),
                            source_evidence_id=ch.id,
                            source_document_id=ch.document_id,
                            confidence=0.8,
                            verification_status="unreviewed",
                        )
                    )
            if _SMOKING_RE.match(line):
                explicit_flags.add("smoking_history")
            if _PREG_RE.match(line):
                explicit_flags.add("pregnancy_status")

    missing_indicators: list[str] = []
    if age_attr is None:
        missing_indicators.append("age_unknown")
    if sex_attr is None:
        missing_indicators.append("sex_unknown")
    if not conditions:
        missing_indicators.append("documented_diagnoses_unknown")
    if "smoking_history" not in explicit_flags:
        missing_indicators.append("smoking_history_unknown")
    if "pregnancy_status" not in explicit_flags:
        missing_indicators.append("pregnancy_status_unknown")

    version_seed = "|".join(f"{ev.id}:{ev.version}" for ev in ev_rows) + "|" + str(len(chunk_rows))
    profile_version = hashlib.sha256(version_seed.encode()).hexdigest()[:16]

    return PatientProfileSchema(
        patient_id=patient_id,
        profile_version=profile_version,
        age_years=age_attr,
        sex=sex_attr,
        documented_conditions=conditions,
        laboratory_findings=labs,
        medications=medications,
        treatments=treatments,
        comorbidities=comorbidities,
        procedures=procedures,
        evidence_source_ids=source_ids,
        evidence_timestamps=timestamps,
        missing_indicators=missing_indicators,
    )
