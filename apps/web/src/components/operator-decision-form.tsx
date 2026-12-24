"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

type Choice = { label: string; body: Record<string, unknown>; secondary?: boolean; disabled?: boolean };

/** A decision by a signed-in reviewer. Every decision needs a reason. */
export function OperatorDecisionForm({
  url,
  note,
  choices,
  done,
}: {
  url: string;
  note: string;
  choices: Choice[];
  done: string;
}) {
  const router = useRouter();
  const [reason, setReason] = useState("");
  const [state, setState] = useState<"idle" | "working" | "done" | "error">("idle");
  const [message, setMessage] = useState("");

  async function decide(choice: Choice) {
    setState("working");
    setMessage("");
    try {
      const response = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...choice.body, operator_id: "merchant-reviewer", reason }),
      });
      if (!response.ok) {
        const body = (await response.json().catch(() => ({}))) as { detail?: unknown };
        throw new Error(typeof body.detail === "string" ? body.detail : "This was not accepted");
      }
      setState("done");
      setMessage(done);
      setReason("");
      router.refresh();
    } catch (error) {
      setState("error");
      setMessage(error instanceof Error ? error.message : "This could not be recorded");
    }
  }

  return (
    <div className="review-decision-controls">
      <p>{note}</p>
      <label>
        Reason
        <input
          value={reason}
          maxLength={1000}
          onChange={(event) => setReason(event.target.value)}
          placeholder="Why are you doing this?"
        />
      </label>
      <div>
        {choices.map((choice) => (
          <button
            key={choice.label}
            type="button"
            className={choice.secondary ? "is-secondary" : ""}
            disabled={state === "working" || choice.disabled || reason.trim().length < 3}
            onClick={() => decide(choice)}
          >
            {choice.label}
          </button>
        ))}
      </div>
      <p role="status" className={`review-decision-controls__${state}`}>
        {message}
      </p>
    </div>
  );
}
