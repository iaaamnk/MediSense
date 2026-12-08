"""Integration tests for P1: auth, patient creation, PDF upload, job polling, and review."""

from httpx import AsyncClient

from tests.unit.test_pdf_pipeline import make_synthetic_pdf


async def test_pdf_upload_extraction_job_and_review_flow(client: AsyncClient):
    reg = await client.post(
        "/api/v1/auth/register",
        json={"username": "dr_synthetic", "password": "StrongPassword123!"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    patient_resp = await client.post(
        "/api/v1/patients",
        json={"synthetic_label": "Synthetic Patient 01", "is_demo": True},
        headers=headers,
    )
    assert patient_resp.status_code == 201
    patient_id = patient_resp.json()["id"]

    pdf_bytes = make_synthetic_pdf(
        [
            (
                "Laboratory Results\n"
                "Hemoglobin A1c: 6.4 % (Ref: 4.0-5.6) [2026-10-14]\n"
                "LDL Cholesterol: 138 mg/dL (Ref: 0-99) [2026-10-14]\n"
            )
        ]
    )

    upload_resp = await client.post(
        "/api/v1/documents",
        data={"patient_id": patient_id, "modality": "pdf"},
        files={"file": ("labs.pdf", pdf_bytes, "application/pdf")},
        headers=headers,
    )
    assert upload_resp.status_code == 201
    upload_data = upload_resp.json()
    assert upload_data["status"] == "completed"
    assert upload_data["evidence_count"] == 2
    ev_id = upload_data["evidence"][0]["id"]
    assert upload_data["evidence"][0]["source_locator"]["page"] == 1

    job_resp = await client.get(f"/api/v1/jobs/{upload_data['job_id']}", headers=headers)
    assert job_resp.status_code == 200
    assert job_resp.json()["status"] == "completed"
    assert job_resp.json()["metrics"]["findings_count"] == 2

    ev_list = await client.get(f"/api/v1/patients/{patient_id}/evidence", headers=headers)
    assert ev_list.status_code == 200
    assert len(ev_list.json()) == 2

    review_resp = await client.post(
        f"/api/v1/evidence/{ev_id}/review",
        json={
            "decision": "corrected",
            "corrected_value": {"numeric_value": 6.3, "raw_value": "6.3"},
            "reason": "Verified against page 1 lab printout",
        },
        headers=headers,
    )
    assert review_resp.status_code == 200
    reviewed = review_resp.json()["evidence"]
    assert reviewed["review_status"] == "corrected"
    assert reviewed["version"] == 2
    assert reviewed["value"]["numeric_value"] == 6.3
