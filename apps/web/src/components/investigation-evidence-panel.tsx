import type { RecoveryCaseDetail } from "@/lib/recovery-api";
import { formatTimestamp, titleCase } from "@/lib/presentation";

type Investigation = RecoveryCaseDetail["investigations"][number];
type Step = Investigation["steps"][number];

function stepAnchor(sessionId: string, sequence: number): string {
  return `investigation-${encodeURIComponent(sessionId)}-step-${sequence}`;
}

function CitationList({
  label,
  ids,
  investigation,
  evidenceSteps,
}: {
  label: string;
  ids: string[];
  investigation: Investigation;
  evidenceSteps: Map<string, Step>;
}) {
  return <div className="investigation-citations">
    <b>{label}</b>
    {ids.length === 0 ? <span>No citations recorded.</span> : <ul>
      {[...new Set(ids)].map((id) => {
        const step = evidenceSteps.get(id);
        return <li key={id}>{step
          ? <a href={`#${stepAnchor(investigation.session_id, step.sequence_number)}`}>
            <code>{id}</code> — {titleCase(step.tool_name)}, observation {step.sequence_number}
          </a>
          : <span><code>{id}</code> — unavailable in this investigation transcript</span>}
        </li>;
      })}
    </ul>}
  </div>;
}

export function InvestigationEvidencePanel({
  investigation,
  detail,
}: {
  investigation: Investigation;
  detail: RecoveryCaseDetail;
}) {
  const evidenceSteps = new Map<string, Step>();
  for (const step of [...investigation.steps].sort((left, right) => left.sequence_number - right.sequence_number)) {
    for (const id of step.evidence_ids) {
      if (!evidenceSteps.has(id)) evidenceSteps.set(id, step);
    }
  }
  const paymentEvidence = new Map(detail.payment_evidence.map((item) => [item.evidence_id, item]));
  const truthEvidence = new Map(detail.payment_truth.map((item) => [`truth:${item.truth_snapshot_id}`, item]));
  const incomplete = ["running", "fallback", "failed_safe"].includes(investigation.status);

  return <section className="trace-citations investigation-evidence" aria-label="Evidence investigation">
    <b>Evidence investigation — {investigation.shadow_mode ? "shadow review" : "model review"}</b>
    <p>Model explanations and hypothesis labels require review. Deterministic payment truth and policy remain authoritative.</p>
    <article>
      <strong>{titleCase(investigation.status)} — {investigation.result_summary ?? "No conclusion recorded yet."}</strong>
      {incomplete ? <p className="brain-fallback">Investigation incomplete. This transcript does not establish a verified AI conclusion.</p> : null}
      {investigation.status === "abstained" ? <p className="brain-fallback">The investigator abstained. Review the missing or conflicting evidence below.</p> : null}
      <span>Recorded reason: {titleCase(investigation.terminal_reason ?? "running")}</span>
      <span>Case v{investigation.case_version} · truth v{investigation.truth_version} · evidence cutoff {formatTimestamp(investigation.evidence_cutoff_at)}</span>
      <span>{titleCase(investigation.provider)}{investigation.model_name ? ` · ${investigation.model_name}` : ""} · {investigation.tool_call_count} read-only calls · {investigation.input_token_count + investigation.output_token_count} tokens</span>
      <CitationList label="Conclusion evidence" ids={investigation.result_evidence_ids} investigation={investigation} evidenceSteps={evidenceSteps} />
    </article>
    {investigation.hypotheses.length ? <b>Model hypotheses</b> : <p>No hypotheses were recorded.</p>}
    {investigation.hypotheses.map((hypothesis) => <article key={hypothesis.hypothesis_key}>
      <strong>{hypothesis.claim}</strong>
      <span>Model label: {titleCase(hypothesis.status)}</span>
      {hypothesis.status === "supported" && hypothesis.supporting_evidence_ids.length === 0
        ? <p className="brain-fallback">No supporting citations were recorded for this older hypothesis. Treat it as unverified.</p> : null}
      {hypothesis.status === "contradicted" && hypothesis.contradicting_evidence_ids.length === 0
        ? <p className="brain-fallback">No contradicting citations were recorded for this older hypothesis. Treat it as unverified.</p> : null}
      <CitationList label="Supporting evidence" ids={hypothesis.supporting_evidence_ids} investigation={investigation} evidenceSteps={evidenceSteps} />
      <CitationList label="Contradicting evidence" ids={hypothesis.contradicting_evidence_ids} investigation={investigation} evidenceSteps={evidenceSteps} />
      {hypothesis.missing_questions.length ? <div><b>Unanswered questions</b><ul>{hypothesis.missing_questions.map((question, index) => <li key={index}>{question}</li>)}</ul></div> : null}
      {hypothesis.next_observation ? <span>Next observation: {hypothesis.next_observation}</span> : null}
    </article>)}
    <b>Recorded tool observations</b>
    {investigation.steps.length === 0 ? <p>No evidence tool observations were recorded.</p> : null}
    {investigation.steps.map((step) => <article id={stepAnchor(investigation.session_id, step.sequence_number)} key={step.sequence_number}>
      <strong>{step.sequence_number}. {titleCase(step.tool_name)} — {titleCase(step.outcome)}</strong>
      <span>Observed {formatTimestamp(step.completed_at)} · cumulative calls {step.cumulative_tool_calls} · {step.elapsed_ms}ms</span>
      {step.error_code ? <span>Recorded retrieval issue: {titleCase(step.error_code)}</span> : null}
      {step.evidence_ids.length === 0 ? <span>No evidence IDs were returned.</span> : <ul>{[...new Set(step.evidence_ids)].map((id) => {
        const evidence = paymentEvidence.get(id);
        const truth = truthEvidence.get(id);
        return <li key={id}>
          <code>{id}</code>
          {evidence ? <div>
            <strong>{titleCase(evidence.fact_name)}: {titleCase(evidence.fact_value)}</strong>
            <span>{titleCase(evidence.source)} · {evidence.verified ? "Verified source record" : "Unverified source record"} · observed {formatTimestamp(evidence.observed_at)}</span>
            {evidence.unavailable_reason ? <span>Unavailable reason: {titleCase(evidence.unavailable_reason)}</span> : null}
          </div> : truth ? <div>
            <strong>Deterministic truth v{truth.version}: {titleCase(truth.state)}</strong>
            {truth.conflict_codes.length ? <span>Recorded conflicts: {truth.conflict_codes.map(titleCase).join(", ")}</span> : null}
          </div> : <span>Source reference returned by this tool. Fact details are not available in this case view.</span>}
        </li>;
      })}</ul>}
    </article>)}
    <p>Citation links identify retrieved sources. They do not certify that a source supports every model claim.</p>
  </section>;
}
