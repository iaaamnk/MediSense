"""Integration tests for P4: multimodal upload (PDF + image + audio) and LangGraph."""

from httpx import AsyncClient

from tests.unit.test_modalities import make_synthetic_png, make_synthetic_wav
from tests.unit.test_pdf_pipeline import make_synthetic_pdf


async def test_multimodal_upload_and_langgraph_parallel_branches(client: AsyncClient):
    reg = await client.post(
        "/api/v1/auth/register",
        json={"username": "multimodal_doc", "password": "StrongPassword123!"},
    )
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    pat_id = (
        await client.post(
            "/api/v1/patients",
            json={"synthetic_label": "Multimodal Synthetic Case", "is_demo": True},
            headers=headers,
        )
    ).json()["id"]

    pdf_bytes = make_synthetic_pdf(
        ["Laboratory Results\nHemoglobin A1c: 6.1 % (Ref: 4.0-5.6) [2026-10-14]\n"]
    )
    png_bytes = make_synthetic_png(64, 64)
    wav_bytes = make_synthetic_wav(0.5)

    r_pdf = await client.post(
        "/api/v1/documents",
        data={"patient_id": pat_id, "modality": "pdf"},
        files={"file": ("report.pdf", pdf_bytes, "application/pdf")},
        headers=headers,
    )
    assert r_pdf.status_code == 201

    r_img = await client.post(
        "/api/v1/documents",
        data={"patient_id": pat_id, "modality": "image"},
        files={"file": ("scan.png", png_bytes, "image/png")},
        headers=headers,
    )
    assert r_img.status_code == 201
    assert "experimental_vision_adapter" in r_img.json()["quality_flags"]

    r_aud = await client.post(
        "/api/v1/documents",
        data={"patient_id": pat_id, "modality": "audio"},
        files={"file": ("consult.wav", wav_bytes, "audio/wav")},
        headers=headers,
    )
    assert r_aud.status_code == 201
    assert "asr_model_unavailable" in r_aud.json()["quality_flags"]

    # Verify authenticated download works for owner
    dl = await client.get(
        f"/api/v1/documents/{r_img.json()['document_id']}/download",
        headers=headers,
    )
    assert dl.status_code == 200
    assert dl.content == png_bytes

    # Run LangGraph workflow across all 3 modalities
    run_resp = await client.post(
        f"/api/v1/patients/{pat_id}/summaries",
        json={"query": "Summarize all uploaded PDF, image, and audio observations."},
        headers=headers,
    )
    assert run_resp.status_code == 201
    run = run_resp.json()
    assert run["status"] == "needs_review"
    branch_step = next(s for s in run["trace"] if s["node"] == "run_modality_branches")
    assert "pdf" in branch_step["detail"]
    assert "image" in branch_step["detail"]
    assert "audio" in branch_step["detail"]
