"""Hybrid eligibility criteria extraction, deterministic evaluation engine, and reranker."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import ClinicalTrial, TrialEligibilityRule
from backend.app.schemas import (
    CriterionEvaluationSchema,
    OverallEligibilityType,
    ParsedEligibilityRuleSchema,
    PatientAttributeSchema,
    PatientProfileSchema,
    TrialMatchResultSchema,
)
from backend.app.services.trial_retrieval import TrialCandidateScore

PARSER_VERSION = "elig-v1.0.0"

_LAB_ALIASES: dict[str, str] = {
    "hba1c": "hemoglobin a1c",
    "hemoglobin a1c": "hemoglobin a1c",
    "a1c": "hemoglobin a1c",
    "glucose": "fasting glucose",
    "fasting glucose": "fasting glucose",
    "ldl": "ldl cholesterol",
    "ldl cholesterol": "ldl cholesterol",
    "hdl": "hdl cholesterol",
    "hdl cholesterol": "hdl cholesterol",
    "triglycerides": "triglycerides",
    "potassium": "serum potassium",
    "serum potassium": "serum potassium",
    "sbp": "systolic bp",
    "systolic bp": "systolic bp",
    "systolic blood pressure": "systolic bp",
    "dbp": "diastolic bp",
    "diastolic bp": "diastolic bp",
    "diastolic blood pressure": "diastolic bp",
    "hr": "heart rate",
    "heart rate": "heart rate",
    "resting heart rate": "heart rate",
    "tsh": "thyroid tsh",
    "thyroid tsh": "thyroid tsh",
    "egfr": "egfr",
}

_AGE_STR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(years?|yrs?|months?|mos?|days?)", re.I)
_BETWEEN_RE = re.compile(
    r"^(?P<name>[A-Za-z0-9\s\-/()]+?)\s+between\s+(?P<low>\d+(?:\.\d+)?)\s+and\s+"
    r"(?P<high>\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-z%/^0-9]+)?$",
    re.I,
)
_CMP_RE = re.compile(
    r"^(?P<name>[A-Za-z0-9\s\-/()]+?)\s*(?P<op>>=|<=|>|<|==|=)\s*"
    r"(?P<val>\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-z%/^0-9]+)?$",
    re.I,
)
_COND_RE = re.compile(
    r"^(?:documented\s+diagnosis\s+of|diagnosis\s+of|history\s+of|documented)\s+(?P<cond>.+)$",
    re.I,
)


def canonical_lab_name(name: str) -> str:
    low = " ".join(name.lower().strip().split())
    return _LAB_ALIASES.get(low, low)


def parse_age_to_years(age_str: str | None) -> float | None:
    if not age_str:
        return None
    m = _AGE_STR_RE.search(age_str)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit.startswith("year") or unit.startswith("yr"):
        return round(val, 2)
    if unit.startswith("month") or unit.startswith("mo"):
        return round(val / 12.0, 2)
    if unit.startswith("day"):
        return round(val / 365.25, 2)
    return None


def convert_numeric_unit(
    value: float, from_unit: str | None, to_unit: str | None, metric_name: str
) -> float | None:
    """Validated clinical unit conversion; returns None if units are incompatible."""
    if not from_unit or not to_unit:
        return value if from_unit == to_unit else None
    f_u = from_unit.strip().lower()
    t_u = to_unit.strip().lower()
    if f_u == t_u:
        return value
    if {f_u, t_u} == {"meq/l", "mmol/l"}:
        return value

    canon = canonical_lab_name(metric_name)
    if "glucose" in canon:
        if f_u == "mmol/l" and t_u == "mg/dl":
            return round(value * 18.0182, 2)
        if f_u == "mg/dl" and t_u == "mmol/l":
            return round(value / 18.0182, 2)
    if "cholesterol" in canon or "ldl" in canon or "hdl" in canon:
        if f_u == "mmol/l" and t_u == "mg/dl":
            return round(value * 38.67, 2)
        if f_u == "mg/dl" and t_u == "mmol/l":
            return round(value / 38.67, 2)
    if "triglyceride" in canon:
        if f_u == "mmol/l" and t_u == "mg/dl":
            return round(value * 88.57, 2)
        if f_u == "mg/dl" and t_u == "mmol/l":
            return round(value / 88.57, 2)
    return None


def _parse_criterion_line(
    line: str,
    criterion_id: str,
    criterion_type: str,
) -> ParsedEligibilityRuleSchema:
    clean = re.sub(r"^[\-\*\u2022\d.)\s]+", "", line).strip()
    clean = re.sub(r"\s*\([^)]*\)\s*$", "", clean).strip() or clean

    m_btw = _BETWEEN_RE.match(clean)
    if m_btw:
        lab = canonical_lab_name(m_btw.group("name"))
        return ParsedEligibilityRuleSchema(
            criterion_id=criterion_id,
            criterion_type=criterion_type,  # type: ignore[arg-type]
            field=f"lab:{lab}",
            operator="between",
            value=[float(m_btw.group("low")), float(m_btw.group("high"))],
            unit=m_btw.group("unit"),
            original_text=line.strip(),
            confidence=0.95,
        )

    m_cmp = _CMP_RE.match(clean)
    if m_cmp:
        op_raw = m_cmp.group("op")
        op = "==" if op_raw == "=" else op_raw
        # Normalize strict > / < cleanly onto >= / <= semantics or keep exact
        if op == ">":
            op = ">="
        elif op == "<":
            op = "<="
        lab = canonical_lab_name(m_cmp.group("name"))
        return ParsedEligibilityRuleSchema(
            criterion_id=criterion_id,
            criterion_type=criterion_type,  # type: ignore[arg-type]
            field=f"lab:{lab}",
            operator=op,  # type: ignore[arg-type]
            value=float(m_cmp.group("val")),
            unit=m_cmp.group("unit"),
            original_text=line.strip(),
            confidence=0.95,
        )

    low = clean.lower()
    if "pregnant" in low or "lactating" in low or "breastfeeding" in low:
        return ParsedEligibilityRuleSchema(
            criterion_id=criterion_id,
            criterion_type=criterion_type,  # type: ignore[arg-type]
            field="pregnancy_status",
            operator="contains",
            value="pregnant",
            original_text=line.strip(),
            confidence=0.92,
        )

    if "smoking" in low or "tobacco" in low:
        return ParsedEligibilityRuleSchema(
            criterion_id=criterion_id,
            criterion_type=criterion_type,  # type: ignore[arg-type]
            field="smoking_history",
            operator="contains",
            value="smoking",
            original_text=line.strip(),
            confidence=0.9,
        )

    if "within" in low and ("day" in low or "month" in low or "year" in low):
        return ParsedEligibilityRuleSchema(
            criterion_id=criterion_id,
            criterion_type=criterion_type,  # type: ignore[arg-type]
            field="temporal_history",
            operator="manual_review",
            value=clean,
            original_text=line.strip(),
            confidence=0.65,
        )

    m_cond = _COND_RE.match(clean)
    if m_cond:
        cond_name = m_cond.group("cond").strip().lower()
        return ParsedEligibilityRuleSchema(
            criterion_id=criterion_id,
            criterion_type=criterion_type,  # type: ignore[arg-type]
            field="condition",
            operator="contains",
            value=cond_name,
            original_text=line.strip(),
            confidence=0.88,
        )

    if len(clean.split()) <= 6:
        return ParsedEligibilityRuleSchema(
            criterion_id=criterion_id,
            criterion_type=criterion_type,  # type: ignore[arg-type]
            field="condition",
            operator="contains",
            value=clean.lower(),
            original_text=line.strip(),
            confidence=0.78,
        )

    return ParsedEligibilityRuleSchema(
        criterion_id=criterion_id,
        criterion_type=criterion_type,  # type: ignore[arg-type]
        field="complex_criterion",
        operator="manual_review",
        value=clean,
        original_text=line.strip(),
        confidence=0.5,
    )


def parse_trial_rules_deterministic(trial: ClinicalTrial) -> list[ParsedEligibilityRuleSchema]:
    """Extract structured inclusion & exclusion rules from a ClinicalTrial record."""
    rules: list[ParsedEligibilityRuleSchema] = []
    inc_idx = 1
    exc_idx = 1

    min_age = parse_age_to_years(trial.minimum_age)
    if min_age is not None:
        rules.append(
            ParsedEligibilityRuleSchema(
                criterion_id=f"INC_{inc_idx:03d}",
                criterion_type="inclusion",
                field="age",
                operator=">=",
                value=min_age,
                unit="years",
                original_text=f"Minimum Age: {trial.minimum_age}",
                confidence=0.99,
            )
        )
        inc_idx += 1

    max_age = parse_age_to_years(trial.maximum_age)
    if max_age is not None:
        rules.append(
            ParsedEligibilityRuleSchema(
                criterion_id=f"INC_{inc_idx:03d}",
                criterion_type="inclusion",
                field="age",
                operator="<=",
                value=max_age,
                unit="years",
                original_text=f"Maximum Age: {trial.maximum_age}",
                confidence=0.99,
            )
        )
        inc_idx += 1

    if trial.sex and trial.sex.upper() in {"MALE", "FEMALE"}:
        rules.append(
            ParsedEligibilityRuleSchema(
                criterion_id=f"INC_{inc_idx:03d}",
                criterion_type="inclusion",
                field="sex",
                operator="==",
                value=trial.sex.upper(),
                original_text=f"Sex Eligibility: {trial.sex}",
                confidence=0.99,
            )
        )
        inc_idx += 1

    for raw_line in trial.inclusion_criteria_text.splitlines():
        if not raw_line.strip():
            continue
        rules.append(_parse_criterion_line(raw_line, f"INC_{inc_idx:03d}", "inclusion"))
        inc_idx += 1

    for raw_line in trial.exclusion_criteria_text.splitlines():
        if not raw_line.strip():
            continue
        rules.append(_parse_criterion_line(raw_line, f"EXC_{exc_idx:03d}", "exclusion"))
        exc_idx += 1

    return rules


async def get_or_parse_trial_rules(
    db: AsyncSession, trial: ClinicalTrial
) -> list[ParsedEligibilityRuleSchema]:
    """Load cached TrialEligibilityRule rows or parse and persist deterministically."""
    existing = (
        await db.execute(
            select(TrialEligibilityRule).where(
                TrialEligibilityRule.trial_id == trial.id,
                TrialEligibilityRule.parser_version == PARSER_VERSION,
            )
        )
    ).scalars().all()

    if existing:
        return [
            ParsedEligibilityRuleSchema(
                criterion_id=r.criterion_id,
                criterion_type=r.criterion_type,  # type: ignore[arg-type]
                **r.normalized_rule,
            )
            for r in existing
        ]

    parsed = parse_trial_rules_deterministic(trial)
    for rule in parsed:
        db.add(
            TrialEligibilityRule(
                trial_id=trial.id,
                criterion_id=rule.criterion_id,
                criterion_type=rule.criterion_type,
                original_text=rule.original_text,
                normalized_rule={
                    "field": rule.field,
                    "operator": rule.operator,
                    "value": rule.value,
                    "unit": rule.unit,
                    "original_text": rule.original_text,
                    "confidence": rule.confidence,
                },
                confidence=rule.confidence,
                parser_version=PARSER_VERSION,
                review_status="needs_review" if rule.operator == "manual_review" else "parsed",
            )
        )
    await db.flush()
    return parsed


def _compare_numeric(val: float, op: str, target: Any) -> bool:
    if op == ">=":
        return val >= float(target)
    if op == "<=":
        return val <= float(target)
    if op == "==":
        return val == float(target)
    if op == "!=":
        return val != float(target)
    if op == "between" and isinstance(target, list) and len(target) == 2:
        return float(target[0]) <= val <= float(target[1])
    return False


def _evaluate_rule(
    rule: ParsedEligibilityRuleSchema,
    profile: PatientProfileSchema,
) -> CriterionEvaluationSchema:
    """Deterministically evaluate a single inclusion or exclusion rule against patient profile."""
    is_excl = rule.criterion_type == "exclusion"
    rule_dict = rule.model_dump()

    if rule.operator == "manual_review" or rule.confidence < 0.7:
        return CriterionEvaluationSchema(
            criterion_id=rule.criterion_id,
            criterion_type=rule.criterion_type,
            original_text=rule.original_text,
            normalized_rule=rule_dict,
            state="REVIEW",
            explanation=(
                "Criterion contains complex or temporal wording requiring clinician review."
            ),
            confidence=rule.confidence,
            unknown_or_review_reason="ambiguous_or_complex_criterion",
        )

    # 1. Age criterion
    if rule.field == "age":
        if profile.age_years is None:
            return CriterionEvaluationSchema(
                criterion_id=rule.criterion_id,
                criterion_type=rule.criterion_type,
                original_text=rule.original_text,
                normalized_rule=rule_dict,
                state="UNKNOWN",
                explanation="Patient age is not documented in authorized records.",
                confidence=rule.confidence,
                unknown_or_review_reason="age_missing",
            )
        age_val = float(profile.age_years.normalized_value)
        matched = _compare_numeric(age_val, rule.operator, rule.value)
        passed = (not matched) if is_excl else matched
        return CriterionEvaluationSchema(
            criterion_id=rule.criterion_id,
            criterion_type=rule.criterion_type,
            original_text=rule.original_text,
            normalized_rule=rule_dict,
            patient_attribute_used=f"age={age_val} years",
            evidence_source_id=profile.age_years.source_evidence_id,
            evidence_document_id=profile.age_years.source_document_id,
            state="PASS" if passed else "FAIL",
            explanation=(
                f"Documented age ({age_val} years) "
                f"{'satisfies' if passed else 'does not satisfy'} '{rule.original_text}'."
            ),
            confidence=min(rule.confidence, profile.age_years.confidence),
        )

    # 2. Sex criterion
    if rule.field == "sex":
        if profile.sex is None:
            return CriterionEvaluationSchema(
                criterion_id=rule.criterion_id,
                criterion_type=rule.criterion_type,
                original_text=rule.original_text,
                normalized_rule=rule_dict,
                state="UNKNOWN",
                explanation="Patient sex is not documented in authorized records.",
                confidence=rule.confidence,
                unknown_or_review_reason="sex_missing",
            )
        sex_val = str(profile.sex.normalized_value).upper()
        matched = sex_val == str(rule.value).upper()
        passed = (not matched) if is_excl else matched
        return CriterionEvaluationSchema(
            criterion_id=rule.criterion_id,
            criterion_type=rule.criterion_type,
            original_text=rule.original_text,
            normalized_rule=rule_dict,
            patient_attribute_used=f"sex={sex_val}",
            evidence_source_id=profile.sex.source_evidence_id,
            evidence_document_id=profile.sex.source_document_id,
            state="PASS" if passed else "FAIL",
            explanation=(
                f"Documented sex ({sex_val}) "
                f"{'matches' if passed else 'does not match'} '{rule.original_text}'."
            ),
            confidence=min(rule.confidence, profile.sex.confidence),
        )

    # 3. Laboratory / Vital thresholds
    if rule.field.startswith("lab:"):
        target_lab = rule.field.split(":", 1)[1]
        matching_attrs: list[PatientAttributeSchema] = [
            attr
            for attr in profile.laboratory_findings
            if canonical_lab_name(attr.name) == target_lab
        ]
        if not matching_attrs:
            return CriterionEvaluationSchema(
                criterion_id=rule.criterion_id,
                criterion_type=rule.criterion_type,
                original_text=rule.original_text,
                normalized_rule=rule_dict,
                state="UNKNOWN",
                explanation=f"No authorized measurement found for '{target_lab}'.",
                confidence=rule.confidence,
                unknown_or_review_reason=f"missing_lab:{target_lab}",
            )

        # Evaluate each matching lab measurement; detect conflicts
        outcomes: list[tuple[bool, PatientAttributeSchema, float]] = []
        for attr in matching_attrs:
            if not isinstance(attr.normalized_value, (int, float)):
                return CriterionEvaluationSchema(
                    criterion_id=rule.criterion_id,
                    criterion_type=rule.criterion_type,
                    original_text=rule.original_text,
                    normalized_rule=rule_dict,
                    patient_attribute_used=f"{attr.name}={attr.extracted_value}",
                    evidence_source_id=attr.source_evidence_id,
                    evidence_document_id=attr.source_document_id,
                    state="REVIEW",
                    explanation=f"Non-numeric lab value '{attr.extracted_value}' requires review.",
                    confidence=0.6,
                    unknown_or_review_reason="non_numeric_lab",
                )
            converted = convert_numeric_unit(
                float(attr.normalized_value), attr.unit, rule.unit, target_lab
            )
            if converted is None:
                return CriterionEvaluationSchema(
                    criterion_id=rule.criterion_id,
                    criterion_type=rule.criterion_type,
                    original_text=rule.original_text,
                    normalized_rule=rule_dict,
                    patient_attribute_used=f"{attr.name}={attr.extracted_value} {attr.unit or ''}",
                    evidence_source_id=attr.source_evidence_id,
                    evidence_document_id=attr.source_document_id,
                    state="REVIEW",
                    explanation=(
                        f"Unit mismatch between patient ({attr.unit}) and trial ({rule.unit})."
                    ),
                    confidence=0.6,
                    unknown_or_review_reason="unit_mismatch",
                )
            matched = _compare_numeric(converted, rule.operator, rule.value)
            outcomes.append((matched, attr, converted))

        distinct_outcomes = {o[0] for o in outcomes}
        if len(distinct_outcomes) > 1:
            latest = outcomes[-1][1]
            return CriterionEvaluationSchema(
                criterion_id=rule.criterion_id,
                criterion_type=rule.criterion_type,
                original_text=rule.original_text,
                normalized_rule=rule_dict,
                patient_attribute_used=f"{latest.name} (conflicting records)",
                evidence_source_id=latest.source_evidence_id,
                evidence_document_id=latest.source_document_id,
                state="REVIEW",
                explanation=(
                    f"Conflicting {target_lab} values across patient records require review."
                ),
                confidence=0.6,
                unknown_or_review_reason="conflicting_evidence",
            )

        matched, latest_attr, converted_val = outcomes[-1]
        passed = (not matched) if is_excl else matched
        state: str
        if is_excl:
            state = "FAIL" if matched else "PASS"
            verb = "triggers exclusion" if matched else "clears exclusion"
        else:
            state = "PASS" if matched else "FAIL"
            verb = "satisfies inclusion" if matched else "fails inclusion"

        return CriterionEvaluationSchema(
            criterion_id=rule.criterion_id,
            criterion_type=rule.criterion_type,
            original_text=rule.original_text,
            normalized_rule=rule_dict,
            patient_attribute_used=f"{latest_attr.name}={converted_val} {rule.unit or ''}".strip(),
            evidence_source_id=latest_attr.source_evidence_id,
            evidence_document_id=latest_attr.source_document_id,
            state=state,  # type: ignore[arg-type]
            explanation=(
                f"{latest_attr.name} ({converted_val} {rule.unit or ''}) {verb} "
                f"'{rule.original_text}'."
            ),
            confidence=min(rule.confidence, latest_attr.confidence),
        )

    # 4. Documented conditions / comorbidities / pregnancy / smoking
    if rule.field == "condition":
        target = str(rule.value).lower()
        all_conds = profile.documented_conditions + profile.comorbidities
        for cond in all_conds:
            cname = str(cond.normalized_value).lower()
            if target in cname or cname in target:
                state = "FAIL" if is_excl else "PASS"
                return CriterionEvaluationSchema(
                    criterion_id=rule.criterion_id,
                    criterion_type=rule.criterion_type,
                    original_text=rule.original_text,
                    normalized_rule=rule_dict,
                    patient_attribute_used=f"condition={cond.extracted_value}",
                    evidence_source_id=cond.source_evidence_id,
                    evidence_document_id=cond.source_document_id,
                    state=state,  # type: ignore[arg-type]
                    explanation=(
                        f"Documented condition '{cond.extracted_value}' "
                        f"{'triggers exclusion' if is_excl else 'matches inclusion'}."
                    ),
                    confidence=min(rule.confidence, cond.confidence),
                )
        return CriterionEvaluationSchema(
            criterion_id=rule.criterion_id,
            criterion_type=rule.criterion_type,
            original_text=rule.original_text,
            normalized_rule=rule_dict,
            state="UNKNOWN",
            explanation=(
                f"Condition '{rule.value}' is not documented; "
                "missing history is treated as UNKNOWN."
            ),
            confidence=rule.confidence,
            unknown_or_review_reason=f"missing_condition_history:{target}",
        )

    # Pregnancy / smoking when not explicitly documented -> UNKNOWN (never assumed negative)
    return CriterionEvaluationSchema(
        criterion_id=rule.criterion_id,
        criterion_type=rule.criterion_type,
        original_text=rule.original_text,
        normalized_rule=rule_dict,
        state="UNKNOWN",
        explanation=f"Required patient attribute '{rule.field}' is unavailable in records.",
        confidence=rule.confidence,
        unknown_or_review_reason=f"missing:{rule.field}",
    )


def evaluate_trial_against_profile(
    rules: list[ParsedEligibilityRuleSchema],
    profile: PatientProfileSchema,
) -> tuple[
    OverallEligibilityType,
    list[CriterionEvaluationSchema],
    list[CriterionEvaluationSchema],
    list[CriterionEvaluationSchema],
    list[CriterionEvaluationSchema],
    str,
]:
    """Evaluate all inclusion and exclusion rules deterministically and classify trial."""
    matched: list[CriterionEvaluationSchema] = []
    failed: list[CriterionEvaluationSchema] = []
    unknown: list[CriterionEvaluationSchema] = []
    review: list[CriterionEvaluationSchema] = []

    for rule in rules:
        ev = _evaluate_rule(rule, profile)
        if ev.state == "PASS":
            matched.append(ev)
        elif ev.state == "FAIL":
            failed.append(ev)
        elif ev.state == "UNKNOWN":
            unknown.append(ev)
        else:
            review.append(ev)

    if failed:
        status: OverallEligibilityType = "Not eligible"
        summary = (
            f"Not eligible: {len(failed)} criterion/criteria failed "
            f"({len(matched)} passed, {len(unknown)} unknown, {len(review)} review)."
        )
    elif unknown or review or not matched:
        status = "Needs review"
        summary = (
            f"Needs review: {len(matched)} passed, {len(unknown)} unknown, "
            f"{len(review)} require clinician review."
        )
    else:
        status = "Potentially eligible"
        summary = f"Potentially eligible: all {len(matched)} evaluated criteria passed."

    return status, matched, failed, unknown, review, summary


def rerank_trial_candidates(
    evaluated: list[tuple[TrialCandidateScore, OverallEligibilityType, dict[str, Any]]],
    *,
    profile: PatientProfileSchema,
    location_preference: str | None = None,
    recruitment_statuses: list[str] | None = None,
    max_results: int = 20,
) -> list[TrialMatchResultSchema]:
    """Two-stage reranking: respect eligibility tiers while keeping hard failures demoted."""
    tier_weight = {
        "Potentially eligible": 3,
        "Needs review": 2,
        "Not eligible": 1,
    }
    pref_statuses = {s.upper() for s in (recruitment_statuses or ["RECRUITING"])}
    loc_pref = (location_preference or "").strip().lower()
    patient_terms = {
        *(str(c.normalized_value).lower() for c in profile.documented_conditions),
        *(canonical_lab_name(lab.name) for lab in profile.laboratory_findings),
    }

    scored_rows: list[
        tuple[tuple[int, float], TrialCandidateScore, OverallEligibilityType, dict[str, Any]]
    ] = []
    for cand, elig_status, eval_payload in evaluated:
        trial = cand.trial
        cond_text = " ".join(trial.conditions or []).lower()
        cond_hits = sum(1 for term in patient_terms if term and term in cond_text)
        recruiting_bonus = 0.01 if trial.recruitment_status.upper() in pref_statuses else 0.0
        loc_bonus = 0.0
        if loc_pref:
            loc_str = " ".join(
                f"{loc.get('city', '')} {loc.get('state', '')} {loc.get('country', '')}"
                for loc in (trial.locations or [])
            ).lower()
            if loc_pref in loc_str:
                loc_bonus = 0.01

        passed_cnt = len(eval_payload["matched"])
        total_cnt = max(
            1,
            passed_cnt
            + len(eval_payload["failed"])
            + len(eval_payload["unknown"])
            + len(eval_payload["review"]),
        )
        pass_ratio = passed_cnt / total_cnt

        combined_relevance = round(
            cand.relevance_score + (0.005 * cond_hits) + recruiting_bonus + loc_bonus,
            6,
        )
        sort_key = (
            tier_weight[elig_status],
            combined_relevance + (0.02 * pass_ratio),
        )
        scored_rows.append((sort_key, cand, elig_status, eval_payload))

    scored_rows.sort(key=lambda item: item[0], reverse=True)
    top_rows = scored_rows[: min(max_results, 20)]

    output: list[TrialMatchResultSchema] = []
    for rank, (_, cand, elig_status, eval_payload) in enumerate(top_rows, start=1):
        t = cand.trial
        output.append(
            TrialMatchResultSchema(
                nct_id=t.nct_id,
                title=t.title,
                recruitment_status=t.recruitment_status,
                phase=t.phase,
                study_type=t.study_type,
                conditions=t.conditions or [],
                interventions=t.interventions or [],
                locations=t.locations or [],
                registry_updated_at=t.registry_updated_at,
                source_url=t.source_url,
                rank_position=rank,
                relevance_score=cand.relevance_score,
                eligibility_status=elig_status,
                matched_criteria=eval_payload["matched"],
                failed_criteria=eval_payload["failed"],
                unknown_criteria=eval_payload["unknown"],
                review_criteria=eval_payload["review"],
                explanation=eval_payload["summary"],
            )
        )
    return output
