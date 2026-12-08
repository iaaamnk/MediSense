"""ClinicalTrials.gov API v2 client, normalization, caching, and offline demo catalog."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings
from backend.app.models import ClinicalTrial
from backend.app.schemas import NormalizedTrialSchema

_API_FIELDS = ",".join(
    [
        "NCTId",
        "BriefTitle",
        "OfficialTitle",
        "BriefSummary",
        "Condition",
        "InterventionName",
        "Phase",
        "StudyType",
        "OverallStatus",
        "EligibilityCriteria",
        "MinimumAge",
        "MaximumAge",
        "Sex",
        "HealthyVolunteers",
        "LocationCity",
        "LocationState",
        "LocationCountry",
        "LocationFacility",
        "LeadSponsorName",
        "LastUpdatePostDate",
    ]
)

_INCLUSION_SPLIT_RE = re.compile(
    r"(?:^|\n)\s*(?:Exclusion\s+Criteria\s*:?)\s*(?:\n|$)", re.IGNORECASE
)
_INCLUSION_HEADER_RE = re.compile(r"^\s*Inclusion\s+Criteria\s*:?\s*", re.IGNORECASE)


def split_eligibility_sections(raw_text: str) -> tuple[str, str]:
    """Split ClinicalTrials.gov eligibilityCriteria into (inclusion, exclusion) cleanly."""
    if not raw_text:
        return "", ""
    parts = _INCLUSION_SPLIT_RE.split(raw_text, maxsplit=1)
    inc = _INCLUSION_HEADER_RE.sub("", parts[0]).strip()
    exc = parts[1].strip() if len(parts) > 1 else ""
    return inc, exc


def normalize_v2_study(study_json: dict[str, Any]) -> NormalizedTrialSchema | None:
    """Normalize one ClinicalTrials.gov API v2 study JSON object."""
    proto = study_json.get("protocolSection") or {}
    ident = proto.get("identificationModule") or {}
    nct_id = str(ident.get("nctId") or "").strip().upper()
    if not nct_id:
        return None

    status_mod = proto.get("statusModule") or {}
    desc_mod = proto.get("descriptionModule") or {}
    cond_mod = proto.get("conditionsModule") or {}
    arms_mod = proto.get("armsInterventionsModule") or {}
    design_mod = proto.get("designModule") or {}
    elig_mod = proto.get("eligibilityModule") or {}
    loc_mod = proto.get("contactsLocationsModule") or {}
    sponsor_mod = proto.get("sponsorCollaboratorsModule") or {}

    raw_elig = str(elig_mod.get("eligibilityCriteria") or "").strip()
    inc_text, exc_text = split_eligibility_sections(raw_elig)

    phases = design_mod.get("phases") or []
    phase_str = ", ".join(str(p) for p in phases) if phases else None

    interventions = [
        str(i.get("name")).strip()
        for i in (arms_mod.get("interventions") or [])
        if isinstance(i, dict) and i.get("name")
    ]
    locations = [
        {
            "facility": loc.get("facility"),
            "city": loc.get("city"),
            "state": loc.get("state"),
            "country": loc.get("country"),
        }
        for loc in (loc_mod.get("locations") or [])[:15]
        if isinstance(loc, dict)
    ]

    last_upd = status_mod.get("lastUpdatePostDateStruct") or {}
    updated_str = str(last_upd.get("date") or "").strip() or None
    sponsor_name = ((sponsor_mod.get("leadSponsor") or {}).get("name")) or None

    return NormalizedTrialSchema(
        nct_id=nct_id,
        brief_title=str(ident.get("briefTitle") or nct_id),
        official_title=ident.get("officialTitle"),
        brief_summary=str(desc_mod.get("briefSummary") or ""),
        conditions=[str(c) for c in (cond_mod.get("conditions") or [])],
        interventions=interventions,
        phase=phase_str,
        study_type=design_mod.get("studyType"),
        recruitment_status=str(status_mod.get("overallStatus") or "UNKNOWN"),
        minimum_age=elig_mod.get("minimumAge"),
        maximum_age=elig_mod.get("maximumAge"),
        sex=elig_mod.get("sex"),
        healthy_volunteers=elig_mod.get("healthyVolunteers"),
        inclusion_criteria=inc_text,
        exclusion_criteria=exc_text,
        eligibility_text=raw_elig,
        locations=locations,
        sponsor=sponsor_name,
        registry_updated_at=updated_str,
        source_url=f"https://clinicaltrials.gov/study/{nct_id}",
    )


def _demo_trial(
    nct_id: str,
    title: str,
    conditions: list[str],
    interventions: list[str],
    phase: str,
    status: str,
    min_age: str,
    max_age: str,
    sex: str,
    inclusion: str,
    exclusion: str,
    city: str = "Boston",
    state: str = "MA",
    country: str = "United States",
    updated: str = "2026-10-01",
    study_type: str = "INTERVENTIONAL",
) -> NormalizedTrialSchema:
    elig_text = f"Inclusion Criteria:\n{inclusion}\n\nExclusion Criteria:\n{exclusion}"
    return NormalizedTrialSchema(
        nct_id=nct_id,
        brief_title=title,
        official_title=f"{title} — Synthetic Registry Mirror",
        brief_summary=(
            f"Synthetic study record for {', '.join(conditions)} evaluating "
            f"{', '.join(interventions)}."
        ),
        conditions=conditions,
        interventions=interventions,
        phase=phase,
        study_type=study_type,
        recruitment_status=status,
        minimum_age=min_age,
        maximum_age=max_age,
        sex=sex,
        healthy_volunteers=False,
        inclusion_criteria=inclusion,
        exclusion_criteria=exclusion,
        eligibility_text=elig_text,
        locations=[
            {
                "facility": "Academic Demo Center",
                "city": city,
                "state": state,
                "country": country,
            }
        ],
        sponsor="MediSense Synthetic Registry Mirror",
        registry_updated_at=updated,
        source_url=f"https://clinicaltrials.gov/study/{nct_id}",
    )


OFFLINE_DEMO_TRIALS: list[NormalizedTrialSchema] = [
    _demo_trial(
        "NCT09000101",
        "Glycemic Coaching and Continuous Glucose Monitoring in Elevated HbA1c",
        ["Prediabetes", "Hyperglycemia", "Type 2 Diabetes Mellitus"],
        ["Digital Lifestyle Coaching", "Continuous Glucose Monitor"],
        "PHASE2",
        "RECRUITING",
        "18 Years",
        "75 Years",
        "ALL",
        "- Hemoglobin A1c >= 5.7 %\n- Fasting Glucose >= 100 mg/dL",
        "- Serum Potassium >= 5.5 mEq/L\n- Pregnant or breastfeeding",
        "Boston",
        "MA",
    ),
    _demo_trial(
        "NCT09000102",
        "Structured Nutrition Therapy for Borderline HbA1c and Elevated LDL",
        ["Hyperglycemia", "Hyperlipidemia", "Metabolic Syndrome"],
        ["Mediterranean Dietary Counseling"],
        "PHASE2",
        "RECRUITING",
        "21 Years",
        "70 Years",
        "ALL",
        "- Hemoglobin A1c between 5.7 and 7.5 %\n- LDL Cholesterol >= 100 mg/dL",
        "- Triglycerides >= 500 mg/dL",
        "New York",
        "NY",
    ),
    _demo_trial(
        "NCT09000103",
        "Intensive Glycemic Intervention for Severe Diabetes (HbA1c >= 8.0%)",
        ["Type 2 Diabetes Mellitus"],
        ["GLP-1 Agonist Protocol"],
        "PHASE3",
        "RECRUITING",
        "18 Years",
        "80 Years",
        "ALL",
        "- Hemoglobin A1c >= 8.0 %\n- Documented diagnosis of Type 2 Diabetes",
        "- History of pancreatitis",
        "Chicago",
        "IL",
    ),
    _demo_trial(
        "NCT09000104",
        "Ambulatory Blood Pressure Monitoring in Mild Systolic Elevation",
        ["Elevated Blood Pressure", "Hypertension"],
        ["Home BP Telemonitoring"],
        "PHASE2",
        "RECRUITING",
        "18 Years",
        "85 Years",
        "ALL",
        "- Systolic BP >= 125 mmHg\n- Diastolic BP >= 75 mmHg",
        "- Systolic BP >= 180 mmHg\n- Recent myocardial infarction within 90 days",
        "Boston",
        "MA",
    ),
    _demo_trial(
        "NCT09000105",
        "Cardiometabolic Risk Reduction in Combined Dyslipidemia and Elevated BP",
        ["Hyperlipidemia", "Hypertension", "Cardiovascular Risk"],
        ["Exercise Prescription", "Statin Optimization"],
        "PHASE3",
        "RECRUITING",
        "30 Years",
        "75 Years",
        "ALL",
        "- LDL Cholesterol >= 110 mg/dL\n- Systolic BP >= 130 mmHg",
        "- Serum Potassium >= 5.5 mEq/L",
        "Seattle",
        "WA",
    ),
    _demo_trial(
        "NCT09000106",
        "Observational Biomarker Registry for Early Metabolic Screening",
        ["Metabolic Syndrome", "Prediabetes"],
        ["Biomarker Panel Follow-up"],
        "NA",
        "RECRUITING",
        "18 Years",
        "90 Years",
        "ALL",
        "- Hemoglobin A1c >= 5.5 %\n- Fasting Glucose >= 90 mg/dL",
        "- Active chemotherapy",
        "San Francisco",
        "CA",
        study_type="OBSERVATIONAL",
    ),
    _demo_trial(
        "NCT09000107",
        "Low-Sodium Dietary Protocol in Stage 1 Hypertension",
        ["Hypertension"],
        ["DASH Dietary Intervention"],
        "PHASE2",
        "RECRUITING",
        "18 Years",
        "75 Years",
        "ALL",
        "- Systolic BP between 130 and 159 mmHg\n- Serum Potassium <= 5.2 mEq/L",
        "- Severe renal impairment (eGFR < 30 mL/min)",
        "Austin",
        "TX",
    ),
    _demo_trial(
        "NCT09000108",
        "Potassium-Sparing Electrolyte Balance in Outpatient Cardiology",
        ["Hyperkalemia Prevention", "Hypertension"],
        ["Electrolyte Monitoring"],
        "PHASE2",
        "RECRUITING",
        "18 Years",
        "80 Years",
        "ALL",
        "- Serum Potassium between 3.5 and 5.1 mEq/L",
        "- Heart Rate <= 45 bpm",
        "Boston",
        "MA",
    ),
    _demo_trial(
        "NCT09000109",
        "Post-Menopausal Lipid Management Trial (Female Only)",
        ["Hyperlipidemia", "Dyslipidemia"],
        ["Lipid Lowering Agent"],
        "PHASE3",
        "RECRUITING",
        "45 Years",
        "75 Years",
        "FEMALE",
        "- LDL Cholesterol >= 130 mg/dL",
        "- Pregnant or lactating",
        "Philadelphia",
        "PA",
    ),
    _demo_trial(
        "NCT09000110",
        "Male Vascular Elasticity Study in Borderline Hypertension",
        ["Hypertension", "Vascular Stiffness"],
        ["Aerobic Conditioning"],
        "PHASE2",
        "RECRUITING",
        "35 Years",
        "65 Years",
        "MALE",
        "- Systolic BP >= 125 mmHg",
        "- Resting Heart Rate >= 110 bpm",
        "Denver",
        "CO",
    ),
    _demo_trial(
        "NCT09000111",
        "Pediatric Glucose Tolerance Observation",
        ["Pediatric Prediabetes"],
        ["Oral Glucose Tolerance Test"],
        "NA",
        "RECRUITING",
        "8 Years",
        "17 Years",
        "ALL",
        "- Fasting Glucose >= 100 mg/dL",
        "- Hemoglobin A1c >= 9.0 %",
        "Chicago",
        "IL",
        study_type="OBSERVATIONAL",
    ),
    _demo_trial(
        "NCT09000112",
        "Completed Legacy Trial in Glycemic and Lipid Control",
        ["Prediabetes", "Hyperlipidemia"],
        ["Lifestyle Coaching"],
        "PHASE2",
        "COMPLETED",
        "18 Years",
        "75 Years",
        "ALL",
        "- Hemoglobin A1c >= 5.7 %\n- LDL Cholesterol >= 100 mg/dL",
        "- Fasting Glucose >= 250 mg/dL",
        "Boston",
        "MA",
    ),
    _demo_trial(
        "NCT09000113",
        "Severe Hypertriglyceridemia Pharmacotherapy Study",
        ["Hypertriglyceridemia"],
        ["Omega-3 Ethyl Esters"],
        "PHASE3",
        "RECRUITING",
        "18 Years",
        "75 Years",
        "ALL",
        "- Triglycerides >= 300 mg/dL",
        "- Documented liver cirrhosis",
        "Houston",
        "TX",
    ),
    _demo_trial(
        "NCT09000114",
        "Thyroid Function Longitudinal Cohort",
        ["Hypothyroidism", "Thyroid Disorder"],
        ["TSH Serial Monitoring"],
        "NA",
        "RECRUITING",
        "18 Years",
        "80 Years",
        "ALL",
        "- Thyroid TSH >= 4.5 mIU/L",
        "- Prior thyroidectomy",
        "Atlanta",
        "GA",
        study_type="OBSERVATIONAL",
    ),
    _demo_trial(
        "NCT09000115",
        "Chronic Kidney Disease Early Biomarker Trial",
        ["Chronic Kidney Disease", "Hypertension"],
        ["SGLT2 Inhibitor"],
        "PHASE3",
        "RECRUITING",
        "18 Years",
        "80 Years",
        "ALL",
        "- Documented diagnosis of Chronic Kidney Disease\n- Systolic BP >= 120 mmHg",
        "- Serum Potassium >= 5.5 mEq/L",
        "Miami",
        "FL",
    ),
    _demo_trial(
        "NCT09000116",
        "Asthma Inhaled Corticosteroid Adherence Study",
        ["Asthma", "Respiratory Disease"],
        ["Smart Inhaler Sensor"],
        "PHASE2",
        "RECRUITING",
        "18 Years",
        "70 Years",
        "ALL",
        "- Documented diagnosis of Asthma",
        "- Current smoking history",
        "Boston",
        "MA",
    ),
    _demo_trial(
        "NCT09000117",
        "Heart Rate Variability Biofeedback in Normotensive and Borderline Adults",
        ["Autonomic Balance", "Hypertension"],
        ["HRV Biofeedback"],
        "PHASE1",
        "RECRUITING",
        "18 Years",
        "70 Years",
        "ALL",
        "- Heart Rate between 50 and 100 bpm\n- Systolic BP >= 115 mmHg",
        "- Atrial fibrillation",
        "San Diego",
        "CA",
    ),
    _demo_trial(
        "NCT09000118",
        "Fasting Glucose Reduction via Digital Coaching (No Potassium Restriction)",
        ["Prediabetes", "Impaired Fasting Glucose"],
        ["Digital Metabolic Coaching"],
        "PHASE2",
        "RECRUITING",
        "18 Years",
        "75 Years",
        "ALL",
        "- Fasting Glucose >= 100 mg/dL\n- Hemoglobin A1c <= 6.8 %",
        "- Fasting Glucose >= 126 mg/dL",
        "Boston",
        "MA",
    ),
    _demo_trial(
        "NCT09000119",
        "Outpatient LDL Reduction with Plant Sterols",
        ["Hypercholesterolemia", "Hyperlipidemia"],
        ["Plant Sterol Supplement"],
        "PHASE2",
        "RECRUITING",
        "18 Years",
        "80 Years",
        "ALL",
        "- LDL Cholesterol >= 120 mg/dL",
        "- Documented statin allergy",
        "Portland",
        "OR",
    ),
    _demo_trial(
        "NCT09000120",
        "Diastolic Blood Pressure Telehealth Titration Study",
        ["Hypertension", "Diastolic Elevation"],
        ["Telehealth Nurse Titration"],
        "PHASE2",
        "RECRUITING",
        "21 Years",
        "80 Years",
        "ALL",
        "- Diastolic BP >= 80 mmHg\n- Systolic BP >= 120 mmHg",
        "- Serum Potassium >= 5.5 mEq/L",
        "Minneapolis",
        "MN",
    ),
    _demo_trial(
        "NCT09000121",
        "Comprehensive Cardiometabolic Panel & Lifestyle Intervention",
        ["Metabolic Syndrome", "Prediabetes", "Hypertension"],
        ["Lifestyle Intervention", "Metabolic Panel"],
        "PHASE3",
        "RECRUITING",
        "18 Years",
        "80 Years",
        "ALL",
        "- Hemoglobin A1c >= 5.7 %\n- Systolic BP >= 120 mmHg\n- LDL Cholesterol >= 100 mg/dL",
        "- Hemoglobin A1c >= 9.0 %\n- Serum Potassium >= 5.5 mEq/L",
        "Boston",
        "MA",
    ),
    _demo_trial(
        "NCT09000122",
        "Glucose and Lipid Exercise Responsiveness Cohort",
        ["Prediabetes", "Dyslipidemia"],
        ["Supervised Endurance Training"],
        "NA",
        "RECRUITING",
        "18 Years",
        "75 Years",
        "ALL",
        "- Fasting Glucose >= 105 mg/dL\n- Heart Rate <= 100 bpm",
        "- Unstable angina",
        "Phoenix",
        "AZ",
        study_type="OBSERVATIONAL",
    ),
]


class ClinicalTrialsClient:
    """Async ClinicalTrials.gov v2 API client with bounded retries, pagination, and fallback."""

    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self._transport = transport

    async def _get_with_retries(
        self, client: httpx.AsyncClient, url: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                resp = await client.get(url, params=params)
                if resp.status_code == 429:
                    retry_after = float(resp.headers.get("Retry-After", "0.5"))
                    await asyncio.sleep(min(retry_after, 2.0))
                    continue
                resp.raise_for_status()
                data = resp.json()
                if not isinstance(data, dict):
                    raise ValueError("Unexpected non-object JSON from ClinicalTrials.gov")
                return data
            except Exception as exc:
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(0.25 * (2**attempt))
        raise RuntimeError(f"ClinicalTrials.gov request failed: {type(last_exc).__name__}")

    async def search_studies(
        self,
        *,
        query_terms: list[str],
        recruitment_statuses: list[str] | None = None,
        max_studies: int | None = None,
    ) -> tuple[list[NormalizedTrialSchema], str]:
        """Fetch and normalize studies; returns (trials, source_mode_used)."""
        limit = max_studies or self.settings.trial_candidate_pool_size

        if self.settings.clinical_trials_mode == "offline_demo":
            return list(OFFLINE_DEMO_TRIALS[:limit]), "offline_demo"

        seen_ncts: set[str] = set()
        results: list[NormalizedTrialSchema] = []
        query_str = " OR ".join(t for t in query_terms if t)[:300] or "metabolic"
        next_token: str | None = None

        async with httpx.AsyncClient(
            base_url=self.settings.clinical_trials_api_base,
            timeout=self.settings.trial_timeout_seconds,
            transport=self._transport,
        ) as client:
            try:
                while len(results) < limit:
                    page_size = min(50, limit - len(results))
                    params: dict[str, Any] = {
                        "query.term": query_str,
                        "fields": _API_FIELDS,
                        "pageSize": page_size,
                    }
                    if recruitment_statuses:
                        params["filter.overallStatus"] = ",".join(recruitment_statuses)
                    if next_token:
                        params["pageToken"] = next_token

                    data = await self._get_with_retries(client, "/studies", params=params)
                    studies = data.get("studies") or []
                    if not studies:
                        break
                    for raw_study in studies:
                        norm = normalize_v2_study(raw_study)
                        if norm and norm.nct_id not in seen_ncts:
                            seen_ncts.add(norm.nct_id)
                            results.append(norm)
                    next_token = data.get("nextPageToken")
                    if not next_token:
                        break
                return results, "live_clinicaltrials_gov"
            except Exception:
                # Graceful degradation if external registry is unreachable
                return list(OFFLINE_DEMO_TRIALS[:limit]), "offline_fallback"

    async def get_study_by_nct(self, nct_id: str) -> NormalizedTrialSchema | None:
        """Fetch and normalize one study by NCT ID."""
        clean_nct = nct_id.strip().upper()
        for trial in OFFLINE_DEMO_TRIALS:
            if trial.nct_id == clean_nct:
                if self.settings.clinical_trials_mode == "offline_demo":
                    return trial

        if self.settings.clinical_trials_mode == "offline_demo":
            return None

        async with httpx.AsyncClient(
            base_url=self.settings.clinical_trials_api_base,
            timeout=self.settings.trial_timeout_seconds,
            transport=self._transport,
        ) as client:
            try:
                data = await self._get_with_retries(client, f"/studies/{clean_nct}")
                return normalize_v2_study(data)
            except Exception:
                return None


async def upsert_normalized_trials(
    db: AsyncSession,
    trials: list[NormalizedTrialSchema],
) -> tuple[list[ClinicalTrial], list[ClinicalTrial]]:
    """Persist new or updated trials using NCT ID + registry_updated_at cache check.

    Returns (all_persisted_trials, newly_inserted_or_updated_trials).
    """
    if not trials:
        return [], []

    nct_ids = [t.nct_id for t in trials]
    existing_res = await db.execute(
        select(ClinicalTrial).where(ClinicalTrial.nct_id.in_(nct_ids))
    )
    by_nct = {row.nct_id: row for row in existing_res.scalars().all()}

    all_rows: list[ClinicalTrial] = []
    changed_rows: list[ClinicalTrial] = []
    now = datetime.now(UTC)

    for norm in trials:
        existing = by_nct.get(norm.nct_id)
        if existing is not None:
            if existing.registry_updated_at == norm.registry_updated_at:
                all_rows.append(existing)
                continue
            existing.title = norm.brief_title
            existing.official_title = norm.official_title
            existing.brief_summary = norm.brief_summary
            existing.conditions = norm.conditions
            existing.interventions = norm.interventions
            existing.phase = norm.phase
            existing.study_type = norm.study_type
            existing.recruitment_status = norm.recruitment_status
            existing.eligibility_text = norm.eligibility_text
            existing.inclusion_criteria_text = norm.inclusion_criteria
            existing.exclusion_criteria_text = norm.exclusion_criteria
            existing.minimum_age = norm.minimum_age
            existing.maximum_age = norm.maximum_age
            existing.sex = norm.sex
            existing.healthy_volunteers = norm.healthy_volunteers
            existing.locations = norm.locations
            existing.sponsor = norm.sponsor
            existing.registry_updated_at = norm.registry_updated_at
            existing.fetched_at = now
            existing.source_url = norm.source_url
            all_rows.append(existing)
            changed_rows.append(existing)
        else:
            row = ClinicalTrial(
                nct_id=norm.nct_id,
                title=norm.brief_title,
                official_title=norm.official_title,
                brief_summary=norm.brief_summary,
                conditions=norm.conditions,
                interventions=norm.interventions,
                phase=norm.phase,
                study_type=norm.study_type,
                recruitment_status=norm.recruitment_status,
                eligibility_text=norm.eligibility_text,
                inclusion_criteria_text=norm.inclusion_criteria,
                exclusion_criteria_text=norm.exclusion_criteria,
                minimum_age=norm.minimum_age,
                maximum_age=norm.maximum_age,
                sex=norm.sex,
                healthy_volunteers=norm.healthy_volunteers,
                locations=norm.locations,
                sponsor=norm.sponsor,
                registry_updated_at=norm.registry_updated_at,
                fetched_at=now,
                source_url=norm.source_url,
            )
            db.add(row)
            by_nct[norm.nct_id] = row
            all_rows.append(row)
            changed_rows.append(row)

    await db.flush()
    return all_rows, changed_rows
