import type { RecoveryCaseDetail } from "@/lib/recovery-api";
import { formatTimestamp, titleCase } from "@/lib/presentation";

type PlanningRun = RecoveryCaseDetail["agent_runs"][number];

export function PlannerResultSummary({ run }: { run: PlanningRun | undefined }) {
  const trace = run?.ai_trace;
  const deterministic = run !== undefined &&
    (trace?.fallback_used === true || run.planner_provider.startsWith("deterministic"));
  const hasRecommendation = !deterministic && Boolean(trace?.recommended_action);
  const providerLabel = run === undefined ? "No saved plan" :
    deterministic ? "Deterministic recovery plan" : titleCase(run.planner_provider);

  return <>
    <div className="decision-boundary"><strong>Payment truth and policy govern recovery.</strong><span>AI may investigate and propose. Execution remains subject to deterministic policy and required human authorization.</span></div>
    <div className="decision-provider"><span>{run ? `Saved planning run ${run.run_number}` : "Awaiting a planning run"}</span><strong>{providerLabel}</strong></div>
    {run ? <p className="brain-tools">Started {formatTimestamp(run.started_at)}. This is a saved result; opening this page does not request a new AI response.</p> : null}
    {deterministic ? <p className="brain-fallback"><b>AI recommendation was not used.</b> Deterministic recovery logic produced this plan.{trace?.fallback_reason ? ` Recorded reason: ${titleCase(trace.fallback_reason)}.` : null}</p> : run && !hasRecommendation ? <p className="brain-fallback"><b>No AI recommendation is recorded for this run.</b> The saved provider label alone does not establish a successful AI result.</p> : null}
    <p className="decision-summary">{run?.reasoning_summary ?? "No planner reasoning is available for this case."}</p>
    {hasRecommendation && trace ? <>
      <dl className="brain-facts">
        {trace.root_cause_category ? <div><dt>Recorded diagnosis</dt><dd>{titleCase(trace.root_cause_category)}</dd></div> : null}
        {trace.recoverability_assessment ? <div><dt>Recoverability</dt><dd>{titleCase(trace.recoverability_assessment)}</dd></div> : null}
        <div><dt>AI recommendation</dt><dd>{titleCase(trace.recommended_action!)}</dd></div>
        <div><dt>Evidence references</dt><dd>{trace.evidence_references.length ? `${trace.evidence_references.length} persisted references` : "No evidence references recorded; support is unverified"}</dd></div>
      </dl>
      {trace.operator_explanation ? <p className="brain-operator-explanation"><b>Recorded explanation:</b> {trace.operator_explanation}</p> : null}
    </> : null}
  </>;
}
