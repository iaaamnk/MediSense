"""Unit tests for ClinicalTrials.gov normalization, patient profile, and eligibility engine."""

import httpx

from backend.app.config import Settings
from backend.app.models import ClinicalTrial
from backend.app.schemas import PatientAttributeSchema, PatientProfileSchema
from backend.app.services.clinical_trials_client import (
    ClinicalTrialsClient,
    normalize_v2_study,
    split_eligibility_sections,
)
from backend.app.services.eligibility_engine import (
    convert_numeric_unit,
    evaluate_trial_against_profile,
    parse_trial_rules_deterministic,
    rerank_trial_candidates,
)
from backend.app.services.trial_retrieval import TrialCandidateScore


def test_split_eligibility_and_normalize_v2_study():
    raw_study = {
        "protocolSection": {
            "identificationModule": {
                "nctId": "nct01234567",
                "briefTitle": "Test Glycemic Study",
                "officialTitle": "Official Test Glycemic Study",
            },
            "statusModule": {
                "overallStatus": "RECRUITING",
                "lastUpdatePostDateStruct": {"date": "2026-10-10"},
            },
            "descriptionModule": {"briefSummary": "Evaluates CGM in elevated HbA1c."},
            "conditionsModule": {"conditions": ["Prediabetes"]},
            "armsInterventionsModule": {"interventions": [{"name": "CGM Device"}]},
            "designModule": {"studyType": "INTERVENTIONAL", "phases": ["PHASE2"]},
            "eligibilityModule": {
                "eligibilityCriteria": (
                    "Inclusion Criteria:\n- Hemoglobin A1c >= 5.7 %\n\n"
                    "Exclusion Criteria:\n- Pregnant or breastfeeding"
                ),
                "minimumAge": "18 Years",
                "maximumAge": "75 Years",
                "sex": "ALL",
                "healthyVolunteers": False,
            },
            "contactsLocationsModule": {
                "locations": [{"facility": "General Hospital", "city": "Boston", "country": "US"}]
            },
            "sponsorCollaboratorsModule": {"leadSponsor": {"name": "Academic Sponsor"}},
        }
    }
    norm = normalize_v2_study(raw_study)
    assert norm is not None
    assert norm.nct_id == "NCT01234567"
    assert norm.source_url == "https://clinicaltrials.gov/study/NCT01234567"
    assert "Hemoglobin A1c >= 5.7 %" in norm.inclusion_criteria
    assert "Pregnant or breastfeeding" in norm.exclusion_criteria

    inc, exc = split_eligibility_sections(norm.eligibility_text)
    assert "Hemoglobin A1c" in inc
    assert "Pregnant" in exc


