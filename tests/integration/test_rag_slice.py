"""Integration tests for P2: Hybrid RAG retrieval, citations, and tenant isolation."""

from httpx import AsyncClient

from tests.unit.test_pdf_pipeline import make_synthetic_pdf


async def test_hybrid_rag_retrieval_and_patient_isolation(client: AsyncClient):
    # User A creates Patient A with HbA1c PDF
    reg_a = await client.post(
        "/api/v1/auth/register",
        json={"username": "user_a", "password": "StrongPassword123!"},
    )
    headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
    pat_a = (
        await client.post(
            "/api/v1/patients",
            json={"synthetic_label": "Patient A", "is_demo": True},
            headers=headers_a,
        )
    ).json()["id"]

    pdf_a = make_synthetic_pdf(
        ["Laboratory Results\nHemoglobin A1c: 6.8 % (Ref: 4.0-5.6) [2026-10-14]\n"]
    )
    up_a = await client.post(
        "/api/v1/documents",
        data={"patient_id": pat_a, "modality": "pdf"},
        files={"file": ("a.pdf", pdf_a, "application/pdf")},
        headers=headers_a,
    )
    assert up_a.status_code == 201
    doc_a_id = up_a.json()["document_id"]

    # User B creates Patient B with unique biomarker (TSH)
    reg_b = await client.post(
        "/api/v1/auth/register",
        json={"username": "user_b", "password": "StrongPassword123!"},
    )
    headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}
    pat_b = (
        await client.post(
            "/api/v1/patients",
            json={"synthetic_label": "Patient B", "is_demo": True},
            headers=headers_b,
        )
    ).json()["id"]

    pdf_b = make_synthetic_pdf(
        ["Laboratory Results\nThyroid TSH: 3.1 mIU/L (Ref: 0.4-4.0) [2026-10-15]\n"]
    )
    await client.post(
        "/api/v1/documents",
        data={"patient_id": pat_b, "modality": "pdf"},
        files={"file": ("b.pdf", pdf_b, "application/pdf")},
        headers=headers_b,
    )

    # User A retrieves for Patient A: gets Patient A + medical_reference, NEVER Patient B
    rag_resp = await client.post(
        f"/api/v1/patients/{pat_a}/retrieve",
        json={"query": "Hemoglobin A1c glycemic markers", "top_k": 5, "mode": "hybrid"},
        headers=headers_a,
    )
    assert rag_resp.status_code == 200
    passages = rag_resp.json()["passages"]
    assert len(passages) >= 2
    source_types = {p["source_type"] for p in passages}
    assert "patient_record" in source_types
    assert "medical_reference" in source_types
    for p in passages:
        assert "Thyroid TSH" not in p["content"]
        if p["source_type"] == "patient_record":
            assert p["patient_id"] == pat_a
            assert p["document_id"] == doc_a_id
            assert p["locator"] == "page:1"

    # Cross-user authorization: User B cannot query Patient A
    forbidden = await client.post(
        f"/api/v1/patients/{pat_a}/retrieve",
        json={"query": "Hemoglobin A1c", "top_k": 3},
        headers=headers_b,
    )
    assert forbidden.status_code == 403
