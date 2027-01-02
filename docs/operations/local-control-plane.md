# Local ReclaimRail control plane

Phase 11B replaces session-scoped PowerShell background jobs with one tracked local
process controller. The process manifest contains the API, isolated webhook ingress,
frontend and all nine background workers.

## Start

Run from the repository root in Windows PowerShell:

```powershell
.\scripts\ReclaimRail-Local.ps1
```

The controller performs these checks before opening the demo:

1. verifies `uv`, `npm.cmd`, `apps/api/.env` and `apps/web/.env.local`;
2. starts PostgreSQL and Redis unless `-SkipDocker` is supplied;
3. refuses to take ports 3000, 8000 or 8001 from an unknown process;
4. applies pending Alembic migrations;
5. starts the API, webhook ingress, nine workers and frontend;
6. waits for database, Redis, all worker heartbeats and the frontend.

Runtime logs and PID state are written under `.runtime`, which is ignored by Git.

## Inspect

```powershell
.\scripts\ReclaimRail-Local.ps1 -Action Status
Invoke-RestMethod http://127.0.0.1:8000/health/workers
Invoke-RestMethod http://127.0.0.1:8000/health/queues
```

Worker health distinguishes `healthy`, `starting`, `delayed`, `degraded`, `stopping`
and `down`. Queue diagnostics expose database work queues, Redis stream depth, consumer
pending messages and dead letters without returning secrets or raw exception messages.

## Restart or stop

```powershell
.\scripts\ReclaimRail-Local.ps1 -Restart
.\scripts\ReclaimRail-Local.ps1 -Action Stop
```

Shutdown reads only PIDs written by the controller and terminates each explicit process
tree. It never selects arbitrary Python or Node processes and never pipes raw process IDs
into `Stop-Process`.

Cloudflare tunnel startup remains separate because the public URL changes and must be
copied into the Razorpay webhook configuration. ReclaimRail still treats only the signed
webhook ingress as payment truth.

Switch these refund events on there as well: `refund.created`, `refund.processed` and `refund.failed`. Without `refund.failed`
nobody notices that a return did not reach the customer (`docs/contracts.md`, section 45).

## Outages

The `incident-detection` worker finds outages, ends them and plans the steps after them. The
`payment-lab-recovery` worker looks again at the cases that wait. No other process is needed.
The settings begin with `RECLAIMRAIL_INCIDENT_` and `RECLAIMRAIL_OUTAGE_RESUME_`; see
`apps/api/.env.example`. If the detector stops, its last outage holds recovery for at most two
windows and 15 minutes more.

```powershell
$Headers = @{ "X-ReclaimRail-Reviewer-Token" = $env:RR_REVIEWER_TOKEN }
Invoke-RestMethod "http://127.0.0.1:8000/recovery/dashboard/outages?state=all" -Headers $Headers
```

Practice outages need `RECLAIMRAIL_INCIDENT_TEST_DRILL_ENABLED=true`. They are labelled `DRILL`
everywhere and are always refused in production.

## Hours for messages

Messages to customers leave from 9:00 to 21:00 in the shop's time zone. One that is planned later waits and is checked again in the morning. To test a message at night on your own
machine, set in `apps/api/.env`:

```dotenv
RECLAIMRAIL_CONTACT_HOURS_START=0
RECLAIMRAIL_CONTACT_HOURS_END=24
```

## Asking the purchase investigator

No worker asks an AI model. An operator can ask for one case, when `RECLAIMRAIL_RECOVERY_INVESTIGATOR_ON_REQUEST_ENABLED=true` and `RECLAIMRAIL_GROQ_API_KEY` is set. **Both are off by
default. Switching them on sends the evidence of that purchase to Groq.** The investigator did not pass its pilot, so leave it off until a new evaluation is approved.

```powershell
$Headers = @{ "X-ReclaimRail-Operator-Token" = $env:RR_OPERATOR_TOKEN }
$Body = @{ requested_by = "operator-1"; reason = "Two payments, one unclear" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/recovery/cases/<case-id>/investigations" `
    -Headers $Headers -ContentType "application/json" -Body $Body
```

An old `.env` may still contain `RECLAIMRAIL_RECOVERY_INVESTIGATOR_SHADOW_ENABLED`. It has no effect any more and can be removed.

## Human approval gate

Recovery payment-link actions at or above
`RECLAIMRAIL_RECOVERY_APPROVAL_THRESHOLD_MINOR` pause before provider execution. Set a
separate operator credential in `apps/api/.env`:

The default approval threshold is ₹10,000 (`1000000` minor units). This review
threshold is intentionally lower than the ₹50,000 hard automation boundary: an
operator may approve an otherwise policy-allowed action in that band, while an
amount above the hard boundary remains escalated and cannot reach provider execution.

```dotenv
RECLAIMRAIL_RECOVERY_APPROVAL_THRESHOLD_MINOR=1000000
RECLAIMRAIL_RECOVERY_APPROVAL_TTL_SECONDS=86400
RECLAIMRAIL_RECOVERY_OPERATOR_ACCESS_TOKEN=<long-random-operator-secret>
```

For the protected-review controls in the local demo, add the same operator secret to
`apps/web/.env.local`; it is used only by Next.js server routes and is never sent to the
browser:

```dotenv
RECLAIMRAIL_RECOVERY_OPERATOR_ACCESS_TOKEN=<same-long-random-operator-secret>
```

Every decision records the dedicated server credential, reviewer identity, reason and
current approval version. The browser is allowed to request a review only after it has
passed the separate Payment Lab reviewer-code check. The API can also be operated
directly for troubleshooting:

```powershell
$Headers = @{ "X-ReclaimRail-Operator-Token" = $env:RR_OPERATOR_TOKEN }
$Queue = Invoke-RestMethod `
    -Uri "http://127.0.0.1:8000/recovery/approvals?status=pending" `
    -Headers $Headers

