"""Integration tests for P3: LangGraph workflow, demo scenario, and citation trace."""

from httpx import AsyncClient


async def test_demo_scenario_and_langgraph_summary_workflow(client: AsyncClient):
    demo_resp = await client.get("/api/v1/demo")
    assert demo_resp.status_code == 200
    demo_data = demo_resp.json()
    patient_id = demo_data["patient_id"]
    assert len(demo_data["sample_documents"]) == 1

    tok_resp = await client.post("/api/v1/auth/demo-token")
    assert tok_resp.status_code == 200
    headers = {"Authorization": f"Bearer {tok_resp.json()['access_token']}"}

    run_resp = await client.post(
        f"/api/v1/patients/{patient_id}/summaries",
        json={"query": "Summarize Hemoglobin A1c and blood pressure values."},
        headers=headers,
    )
    assert run_resp.status_code == 201
    run = run_resp.json()
    assert run["model_mode"] == "demo"
    assert run["status"] == "needs_review"
    assert run["review_required"] is True
    assert run["synthesis"] is not None
    assert len(run["synthesis"]["claims"]) >= 2
    assert all(c["supported"] is True for c in run["synthesis"]["claims"])

    node_names = [step["node"] for step in run["trace"]]
    assert "validate_and_route" in node_names
    assert "run_modality_branches" in node_names
    assert "retrieve_authorized_evidence" in node_names
    assert "validate_schema_and_citations" in node_names
    assert "human_review_gate" in node_names

    # Inspect run via GET /api/v1/runs/{run_id}
    inspect_resp = await client.get(f"/api/v1/runs/{run['run_id']}", headers=headers)
    assert inspect_resp.status_code == 200
    assert inspect_resp.json()["run_id"] == run["run_id"]


async def test_workflow_with_missing_documents_skips_modality_branches(client: AsyncClient):
    reg = await client.post(
        "/api/v1/auth/register",
        json={"username": "empty_pat_user", "password": "StrongPassword123!"},
    )
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    pat_id = (
        await client.post(
            "/api/v1/patients",
            json={"synthetic_label": "Empty Patient", "is_demo": True},
            headers=headers,
        )
    ).json()["id"]

    run_resp = await client.post(
        f"/api/v1/patients/{pat_id}/summaries",
        json={"query": "Summarize patient records", "include_reference": False},
        headers=headers,
    )
    assert run_resp.status_code == 201
    run = run_resp.json()
    assert run["status"] == "needs_review"
    branch_step = next(s for s in run["trace"] if s["node"] == "run_modality_branches")
    assert branch_step["status"] == "skipped"
