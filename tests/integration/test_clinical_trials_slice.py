"""Integration tests for Clinical Trial Discovery, AuthZ, and Consent Enforcement."""

from httpx import AsyncClient

from tests.unit.test_pdf_pipeline import make_synthetic_pdf


async def test_clinical_trial_matching_end_to_end_and_consent_enforcement(client: AsyncClient):
    # 1. Seed demo scenario + get token
    demo = await client.get("/api/v1/demo")
    assert demo.status_code == 200
    patient_id = demo.json()["patient_id"]

    tok = (await client.post("/api/v1/auth/demo-token")).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}

    # 2. Start matching workflow
    start_resp = await client.post(
        f"/api/v1/clinical-trials/match/{patient_id}",
        json={"max_results": 20, "location_preference": "Boston"},
        headers=headers,
    )
    assert start_resp.status_code == 202
    match_id = start_resp.json()["match_id"]

    # 3. Retrieve match results
    get_resp = await client.get(
        f"/api/v1/clinical-trials/matches/{match_id}",
        headers=headers,
    )
    assert get_resp.status_code == 200
    data = get_resp.json()
    assert data["status"] in {"completed", "needs_review"}
    assert 1 <= len(data["results"]) <= 20
    assert data["retrieved_studies_count"] >= len(data["results"])
    assert len(data["trace"]) == 11

    # Verify pediatric & male-only trials are Not eligible for 54yo Female demo case
    by_nct = {r["nct_id"]: r for r in data["results"]}
    if "NCT09000111" in by_nct:
        assert by_nct["NCT09000111"]["eligibility_status"] == "Not eligible"
    if "NCT09000110" in by_nct:
        assert by_nct["NCT09000110"]["eligibility_status"] == "Not eligible"
    if "NCT09000102" in by_nct:
        # Demo: Age 54, HbA1c 6.4% (5.7-7.5%), LDL 132 (>=100), Triglycerides unknown
        assert by_nct["NCT09000102"]["eligibility_status"] in {
            "Potentially eligible",
            "Needs review",
        }
        assert by_nct["NCT09000102"]["source_url"] == "https://clinicaltrials.gov/study/NCT09000102"

    # 4. Individual trial detail endpoint
    detail_resp = await client.get("/api/v1/clinical-trials/NCT09000101", headers=headers)
    assert detail_resp.status_code == 200
    assert detail_resp.json()["nct_id"] == "NCT09000101"

    # 5. Cross-user authorization blocked
    other = await client.post(
        "/api/v1/auth/register",
        json={"username": "other_clinician", "password": "StrongPassword123!"},
    )
    other_headers = {"Authorization": f"Bearer {other.json()['access_token']}"}
    assert (
        await client.post(
            f"/api/v1/clinical-trials/match/{patient_id}",
            json={"max_results": 5},
            headers=other_headers,
        )
    ).status_code == 403
    assert (
        await client.get(f"/api/v1/clinical-trials/matches/{match_id}", headers=other_headers)
    ).status_code == 403

    # 6. Consent revocation blocks clinical processing (matching & PDF upload)
    revoke = await client.post(f"/api/v1/patients/{patient_id}/consent/revoke", headers=headers)
    assert revoke.status_code == 200
    blocked_match = await client.post(
        f"/api/v1/clinical-trials/match/{patient_id}",
        json={"max_results": 5},
        headers=headers,
    )
    assert blocked_match.status_code == 403
    blocked_upload = await client.post(
        "/api/v1/documents",
        data={"patient_id": patient_id, "modality": "pdf"},
        files={"file": ("x.pdf", make_synthetic_pdf(["Hemoglobin A1c: 6.0 %"]), "application/pdf")},
        headers=headers,
    )
    assert blocked_upload.status_code == 403

    # 7. Re-granting consent restores access
    regrant = await client.post(
        f"/api/v1/patients/{patient_id}/consent",
        json={"purpose": "clinical_trial_matching", "scope": "synthetic_trial_discovery"},
        headers=headers,
    )
    assert regrant.status_code == 200
    allowed_match = await client.post(
        f"/api/v1/clinical-trials/match/{patient_id}",
        json={"max_results": 5},
        headers=headers,
    )
    assert allowed_match.status_code == 202