$Approval = $Queue.approvals | Select-Object -First 1
$Body = @{
    decision = "approve"
    reviewer_id = "demo-operator"
    reason = "Verified amount, provider failure, and policy evidence"
    expected_version = $Approval.version
} | ConvertTo-Json

Invoke-RestMethod `
    -Method Post `
    -Uri "http://127.0.0.1:8000/recovery/approvals/$($Approval.approval_id)/decision" `
    -Headers $Headers `
    -ContentType "application/json" `
    -Body $Body
```

Approval releases only the gated action. The action worker still reloads provider state,
incident context and deterministic policy before any money-facing call. Rejection or
expiry cancels the action and escalates the case; it never silently falls through to
execution.

## Original order, sample setup in Test Mode

Off by default. For one sample shop only, with a database of its own, so that nothing mixes with other data.
A run against Razorpay needs the owner's separate approval.

Set these in a copy of `apps/api/.env`. A missing or wrong line stops the start and is named:

```text
RECLAIMRAIL_DATABASE_URL=                              a separate, empty database
RECLAIMRAIL_ORIGINAL_ORDER_RECOVERY_ENABLED=true
RECLAIMRAIL_ORIGINAL_ORDER_LINK_FALLBACK_ENABLED=false  no separate link in this setup; a person instead
RECLAIMRAIL_ORIGINAL_ORDER_ADDRESS_KEY=                at least 32 characters, its own secret
RECLAIMRAIL_ORIGINAL_ORDER_PAGE_URL=                   where customers reach the page
RECLAIMRAIL_ORIGINAL_ORDER_SHOP_URL=                   where the shop receives signed messages
RECLAIMRAIL_ORIGINAL_ORDER_SHOP_ACCOUNT_ID=            the same as RECLAIMRAIL_RAZORPAY_ACCOUNT_ID
RECLAIMRAIL_ORIGINAL_ORDER_SHOP_NAME=
RECLAIMRAIL_MERCHANT_MESSAGE_KEYS=                     the shared secret of this shop
RECLAIMRAIL_CONTACT_FINGERPRINT_KEY=
RECLAIMRAIL_RECOVERY_GENERAL_INTAKE_ENABLED=false      must stay off
```

`RECLAIMRAIL_ORIGINAL_ORDER_HINTS_ENABLED` stays `false`. It adds one fixed sentence to our page when the cause is known and
Razorpay advises that step. It also needs `RECLAIMRAIL_SHADOW_DIAGNOSIS_ENABLED=true`; otherwise the start is stopped and says so.
`RECLAIMRAIL_ORIGINAL_ORDER_NEWEST_HINT_ENABLED` stays `false` too. With it the sentence follows a newer failure; it needs the one above.
`RECLAIMRAIL_OUTAGE_HOLD_COUNT_ENABLED` stays `false`. It only counts what an outage held back, for a report.

At least 15 minutes must be left when a customer is written to (`RECLAIMRAIL_ORIGINAL_ORDER_MINIMUM_MINUTES_LEFT`), and the address must
live longer than that. The letter itself is written by the shop. The sample shop does it only with its three settings for the
test inbox (`apps/sample-shop/README.md`, "Writing to the customer"), and only while it can ask this backend for permission:
the service that takes Razorpay's events also answers `/merchant/delivery-permission` and `/merchant/delivery-outcome`.

No new process is needed. `payment-lab-recovery` opens cases for reported orders of this shop only, the action worker
makes the address, and the `recovery-message` worker sends the messages and ends addresses. It also ends old
addresses after the switch is turned off.

## Reports, notices, promises and the guard

All switches are off (`apps/api/.env.example`, section "What the shop, its people and other agents say"). No new process is needed:
`recovery-outcome` does the work for endings, late payments, the second opinion, notices and abandoned checkouts; `recovery-message` does
the work for promises and for the check after a charge that another agent was allowed. Both show counts in their health.

