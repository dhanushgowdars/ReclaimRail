# Phase 17 — Gemini Evidence Investigator

## Status

Core runtime merged through PR #19 as merge `1912645`. PostgreSQL migration/schema checks, the full
backend suite, frontend gates, GitHub CI and owner-only authorship passed. Corrective closure remains
open until a real Gemini frozen-corpus benchmark report is recorded and reviewed.

## Delivered runtime

- A versioned registry of 11 read-only evidence tools. Unknown tools, mutation-shaped requests,
  extra arguments, cross-case IDs and observations after the session cutoff fail closed.
- Case-backed policy capabilities and privacy-bounded, account/currency/method-scoped aggregate
  outcomes. Aggregate results contain no case or customer identifiers and require a cohort of three.
- A durable investigation session, ordered tool transcript and versioned hypothesis ledger.
- A bounded loop with tool-call, model-retry, token and wall-clock budgets.
- Strict structured model turns: call one tool, complete with citations, or explicitly abstain.
- Citation validation against evidence IDs returned earlier in the same session.
- An isolated Gemini adapter using JSON-schema output with automatic function calling disabled.
- A bounded availability layer that retries only transient provider failures with exponential
  backoff and jitter, then moves through an explicit configured model route.
- Safe per-attempt benchmark evidence: model, attempt number, outcome, latency and sanitized
  provider code/status. Raw provider bodies and credentials are never recorded.
- Recursive removal of secret/contact fields before model-visible tool output.
- Idempotent ownership per `(recovery_case_id, case_version)` and stale-version invalidation when
  payment truth changes.
- Shadow-mode wiring beside the existing planner. Investigation failure cannot block deterministic
  recovery, and the investigator has no action/execution tool.
- A reviewer-safe API and minimal case-page trace containing versions, cutoff, steps, hypotheses,
  evidence IDs, budget consumption, terminal state and labelled fallback.

## Authority boundary

The investigator may read and explain persisted evidence. It cannot create a payment link, contact a
customer, approve an action, change payment truth or invoke a provider mutation. The existing
deterministic policy remains authoritative. Provider reconciliation persists normalized observations
to `payment_evidence`; investigator tools read that ledger rather than exposing an unledgered raw
provider response to Gemini.

## Different evidence paths proved

The service contract suite executes these distinct model-selected sequences:

1. `get_truth_snapshot` → `get_verified_webhooks`;
2. `get_provider_payment` → `get_internal_payment` → `get_recovery_history`;
3. `get_provider_order` → `get_route_health` → `get_payment_link_status`.

These are provider-adapter scripts for deterministic testing, not claims about production model
quality. The corrective closure adds a ten-scenario frozen corpus and real Gemini runner that records
tool selection and efficiency, terminal compatibility, citation validity, abstention accuracy,
malformed output, provider failure, fail-safe frequency, latency and token use. Monetary cost remains
labelled unavailable until model pricing is pinned. Semantic claim validation remains honestly
labelled unavailable until Phase 18. A real diagnostic call to `gemini-3.5-flash` returned
`503 UNAVAILABLE`; that failed-safe result triggered transport hardening and is not counted as
successful model-quality evidence.

## Persistence

Migration `e7a1c2d3f417` adds:

- `recovery_investigation_sessions`;
- `recovery_investigation_steps`; and
- `recovery_investigation_hypotheses`.

The session unique constraint prevents duplicate investigations for the same case version. A newer
truth version increments the recovery-case version and marks a running older investigation
`failed_safe` with `superseded_by_new_evidence`.

## Merged verification

- backend: 686 passed, 1 skipped;
- Ruff format/check: passed for 249 files;
- strict mypy: passed for 119 source files;
- Alembic upgrade/check: passed at `e7a1c2d3f417`;
- frontend install/audit/lint/production build: passed with zero npm vulnerabilities;
- GitHub CI: four checks passed;
- feature commit: `fac8309`;
- merge: PR #19, merge `1912645`; and
- author and committer: `Dhanush R S <dhanushrs981@gmail.com>`.

## Real-model closure command

From `apps/api`, with `GEMINI_API_KEY` configured only in the local environment:

```powershell
uv run --frozen python -m scripts.run_investigator_benchmark `
  --output "../../.runtime/phase17-investigator-benchmark.json"
```

The live runner evaluates each requested model independently with the same bounded transient-retry
policy. Provide `--models` with comma-separated model IDs to compare models on the same frozen
corpus. Production shadow mode uses the explicit
`RECLAIMRAIL_RECOVERY_INVESTIGATOR_MODEL_NAMES` route; this is availability routing, not permission
to select an unbenchmarked model as the winner. The report contains no API key and includes average
provider attempts and failover rate. Provider failures are measured separately from malformed model
output. The runner selects no model unless citations are perfect, provider and malformed-output
rates are zero, and truth compatibility, tool selection and abstention are each at least 80%. The
generated report must be reviewed before Phase 18 begins.

## Required final commands

From `apps/api` with the local services and `.env` configured:

```powershell
uv sync --locked --group dev
uv run --frozen ruff format --check .
uv run --frozen ruff check .
uv run --frozen mypy app
uv run --frozen alembic upgrade head
uv run --frozen alembic check
uv run --frozen pytest -q
```

From `apps/web`:

```powershell
npm ci --include=optional
npm audit
npm run lint
npm run build
```
