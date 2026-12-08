"use client";

import { useState } from "react";
import {
  CriterionEvaluation,
  TrialMatchResponse,
  TrialMatchResult,
  getClinicalTrialMatch,
  startClinicalTrialMatch,
} from "@/services/api";

interface Props {
  patientId: string;
  token: string;
}

function EligibilityBadge({ status }: { status: TrialMatchResult["eligibility_status"] }) {
  const cls =
    status === "Potentially eligible"
      ? "bg-emerald-100 text-emerald-900"
      : status === "Needs review"
        ? "bg-amber-100 text-amber-900"
        : "bg-rose-100 text-rose-900";
  return <span className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${cls}`}>{status}</span>;
}

function CriterionGroup({
  title,
  items,
  accent,
}: {
  title: string;
  items: CriterionEvaluation[];
  accent: string;
}) {
  if (items.length === 0) return null;
  return (
    <div className="space-y-1">
      <h5 className={`text-[11px] font-semibold ${accent}`}>
        {title} ({items.length})
      </h5>
      <ul className="space-y-1">
        {items.map((c) => (
          <li key={c.criterion_id} className="rounded border border-slate-200 bg-white p-2 text-[11px]">
            <div className="flex justify-between gap-2 font-medium text-slate-800">
              <span>
                [{c.criterion_type.toUpperCase()}] {c.original_text}
              </span>
              <span className="shrink-0 text-slate-500">{c.state}</span>
            </div>
            <p className="mt-0.5 text-slate-600">{c.explanation}</p>
            {c.patient_attribute_used && (
              <p className="mt-0.5 text-[10px] text-slate-500">
                Evidence: {c.patient_attribute_used} (source={c.evidence_source_id?.slice(0, 8) ?? "n/a"})
              </p>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function ClinicalTrialsPanel({ patientId, token }: Props) {
  const [locationPref, setLocationPref] = useState("");
  const [includeNonRecruiting, setIncludeNonRecruiting] = useState(false);
  const [match, setMatch] = useState<TrialMatchResponse | null>(null);
  const [expandedNct, setExpandedNct] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  async function handleFindTrials() {
    setLoading(true);
    setError("");
    try {
      const queued = await startClinicalTrialMatch(patientId, token, {
        max_results: 20,
        location_preference: locationPref || undefined,
        include_non_recruiting: includeNonRecruiting,
      });
      setMatch(queued);

      // Poll until terminal state
      let latest = queued;
      for (let i = 0; i < 20; i++) {
        if (latest.status !== "queued" && latest.status !== "processing") break;
        await new Promise((r) => setTimeout(r, 400));
        latest = await getClinicalTrialMatch(queued.match_id, token);
        setMatch(latest);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run clinical trial matching");
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            3. Clinical Trial Discovery &amp; Eligibility Matching
          </h2>
          <p className="text-xs text-slate-600">
            Retrieves candidate studies via Hybrid RAG and evaluates eligibility deterministically.
            Relevance scores never imply enrollment probability or treatment benefit.
          </p>
        </div>
        <button
          type="button"
          onClick={handleFindTrials}
          disabled={loading}
          className="rounded-lg bg-indigo-700 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-600 disabled:opacity-50"
        >
          {loading ? "Matching Trials..." : "Discover Top 20 Trials"}
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-4 text-xs">
        <input
          type="text"
          value={locationPref}
          onChange={(e) => setLocationPref(e.target.value)}
          placeholder="Optional city/state preference (e.g., Boston)"
          className="w-72 rounded-lg border border-slate-300 px-3 py-1.5"
        />
        <label className="flex items-center gap-2 text-slate-700">
          <input
            type="checkbox"
            checked={includeNonRecruiting}
            onChange={(e) => setIncludeNonRecruiting(e.target.checked)}
          />
          Include non-recruiting studies
        </label>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-900">
          {error}
        </div>
      )}

      {match && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            <div className="rounded-lg bg-slate-50 p-2.5 text-xs">
              <div className="text-slate-500">Status</div>
              <div className="font-semibold text-slate-900">{match.status}</div>
            </div>
            <div className="rounded-lg bg-slate-50 p-2.5 text-xs">
              <div className="text-slate-500">Studies Retrieved</div>
              <div className="font-semibold text-slate-900">{match.retrieved_studies_count}</div>
            </div>
            <div className="rounded-lg bg-emerald-50 p-2.5 text-xs">
              <div className="text-emerald-700">Potentially Eligible</div>
              <div className="font-semibold text-emerald-900">{match.potentially_eligible_count}</div>
            </div>
            <div className="rounded-lg bg-amber-50 p-2.5 text-xs">
              <div className="text-amber-700">Needs Review</div>
              <div className="font-semibold text-amber-900">{match.needs_review_count}</div>
            </div>
            <div className="rounded-lg bg-rose-50 p-2.5 text-xs">
              <div className="text-rose-700">Not Eligible</div>
              <div className="font-semibold text-rose-900">{match.not_eligible_count}</div>
            </div>
          </div>

          <div className="space-y-2.5">
            {match.results.map((trial) => {
              const isExpanded = expandedNct === trial.nct_id;
              const loc = trial.locations[0];
              const locStr = loc
                ? [loc.city, loc.state, loc.country].filter(Boolean).join(", ")
                : "Location not listed";
              return (
                <div
                  key={trial.nct_id}
                  className="rounded-lg border border-slate-200 bg-slate-50 p-3.5 text-xs"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono font-semibold text-indigo-800">
                          #{trial.rank_position} {trial.nct_id}
                        </span>
                        <EligibilityBadge status={trial.eligibility_status} />
                        <span className="rounded bg-slate-200 px-2 py-0.5 text-[10px] font-medium">
                          {trial.recruitment_status}
                        </span>
                        {trial.phase && (
                          <span className="rounded bg-slate-200 px-2 py-0.5 text-[10px]">
                            {trial.phase}
                          </span>
                        )}
                      </div>
                      <h3 className="mt-1 text-sm font-semibold text-slate-900">{trial.title}</h3>
                      <p className="mt-0.5 text-[11px] text-slate-600">
                        Relevance: {trial.relevance_score.toFixed(4)} • Location: {locStr} • Updated:{" "}
                        {trial.registry_updated_at ?? "unknown"}
                      </p>
                      <p className="mt-1 text-slate-700">{trial.explanation}</p>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <a
                        href={trial.source_url}
                        target="_blank"
                        rel="noreferrer"
                        className="rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
                      >
                        ClinicalTrials.gov
                      </a>
                      <button
                        type="button"
                        onClick={() => setExpandedNct(isExpanded ? null : trial.nct_id)}
                        className="rounded bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-slate-700"
                      >
                        {isExpanded ? "Hide Criteria" : "Eligibility Breakdown"}
                      </button>
                    </div>
                  </div>

                  {isExpanded && (
                    <div className="mt-3 space-y-2 border-t border-slate-200 pt-3">
                      <CriterionGroup
                        title="Passed Criteria"
                        items={trial.matched_criteria}
                        accent="text-emerald-800"
                      />
                      <CriterionGroup
                        title="Failed Criteria"
                        items={trial.failed_criteria}
                        accent="text-rose-800"
                      />
                      <CriterionGroup
                        title="Unknown Information (Not Assumed Negative)"
                        items={trial.unknown_criteria}
                        accent="text-amber-800"
                      />
                      <CriterionGroup
                        title="Requires Clinician Review"
                        items={trial.review_criteria}
                        accent="text-amber-900"
                      />
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}