async def test_client_pagination_retries_and_429_handling(test_settings: Settings):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0.01"})
        if "pageToken=p2" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "studies": [
                        {
                            "protocolSection": {
                                "identificationModule": {"nctId": "NCT00000002", "briefTitle": "T2"}
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "studies": [
                    {
                        "protocolSection": {
                            "identificationModule": {"nctId": "NCT00000001", "briefTitle": "T1"}
                        }
                    },
                    {
                        "protocolSection": {
                            "identificationModule": {"nctId": "NCT00000001", "briefTitle": "Dup"}
                        }
                    },
                ],
                "nextPageToken": "p2",
            },
        )

    live_settings = test_settings.model_copy(update={"clinical_trials_mode": "live"})
    client = ClinicalTrialsClient(live_settings, transport=httpx.MockTransport(handler))
    trials, mode = await client.search_studies(query_terms=["prediabetes"], max_studies=10)
    assert mode == "live_clinicaltrials_gov"
    assert [t.nct_id for t in trials] == ["NCT00000001", "NCT00000002"]


def test_unit_conversion_and_deterministic_eligibility_rules():
    assert abs(convert_numeric_unit(6.5, "mmol/L", "mg/dL", "Fasting Glucose") - 117.12) < 0.05
    assert convert_numeric_unit(6.4, "%", "mg/dL", "Hemoglobin A1c") is None

    trial = ClinicalTrial(
        id="t1",
        nct_id="NCT99990001",
        title="Diabetes Trial",
        conditions=["Prediabetes"],
        interventions=["Coaching"],
        recruitment_status="RECRUITING",
        minimum_age="18 Years",
        maximum_age="75 Years",
        sex="FEMALE",
        inclusion_criteria_text="- Hemoglobin A1c >= 5.7 %\n- Fasting Glucose >= 100 mg/dL",
        exclusion_criteria_text="- Serum Potassium >= 5.5 mEq/L",
        source_url="https://clinicaltrials.gov/study/NCT99990001",
    )
    rules = parse_trial_rules_deterministic(trial)

    # Potentially eligible patient (with glucose in mmol/L converted deterministically!)
    eligible_profile = PatientProfileSchema(
        patient_id="p1",
        profile_version="v1",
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
                extracted_value="6.5",
                normalized_value=6.5,
                unit="mmol/L",
                source_evidence_id="ev-glu",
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
    status, matched, failed, unknown, review, _ = evaluate_trial_against_profile(
        rules, eligible_profile
    )
    assert status == "Potentially eligible"
    assert len(failed) == 0 and len(unknown) == 0 and len(review) == 0
    assert len(matched) == 6

    # Missing age -> Needs review (NEVER PASS!)
    no_age_profile = eligible_profile.model_copy(update={"age_years": None})
    status_no_age, _, _, unk_no_age, _, _ = evaluate_trial_against_profile(rules, no_age_profile)
    assert status_no_age == "Needs review"
    assert any(c.unknown_or_review_reason == "age_missing" for c in unk_no_age)

    # Exclusion triggered (Potassium 5.8 mEq/L >= 5.5) -> Not eligible even if all else passes
    excl_profile = eligible_profile.model_copy(
        update={
            "laboratory_findings": [
                *eligible_profile.laboratory_findings[:2],
                PatientAttributeSchema(
                    name="Serum Potassium",
                    extracted_value="5.8",
                    normalized_value=5.8,
                    unit="mEq/L",
                    source_evidence_id="ev-k2",
                    source_document_id="doc-1",
                ),
            ]
        }
    )
    status_excl, _, failed_excl, _, _, _ = evaluate_trial_against_profile(rules, excl_profile)
    assert status_excl == "Not eligible"
    assert len(failed_excl) == 1

    # Conflicting HbA1c values (5.2% vs 6.4%) -> REVIEW
    conflict_profile = eligible_profile.model_copy(
        update={
            "laboratory_findings": [
                eligible_profile.laboratory_findings[0],
                PatientAttributeSchema(
                    name="Hemoglobin A1c",
                    extracted_value="5.2",
                    normalized_value=5.2,
                    unit="%",
                    source_evidence_id="ev-a1c-conflict",
                    source_document_id="doc-2",
                ),
                *eligible_profile.laboratory_findings[1:],
            ]
        }
    )
    status_conf, _, _, _, rev_conf, _ = evaluate_trial_against_profile(rules, conflict_profile)
    assert status_conf == "Needs review"
    assert any(c.unknown_or_review_reason == "conflicting_evidence" for c in rev_conf)


def test_reranker_never_promotes_not_eligible_above_eligible():
    t_ok = ClinicalTrial(
        id="t_ok",
        nct_id="NCT00000010",
        title="Eligible Study",
        conditions=["Prediabetes"],
        interventions=["Coaching"],
        recruitment_status="RECRUITING",
        source_url="https://clinicaltrials.gov/study/NCT00000010",
    )
    t_fail = ClinicalTrial(
        id="t_fail",
        nct_id="NCT00000011",
        title="High Relevance Ineligible Study",
        conditions=["Prediabetes"],
        interventions=["Drug"],
        recruitment_status="RECRUITING",
        source_url="https://clinicaltrials.gov/study/NCT00000011",
    )
    profile = PatientProfileSchema(patient_id="p1", profile_version="v1")
    empty_eval = {"matched": [], "failed": [], "unknown": [], "review": [], "summary": "ok"}
    ranked = rerank_trial_candidates(
        [
            (
                TrialCandidateScore(t_fail, 0.99, ["dense", "bm25"], ["overview"]),
                "Not eligible",
                empty_eval,
            ),
            (
                TrialCandidateScore(t_ok, 0.02, ["bm25"], ["overview"]),
                "Potentially eligible",
                empty_eval,
            ),
        ],
        profile=profile,
    )
    assert ranked[0].nct_id == "NCT00000010"
    assert ranked[1].nct_id == "NCT00000011"
