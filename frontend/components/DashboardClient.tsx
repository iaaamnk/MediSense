"use client";

import { useEffect, useState } from "react";
import ClinicalTrialsPanel from "@/components/ClinicalTrialsPanel";
import {
  DemoScenario,
  EvidenceItem,
  HealthResponse,
  Modality,
  RetrievalMode,
  RetrievedPassage,
  RunStatusResponse,
  fetchDemoScenario,
  fetchHealth,
  issueDemoToken,
  listPatientEvidence,
  retrievePassages,
  reviewEvidence,
  runSummaryWorkflow,
  uploadDocument,
} from "@/services/api";

export default function DashboardClient() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [demo, setDemo] = useState<DemoScenario | null>(null);
  const [token, setToken] = useState<string>("");
  const [evidence, setEvidence] = useState<EvidenceItem[]>([]);
  const [modality, setModality] = useState<Modality>("pdf");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [query, setQuery] = useState(
    "Summarize Hemoglobin A1c, fasting glucose, and blood pressure trends with citations."
  );
  const [mode, setMode] = useState<RetrievalMode>("hybrid");
  const [passages, setPassages] = useState<RetrievedPassage[]>([]);
  const [runResult, setRunResult] = useState<RunStatusResponse | null>(null);
  const [statusMsg, setStatusMsg] = useState<string>("");
  const [errorMsg, setErrorMsg] = useState<string>("");
  const [busy, setBusy] = useState<boolean>(false);

  useEffect(() => {
    fetchHealth()
      .then(setHealth)
      .catch(() => setErrorMsg("Backend API unreachable at configured NEXT_PUBLIC_API_URL."));
  }, []);

  async function handleLoadDemo() {
    setBusy(true);
    setErrorMsg("");
    setStatusMsg("Loading synthetic demo workspace...");
    try {
      const [demoData, tok] = await Promise.all([fetchDemoScenario(), issueDemoToken()]);
      setDemo(demoData);
      setToken(tok.access_token);
      if (demoData.sample_queries.length > 0) {
        setQuery(demoData.sample_queries[0]);
      }
      const ev = await listPatientEvidence(demoData.patient_id, tok.access_token);
      setEvidence(ev);
      setStatusMsg(`Loaded ${demoData.synthetic_label} (${ev.length} extracted items).`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load demo");
    } finally {
      setBusy(false);
    }
  }

  async function handleUpload(e: React.FormEvent) {
    e.preventDefault();
    if (!demo || !token || !selectedFile) return;
    setBusy(true);
    setErrorMsg("");
    setStatusMsg(`Uploading ${modality.toUpperCase()} document...`);
    try {
      const res = await uploadDocument(demo.patient_id, modality, selectedFile, token);
      const ev = await listPatientEvidence(demo.patient_id, token);
      setEvidence(ev);
      setStatusMsg(
        `Processed job ${res.job_id.slice(0, 8)}: ${res.evidence_count} evidence items extracted.`
      );
      setSelectedFile(null);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleReview(evId: string, decision: "approved" | "rejected") {
    if (!demo || !token) return;
    setBusy(true);
    setErrorMsg("");
    try {
      await reviewEvidence(evId, decision, token, undefined, `Reviewer marked ${decision} in UI`);
      const ev = await listPatientEvidence(demo.patient_id, token);
      setEvidence(ev);
      setStatusMsg(`Recorded human review decision '${decision}' for ${evId.slice(0, 8)}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Review update failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleRetrieve() {
    if (!demo || !token) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await retrievePassages(demo.patient_id, query, mode, token);
      setPassages(res.passages);
      setStatusMsg(`Retrieved ${res.passages.length} passages using ${mode.toUpperCase()} RAG.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Retrieval failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleRunWorkflow() {
    if (!demo || !token) return;
    setBusy(true);
    setErrorMsg("");
    setStatusMsg("Running LangGraph conditional workflow...");
    try {
      const run = await runSummaryWorkflow(demo.patient_id, query, token);
      setRunResult(run);
      setStatusMsg(`Workflow ${run.run_id.slice(0, 8)} finished with status '${run.status}'.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Workflow run failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto max-w-6xl space-y-6 px-4 py-8">
      <header className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold text-slate-900">MediSense AI</h1>
            <p className="text-sm text-slate-600">
              Multimodal Healthcare Intelligence &amp; Agentic AI Workspace
            </p>
          </div>
          <div className="flex items-center gap-3">
            <span className="rounded-full bg-amber-100 px-3 py-1 text-xs font-medium text-amber-900">
              Mode: {health?.model_mode ?? "unknown"}
            </span>
            <span
              className={`rounded-full px-3 py-1 text-xs font-medium ${
                health?.status === "ok"
                  ? "bg-emerald-100 text-emerald-800"
                  : "bg-rose-100 text-rose-800"
              }`}
            >
              API: {health?.status ?? "offline"}
            </span>
            <button
              onClick={handleLoadDemo}
              disabled={busy}
              className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
            >
              Load Synthetic Demo
            </button>
          </div>
        </div>
        <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
          <strong>Clinical Safety Boundary:</strong>{" "}
          {health?.disclaimer ??
            "Educational and research prototype using synthetic data only. Not for diagnosis, prescribing, or clinical triage."}
        </div>
      </header>

      {(statusMsg || errorMsg) && (
        <div
          className={`rounded-lg border px-4 py-3 text-sm ${
            errorMsg
              ? "border-rose-200 bg-rose-50 text-rose-900"
              : "border-sky-200 bg-sky-50 text-sky-900"
          }`}
        >
          {errorMsg || statusMsg}
        </div>
      )}

      {demo && (
        <div className="grid gap-6 lg:grid-cols-2">
          <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <h2 className="text-lg font-semibold">1. Multimodal Document Intake</h2>
            <p className="text-xs text-slate-500">
              Active Workspace: <span className="font-medium text-slate-700">{demo.synthetic_label}</span>
            </p>
            <form onSubmit={handleUpload} className="space-y-3">
              <div className="flex flex-wrap gap-3">
                <select
                  value={modality}
                  onChange={(e) => setModality(e.target.value as Modality)}
                  className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
                >
                  <option value="pdf">PDF Lab / Report</option>
                  <option value="image">Medical Image (Experimental)</option>
                  <option value="audio">Consultation Audio (Experimental)</option>
                </select>
                <input
                  type="file"
                  onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
                  className="text-sm text-slate-700"
                />
              </div>
              <button
                type="submit"
                disabled={busy || !selectedFile}
                className="rounded-lg bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-600 disabled:opacity-50"
              >
                Upload &amp; Extract Evidence
              </button>
            </form>

            <div className="pt-2">
              <h3 className="mb-2 text-sm font-semibold text-slate-800">
                Normalized Evidence Timeline ({evidence.length})
              </h3>
              <div className="max-h-96 space-y-2 overflow-y-auto pr-1">
                {evidence.map((item) => (
                  <div
                    key={item.id}
                    className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-slate-900">
                        [{item.modality.toUpperCase()}]{" "}
                        {String(item.value.test_name ?? item.kind)}
                      </span>
                      <span className="rounded bg-slate-200 px-2 py-0.5 text-[11px] font-medium">
                        v{item.version} • {item.review_status}
                      </span>
                    </div>
                    <p className="mt-1 text-slate-700">
                      {item.value.raw_value !== undefined
                        ? `${String(item.value.raw_value)} ${String(item.value.unit ?? "")} (Ref: ${String(item.value.reference_range ?? "n/a")})`
                        : String(item.value.description ?? item.value.transcript_summary ?? "")}
                    </p>
                    <p className="mt-1 text-[11px] text-slate-500">
                      Locator: {JSON.stringify(item.source_locator)}
                    </p>
                    {item.quality_flags.length > 0 && (
                      <div className="mt-1 flex flex-wrap gap-1">
                        {item.quality_flags.map((flag) => (
                          <span
                            key={flag}
                            className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-900"
                          >
                            {flag}
                          </span>
                        ))}
                      </div>
                    )}
                    <div className="mt-2 flex gap-2">
                      <button
                        type="button"
                        onClick={() => handleReview(item.id, "approved")}
                        className="rounded bg-emerald-600 px-2 py-1 text-[11px] text-white hover:bg-emerald-500"
                      >
                        Approve
                      </button>
                      <button
                        type="button"
                        onClick={() => handleReview(item.id, "rejected")}
                        className="rounded bg-rose-600 px-2 py-1 text-[11px] text-white hover:bg-rose-500"
                      >
                        Reject
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </section>

          <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <h2 className="text-lg font-semibold">2. Hybrid RAG &amp; LangGraph Synthesis</h2>
            <textarea
              rows={3}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="w-full rounded-lg border border-slate-300 p-2.5 text-sm"
            />
            <div className="flex flex-wrap items-center gap-2">
              <select
                value={mode}
                onChange={(e) => setMode(e.target.value as RetrievalMode)}
                className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
              >
                <option value="hybrid">Hybrid (Dense + BM25 + RRF)</option>
                <option value="dense">Dense Only</option>
                <option value="bm25">BM25 Only</option>
              </select>
              <button
                type="button"
                onClick={handleRetrieve}
                disabled={busy}
                className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium hover:bg-slate-50"
              >
                Retrieve Passages
              </button>
              <button
                type="button"
                onClick={handleRunWorkflow}
                disabled={busy}
                className="rounded-lg bg-emerald-700 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-600"
              >
                Run LangGraph Summary
              </button>
            </div>

            {passages.length > 0 && (
              <div className="space-y-2">
                <h3 className="text-sm font-semibold">Retrieved Passages ({passages.length})</h3>
                <div className="max-h-52 space-y-2 overflow-y-auto">
                  {passages.map((p) => (
                    <div key={p.chunk_id} className="rounded-lg border border-slate-200 p-2.5 text-xs">
                      <div className="flex justify-between font-medium text-slate-800">
                        <span>
                          {p.source_type} • {p.locator}
                        </span>
                        <span>RRF={p.score}</span>
                      </div>
                      <p className="mt-1 whitespace-pre-wrap text-slate-700">{p.content}</p>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {runResult && runResult.synthesis && (
              <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-slate-900">
                    Workflow Status: {runResult.status} ({runResult.duration_ms} ms)
                  </span>
                  <span className="rounded bg-amber-100 px-2 py-0.5 text-amber-900">
                    review_required={String(runResult.review_required)}
                  </span>
                </div>
                <p className="text-slate-800">{runResult.synthesis.summary_text}</p>
                <div>
                  <h4 className="font-semibold text-slate-800">Cited Claims</h4>
                  <ul className="mt-1 list-disc space-y-1 pl-4">
                    {runResult.synthesis.claims.map((c, idx) => (
                      <li key={idx}>
                        {c.claim}{" "}
                        <span className="text-slate-500">
                          [{c.source_type} | {c.locator} | supported={String(c.supported)}]
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
                <div>
                  <h4 className="font-semibold text-slate-800">LangGraph Execution Trace</h4>
                  <div className="mt-1 space-y-1">
                    {runResult.trace.map((step, i) => (
                      <div key={i} className="flex justify-between text-[11px] text-slate-600">
                        <span>
                          {step.node} ({step.status}) — {step.detail}
                        </span>
                        <span>{step.duration_ms} ms</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </section>
        </div>
      )}

      {demo && token && <ClinicalTrialsPanel patientId={demo.patient_id} token={token} />}
    </main>
  );
}