| To try | Switch on | Then |
| --- | --- | --- |
| a purchase that ended | nothing | cancel an order in the sample shop, then `GET /recovery/late-payments` |
| the guard | `COLLECT_GUARD_ENABLED`, `CONTACT_FINGERPRINT_KEY` | signed `POST /guard/v1/collect-check` on the webhook process |
| the guard for MCP | also `COLLECT_GUARD_MCP_ENABLED`, `COLLECT_GUARD_MCP_TOKENS` | an MCP client at `/guard/mcp` with `Authorization: Bearer …` |
| promises | `PAYMENT_PROMISES_ENABLED` | **somebody must look at `GET /recovery/promises`**; until a decision, contact waits |
| notices about approvals | `APPROVAL_NOTICES_ENABLED`, `APPROVAL_NOTICE_KEY`, `APPROVAL_NOTICE_PAGE_URL` | the health of `recovery-outcome` counts them. The transport is `simulated`: nothing is sent |
| saved explanations of failures | `SHADOW_DIAGNOSIS_ENABLED`, `PAYMENT_DIAGNOSIS_MODEL=recorded` | they stay off until `POST /recovery/ai-modes/failure_explanation` sets `recorded` for one shop. No model is asked |
| a model that asks for more care about a message | nothing to try: `CUSTOMER_MESSAGE_AI_MODE=assist` starts with a Test Mode key and asks nobody | the health of `customer-message` shows `ai_gate_missing`. What it would do: [`evidence/package-2/`](../product/evidence/package-2/README.md) |
| which payment a message means | `CUSTOMER_MESSAGE_LINKS_ENABLED` | rows in `message_payment_links`; no page or decision reads them yet |
| a person's answer before a model's is shown | `CUSTOMER_MESSAGE_DECISIONS_ENABLED` | **somebody must look at `GET /recovery/customer-messages/undecided`**; until the first decision, receipts issued after the message are not shown |
| a model beside the payment rules | nothing to try: `PAYMENT_DIAGNOSIS_MODEL=shadow` and `RECOVERY_STRATEGIST_MODE=shadow` start and ask nobody | the health of `incident-detection` shows `explanations_gate_missing` |
| how often stops are missed | nothing | `GET /recovery/missed-stops?account_id=…` |
| does the money follow from the raw events | look at each difference yourself: the worker `recovery-compensation` checks all the time, writes `Money difference for a person to look at` to its log and counts it in `/health/workers` (`money_differences`). It pauses nobody and corrects nothing (`DEC-257`). Right after a long queue a difference can go away by itself | `GET /recovery/money-check?account_id=…`, or in `apps/api`: `uv run --frozen python -m app.reconciliation --account …`. Without `--account` it also shows purchases of which nobody knows the shop |

**Do not set `APPROVAL_NOTICE_TRANSPORT=email` yet.** It sends real e-mails and waits for the owner's choice of a service, a sender and one receiver. The start refuses it in production and without all four values.

Behind a public name, set `COLLECT_GUARD_MCP_HOSTS` to that name, and let only `/webhooks`, `/merchant` and `/guard` reach the webhook process.
Several worker machines are safe: every row is claimed in the database.

**The shop.** `apps/sample-shop/shop.py` needs only Python. Its settings are listed in `apps/sample-shop/.env.example`; it reads them from the environment:

```powershell
Get-Content apps\sample-shop\.env | Where-Object { $_ -match '^\w+=.' } | ForEach-Object { $n, $v = $_ -split '=', 2; Set-Item "env:$n" $v }
python apps\sample-shop\shop.py
```

Then set `RECLAIMRAIL_ORIGINAL_ORDER_SHOP_URL=http://127.0.0.1:8100/reclaimrail/messages` and `RECLAIMRAIL_ORIGINAL_ORDER_PAGE_URL=http://127.0.0.1:3000`
in `apps/api/.env`, and the same secret on both sides. For a customer who closes the browser after paying, the shop needs a second webhook of its own in the Dashboard: `https://…/razorpay/events` with `payment.captured`, `order.paid` and `refund.failed`,
and its secret in `SAMPLE_SHOP_RAZORPAY_WEBHOOK_SECRET`. Without `refund.failed` the shop hears of a failed refund only from ReclaimRail. It is not the webhook of ReclaimRail. In containers both addresses must be HTTPS or a public tunnel, because
"this computer" is another one inside each container.

**The page for the shop's staff** lists orders that need a person. It is off until `SAMPLE_SHOP_STAFF_PASSWORD` is set; setup and address: `apps/sample-shop/README.md`.

## Containers, on Linux, macOS or Windows

```text
docker compose -f compose.yaml -f compose.app.yaml up --build
```

This builds and starts the databases, the migrations, the API, the webhook entry, all nine workers in one process and the web app in
production mode. It reads the same files as above: `.env`, `apps/api/.env` and `apps/web/.env.local`. The addresses of the two databases are the only
settings it replaces. The workers need the Test Mode key and its secret; without them they stop, name what is missing, and are started again.
The sample shop starts only with `--profile shop`. GitHub Actions does the same with the copied examples in the job "Containers".

- **One process or nine:** `python -m app.workers.all_workers` runs every worker with its own loop and heartbeat. If one stops, all stop with an error, so that nothing goes on by half. The nine separate commands stay, and the Windows script uses them.
- **Ports** are open on this computer only: 3000 pages, 8000 API, 8001 webhook entry, 8100 sample shop.
- **Not decided and not done:** a host, a public address, HTTPS, backups, who may read the logs, and limits against abuse. They need the owner (M14, `DEC-029`).
