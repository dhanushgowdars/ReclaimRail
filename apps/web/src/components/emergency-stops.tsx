import { OctagonX } from "lucide-react";

import { OperatorDecisionForm } from "@/components/operator-decision-form";
import { type RecoveryStop } from "@/lib/recovery-api";
import { formatTimestamp } from "@/lib/presentation";

function scopeOf(stop: RecoveryStop): string {
  return stop.account_id === null ? "All recovery" : `Account ${stop.account_id}`;
}

export function EmergencyStops({ stops }: { stops: RecoveryStop[] | null }) {
  const active = stops?.filter((stop) => stop.released_at === null) ?? [];
  const released = stops?.filter((stop) => stop.released_at !== null).slice(0, 5) ?? [];
  const everythingStopped = active.some((stop) => stop.account_id === null);

  return (
    <section className="panel emergency-stops" aria-label="Emergency stop">
      <div className="panel-heading">
        <div>
          <p className="kicker">Emergency stop</p>
          <h2>
            {stops === null
              ? "Emergency stops could not be read"
              : active.length === 0
                ? "Recovery is running"
                : everythingStopped
                  ? "All recovery is stopped"
                  : `Recovery is stopped for ${active.length} account${active.length === 1 ? "" : "s"}`}
          </h2>
          <p>
            A stop blocks new payment links and messages. Checking payments and withdrawing
            unsafe links carries on.
          </p>
        </div>
        <OctagonX size={26} aria-hidden="true" />
      </div>
      {active.map((stop) => (
        <article className="emergency-stops__active" key={stop.stop_id}>
          <strong>{scopeOf(stop)}</strong>
          <p>{stop.reason}</p>
          <small>
            Stopped by {stop.activated_by} on {formatTimestamp(stop.activated_at)}
          </small>
          <OperatorDecisionForm
            url={`/api/recovery/stops/${stop.stop_id}/release`}
            note="Release the stop only when the problem is fixed. New links may be sent after this."
            choices={[{ label: `Release: ${scopeOf(stop)}`, body: {}, secondary: true }]}
            done="Released."
          />
        </article>
      ))}
      {stops !== null && !everythingStopped ? (
        <OperatorDecisionForm
          url="/api/recovery/stops"
          note="Stop all new links and messages now, for every account."
          choices={[{ label: "Stop all recovery", body: {}, secondary: true }]}
          done="All recovery is stopped."
        />
      ) : null}
      {released.length > 0 ? (
        <details>
          <summary>Earlier stops</summary>
          <ul>
            {released.map((stop) => (
              <li key={stop.stop_id}>
                {scopeOf(stop)}: {stop.reason} (released by {stop.released_by},{" "}
                {formatTimestamp(stop.released_at)}: {stop.release_reason})
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}
