# ReclaimRail Integration and Agent Contracts

## 1. Purpose

This document defines the versioned interfaces between:

- Razorpay and the Webhook Gateway
- The Webhook Gateway and internal workers
- The Recovery Agent and diagnostic tools
- Gemini and the deterministic Policy Gate
- The Policy Gate and Action Executor
- The backend and operations dashboard

Every external or AI-generated value is untrusted until it passes the relevant contract and validation boundary.

## 2. Contract Versioning

Every internal message and structured AI response contains a `schema_version`.

Initial version:

```text
1.0
```

Rules:

1. Additive optional fields may remain within the same major version.
2. Renaming or removing a field requires a new major version.
3. Workers must reject unsupported major versions.
4. Raw events are preserved so they can be replayed through newer normalisers.
5. Agent prompt, model and schema versions are stored with every run.

## 3. Razorpay Webhook Contract

### Endpoint

```http
POST /webhooks/razorpay
Content-Type: application/json
X-Razorpay-Signature: <signature>
X-Razorpay-Event-Id: <unique-event-id>
```

### Required headers

| Header | Purpose |
|---|---|
| `Content-Type` | Must be `application/json` |
| `X-Razorpay-Signature` | HMAC-SHA256 signature used to authenticate the raw body |
| `X-Razorpay-Event-Id` | Unique event identifier used for idempotency |

Header lookup is case-insensitive.

### Signature verification

The signature is calculated over the exact raw request bytes:

```text
expected_signature =
    HMAC_SHA256(
        key = RAZORPAY_WEBHOOK_SECRET,
        message = raw_request_body
    )
```

Verification requirements:

1. Read the raw request body before JSON parsing.
2. Never re-serialise JSON for signature verification.
3. Use constant-time signature comparison.
4. The webhook secret is separate from the Razorpay API Key Secret.
5. An invalid signature must not create or update payment state.
6. Secrets and signature values must not be written to logs.

### Supported initial events

- `payment.failed`
- `payment.authorized`
- `payment.captured`
- `refund.created`, `refund.processed`, `refund.failed` (section 45)

Additional event types may be stored but remain unsupported until a normaliser and tests are added.

### Example external envelope

All identifiers below are synthetic.

```json
{
  "entity": "event",
  "account_id": "acc_test_merchant",
  "event": "payment.failed",
  "contains": ["payment"],
  "payload": {
    "payment": {
      "entity": {
        "id": "pay_test_001",
        "entity": "payment",
        "amount": 49900,
        "currency": "INR",
        "status": "failed",
        "order_id": "order_test_001",
        "method": "upi",
        "error_code": "BAD_REQUEST_ERROR",
        "error_description": "Payment processing failed",
        "error_source": "bank",
        "error_step": "payment_authorization",
        "error_reason": "payment_failed",
        "created_at": 1787500000
      }
    }
  },
  "created_at": 1787500001
}
```

The example describes shape only. Implementation must tolerate additional Razorpay fields.

## 4. Webhook Response Contract

### Accepted event

```http
200 OK
```

```json
{
  "status": "accepted",
  "event_id": "evt_internal_uuid",
  "correlation_id": "corr_uuid"
}
```

### Duplicate event

```http
200 OK
```

```json
{
  "status": "duplicate",
  "event_id": "evt_internal_uuid",
  "correlation_id": "corr_uuid"
}
```

### Invalid signature

```http
401 Unauthorized
```

```json
{
  "error": {
    "code": "WEBHOOK_SIGNATURE_INVALID",
    "message": "Webhook authentication failed.",
    "correlation_id": "corr_uuid"
  }
}
```

### Invalid payload

```http
422 Unprocessable Entity
```

```json
{
  "error": {
    "code": "WEBHOOK_PAYLOAD_INVALID",
    "message": "Webhook payload failed schema validation.",
    "correlation_id": "corr_uuid"
  }
}
```

### Durable storage unavailable

```http
503 Service Unavailable
```

```json
{
  "error": {
    "code": "WEBHOOK_STORAGE_UNAVAILABLE",
    "message": "The event could not be stored durably.",
    "correlation_id": "corr_uuid"
  }
}
```

A success response is returned only after the event is stored durably. Slow processing occurs asynchronously.

## 5. Webhook Idempotency Contract

Primary deduplication key:

```text
merchant_id + X-Razorpay-Event-Id
```

Fallback when the event header is absent:

```text
merchant_id + SHA256(raw_request_body)
```

Processing rules:

1. Insert the event using a unique database constraint.
2. If the constraint conflicts, fetch the existing event.
3. Return `200 duplicate`.
4. Do not enqueue another logical processing job.
5. Worker retries remain safe because state transitions and actions are separately idempotent.

### The shop of a payment

A signed event names the account of its payment and its purchase, also when it changes no state. An account is never overwritten and never guessed; an event of another account about the same payment is refused. **A refused event leaves only itself, as `failed`:** what it had begun to write is undone, and the event of the right shop is accepted afterwards.
**An answer of Razorpay names no shop.** It comes through our own key, so it gets the account of that key (`RECLAIMRAIL_RAZORPAY_ACCOUNT_ID`), unless something stored about the same payment, order or purchase names another shop. Without a proven shop it stays in a purchase of its own and never joins one of a shop by the number. While both exist, both are held (`purchase_join_pending`); a signed event or a confirmed report of the shop joins them, and after 24 hours a person gets the waiting cases (`purchase.shop_not_proven`). A signed event corrects a name that only the setting gave, never one that an event or a confirmed report gave. If our key answers about a payment that an event gives to another shop, the setting names nothing more.

## 6. Canonical Payment Event

The normaliser converts supported Razorpay events into this internal contract:

```json
{
  "schema_version": "1.0",
  "event_id": "evt_internal_uuid",
  "source_event_id": "razorpay_event_identifier",
  "correlation_id": "corr_uuid",
  "merchant_id": "merchant_uuid",
  "event_type": "PAYMENT_FAILED",
  "payment": {
    "razorpay_payment_id": "pay_test_001",
    "razorpay_order_id": "order_test_001",
    "amount_paise": 49900,
    "currency": "INR",
    "status": "FAILED",
    "method": "UPI",
    "provider": "SYNTHETIC_BANK",
    "error_code": "BAD_REQUEST_ERROR",
    "error_category": "PROVIDER_UNAVAILABLE"
  },
  "provider_created_at": "2026-08-23T15:46:40Z",
  "received_at": "2026-08-23T15:46:41Z",
  "payload_hash": "sha256_hex",
  "raw_event_record_id": "raw_event_uuid"
}
```

### CanonicalEventType

- `PAYMENT_FAILED`
- `PAYMENT_AUTHORIZED`
- `PAYMENT_CAPTURED`

### Normalisation rules

1. Amount remains in integer paise.
2. Currency is uppercase.
3. Method and provider values are normalised.
4. Unknown provider errors map to `UNKNOWN`.
5. Raw error fields remain available only in the stored raw event.
6. Internal services consume canonical events, not raw Razorpay payloads.
7. Unsupported events are stored and marked `UNSUPPORTED`; they are not silently discarded.

## 7. Background Job Contract

```json
{
  "schema_version": "1.0",
  "job_id": "job_uuid",
  "job_type": "PROCESS_PAYMENT_EVENT",
  "event_id": "evt_internal_uuid",
  "correlation_id": "corr_uuid",
  "attempt": 1,
  "created_at": "2026-08-23T15:46:41Z"
}
```

### JobType

- `PROCESS_PAYMENT_EVENT`
- `EVALUATE_INCIDENT_WINDOW`
- `RUN_RECOVERY_AGENT`
- `EXECUTE_RECOVERY_ACTION`
- `RECONCILE_RECOVERY_OUTCOME`

Requirements:

- `job_id` is unique.
- Consumers may receive a job more than once.
- Jobs must be idempotent.
- A job exceeding its retry limit moves to the dead-letter queue.
- Secrets and complete raw webhook bodies are not placed in Redis.

## 8. Diagnostic Tool Contract

The agent can call only four read-only tools:

- `get_payment_snapshot`
- `get_retry_history`
- `get_incident_health`
- `get_merchant_policy`

Every tool is scoped using `recovery_case_id`. Gemini cannot supply arbitrary merchant or payment identifiers.

### Common tool request

```json
{
  "schema_version": "1.0",
  "recovery_case_id": "case_uuid"
}
```

### Common tool result

```json
{
  "schema_version": "1.0",
  "tool_name": "get_payment_snapshot",
  "status": "SUCCEEDED",
  "evidence_id": "evidence_uuid",
  "observed_at": "2026-08-23T15:47:00Z",
  "data": {},
  "error": null
}
```

### Tool failure

```json
{
  "schema_version": "1.0",
  "tool_name": "get_payment_snapshot",
  "status": "FAILED",
  "evidence_id": null,
  "observed_at": "2026-08-23T15:47:00Z",
  "data": null,
  "error": {
    "code": "TOOL_DATA_UNAVAILABLE",
    "message": "Verified payment data is temporarily unavailable."
  }
}
```

Tool failures expose safe error categories, not database details or stack traces.

## 9. `get_payment_snapshot`

### Output data

```json
{
  "payment_id": "payment_uuid",
  "status": "FAILED",
  "amount_paise": 49900,
  "currency": "INR",
  "method": "UPI",
  "provider": "SYNTHETIC_BANK",
  "error_category": "PROVIDER_UNAVAILABLE",
  "status_age_seconds": 45,
  "authorized_at": null,
  "captured_at": null,
  "has_active_recovery_link": false,
  "payment_version": 3
}
```

This tool never returns customer payment credentials or API secrets.

## 10. `get_retry_history`

### Output data

```json
{
  "completed_attempts": 1,
  "maximum_attempts": 3,
  "last_attempt_at": "2026-08-23T15:40:00Z",
  "quiet_period_ends_at": "2026-08-23T15:55:00Z",
  "attempts": [
    {
      "attempt_number": 1,
      "attempt_type": "ORIGINAL",
      "status": "FAILED",
      "method": "UPI",
      "error_category": "PROVIDER_UNAVAILABLE"
    }
  ]
}
```

## 11. `get_incident_health`

### Output data

```json
{
  "matching_incident_id": "incident_uuid",
  "status": "OPEN",
  "severity": "HIGH",
  "payment_method": "UPI",
  "provider": "SYNTHETIC_BANK",
  "baseline_failure_rate": 0.08,
  "observed_failure_rate": 0.61,
  "robust_deviation_score": 5.4,
  "sample_count": 120,
  "detected_at": "2026-08-23T15:42:00Z"
}
```

If no matching incident exists:

```json
{
  "matching_incident_id": null,
  "status": "NONE"
}
```

## 12. `get_merchant_policy`

### Output data

```json
{
  "policy_id": "policy_uuid",
  "policy_version": 2,
  "max_retries": 3,
  "quiet_period_minutes": 15,
  "incident_circuit_breaker_enabled": true,
  "human_review_below_confidence": 0.72,
  "max_recovery_amount_paise": 100000,
  "allowed_actions": [
    "VERIFY_STATUS",
    "WAIT_FOR_INCIDENT_RECOVERY",
    "RETRY_LATER",
    "CREATE_PAYMENT_LINK",
    "SUGGEST_ALTERNATE_METHOD",
    "ESCALATE",
    "STOP"
  ]
}
```

## 13. Agent Execution Limits

Each agent run enforces:

| Limit | Value |
|---|---:|
| Maximum diagnostic tool calls | 4 |
| Maximum repeated call to the same tool | 1 |
| Maximum wall-clock duration | 20 seconds |
| Maximum plan explanation length | 300 characters |
| Required evidence references | At least 1 |
| Proposed actions | Exactly 1 |

A timeout, invalid response or exhausted tool budget triggers deterministic fallback and human review.

## 14. Gemini Recovery Plan Contract

Gemini must return JSON matching this logical schema:

```json
{
  "schema_version": "1.0",
  "root_cause_category": "BANK_OR_PROVIDER",
  "recoverability": "HIGH",
  "urgency": "MEDIUM",
  "confidence": 0.91,
  "evidence_ids": [
    "evidence_payment_uuid",
    "evidence_incident_uuid"
  ],
  "proposed_action": "WAIT_FOR_INCIDENT_RECOVERY",
  "explanation": "A matching provider incident is active, so another immediate retry would likely repeat the failure.",
  "requires_human_review": false
}
```

### Field constraints

| Field | Constraint |
|---|---|
| `schema_version` | Must equal `1.0` |
| `root_cause_category` | Controlled enum |
| `recoverability` | `LOW`, `MEDIUM`, `HIGH`, `UNKNOWN` |
| `urgency` | `LOW`, `MEDIUM`, `HIGH` |
| `confidence` | Number from `0.0` to `1.0` |
| `evidence_ids` | Between 1 and 8 valid evidence identifiers |
| `proposed_action` | Exactly one allowed action |
| `explanation` | Non-empty and at most 300 characters |
| `requires_human_review` | Boolean |
| Additional fields | Rejected |

### RootCauseCategory

- `CUSTOMER`
- `AUTHENTICATION`
- `BANK_OR_PROVIDER`
- `NETWORK`
- `MERCHANT_INTEGRATION`
- `RISK`
- `UNKNOWN`

### AI validation rules

1. Parse through a Pydantic model.
2. Reject additional fields.
3. Reject nonexistent evidence identifiers.
4. Reject action values outside the allow-list.
5. Reject confidence outside `0.0–1.0`.
6. Force review when root cause is `UNKNOWN`.
7. Force review when confidence is below merchant policy.
8. Store the original model response in a redacted agent trace.
9. Never execute a plan directly.

## 15. Deterministic Fallback Plan

Used when Gemini is unavailable, times out or fails schema validation:

```json
{
  "schema_version": "1.0",
  "root_cause_category": "UNKNOWN",
  "recoverability": "UNKNOWN",
  "urgency": "MEDIUM",
  "confidence": 0.0,
  "evidence_ids": ["fallback_reason_uuid"],
  "proposed_action": "ESCALATE",
  "explanation": "Automated planning was unavailable; manual review is required.",
  "requires_human_review": true
}
```

## 16. Policy Gate Input

```json
{
  "schema_version": "1.0",
  "evaluation_id": "evaluation_uuid",
  "evaluated_at": "2026-08-23T15:47:02Z",
  "recovery_case": {
    "id": "case_uuid",
    "status": "PLANNED",
    "retry_count": 1,
    "at_risk_amount_paise": 49900
  },
  "payment": {
    "id": "payment_uuid",
    "status": "FAILED",
    "amount_paise": 49900,
    "currency": "INR",
    "version": 3,
    "has_active_recovery_link": false
  },
  "incident": {
    "id": "incident_uuid",
    "status": "OPEN",
    "severity": "HIGH"
  },
  "merchant_policy": {
    "id": "policy_uuid",
    "version": 2,
    "max_retries": 3,
    "quiet_period_minutes": 15,
    "incident_circuit_breaker_enabled": true,
    "human_review_below_confidence": 0.72,
    "max_recovery_amount_paise": 100000,
    "allowed_actions": [
      "VERIFY_STATUS",
      "WAIT_FOR_INCIDENT_RECOVERY",
      "RETRY_LATER",
      "CREATE_PAYMENT_LINK",
      "SUGGEST_ALTERNATE_METHOD",
      "ESCALATE",
      "STOP"
    ]
  },
  "recovery_plan": {
    "id": "plan_uuid",
    "confidence": 0.91,
    "proposed_action": "WAIT_FOR_INCIDENT_RECOVERY",
    "requires_human_review": false,
    "evidence_ids": [
      "evidence_payment_uuid",
      "evidence_incident_uuid"
    ]
  }
}
```

## 17. Stable Policy Rule Identifiers

- `PAYMENT_STATUS_ELIGIBLE`
- `PAYMENT_AMOUNT_CURRENCY_MATCH`
- `PAYMENT_STATUS_FRESH`
- `ACTION_ALLOWED_FOR_MERCHANT`
- `RETRY_BUDGET_AVAILABLE`
- `QUIET_PERIOD_ELAPSED`
- `INCIDENT_CIRCUIT_BREAKER_CLEAR`
- `NO_ACTIVE_PAYMENT_LINK`
- `CONFIDENCE_THRESHOLD_MET`
- `HIGH_VALUE_REVIEW_COMPLETE`
- `EVIDENCE_REFERENCES_VALID`
- `RECOVERY_CASE_ACTIVE`

Stable identifiers make policy outcomes testable and auditable.

## 18. Policy Gate Output

### Permitted action

```json
{
  "schema_version": "1.0",
  "policy_decision_id": "decision_uuid",
  "decision": "PERMITTED",
  "approved_action": "VERIFY_STATUS",
  "reason_codes": [],
  "rule_results": [
    {
      "rule_id": "PAYMENT_STATUS_ELIGIBLE",
      "passed": true
    }
  ],
  "safe_parameters": {},
  "expected_payment_version": 3,
  "revalidate_before_execution": true,
  "evaluated_at": "2026-08-23T15:47:02Z"
}
```

### Deferred action

```json
{
  "schema_version": "1.0",
  "policy_decision_id": "decision_uuid",
  "decision": "DEFERRED",
  "approved_action": "WAIT_FOR_INCIDENT_RECOVERY",
  "reason_codes": ["ACTIVE_PROVIDER_INCIDENT"],
  "rule_results": [
    {
      "rule_id": "INCIDENT_CIRCUIT_BREAKER_CLEAR",
      "passed": false
    }
  ],
  "safe_parameters": {
    "recheck_after_seconds": 900
  },
  "expected_payment_version": 3,
  "revalidate_before_execution": true,
  "evaluated_at": "2026-08-23T15:47:02Z"
}
```

### Blocked action

```json
{
  "schema_version": "1.0",
  "policy_decision_id": "decision_uuid",
  "decision": "BLOCKED",
  "approved_action": "STOP",
  "reason_codes": ["PAYMENT_ALREADY_AUTHORIZED"],
  "rule_results": [
    {
      "rule_id": "PAYMENT_STATUS_ELIGIBLE",
      "passed": false
    }
  ],
  "safe_parameters": {},
  "expected_payment_version": 4,
  "revalidate_before_execution": true,
  "evaluated_at": "2026-08-23T15:47:02Z"
}
```

Only deterministic code constructs `safe_parameters`.

## 19. Action Execution Command

```json
{
  "schema_version": "1.0",
  "action_id": "action_uuid",
  "recovery_case_id": "case_uuid",
  "policy_decision_id": "decision_uuid",
  "action_type": "CREATE_PAYMENT_LINK",
  "idempotency_key": "reclaimrail:case_uuid:decision_uuid",
  "expected_payment_version": 3,
  "safe_parameters": {
    "amount_paise": 49900,
    "currency": "INR",
    "expire_by": "2026-08-24T15:47:02Z"
  },
  "correlation_id": "corr_uuid",
  "created_at": "2026-08-23T15:47:02Z"
}
```

Execution requirements:

1. Reload the payment from PostgreSQL.
2. Fetch current Razorpay status when an external action is possible.
3. Compare the current payment version with `expected_payment_version`.
4. Re-run safety-critical policy checks.
5. Acquire an action-specific idempotency lock.
6. Execute at most once.
7. Persist the result before acknowledging job completion.
8. Never log credentials or complete payment-link URLs.

## 20. Action Result Contract

```json
{
  "schema_version": "1.0",
  "action_id": "action_uuid",
  "status": "SUCCEEDED",
  "external_reference": "plink_test_reference",
  "failure_code": null,
  "safe_message": "A Test Mode recovery payment link was created.",
  "observed_at": "2026-08-23T15:47:04Z",
  "correlation_id": "corr_uuid"
}
```

### ActionResultStatus

- `SUCCEEDED`
- `FAILED`
- `SKIPPED`
- `CANCELLED`

`SKIPPED` is used when revalidation shows that the action is no longer necessary or safe.

### The end of a payment link

Since 29 December 2026 (`DEC-278`, T-167). We ask for an end (`expire_by`), and **only Razorpay's own answer proves it.** `provider_action_expires_at` holds what Razorpay said, never our own request.

| Razorpay says about the end | What happens |
| --- | --- |
| our time, or an earlier one | the link is used. Its time is the one of Razorpay |
| nothing, `0`, or a later time | nobody is written to and the link is cancelled at Razorpay. The case gets the reason `payment_link_deadline_not_confirmed` and the event `action.payment_link.deadline_not_kept` with both times |
| still open when its end is reached | the same with `payment_link_open_after_deadline` |

- It is asked when the link is made, when a lost link is found, at each look at the link, and just before the first message and the reminder. A payment that Razorpay shows is named before a missing end.
- **Until Razorpay confirms the cancelling, the case stays open** with its reason and `action.payment_link.cancellation_failed`. The worker tries again after 30 seconds, 2 and 10 minutes; then **a person sees the case** (`escalated`) and it is tried once an hour. When the purchase is paid in the meantime, it is tried every minute as before, because the link could take a second payment. While the link is not over, the purchase gets no new case, link, address or message, also when two orders turn out to be one purchase. If both orders already had a link by then, the second one stays unsent.
- A case with a dispute stays with its person after the link is over. Every other case closes with the reason and holds up no later recovery.
- At or after the end no message and no reminder leaves, also when Razorpay still calls the link open.
- Closing a case says nothing about Razorpay. A payment on the link that is told later still counts, once, by the rules of the ledger.

**What Razorpay really answers, and how exactly it ends a link at that second, was not observed.** All answers in the tests are written by us.

### Every time limit, and what it ends

Defaults of the code. Contact hours say when we may write; they never make a payment valid for longer.

| Time | Setting and default | Starts | Checked by | When it is over |
| --- | --- | --- | --- | --- |
| Payment link | `RECLAIMRAIL_RECOVERY_PAYMENT_LINK_EXPIRY_HOURS`, 24 h (1 to 168) | when the link is asked for | Razorpay (`expire_by`, seconds, UTC), and we before each contact | case `cancelled`, `payment_link_expired_without_recovery`, nothing earned |
| Address of the original order | `RECLAIMRAIL_ORIGINAL_ORDER_ADDRESS_MINUTES`, 60 min (more than the 15 minutes below, to 1 day) | when it is made, also if its message waits | our server at each opening, again before Checkout when the page stood open, and at each try to tell the shop | address `expired`. The order at Razorpay stays as it is (section 36) |
| Shortest time for a customer who is written to | `RECLAIMRAIL_ORIGINAL_ORDER_MINIMUM_MINUTES_LEFT`, 15 min | before the word to the shop, and in each permission | our server; the shop looks at the end of the permission again when it writes | nobody is written to and no contact counts; after a try without an answer the address stays until its end (section 36) |
| Permission for one letter | fixed: 60 s, or less | when the shop asks | our signature, and the shop's own look right before it writes | the shop asks again, or writes nothing (section 36) |
| Contact hours | 9 to 21 h, `Asia/Kolkata`; per shop `RECLAIMRAIL_MERCHANT_CONTACT_HOURS` | each day | before each message, reminder and first word to the shop | it waits for the next opening. A link needs 2 more hours then, otherwise a person gets the case |
| Reminder | 6 h after the first message (`DEC-066`), no setting | when the first message was accepted | message worker, looks again after 15 min | one at most, for links only, never in the last 2 h of the link. It never moves an end |
| Unclear failure | 24 h (invariant 30) | the failed payment | policy, again before each step | recovery may ask, if a person agrees |
| Approval | `RECLAIMRAIL_RECOVERY_APPROVAL_TTL_SECONDS`, 24 h | when it is asked for | before the step, and when a word that waited goes on | asked again, or a person has the case |
| No permission to write | 1 day | the case | recovery worker | case `exhausted`, `no_contact_permission` |
| Message of a customer that nobody answered | shown as late after 24 h | when it arrived | message worker | **nothing is released.** Contact waits for a person |

A case has no end of its own. It ends with its link, with a payment, with a stop, or a person has it.

### How Razorpay is asked about a payment

`checks` of a payment in `GET /recovery/dashboard/cases/{id}/purchase`. Code: `payment_truth_reconciliation.py`, row `payment_truth_reconciliation_state`.

| `checks` | Meaning | A person has to look |
| --- | --- | --- |
| null | not asked yet | no |
| `active` | asked at its normal times | no |
| `retrying` | Razorpay did not answer; asked again, first quickly, then slowly | no |
| `not_stored` (since 1 January 2027, `DEC-299`) | Razorpay answers, and a part of its answer does not fit what is stored. Five tries are used up; slow ones go on for a week, or every 3 hours while a recovery is open | **yes:** compare the order in Razorpay |
| `undecided` | the checks ended without a clear answer | **yes** |
| `finished` | the checks ended with a known answer | no |
| `controlled_synthetic` | an invented payment; Razorpay is never asked | no |

- What fits is stored at once, whatever else in the same answer does not. What does not fit is never stored.
- `last_checked_at` is the last **complete** answer. An answer that was stored in part moves it as little as a silence does, and nobody may take it for "nothing was paid".
- Health of the worker `payment_lab_recovery`: `truth_reconciliation_persistence_failures` (this round) and `truth_reconciliation_not_stored_controls` (payments that wait for a person).

## 21. Human Review Contract

### Endpoints

```http
GET /recovery/approvals?status=pending
POST /recovery/approvals/{approval_id}/decision
```

Both endpoints require `X-ReclaimRail-Operator-Token`. The operator token is distinct
from reviewer identity and is never returned by an API response.

### Request

```json
{
  "decision": "approve",
  "reviewer_id": "merchant-operator-17",
  "reason": "Verified exact amount and current policy evidence.",
  "expected_version": 0
}
```

### Decision enum

- `approve`
- `reject`

Approval requirements:

- Authenticate the reviewer.
- Validate the expected approval version.
- Store the reviewer identity.
- Re-run payment-status and policy checks.
- Expire unanswered requests and cancel their actions.
- Treat an identical replay as idempotent and a conflicting replay as `409 Conflict`.
- Never treat human approval as permission to bypass safety invariants.

### When a person is needed (`DEC-260`)

Worked out when the case is planned **and again at the moment of the request**, from the facts of that moment: the amount against the threshold, and an unclear failure of any payment of the purchase, also one that joined later. The wait of 24 hours and the need for a person are two things: the wait ends, the need stays (invariant 30). `recovery_approval_service.py`, `reasons_for_a_person`.

| Moment | Without a yes |
| --- | --- |
| separate link, or address on the original order, also each repeat | the step ends as `cancelled`, `last_error` begins with `returned_for_approval`, event `action.returned_for_approval`; the case is planned again at once and one person is asked. At the third return in a case without a question a person takes the case |
| first message about a link that exists, by us or by the shop | the same; the question is about the message. No answer or a no withdraws the open link |
| reminder | not sent, reason `unclear_payment_failure`; nobody is asked |
| an address that is opened | `closed`, and a person gets the case |

- A yes counts for the failures that the person saw. A new unclear failure needs a new one.
- **All waiting steps of a plan end together.** Events name them in `cancelled_with_it`. The next plan brings its own message.
- A yes about a message is bound to its facts, like one about a link, and is looked at before the message is prepared and again just before it leaves.
- That a link may exist stays known when its step ends; it is looked for after a late payment. "No link seen" is no permission.
- `GET /recovery/approvals` and the answer to a notice say what is decided: `action_type` (`create_payment_link`, `resume_original_order`, `send_recovery_message`) and `without_a_yes` (`open_link_is_withdrawn`, `nothing_is_asked`). Both are empty for an approval from before its facts were stored.
- The start of each request stores `person_needed_for`, `approval_threshold_minor` and `approval_id`.

## 22. Dashboard API Surface

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health/live` | Process liveness |
| `GET` | `/health/ready` | Database and Redis readiness |
| `GET` | `/recovery/dashboard/incidents` | Incidents |
| `GET` | `/recovery/dashboard/cases` | Recovery queue with total and pages; by shop and order number (section 32) |
| `GET` | `/recovery/dashboard/cases/{id}` | One case |
| `GET` | `/recovery/dashboard/summary`, `/recovery/dashboard/ledger` | Totals, and the purchases behind one total; also for a period (section 32) |
| `GET` | `/recovery/dashboard/outcomes` | Outcomes, the newest first |
| `GET` | `/recovery/dashboard/receipts` | Receipts of a shop, a case or a purchase (sections 32 and 33) |
| `GET` | `/recovery/approvals` | List the protected operator approval queue |
| `POST` | `/recovery/approvals/{id}/decision` | Approve or reject one gated action |
| `POST` | `/merchant/customer-messages` | Signed by the shop: what a customer wrote about one purchase (section 28) |
| `GET` | `/recovery/customer-messages` | Messages waiting for a person, or one (`message_id`, `account_id`): the reading of the rules and of an AI with the quoted words from our text, our verdict on each claim, what came of asking an AI (`ai_outcome`), and what a person still decides (`person_decides`, `contact`). Pages, order and total: section 32 |
| `POST` | `/recovery/customer-messages/{id}/resolve` | A person has read the message; the pause ends. `finding: "harmless"` says more: it was no stop (section 28) |
| `GET` | `/recovery/dashboard/cases/{id}/investigations` | Investigations of a case with every checked and refused part (section 29) |
| `GET` | `/recovery/dashboard/cases/{id}/decisions` | Decisions of a case with alternatives, sources and next look (section 30) |
| `GET` | `/recovery/dashboard/outages`, `/recovery/dashboard/outages/{id}` | Outages with evidence, history, steps and cases; read only (section 31) |
| `GET` | `/recovery/dashboard/decision-report` | What holds recovery, for how long, and why people are asked (section 30) |
| `POST` | `/recovery/cases/{id}/contact-permission` | Record what the customer said: agreed to one channel, or stop |

Mutating demonstration endpoints are disabled outside Test/Demo environments.

The addresses `/api/v1/…` that stood here until 31 December 2026 were a plan and never existed.

## 23. Standard API Error Envelope

```json
{
  "error": {
    "code": "RECOVERY_CASE_VERSION_CONFLICT",
    "message": "The recovery case changed. Refresh and try again.",
    "correlation_id": "corr_uuid",
    "details": []
  }
}
```

Rules:

- Error codes are stable and machine-readable.
- Messages are safe for display.
- Stack traces and secrets never appear in API responses.
- Validation details identify fields without exposing internal infrastructure.

## 24. Audit Event Contract

```json
{
  "schema_version": "1.0",
  "audit_id": "audit_uuid",
  "recovery_case_id": "case_uuid",
  "actor_type": "POLICY",
  "actor_reference": "policy-engine:v1",
  "event_type": "RECOVERY_ACTION_BLOCKED",
  "entity_type": "POLICY_DECISION",
  "entity_id": "decision_uuid",
  "summary": "Recovery action was blocked because the payment was already authorized.",
  "details": {
    "reason_codes": ["PAYMENT_ALREADY_AUTHORIZED"]
  },
  "correlation_id": "corr_uuid",
  "occurred_at": "2026-08-23T15:47:02Z"
}
```

Audit records are append-only and contain redacted details.

## 25. Required Contract Tests

### Webhook tests

1. Valid raw body and valid signature are accepted.
2. Modified body with the original signature is rejected.
3. Duplicate `X-Razorpay-Event-Id` is accepted without duplicate processing.
4. Missing event ID uses the payload-hash fallback.
5. Supported events normalise correctly.
6. Unsupported events are preserved without changing payment state.
7. Out-of-order authorization and capture events do not regress state.

### Tool tests

1. Every tool is read-only.
2. Tool access is scoped to the supplied recovery case.
3. A fifth tool call is rejected.
4. Repeating the same tool is rejected.
5. Tool failures return safe error codes.
6. Tool results contain no secrets or unnecessary PII.

### Gemini-plan tests

1. Every allowed action parses successfully.
2. Unknown actions fail validation.
3. Additional properties fail validation.
4. Missing evidence fails validation.
5. Invalid confidence fails validation.
6. Unknown root cause forces review.
7. Timeout produces the deterministic fallback.

### Policy tests

1. Authorized payment blocks recovery.
2. Active incident defers matching retries.
3. Retry limit blocks another attempt.
4. Quiet period defers another attempt.
5. Existing active link blocks duplicate-link creation.
6. Low confidence requires review.
7. High amount requires review.
8. Disallowed merchant action is blocked.
9. Stale payment version skips execution.
10. A repeated action command executes at most once.

## 26. Contact Permission Contract

### What a shop sends

The shop writes a note on the Razorpay order: `recovery_contact` with `sms`, `email` or
`sms,email` (the name is configurable). It must mean: this customer agreed, for this purchase,
to be contacted about an unfinished payment on that channel.

- Only the note on the **order** counts. A note on the payment does not, because the browser can
  influence it at checkout.
- No note, an empty note or an unknown word means no permission.
- Changing or removing the note later does not take back a permission. A stop is recorded with
  `POST /recovery/cases/{id}/contact-permission`.

### What the product does with it

- Without permission: no plan, no link, no message. The case waits one day and closes as
  `no_contact_permission`. A person can record a yes in that time.
- Each answer is a new row in `contact_permissions` with source, evidence, person and time.
  Nothing is overwritten.
- A stop covers every channel. If the person already got a message from us, it covers their other
  purchases at that shop too. They are recognised by a keyed fingerprint; no number or address
  is stored.
- Permission is read when a link is planned and again just before each message.

### What the shop stays responsible for

This is a list of requirements, not legal advice. The product does not check these points.

| Requirement | Why |
| --- | --- |
| Ask in clear words at checkout, not with a pre-ticked box, and keep proof of what was shown | India's [DPDP Act 2023](https://www.indiacode.nic.in/bitstream/123456789/22037/2/a2023-22.pdf), section 6, asks for a clear and specific consent and puts the burden of proof on the business |
| Offer a way to stop that is as easy as saying yes | the same section. The matching [DPDP Rules 2025](https://www.scconline.com/blog/post/2025/12/26/digital-personal-data-protection-rules-2025-key-highlights/) on notices apply 18 months after publication, so from May 2027 |
| Check how the SMS sender and template are registered, and which hours apply | [TRAI rules](https://trai.gov.in/sites/default/files/2025-02/Regulation_12022025.pdf) on commercial messages. Our sources disagree on hours and on the category of a payment reminder, so this must be settled with the SMS provider before real use |

### Hours (since 25 December 2026, `DEC-171`)

Code: `app/domain/recovery/contact_hours.py`, `recovery_message_executor.py`. They hold for the first message and for the reminder.

| Point | Rule |
| --- | --- |
| Default | 9:00 to 21:00, `Asia/Kolkata`. The end hour itself is outside. A provisional product policy, not a measured optimum |
| A shop's own hours | `RECLAIMRAIL_MERCHANT_CONTACT_HOURS`, by Razorpay account. What an entry leaves out comes from the default. Wrong hours or an unknown time zone stop the start |
| Outside the hours | the message waits for the next opening in the shop's time zone, by its calendar and with summer time. This is not an attempt and not a fault. Event `action.recovery_message.waits_for_contact_hours` |
| When it opens | the message starts from the beginning: payment, link, known orders at Razorpay, permission, stop, dispute, outage, emergency stop, approval and limits are judged anew |
| Just before sending | the hours are looked at again, because asking Razorpay takes time |
| The link ends less than 2 hours after the opening | no message; a person is asked (`link_ends_before_contact_hours`). Links and approvals are never extended |
| Not affected | payment checks, notices from Razorpay, a customer's stop, late-payment protection, warnings to the shop. They work day and night |

### Known gaps

- A reply to an SMS goes to Razorpay's sender, not to us. A stop works by itself only when the shop passes the
  message on (section 28). Otherwise a person has to record it.
- A stop recorded before any message was sent covers only that purchase, because the person's
  fingerprint is not known yet.

## 27. Purchase and Order Contract

Status: built, and tested with a simulated Razorpay. Not yet used by a real shop.

### How orders become one purchase

- **Purchase number.** The shop writes its own number into the note `purchase_id` of **every** Razorpay
  order (the name is configurable). Orders of one Razorpay account with the same number are one purchase.
  Name, phone, amount and time never join two orders.
- **Mapping.** `purchases` holds the purchase, `payment_attempts.provider_order_id` its orders. The fresh check
  before a message asks Razorpay about all of them, and about every registered order that Razorpay confirmed.
- **Receipts do not join orders.** Razorpay says that a receipt [must be unique](https://razorpay.com/docs/api/orders/create/).
  The old setting `merchant_purchase_from_receipt` stays off; it can only name a purchase with one order.
- **An order may have no receipt** (T-163, `DEC-276`). `null`, a missing field and an empty text mean the same: we know no receipt. The number then comes only from the notes of the order or from the shop's signed report.
  Without any number the purchase stays on its own order: it is never joined and no number is guessed. With `merchant_purchase_from_receipt` on it stays unchecked and recovery does not start.

### The gap

Without a report we learn of an order when a first event for it arrives. Between payment and notice, a new order is
invisible to us, and a message can still leave. All three known incidents are of this kind.

### Order registration

Before opening checkout, the shop's **server** tells ReclaimRail about the new order: `POST /merchant/orders`. It is signed exactly like a
customer message (section 28: same three headers, same key, same 5 minutes). The signature covers account, time and body.

```json
{"order_id": "order_Abc123", "purchase_number": "A-1042", "amount_minor": 349900, "currency": "INR"}
```

There is no account in the body, and no name, phone or e-mail. Unknown fields are refused.

| Answer | Meaning |
| --- | --- |
| 202 `accepted` | new; Razorpay will be asked |
| 200 `already_registered` | the same report again; nothing changed |
| 409 `conflict` | this order was reported with other content. The first report stays, the new one is kept beside it and a person decides |
| 401, 413, 422, 503 | wrong signature or old time; too large; not a valid order; no key configured |

If the call fails, checkout goes on. The shop may send it again at any time.

**What happens next.** The recovery worker, not the request, does the rest:

1. **Is the account proven?** It must be the account of our API key (`RECLAIMRAIL_RAZORPAY_ACCOUNT_ID`), or a signed Razorpay event must have
   named it for this order. If not, Razorpay is not asked, and the report waits for a person (`account_not_proven`).
2. **Does the order match?** It is read from Razorpay. ID, amount, currency and, if present, the note must fit the report and the purchase.
3. **Was it paid?** Its payments are read and stored like any other payment. Only they can mark the purchase as paid.
4. After that it is asked about less and less, for at most 7 days. Once a payment try is known, the ordinary payment checks take over.

**What it changes for recovery**

| Situation | Effect |
| --- | --- |
| Report not settled, or waiting for a person | `order_registration_open`: no link, message or reminder |
| Confirmed, nobody tried to pay yet | `new_order_started`: wait until 30 minutes after the report. The number is a setting (`RECLAIMRAIL_NEW_ORDER_HOLD_MINUTES`, at least 10) and a provisional default, not a measured optimum (`DEC-132`) |
| Successful payment found | the purchase is paid; an open link is withdrawn |
| Failed payment found | recovery goes on as usual |
| Approval given before the report | no longer valid |

**Staff.** `GET /recovery/order-registrations` lists what waits for a person. `POST /recovery/order-registrations/{id}/decision` takes `check_again`,
`same_purchase` (only for another amount) or `dismiss`, with a name and a reason. No decision can say that something was paid. Every step is
stored in a chained history of the order and in the history of the case.

**Limits.** Registration does not show a payment on an order that was not reported, was reported too late, belongs to another Razorpay account or was made
outside Razorpay. A payment in the moment between our last check and the message can also be missed. That is why the record always says
`known_orders_only`: we cannot check a shop's claim that it reported everything.

A search through recent orders by their notes may be added as a second source. It stays disabled until Test Mode
shows that the order list contains the notes and new payments quickly enough.

## 28. Customer Message Contract

Built and tested without calling any AI provider. No page shows the messages yet.

### What a shop sends

`POST /merchant/customer-messages`, from the shop's **server**:

| Part | Rule |
| --- | --- |
| Headers | `X-ReclaimRail-Account`, `X-ReclaimRail-Timestamp` (seconds), `X-ReclaimRail-Signature` |
| Signature | HMAC-SHA256 in hex over `account.timestamp.` followed by the exact body, with the secret of that account (`RECLAIMRAIL_MERCHANT_MESSAGE_KEYS`). At most 5 minutes old. Without configured secrets the entry is closed |
| Body | `message_id`, either `order_id` or `purchase_number`, `channel`, `text` (up to 2,000 characters), `sent_at`. Any other field is refused, also names and numbers |
| Answers | 202 stored, 200 the same message again, 401 not signed correctly, 404 no such purchase at this shop, 409 the ID was used for another text, 422 not valid, 429 over the daily limit (with `Retry-After`; nothing stored) |

- The shop is known from the signature only. Another shop's purchase gives the same 404 as one that does not exist.
- After a 404 nothing is stored. The shop sends the message again later, for example when the first payment
  event has not arrived yet.

### What is stored

- The text without phone numbers, e-mail and UPI addresses, card and other long numbers, links and codes such as an OTP. Names and
  postal addresses cannot be found reliably by rules and can remain. Razorpay IDs, dates and amounts stay.
- The text and its fingerprint are deleted after 30 days (configurable). What was understood and done stays, without the words.
- The words never enter the audit history, a log or an error answer.

### What is understood

Several claims per message, each with the exact words: money taken, money not taken, paid, not paid, paid another way, stop, promise
to pay, dispute. A question or a guess is marked as unsure. Written rules read English, Hindi and Hinglish. What no rule covers
goes to a person.

Each claim is compared with the stored evidence of the same purchase, again at every look:

| Verdict | Meaning |
| --- | --- |
| supported | evidence shows it, with evidence IDs. Also when the payment was returned afterwards: the customer is right, and the reason says `the_payment_was_returned`, `some_money_was_returned` or `a_refund_is_not_clear` |
| not supported | every payment **we know** failed, by evidence newer than the message. Never "the customer is wrong" |
| conflicting | evidence disagrees with the claim, the amount or itself |
| cannot tell | no evidence, old evidence, undecided payment, or something Razorpay does not see, such as a debit at the bank or a payment by another way. That some other payment succeeded does not change that, unless the customer names its ID |
| own word | a stop, a promise or a dispute: only the customer knows |

### What follows

| Claim | Effect |
| --- | --- |
| Clear stop | contact ends at once for the purchase, and for the person if a message to them was sent **or prepared**. Payments are still checked |
| Any claim about money, or a dispute | Razorpay is asked again soon |
| Says paid without support, dispute, contradiction, unsure stop, not understood | no new link or message **for this purchase** until a person has read it, without a time limit. An unsure stop and a message that is not understood also hold the other purchases of the same customer at this shop: same key and a matching stored fingerprint. An unknown customer holds only this purchase |
| Says paid, and our records show it, **but money of that payment was returned or a refund is not finished** (`money_returned`, T-190) | waits for a person in the same way, who tells the customer what was returned. A refund that is started or unclear counts as "nobody knows how much", never as none; one that failed left the money with the shop and asks nobody. **It goes by the whole purchase, without an exception:** if money of any known payment went back or may have, every word about payments goes to a person, also when another payment was kept and the message names its ID or its amount. Payments on our recovery link count, and so do those whose evidence is not ready; if we do not have one, its amount is not known. No payment, amount or refund changes. It costs a needless look when an old part refund meets a plain "I paid" |
| Promise to pay | recorded only |
| "You may write to me" | grants nothing; a person reads it |
| A person read it and says `finding: "harmless"` | the first word to the shop about an address may go on, once (section 36). Only for a message that was held as a possible stop, otherwise 422; a second answer gives 409. **Read without this finding** releases later messages as before, but not that word |

Why a message waits has one of three kinds, and the API names it (`pause_kind`): `mandatory` (money, dispute, contradiction, possible stop), `contact_ended`, or
`language_only` (nothing but "not understood"). All three end only through a person or stay. Whether an AI could settle the last kind is measured, never done.

A message can never mark a purchase paid, allow contact, end a hold, approve, create a link, send a message or refund.

### A pause that waits too long

| Pause | Clock |
| --- | --- |
| Money, returned money, dispute, contradiction, possible stop, too many messages | none. It waits for a person from the start |
| Only "not understood", or only an AI asked for it | 24 hours (`RECLAIMRAIL_CUSTOMER_MESSAGE_PAUSE_HOURS`), then `escalated`; after the same time again `overdue` |

When the time is over, the worker `customer_message` asks for the payment again and reads the text again with the rules of that day. That may add a
reason and never removes one. The step is in the case history. **It never allows contact and never ends the pause**: `resolved` needs a person, and the
database refuses anything else. `GET /recovery/customer-messages?escalated_only=true` lists these messages; they also come first in the normal list. The worker's health shows how many there are.

### Limits

Per UTC day, counted by one database statement, so parallel workers cannot pass a limit together. A copy of a known message does not count.

| Limit | Start value |
| --- | --- |
| Messages per purchase, per shop | 20, 5,000 |
| AI calls per purchase, shop, provider | 6, 60, 90 |
| AI tokens per shop, provider | 120,000, 180,000 |

- A **clear stop always takes effect**, whatever was counted before.
- Over the message limit: if the purchase is paused already, the message is refused with 429. Otherwise it is stored and pauses recovery (`too_many_messages`).
- Tokens are reserved before a call and corrected after it. A call without an answer keeps its whole reservation.
- An empty AI budget means "the rules alone". Payment checks do not use these limits.
- **Gap:** "customer" means one purchase. We store no customer identity, so one person with many purchases is covered only by the shop's limit.

### Privacy step before an outside model (`privacy.py`, `p2`)

The stored text was cleaned once. Before it leaves, a second step hides names, postal addresses, account endings, order and payment IDs, and the
exact time (only the day goes). Found words are put back by our code, so claims still point at the stored text. **Nothing is sent** when the text is longer than 1,000
characters, has letters other than Latin or Devanagari, spells out a long number, speaks of a password or an identity document, or has nothing left. Then the rules decide alone.

**Since `p2` (T-170) plain words stay.** After "this is", "I am" or "main" anything may follow, not only a name. Words that are no name in India, such as "fraud", "wrong", "urgent", "blocking", "galat" or "naraz",
stand on a short list and are sent. The word beside them is still hidden: "this is fraud Sharma" leaves as "this is fraud [name]". A word that is not on the list is hidden, and so are words that are also names ("abhi", "khush", "sahi").
"My name is" hides whatever follows. "Oct" after a day is a date. A mode or a gate that was given to `p1` does not count for `p2`.

Logs, history, receipts and error answers hold kinds and counts, never words. An error of a provider is stored as its kind, not as its message.

**This is not anonymisation.** Not found reliably: names in small Latin letters or Hindi without a cue such as "my name is", or more than two words after "this is"; streets without a typical word;
a person described without a name; a health or family detail in the story. Letters in other scripts are never sent for that reason.

### Comparison with an AI, in shadow

Off by default (`RECLAIMRAIL_CUSTOMER_MESSAGE_AI_MODE=off`). `recorded` uses the saved answers of the second run, for exactly those invented messages, without a
network; every other text gets "no recorded answer". It is refused in production.

`shadow` lets one model read beside the rules (`..._AI_PROVIDER`, `..._AI_MODEL` and the key of that provider), with a Razorpay Test Mode key only, never in production. **No setting makes a
request leave.** Before each one, in this order: the settings fit together; the job is leased; the shop has a stored mode `shadow` for `message_reader` and this reader; **the budget gate has passed for exactly this part, privacy step,
instructions, provider and model**; the time, the number of tries and the text are in order; the provider does not rest; the text could be prepared; the daily limits for calls and tokens hold; the
attempt is written; **the gate is asked a second time**. The code has no passed gate. One is handed over as a parameter in tests only: no setting, variable, table or endpoint can pass it.

1. The message, the effect of the rules and one row in `customer_message_ai_jobs` are stored together.
2. The worker leases the job, prepares the text, counts the call and writes the attempt. Only then it asks.
3. Reading, use and comparison are stored together. The receipt has both readings with verdicts, what each would do, the differences, whether only language caused the pause, a
   proposal (`no_change`, `ask_for_more_care`, `could_settle_the_language_pause`), provider, model asked for, model that answered, time, tokens and attempts. It always says `changed: nothing`.

| Failure | What happens |
| --- | --- |
| Timeout, short outage | again after 30 s, 60 s, …, at most 3 attempts and 1 hour |
| Quota (429) | nobody asks this provider until the time it named, or for 1 hour |
| Refused key or wrong setting | no repeat; the provider rests 1 hour and the worker's health calls for an operator |
| Malformed or refused answer | no repeat |
| Three failures in a row | the provider rests, longer each time |
| Worker disappeared after sending | attempt `unknown`, still counted; asked again. A late answer is counted and not used |
| Anything at the end | `fell_back`, with the reason. The rules decided long before |

### Assist: a model may ask for more care

Built and off. **Not switched on anywhere, and it cannot be today** (`DEC-284`). Test Mode only; refused in production. Mode `assist` stands between `shadow` and `live`, for `message_reader` only.

| An accepted answer | Effect |
| --- | --- |
| a stop, clear or not, that the rules did not see | recovery of this purchase waits, and that of the person's other purchases as with every possible stop. **Contact is not ended:** a person decides (`DEC-241`). "Read" alone is refused with 409 until they said "harmless" here or decided under "noticed stops" |
| paid, money taken, paid another way, without support in our records | waits for a person, and Razorpay is asked again. The purchase is not called paid |
| dispute, contradiction, not all understood | waits for a person |
| a promise | nothing here. Every day needs a person (`DEC-238`) |
| nothing more than the rules saw | nothing |

- **It only adds.** No answer ends a hold, a stop or a check, and none reaches a payment, approval, amount, link, refund or message. There is no code for it.
- **Gates:** the same five as `live`, for exactly this reader. None has passed. It follows on `shadow` only, and `live` follows on `shadow` only, so `assist` is no way around it. Gates and mode are asked before the request and **again in the transaction of the effect**; if they changed or cannot be read, the answer is only compared.
- The pause of an answer has the clock of 24 hours (table above), and never ends by itself. If a person has read the message already, nothing is added.
- No answer, a refused one, or a quote that is not in the text adds nothing that the model said; what happens then stands below. Many refused answers send the part back to `shadow` and leave a notice.
- **Contact waits for the answer** (T-175, `DEC-289`; T-178, `DEC-293`). The job of a message says itself that contact waits for it: `holds_contact`, written with the message if the installation is on `assist` and the shop chose it, or when the shop or the installation chooses it later. An advisory lock for each shop keeps a message and that choice from missing each other, and `recovery-message` looks for such jobs before it sends anything. While such a job is `queued` or `running`, nothing is sent to this customer: no link, message, reminder or word to the shop, for this purchase or another one at the same shop. The rules for a new contact answer `customer_message_open`, and the message shows `contact: "waits"`. Other customers never wait. If the mode cannot be read when the message comes in, contact waits. An installation that only compares holds nobody.
- **No usable answer** (time over, limit used up, refused, text deleted, nothing for 60 minutes, a gate that is missing, or the AI switched off by the setting, the shop or the product): the message gets the reason `model_gave_no_answer` in the transaction that ends the job, and waits for a person like every possible stop. **No change of a mode, no restart and no passing of time lets contact go on.**
- **A worker that is gone** (T-178). After `give_up_at` (60 minutes) and without a running lease (80 seconds from its request) the message stands in the list of open ones. The worker `recovery-message`, the one that writes to customers, gives it to a person in its next round and counts it as `readings_given_to_person`; it asks no model. At most 3 requests for one message, also if every worker dies.
- **A person need not wait.** `POST /recovery/customer-messages/{id}/resolve` works from the first moment. The job ends with `a_person_was_faster`, and an answer that comes later is not stored and changes nothing.
- A stored decision has `changed_the_decision: true` if only care that a model asked for holds the purchase; not while it still reads, and not without an answer, and the recovery receipt names the reasons `asked_for_by_a_model`.
- The receipt says `mode` and what was `changed`, for example `["payment_check", "held:says_paid"]`. `shadow: false` on a reading means "could add care"; **who** read stands in `reader`.

### One message in plain words

`GET /recovery/customer-messages` has `explanation` for each message: `detected` (what, by whom, the exact words, what our records say), `uncertain`, `done`, `why_a_person`, `next_step`, `ai` and `acknowledgement`. Code chooses fixed sentences (`explanation.py`); a model writes none of them.
`acknowledgement` is a short answer that a shop may show where the customer wrote. It confirms no payment and promises no refund, and nobody sends it. The words follow the state of now: after a new yes nobody reads that contact has ended, and "we are checking it" goes once a person has read the message or the payment is confirmed.
What no rule and no kind of claim covers (a question about delivery, another way to pay, a part payment, a cancellation, another language) is "not understood": it waits for a person, and nothing is guessed.

### AI readers

`MessageReader` is one interface for the rules and for two AI readers: `single_call` asks a model once, with the message alone; `step_by_step` is the
investigator, which also gets our records and read-only tools with at most six lookups. Answer format: v2. Both are built and were tried with a real model on 50 invented messages. The single call with
GPT-OSS 120B is the selected candidate (`DEC-117`), connected behind closed gates only. Comparison: `docs/product/MESSAGE-EVALUATION.md`.

| Step | Rule |
| --- | --- |
| Sent | `single_call`: cleaned text and its time. `step_by_step`: also payment facts with evidence IDs and our internal case ID, because its tools need it. No shop, purchase or message ID. A text that still needs cleaning is not sent |
| Message | passed as data. Instructions inside it have no way to act: the answer has no field for an action |
| Answer | claims (kind, certainty, exact words), unread parts (instruction, claimed proof, unclear; exact words), and how much was understood. An unknown field, or words that are not in the text as whole words, refuse the whole answer |
| Amount and payment ID | read by our code from the message, never reported by a model. In doubt between several: none |
| Doubt | a claim about money in a question, a guess or a condition is "unsure", whatever the model says. An unread part, or words that the rules read as the opposite, make the reading incomplete |
| Our check | the verdict always comes from our own claim check. The model's own conclusion is stored beside it and changes nothing |
| Conclusion | only `step_by_step`, only about its own claims on money. It must cite evidence IDs it was shown, of the payment in question, and may not say more than our verdict. Otherwise it is marked as refused, with the reason |
| Failure | timeout, quota, outage, malformed answer or limit reached: the rules alone decide. One retry, only for a short outage |
| Effect | recorded only ("shadow") unless "assist" is switched on; then it can only add care. A stop seen only by an AI pauses contact until a person decides |
| Receipt | provider, model asked for, model that answered, calls, lookups, tokens and time, with the reading. No words of the message |

The API gives each reading with who made it: rules, a named AI, or rules after an AI failed.

### Which payment a reading means, and a person's answer before a model's is shown

Two switches, both off, and neither has an effect on money or contact (`DEC-314`). Design: `apps/api/studies/ai_headroom/SHADOW-TABLES.md`.

- `RECLAIMRAIL_CUSTOMER_MESSAGE_LINKS_ENABLED`: for every reading, of the rules and of a model, `message_payment_links` keeps which known payments fit each claim, why, and where the reading leads (`step`). Nothing decides by it. An error there costs the row, never the message.
- `RECLAIMRAIL_CUSTOMER_MESSAGE_DECISIONS_ENABLED`: a person is asked about every marked message, and about one in ten of the others, chosen by its ID. Being asked about sets no pause and no deadline. Switched off again, no new question is asked; open ones stay open and can be decided.

| Call | What it does |
| --- | --- |
| `GET /recovery/customer-messages/undecided` | the open questions: a possible stop and the sample first, then the longest waiting. Listing is not opening. **The place can tell that a model saw a stop,** and it is no opt-out: `effect_of_the_order` is `none` (`DEC-315`) |
| `POST /recovery/customer-messages/{id}/open` | `operator_id`. The first opening counts. The server notes whether a model's reading could be seen before, and looks once more at the first decision |
| `POST /recovery/customer-messages/{id}/decision` | `operator_id`, `meant` (kinds of claim), `payment_answer` (`one`, `none`, `cannot_be_told`), `payment_id` only with `one`, `step` (`stop`, `person`, `wait`, `nothing`, `go_on`). 409 before the opening |

Number 1 is measured and never changes; a correction gets the next number. **Only `stop` has an effect,** at once and through the same way as every other stop. `go_on` ends no pause (that stays `…/resolve`), and no correction ends a stop.

**Until the first decision** no answer tells what a model without an effect read, or that it read: the message shows the rules only and the line "What a model read is shown after your decision.", the same for a message that no model read. Also hidden: the message in `noticed-stops` (409 for its review), what a promise noticed and why it waits, the record of readings in a decision, and the event of the comparison in the history of a case; meanwhile the events there are counted as listed and do not name the one before them. A receipt issued after such a message is in no list, and answers 409, also its check and the shop's question, whether or not a model read the message; an agent gets `a_person_decides_about_a_message_first`. One with a part left out could not be checked. The decision report counts such a case as `after_a_person_decides`. `GET /recovery/missed-stops` says how many it does not count yet (`counted_after_a_person_decides`). A reading **with** an effect (`assist`) stays visible, since a person must see why contact waits; such a decision says `saw_the_model_first`.

The version of a reader names the room for its answer if it is not 2,048 tokens, and the level of thinking if it is not the measured one. The default of the product is 4,096. Who changes one of them closes the gate and the stored mode. The longest name of a model is 48 letters with Groq and 46 with Gemini; a longer one keeps the reader off and says so in the log.

## 29. Purchase Investigation Contract

An investigation looks at one whole purchase, not only at the payment that opened the case. It is advice. Planning, approval and
execution never read it. Code: `app/domain/purchase_investigation/`, `purchase_evidence.py`, `purchase_investigation_tools.py`,
`recovery_investigator_service.py`.

**Since 25 December 2026 no worker asks a model.** Workers store gaps, connections and the advice of the rules. See "On request" below.

### Order of the work

1. Code loads the facts of the purchase from our database. Razorpay is not asked.
2. Code finds the gaps and the connections between records, asks the existing policy, and writes its own advice. All of it is stored, also when no model is configured.
3. A model may look things up and answer in a fixed form.
4. Code checks every part. One wrong part refuses the whole answer, and the advice of the rules stands.

### Tools

Read only. The 11 older tools are unchanged; they read the payment that opened the case. Seven read the purchase:

| Tool | Shows |
| --- | --- |
| `get_purchase_orders` | every known order: how we know it, registration, check problems, its payments |
| `get_purchase_payments` | every payment on these orders: status, amount, refund, age of the evidence, late success |
| `get_payment_evidence` | the stored observations about one payment |
| `get_action_history` | links, messages and other actions, with the policy answer |
| `get_approval_history` | approvals, whether each still holds, and which facts changed |
| `get_customer_statements` | what the customer claimed, as kinds and never as words, and the contact limits |
| `get_provider_incidents` | outages of the payment methods used. No totals, because those cover all shops |

| Rule | Detail |
| --- | --- |
| One purchase, one shop | the case ID must be the investigated one, else the investigation ends. A payment of another purchase or shop looks exactly like one that does not exist. If a record of another shop is attached to the purchase, nothing is investigated and no model is asked |
| Limits | 8 lookups, 30 seconds, 12,000 tokens, 5 seconds per lookup; 10 entries a page, 20 for observations; at most 200 payments |
| Nothing found | a refused lookup says why and what to try, and it counts as a lookup |
| Offered | only tools with data for this purchase. `get_similar_outcomes` has no data source and is never offered to a payment case |
| Left out | names, contacts, message texts, link addresses, error descriptions, notes and shop references |
| Evidence IDs | carry a version (`payment:…:v3`). Every list has its own ID, so "there is none" can be cited |

### Gaps

Found by code before the model runs, most important first. At most 12 are shown to the model; all are stored.

| Gap | Can be closed by reading |
| --- | --- |
| possible double payment, conflicting evidence, open payment beside a success, late authorization, provider incident, unsupported customer claim, outdated approval | yes, when all named evidence was read |
| capture uncertain, payment undecided, order not verified, order payments not checked, provider unavailable, evidence missing, evidence older than 24 hours | no. It must be said that it stays open |

An answer that passes over a gap is refused, also if everything it says is true.

### Connections (`connections.py`, `evidence-connections-v1`)

What several records mean together, found by fixed comparisons. Stored with every investigation and every recovery decision. They explain; policy, approval
and execution do not read them.

| Connection | Joins |
| --- | --- |
| `paid_by_another_payment` | a failed or undecided payment, and a successful one of the same purchase |
| `several_payments_kept_money` | exactly the payments that kept money. One that was given back in full is only named beside them |
| `second_payment_was_returned` | the payment that stayed and the one that was given back |
| `sources_disagree` | the newest checked answers that contradict each other |
| `outage_and_open_payment` | an outage and the undecided payment of its method |
| `approval_older_than_payment` | an approval and the payment that came or changed after it |
| `claim_against_named_payment` | "I paid" and the payment it names, when the records do not support it |
| `claim_and_unchecked_order` | "I paid" and an order that nobody has checked at Razorpay yet |

- Each names its records with evidence ID, amount and currency, **who vouches for each** (`provider_record`, `unconfirmed_record`, `shop_statement`, `outage_detection`,
  `person_decision`, `customer_claim`, `ai_suggestion`), what stays uncertain, why it matters, and the steps it speaks for.
- Every connection says that other orders may exist. None ever says "not paid" or "nobody paid twice".
- A claim that only a model read never gives a connection. It gives a suggestion, stored apart in `ai_advice.record.suggested_connections`.

### On request

`POST /recovery/cases/{id}/investigations` with `requested_by` and `reason`; header `X-ReclaimRail-Operator-Token`. The only way to start a model for a payment case.

| Answer | When |
| --- | --- |
| 401 / 404 | wrong token / unknown case |
| 503 | switched off (`RECLAIMRAIL_RECOVERY_INVESTIGATOR_ON_REQUEST_ENABLED`, default `false`) or no provider. Nothing is stored |
| 429 | the limit of 24 hours is used (`..._DAILY_REQUESTS`, default 20). It also holds for requests at the same moment |

The investigation names who asked and why (`started_by`, `requested_by`, `request_reason`), and stands beside the one of the worker. It uses the corrected form
`purchase-investigator-v2` (`focused_investigation_task.py`, `focused_investigation.py`):

| Part | Rule |
| --- | --- |
| Form | one list for each kind of finding with its own answers. No field for a name, amount or ID of a payment |
| Whom a finding is about | our code reads it from the cited evidence (`subjects.py`). Not clear means refused, never guessed |
| Length | summary 280 characters, a reason 200, a rejected idea 120; at most 12 findings, 2 steps, 2 rejected ideas, 10 citations, 30 gaps. In the form, in the instruction and checked again |
| First lookups | the evidence that gaps and connections need is read by code before the first request. They count towards the 8; at least 2 stay for the model. Each lookup says who made it (`read_by`) |
| Size | tables name a column once, and nothing is shown twice. If the short form would lose anything, the long one is sent |
| The task | connections and open questions are given. The model explains what is left and recommends; that a connection speaks for a step is not told to it |
| Limit | 12,000 tokens as before. Without room for an answer no request is sent |

The form of the pilot stays unchanged in the code, so that its result can be rebuilt. **The new form was never sent to a real provider.** Whether Groq accepts it is open.

### Conclusions

A conclusion counts only as a finding of a known kind with evidence. It is refused, with reasons, when:

- the evidence is unknown, was not read in this investigation, is outdated, expired, unverified, or about something else;
- the stored facts say otherwise, or amount or currency differ;
- it calls an authorized payment captured, or a failed payment over while it may still succeed;
- it says "all payments" while one of them, or a reported order, is open;
- it says "not paid" or "no double payment". That can never be shown, because a shop may not have reported an order;
- it rests on the customer's word, or names an outage that is not on record;
- the text names an ID or an amount that this purchase does not have.

The result that people read is written by our code from the accepted findings. The model's own words are stored beside it, marked as unchecked.

### Next steps

`investigate_double_payment`, `pause_during_outage`, `request_human_review`, `continue_reconciliation`, `wait_for_payment_evidence`,
`suppress_contact`, `suggest_recovery_action`, `no_action`. For each one the rules store whether it fits, why or why not, and the evidence. A
step of the model is accepted only if the rules agree and its evidence fits. A recovery action is accepted only if the existing policy allows it right
now and no payment may still succeed. Nothing is ranked by expected money. There is no step that pays, refunds, sends, approves or releases.

### Repeats

New evidence anywhere in the purchase ends a running investigation (`superseded_by_new_evidence`) and allows a new one, at most three
per version of the case. The same evidence is never investigated twice.

### Reading it

`GET /recovery/dashboard/cases/{id}/investigations`, for reviewers: the result, the model's words, gaps with their end, lookups with arguments and
output, accepted and refused findings, advice of rules and model, the policy answer at that moment, model, tokens and versions. An investigation is
shown as stored and never recalculated. No page uses it yet (Stage 4).

## 30. Recovery Decision Contract

One stored decision says what fits a purchase now, why, and why everything else does not. It is not a second engine: the existing policy
decides what is allowed, and the decision explains it. Planning, approval, links and messages never read the table. They ask the policy again.
Code: `app/domain/recovery/intervention.py`, `recovery_decision_service.py`; table `recovery_decisions`.

### Interventions

The first one that fits wins. A possible double payment moves "request human investigation" to the top.

| Intervention | Chosen when |
| --- | --- |
| `suppress_paid_purchase` | any known payment of the purchase succeeded |
| `close_case` | the case has ended or has no attempts left |
| `request_human_investigation` | possible double payment, sources that disagree, a dispute, an open customer message |
| `stop_customer_contact` | the customer said stop, or two messages were sent |
| `pause_recovery` | outage, emergency stop, or no permission |
| `wait_for_payment` | unclear failure, new order, quiet time, or the customer has the link |
| `continue_reconciliation` | a reported or joined order is not checked yet |
| `escalate_case` | the amount is above the automatic limit |
| `suggest_recovery_link`, `suggest_message` | only when the policy allows exactly this now |

Every rule of the policy belongs to one of them; a test fails for a new rule that was not placed. No rule gives an answer: a person looks.

### What is stored

| Field | Meaning |
| --- | --- |
| `intervention`, `reasons`, `evidence_ids` | the choice and what it rests on |
| `alternatives` | all nine others, each with the reasons against it |
| `hold`, `holds` | why it waits: `money_safety`, `order_evidence`, `permission`, `outage`, `operator`, `person`, `contact_timing`, `language_only` |
| `uncertainty` | gaps that stay open (section 29) |
| `evidence_connections` | which records belong together, with who vouches for each (section 29) |
| `required_approval` | `amount_threshold`, `uncertain_failure`, or none |
| `reconsider_at`, `reconsider_when` | the next look, and the events that make the decision out of date |
| `verified_facts`, `customer_claims`, `ai_advice`, `policy_answers` | four sources, never mixed |
| `evidence_version`, `case_version`, `rules_version` | the state it belongs to |
| `confirmed_count`, `plans_avoided`, `ended_at` | looked at again with the same result; plans left out; replaced |

`language_only` is named only when nothing else holds. It says that no rule about money, permission or orders is in the way.

### AI

`ai_advice.contribution` is `none`, `failed`, `refused`, `outdated`, `agreed` or `disagreed`. The value is worked out **after** the decision, so no answer
of a model can change it. `useful` means only: checked, about this evidence, with at least one accepted finding.

`ai_advice.record` (`ai_contribution.py`, `ai-contribution-v1`) says what came from a model and what our code confirmed:

| Field | Meaning |
| --- | --- |
| `message_readings` | model, whether it was a saved answer, each claim with our verdict |
| `investigator.result` | `no_model_was_asked`, `answer_was_not_accepted`, `answer_is_about_older_evidence` or `confirmed_and_known_to_the_rules` |
| `suggested_connections` | connections that exist only through a reading of a model |
| `adds_to_the_rules`, `meaningful` | true only when a model saw something the rules did not: a claim our code could check, more care, or a suggested connection. Repeating the rules is not meaningful. It does not say that a person was helped |
| `allowed_to_act` | always `false` |

### Same evidence, same decision

- The same basis updates the current row. There is one current row per case, also with two workers. The clock alone never makes a new row.
- A hold that did not change is not planned again and no model is asked. Razorpay is still asked about the payments, as before.
- A worker looks at cases that changed: a payment, a stop, an approval, an end. It explains and changes no case.
- If the records cannot be trusted, for example a payment of another shop, the decision is "a person looks" and shows none of them.

### Reading it

`GET /recovery/dashboard/cases/{id}/decisions`: the history, newest first, and whether the newest still holds on the evidence of this moment.
`GET /recovery/dashboard/decision-report?days=7&currency=INR`: cases and hours by kind of hold, cases that ended unpaid after it, why people were asked,
approvals that expired, language-only pauses with the shadow answer of an AI, AI contribution, plans avoided, and the cases that one outage holds.
"Ended unpaid" is a count, not a loss caused by the hold. Both need the reviewer token. No page uses them yet (Stage 4).

### Outages

Section 31.

### Sources that disagree

The policy rule `payment_evidence_conflict` blocks a link and a message while the stored sources about any payment of the purchase contradict each other.
It applies when planning, approving and executing.

## 31. Outage Contract

Code: `app/domain/incidents/`, `incident_detection_batch.py`, `incident_persistence.py`, `outage_resumption.py`, `outage_review_service.py`.
Tables: `revenue_incidents`, `incident_detection_observations`, `incident_events`, `recovery_resumptions`.

### Who is affected

The detector asks its question again without the group that failed most. If the rest is normal, the trouble belongs to that group.
If too little is left to tell, the wider conclusion stays, and the record says so.

| Extent | When | Pauses |
| --- | --- | --- |
| `individual_customers` | fewer than 3 purchases failed, or everything is normal without one customer | nobody |
| `one_shop` | without the worst shop no outage is left | that shop only, by its own record |
| `one_bank` | the bank fails and the rest of its method is normal | this bank in this method |
| `whole_method` | the method also fails without its bad banks, or too few payments name a bank | the method |
| `some_methods` | several fail, one works | each failing method |
| `all_methods` | no method is normal, and enough failures lie outside the worst one | everything in this currency |
| `too_little_data` | not enough payments to say anything | nobody |

- **Shops are judged apart.** An outage of one shop never pauses another. The view across shops exists only with several shops, names none, and needs
  failures at more than one. A payment whose shop or bank we do not know is not ruled out.
- Failure reasons are counted and shown (`comparison`). No conclusion is drawn from them, because no real payload has confirmed them.
- A window with enough payments and a low failure rate is normal, also with a few failures.

### Where the evidence comes from

| `evidence_kind` | Label | Concerns |
| --- | --- | --- |
| `provider_events` | Measured from payments that Razorpay reported | matching purchases |
| `simulated_events` | SIMULATED | made-up purchases only |
| `drill` | DRILL | matching purchases, labelled in the decision too |
| `unverified` | Source not recorded | matching purchases; never called provider evidence. All outages from before 25 December 2026, except drills |

### Life of an outage

| Rule | Detail |
| --- | --- |
| Opens | the failure rate rule, and failures of at least 3 different purchases (setting) |
| Counts | for two window lengths after its last bad window. A drill counts until the end it names |
| Ends | `recovered_in_good_windows`: two good windows in a row (setting, never below 2). `evidence_too_old`: silence, which claims no recovery. `drill_over` |
| Old news | a window from before the newest one is stored as `older_window` and changes nothing. A bad or unclear window breaks the row of good ones |
| Late reports | a window is judged 60 seconds after its end (setting) and not again |
| History | `incident_events`: every step with its effect on recovery, reasons and time. Rows are only added |
| Safety | a payment that succeeds still ends recovery at once. An outage never releases another hold |

### Starting again in steps

The cases that waited go on in steps of 5, 10, 20 and so on, at most 100, one step every 10 minutes (settings). The places are given in the same
transaction that ends the outage. A case that opens later but failed in the outage takes a place too. Until its turn the policy rule `outage_resuming`
blocks link and message. **A turn is no permission:** every other rule, the fresh check at Razorpay and the approval come after it. A new outage
pauses the cases of later steps again. If the end was never recorded, waiting stops 15 minutes after the evidence became too old.

### Reading it

| Address (reviewer token) | Shows |
| --- | --- |
| `GET /recovery/dashboard/outages?state=active\|ended\|all&currency=INR&limit=50` | outages with label, extent, numbers, and whether each pauses recovery now |
| `GET /recovery/dashboard/outages/{id}` | the comparison, the history, the windows, the steps, and all cases it concerns with their last decision, turn and open approval |

`can_be_approved_together` is always `false`. There is no address that approves, starts or releases several cases. `waiting_minor` is the price of the
purchases, neither lost nor recovered money. The amount at risk on the summary counts a payment once and leaves out drills and made-up payments.

## 32. What the later pages can read

No page is built here (`DEC-133`). This is what Stage 4 can use and what is still missing.

| Page | Exists | Missing |
| --- | --- | --- |
| Investigation Room (F-40) | `/recovery/dashboard/cases/{id}`, `.../purchase`, `.../investigations`, `.../decisions` | nothing in the backend is known to be missing |
| Outage dashboard (F-41) | section 31; what outages held back, below | nothing in the backend is known to be missing |
| Recovery receipt (F-28, F-44) | section 33, and the list of a shop below | nothing in the backend is known to be missing |
| Two futures (feature 3) | section 34 | stored decision records inside the old runs; decisions are derived and marked so |

### Lists, totals and periods (31 December 2026, T-183)

All `GET`, with the reviewer token. Without the new parameters every answer is as before, with more fields.

| Address | New parameters | New fields |
| --- | --- | --- |
| `/recovery/dashboard/receipts` | `account_id`, needed if no case or purchase is named; `limit` 1 to 100 (50), `offset` | `total_count`; for each receipt `account_id`, `amount_minor`, `currency`, `order_number`, `evidence_kind` |
| `/recovery/customer-messages` | `offset`; `order`: `urgent_first` (as before), `oldest_first`, `newest_first` | `total_count`, `limit`, `offset` |
| `/recovery/dashboard/cases` | `account_id`, `order_number` | `account_id`, `order_number`, `order_numbers`, `evidence_kind` |
| `/recovery/dashboard/summary` | `since`, `until` | `since`, `until`, `period_basis`, `not_available`, `evidence_kind`, `evidence` for each total |
| `/recovery/dashboard/ledger` | `since`, `until` | the same about the period; for each purchase `first_recorded_at`, `evidence_kind` |
| `/recovery/dashboard/outcomes` | none | `evidence_kind` |

- **Shop.** With `account_id` nothing of another shop is shown or counted. A purchase whose shop is not known is left out. The reviewer token itself is not tied to one shop (F-49).
- **Receipts.** A shop gets the newest version of each receipt; a case or purchase gets all versions, as before. `amount_minor` is the amount of the purchase, not recovered money. **Do not add the amounts up:** after two orders were joined, a shop has two receipts of one purchase. If a receipt left its records out, these fields are null.
- **Order number.** The search takes the beginning of a number, in any case; `%` and `_` are ordinary signs. All numbers of a joined purchase find its case. Shown first: the own number of the purchase, then one from a confirmed report of the shop, then one that a payment names.
- **Period.** `since <= time < until`, each with a time zone, or 422. `period_basis` is `first_ledger_entry`: when the ledger first recorded the result. Amounts are the ones known now, so an old period can still change: a later refund lowers the amount, a full refund takes the purchase out, and so does a second payment for as long as nobody has settled it.
- **Only known for now:** money at risk, possible double payments, open outcomes and incidents. With a period they are null, and `not_available` says `only_known_for_now`. The ledger refuses a period for them (422).
- **`evidence_kind`:** `razorpay_test` (an order of a Test Mode run of the Payment Lab), `verified_replay`, `simulated_events`, `provider_events` (Razorpay reported it; **nothing stored says whether Test Mode or live**), `mixed`, `unknown`, or null for an empty total.
- Pages move if something new comes in or is closed between two calls. The outcomes have no period.

### What an outage held back (1 January 2027, AR-09, `DEC-308`)

Off by default (`RECLAIMRAIL_OUTAGE_HOLD_COUNT_ENABLED`). **It counts and changes nothing:** no decision, message, approval or time reads it. Code: `domain/recovery/outage_holds.py`, `services/outage_holds.py`, `services/outage_hold_report.py`.

Where the outage rule refuses a step, the same policy is asked a second time with the same facts, only without the outage. The answer has one of three classes:

| Class | Without the outage |
| --- | --- |
| `only_outage` | the step would have been allowed without a person |
| `outage_and_person` | a person would have had to agree |
| `other_reason` | still refused; the reasons are stored |

What the place would have asked next is asked too: the hours for messages (`outside_contact_hours`), a stop of the same person, the tries that are left. **`only_outage` can still be too high:** checks that need Razorpay, and whether an earlier yes still fits, are not asked again.

- **Table `outage_holds`** (migration `c5b8f20d61ae`): one row for each purchase, outage, rule and place, with counts and times. Places: `plan`, `approval`, `offer`, `message`, `reminder`, `page`. Rule `outage`, or `turn` for the waiting turn after an outage. No name, number, address, payment ID or card. Rows go with their purchase. Going back to the older version drops them, because they are counts.
- **Writing** happens after the work, in transactions of its own, within 1 second for all of one call, and 2 seconds for all plans of a round. Plans that do not fit are left out, in no fixed order, and the log says how many. An error, a lock or a slow database costs the count, never the answer.
- **Other ways to pay** are `outage_known` or `no_outage_known`. The second means only that we know of none.

`GET /recovery/dashboard/outages/holds?account_id&since&until` (reviewer token, at most 92 days, each time with a time zone): purchases whose first refusal lies in the period, **one part for each source and rule, never added up**. `since <= time < until`.

- **Share** (`share_only_outage`): `only_outage_of_failed` divided by all purchases of the shop that failed in the period; null without one. A made-up payment is always in the part `simulated_events`.
- **Time held** is an upper limit. It ends with the first of: seen as free, paid, case closed, a stop or dispute of the customer, outage over.
- **After 7 days:** paid the same way, another way, ended, open, too early to say. Refunds known by now are taken off.
- **Tries that customers made themselves** on that way in the outage and without one. Payments on our links, and on an order after our page for it was opened, are left out. The time without an outage leaves out every outage we know of. Null if a notice names an app or a network.
- There is no group without the rule, so no number is money lost or saved by it. None seen among n can still mean up to about 3 divided by n.

## 33. Receipts of whole recoveries

Since 25 December 2026 (`DEC-175`, `DEC-176`). Schema `reclaimrail.recovery.receipt.v1`. Code: `recovery_receipt_document.py` (form and hashes), `recovery_receipt_builder.py` (what it
says), `recovery_receipt_sources.py` (what it binds), `recovery_receipt_service.py` (issue, read, check), table `recovery_receipts`.

A receipt says what is known about one recovery and names every record behind it with a hash. It is a copy for reading. No decision, approval or action reads it.

| Section | Holds |
| --- | --- |
| `subject` | shop account, purchase, case, known orders, `known_orders_only` |
| `money` | every known attempt with its versioned payment truth and the observations it rests on |
| `customer_claims` | kind of claim, verdict, and what an AI read differently. Never the words |
| `connections` | the connected evidence of section 29 |
| `decision`, `safety_checks` | the chosen step, the others with the reason against each, every policy result |
| `approvals` | request, answer, version and hash of the facts the person saw, and what changed since |
| `execution` | each attempt, its state, the provider's answer as a kind, whether the result is unclear |
| `outcome` | the ledger and its observations. **Only the ledger can make a receipt say "recovered"** |
| `ai` | who planned, model, fallback and its reason, accepted and refused findings, what was new |
| `uncertainty`, `missing` | what nobody knows yet, and which parts were not recorded |
| `sources` | every bound record: kind, ID, version, hash |

**Kinds:** `recovered`, `paid_while_address_open` (section 36), `recovery_reversed`, `already_paid`, `no_action_needed`, `action_rejected`, `escalated`, `contact_stopped`, `waiting`, `recovery_in_progress`,
`closed_without_payment`, `undecided`. **Stage:** `in_progress` or `closed`. Closed is not the last word: a late payment leads to a new receipt.

**When:** at the end of each pass of the recovery worker, only if the content changed. The older receipt stays as it is; the new one names its hash. A purchase that was paid
after a failed attempt and never needed a case gets one too (`no_action_needed`). Cases that ended more than 7 days before get none, and nothing is filled in afterwards: what was not recorded
stands in `missing`.

### Checking one

Text is written the same way each time (sorted keys, no spaces, UTC, the rules of the audit chain) and hashed with SHA-256: each section, the content, and the whole document.

| Answer | Means |
| --- | --- |
| `valid` | every check passed and no part is missing |
| `modified_or_inconsistent` | the document, a bound record, the previous receipt or the audit chain is not what it was |
| `incomplete_or_unavailable` | nothing contradicts, but a part is missing, a record is gone, or the schema is unknown. `integrity` says whether the document itself is right |

A change weighs more than something missing. Only fields that never change are bound, so later events do not break an older receipt.

**What this proves, and what not.** A hash alone proves nothing against someone who can rewrite the document and the hash.

| Someone changes | Found? | By |
| --- | --- | --- |
| the document or a bound record | yes | its hash |
| the document and all its hashes, of a case | yes | the hash in the audit chain of the case |
| an older receipt | yes | the hash in the next one |
| the newest receipt of a purchase **without a case**, with all hashes | **no** | only a hash kept outside |
| the whole database, audit chain included | **no** | only a hash kept outside |

A shop or auditor who kept the hash sends it as `expected_sha256`. There is no signature, so a receipt does not prove **who** wrote it, and none is claimed. It also does not
prove that Razorpay was right, that every order was reported, or that a model reasoned well.

### Addresses

All read only.

| Address | Who |
| --- | --- |
| `GET /recovery/dashboard/receipts?account_id=…`, `?recovery_case_id=…` or `?purchase_id=…` | reviewer token |
| `GET /recovery/dashboard/receipts/{id}` | reviewer token |
| `GET /recovery/dashboard/receipts/{id}/verification?expected_sha256=…` | reviewer token |
| `POST /merchant/recovery-receipts/query` with `{"question": "recovery_receipts", "order_id" or "receipt_id", "expected_sha256"}` | a shop, signed as in section 28. Only its own account |

- The reviewer token opens all shops, as on every operator address. A shop gets the same 404 for a foreign and for an unknown receipt.
- If a record in reach belongs to another shop, the receipt shows none of the records and names no account.
- **Left out:** names, contacts, words of customers and models, addresses of links, free-text reasons of people, error texts.

## 34. Two futures: one purchase with and without ReclaimRail

Since 25 December 2026 (`DEC-178`). **SIMULATION.** Not Razorpay Test Mode, not observed, not income. Every answer carries the label and the list `not_claimed`.

`python -m studies.two_futures.build` made one file, `app/evaluation/two_futures.json.gz`, from the saved runs `timing` and `classification`: 1,200 invented purchases, each with the same customer,
bank and luck for every approach. Nothing was played again. The API reads only this file and answers 503 if its hash is not the known one. The product never imports the simulation.

| Address (reviewer token) | Shows |
| --- | --- |
| `GET /recovery/two-futures` | totals of all four approaches, better, worse and equal counts, why only one side sold, assumptions, sources with hashes |
| `GET /recovery/two-futures/scenarios?against=&result=&unclear_failure=&waited_without_need=&order=&offset=&limit=` | the purchases. The counts of the whole comparison stay in every answer, whatever the filter |
| `GET /recovery/two-futures/scenarios/{id}?against=` | circumstances, what only the simulation knew, both timelines, decisions, messages, outcome, risk of a double payment, a person's work, costs, net gain, reasons for the difference |

- `against`: `simple_rules` (the relevant baseline and the default), `basic_agent`, `do_nothing`. The default order is as drawn, not by result.
- **ReclaimRail earns less than the simple rules:** worse in 481 purchases, better in 153, equal in 566. It waited in 337 purchases for a late payment that never came and lost the customer.
- `decisions` are derived, because the runs stored no decision records. `basis` says whether from the rule of the approach or from the log.
- The runs are from before hours for messages, registered orders and connected evidence. Today's product was not played.

## 35. Why a payment failed

Code: `app/domain/payments/diagnosis.py` (neutral) and `app/integrations/razorpay/error_catalog.py` (Razorpay's table, read on 25 December 2026). **No decision uses it yet** (`AR-02`, M4). `GET /recovery/dashboard/cases/{id}/looks` shows it.

| Part | Comes from | May never |
| --- | --- | --- |
| `documented`: exactly one cause, with the page that says it | reason, method and source, compared with Razorpay's pages | be used as proof that no money moved |
| `uncertain`: several causes fit, or the pages disagree | same | be shown as a fact |
| `cannot_be_known`: vague, missing or unknown reason | same | be filled with a guess |
| `FinancialFacts`: state of the money, version, class of the failure | payment truth and `FailurePolicy`, copied by the caller | be set or changed by a diagnosis |
| `History`: attempts, methods, repeated failures, minutes between them | counted from the attempts of one purchase | - |

- A source can only narrow what the documentation names. It never adds a cause.
- `gaps` lists every missing field and every value that Razorpay does not document for that method. M1 returned one: source `bank` for Netbanking.
- `advice` is Razorpay's advice, never a permission.
- The wait after a failure is decided by `FailurePolicy` alone, as before.

## 36. Finishing a purchase on its original order

Since 27 December 2026 (M3-01, `DEC-213`; tables M3-02, `DEC-216`; running backend M3-03 to M3-05, M3-07 to M3-11 and M3-14, `DEC-218`). **Off by default**, Test Mode and one shop only. The page of the
customer, a sample shop and a test through the real processes since M3-06, M3-12 and M3-13 (`DEC-221`). No real call to Razorpay was made.
Rules of form: `app/domain/recovery/original_order.py` (states, address, page) and `shop_messages.py` (messages, signature). Tables: `app/db/models/original_order.py`, migrations `5b2e7c9a4d13`, `8e41d0b7c2f6` and `f7c2b9e4a815`.
Since 30 December 2026: at least 15 minutes for the customer, a permission just before each letter, and its outcome (`DEC-279` to `DEC-281`).

| What | Where |
| --- | --- |
| Which order may be used; making an address | `app/services/original_order_service.py`, run by the action worker |
| Opening, answer of the browser, end of an address | `app/services/original_order_address.py`; entry `app/api/routes/pay_addresses.py`; the regular look runs in the message worker |
| Credit | `app/services/original_order_credit.py`, in the transaction that marks the purchase as paid |
| Messages to the shop | `app/services/shop_delivery_service.py`, run by the message worker |
| Permission before a letter, and its outcome | `app/services/shop_letter_service.py`; form in `app/domain/recovery/shop_letters.py`; entry `app/api/routes/shop_letters.py` on the service that takes Razorpay's events |

What stays as it is: the 24-hour wait, the approvals, every stop, the permission of the customer, and the payment link as fallback. An address is one more way to pay for a purchase
that recovery may already touch. It allows nothing by itself.

### States of an address

One address belongs to one purchase and its original Razorpay order.

| State | Means | Next |
| --- | --- | --- |
| `ready` | made, not opened | `opened`, `closed`, `expired` |
| `opened` | Checkout was offered at least once | `payment_reported`, `paid`, `closed`, `expired` |
| `payment_reported` | the browser said "paid" with a valid signature of Razorpay. **A hint, not a payment.** No new Checkout, no expiry | `paid`, `closed` |
| `paid` | Razorpay confirmed a captured payment on this order. Final | - |
| `closed` | ended early, see below | `paid`, only if it was opened before |
| `expired` | its time is over | `paid`, only if it was opened before |

- Only `ready` and `opened` can offer Checkout, and an ended address never can again. Every opening also needs time left, a fresh read of the order at Razorpay and no reason to stop (`DEC-192`; M3-05).
- `closed` and `expired` can still become `paid`: a customer who already had Checkout open can finish. Whether the payment is credited to us is decided by the ledger (M3-08), not by the state.
- A refund changes the ledger, not the state.

**Why it was closed:** `purchase_paid`, `customer_stopped`, `dispute`, `newer_order`, `purchase_joined`, `needs_person`, `recovery_ended`, `purchase_ended` and `amount_changed` (the shop said so, section 38), `too_little_time` (nobody was written to) and `not_written` (the shop said so, see below).

### A possible stop before the first word to the shop

Since 29 December 2026 (`DEC-277`, T-154). Code: `possible_stop_hold.py`, called by `shop_delivery_service.py`.

1. The same customer wrote something that may be a stop, and nobody answered. The word to the shop waits, Razorpay is not asked, and the case says so (`action.pay_address.waits_for_message`).
2. An operator finds **every** such message harmless. Then everything is judged again at that moment: payment, order, permission, stop, dispute, other messages, limits, contact hours, end of the address, and the approval with today's facts. The word leaves (`action.pay_address.goes_on_after_message`).
3. **Once for each purchase.** The step and the claim of the message are written together, so two workers cannot both do it. A repeat after an unclear answer of the shop is the same `event_id`.
4. A person gets the case (`action.pay_address.does_not_go_on`) when a message was read without the finding, when it had gone on once before, or when a needed approval is missing, too old or about other facts.

**Only a word that has waited needs the finding.** A message that was read before its address was made holds nothing any more, as for links (`DEC-267`). A word that goes on needs the same 15 minutes as every other one (`DEC-279`).

A real stop, a payment or the end of the address wins at any time. The wait never moves the end of the address.

### The address

`{our page}/r/{token}`. The token is HMAC-SHA256, with a key of its own, over a fixed word and the ID of the session: 43 characters that nobody can guess and that say nothing. The same session always gives the
same address, so a repeat after a crash makes no second one. The database keeps only the SHA-256 of the token. The whole address never stands in a log. When it ends is stored, not written into it.

### What the customer reads

Every opening gives exactly one answer. The words are fixed.

| Answer | Title | Text |
| --- | --- | --- |
| `open` | Complete your payment | We know of no confirmed payment for this order. You can pay here. If money has already left your account, please ask the shop before you pay again. |
| `already_paid` | This order is paid | There is nothing more to pay. |
| `being_confirmed` | Your payment is being confirmed | A payment for this order is still being confirmed. Please do not pay again. |
| `wait` | Please wait before you pay again | We are still checking an earlier payment attempt for this order. Please do not pay again yet. |
| `cannot_check` | We cannot check this order right now | To be safe, no payment is possible at the moment. Please try again in a few minutes. |
| `closed` | This page is closed | You can no longer pay here. Please contact the shop if you have a question. |
| `expired` | This page has expired | You can no longer pay here. Please contact the shop if you still want to pay. |
| `not_found` | Page not found | Please check the address. |

- Beside the words: name of the shop, the shop's own number of the purchase, amount, currency, and the mark "Test Mode". Never our name alone, a contact, or an ID of ours or Razorpay's. If the shop used an ID of Razorpay as its number, no number is shown.
- `open` is the only answer with the data that Razorpay Checkout needs in the browser: the public Test Mode key and the order. They are not shown as text.
- `not_found` is the same for every unknown address and shows nothing about any order.
- **Entry for the page:** `POST /pay-addresses/open` with `{"token": "…"}`, and `POST /pay-addresses/report` with `token`, `razorpay_payment_id` and `razorpay_signature`. Both give one answer of this table. The token stands in the body, so it is in no access log, and reading the page alone opens nothing. A signature that is not Razorpay's gives 400 and changes nothing. With the switch off both give 503.
- A page that was closed says "paid" if it is paid. Every other reason stays with us.
- No answer says that the customer has not paid. We know only what Razorpay told us.
- **One more sentence, only with `open`** (T-159, off by default): the field `hint`. Without one the field is missing, and the answer is the one from before. `other_method`: "You can also pay in another way." `correct_details`: "Please check the details you enter." No other words, and never a reason of the bank. Rule: `app/domain/recovery/hints.py`. It needs a fresh diagnosis with exactly one documented cause **and** the same step in Razorpay's advice for that reason; after a risk check there is none. The hint is stored with the address. An opening shows it only while the same diagnosis is still the newest about the facts of now. It stands in no message to the shop and changes no order, amount, end, approval or permission. An error while it is worked out means "no hint".
- **After another failure** (AR-02, AR-03; off by default, `NEWEST_HINT_ENABLED`): without this switch the sentence only disappears. With it, each opening that is answered with `open` gives the sentence of the **newest** failure, or none. Code: `app/services/page_sentences.py`. The opening first stores the diagnosis itself, by the written rules, if the worker has not done it yet: no model and no question to Razorpay. This happens after the opening is stored, in transactions of its own and within 2 seconds, so an error or a slow database costs the sentence and nothing else. What was given stands in `resume_session_hints`, one row for each diagnosis, and in the history of the case as `action.pay_address.sentence_given`; that is what was chosen for the page; whether the customer saw it is not known. A payment, a stop, a dispute or a new order since the opening takes it away. The address, its first hint and the waiting time never change: after an unclear failure the answer stays `wait`, without a sentence. Unless events of Razorpay show that every other try failed earlier, there is no sentence, because the rules explain the try that was made last.

### How an opening is decided

1. What is stored and certain comes first: paid, reported, closed, over.
2. One address asks Razorpay at most 30 times and not twice within 3 seconds (both are settings). Beyond that the answer is `cannot_check`.
3. Razorpay is asked for the order and every payment on every known order of the purchase, without holding a lock. Checkout needs: the order unpaid, with the same amount, and **every** payment on it failed and known to us.
4. Under lock everything stored is read again and compared with that answer, which may be 10 seconds old at most. Then all rules of recovery run again. Four are left out because they are about making or announcing a way to pay, and that is done: number of tries, number of messages, pause between messages, and the amount above which a person must agree first. An unclear failure that nobody decided about closes the address and brings a person in, also after its 24 hours (section 21).

| Found | Answer |
| --- | --- |
| a captured or authorised payment that we do not know yet | `being_confirmed`; the orders are checked soon |
| a failed payment that we do not know yet, or a wait after an uncertain failure (**the 24 hours stay**), or evidence that disagrees | `wait` |
| no answer, an incomplete one, a stop by an operator, an outage | `cannot_check` |
| a lasting reason | the address closes: `closed`, or `already_paid` |

### When an address ends

One function gives the reason, and the opening, every try to send and the regular look use it: paid without this address, the customer's stop, a dispute, a newer order of the shop, joined purchase, a person has the case, recovery is over. The unsent message is taken back.
After the end the case gets its next step: four hours after the last contact, or its end when the customer said stop or the limits of 3 tries or 2 messages are reached. A dispute goes to a person. A payment that the browser reported, or that was only authorised, and that Razorpay does not confirm within 60 minutes (a start value) goes to a person.
The regular look also runs with the switch off, so an address made before still ends.

### Fifteen minutes for the customer (`DEC-279`)

Whoever gets a letter needs time to read it and to pay. When a customer is written to, at least `MINIMUM_MINUTES_LEFT` of the address must be left. Exactly 15:00 is enough, 14:59 is not. The address still lasts 60 minutes.

| When it is too late | What happens |
| --- | --- |
| before the first try to reach the shop | nothing is sent, the message is taken back, the address closes (`too_little_time`), no contact is counted, and the rules judge the case again. A new address is one more of the 3 tries |
| after a try without an answer | no more repeats, and a person sees the message. The customer may have the letter, so the address works until its own end, and no second one is made before that |

### Which payments count as ours

| The payment on the original order | Credit |
| --- | --- |
| began after the opening, and the browser reported it with a valid signature | `reported_by_address` |
| began after the opening and before the end, without that report | `paid_while_address_open`, shown beside "recovered" and never inside it |
| began in an earlier second than the opening, or after the end without a report | none. It is the customer's own payment |

Razorpay gives times in whole seconds. A payment that began in the second of the opening counts as after it (T-55): just before it, Razorpay listed no payment that had not failed. One begun in another window in that same second counts too, as `paid_while_address_open`.
Razorpay's event is often faster than the browser. When the report comes later, the credit goes from the second kind to the first, never back. The receipt has its own kind for the second one, `paid_while_address_open`, and names the basis of both. "Recovered" is written into the Outcome Ledger once for each credit; a refund takes it back there.

### Messages to the shop

ReclaimRail sends two messages as `POST` to the one configured address of the shop. No redirect is followed.

**`recovery.intent`:** the customer may complete the payment; the shop tells its customer.
**`purchase.result`:** how it ended. It is written when the case is over or with a person, its receipt is up to date, and it says something new. A later change, such as a late confirmation or a second payment, leads to a new message with a higher `sequence`. Before every try the message is compared with what is true now; one that is no longer true is taken back and the new one follows.

**Before `recovery.intent` leaves**, everything of an opening is checked again, and also: the customer's yes, a "stop" of the same person on any other purchase, and contact hours. From the first try on, it counts as one contact with the customer.
**Repeats:** each try is counted before it leaves. Pauses after a try without confirmation: 1, 3, 5, 10, 15 minutes for the intent; 1, 5, 15, 60, 240, 720 minutes for the result. Then a person takes over. Start values, not measured; both rows are settings.

| Field | In | Meaning |
| --- | --- | --- |
| `type`, `version`, `test_mode` | both | kind; form, now 1; always `true` |
| `event_id` | both | the same for every repeat |
| `sequence` | both | grows with each message about one purchase. An older one that arrives late is confirmed and left out |
| `created_at` | both | when it was written |
| `purchase_number`, `order_id` | both | as the shop reported them |
| `amount_minor`, `currency` | both | amount of the purchase, in the smallest unit |
| `pay_url`, `pay_until` | intent | the address and its end |
| `result` | result | `recovered`, `stopped` or `needs_attention` |
| `credit` | recovered only | `reported_by_address`, `paid_on_link` (the separate link), or `paid_while_address_open`. The last is not "recovered through ReclaimRail" (`DEC-203`). None is extra money |
| `payment_id` | recovered only | the captured payment |
| `reason` | the other two | `stopped`: `paid_without_us`, `customer_stopped`, `no_confirmed_payment`, `ended_by_person`, `purchase_ended` (the shop itself said so). `needs_attention`: `possible_double_payment`, `payment_returned` (the payment that counted was refunded in full), `conflicting_evidence`, `dispute`, `purchase_ended` and `amount_changed` (the shop ended or changed the purchase and money came all the same: do not deliver by yourself), `other` |
| `receipt_sha256` | result | hash of the receipt (section 33). The shop keeps it outside our database |

There is no field for a name, phone number, e-mail address or an ID of ours, and unknown fields are refused.

| Header | Value |
| --- | --- |
| `X-ReclaimRail-Account` | the shop's Razorpay account |
| `X-ReclaimRail-Event` | `event_id` |
| `X-ReclaimRail-Timestamp` | seconds since 1970, new for each try |
| `X-ReclaimRail-Signature` | HMAC-SHA256 in hex, with the secret the shop already has (section 28), over `reclaimrail-to-shop.v1.` + account + `.` + event + `.` + time + `.` + exact body |

The first word is the direction. A shop signs without it, so our message cannot be sent back to us as the shop's, nor the other way round.

**What the shop does**

1. Check the signature over the exact bytes, and that the time is at most 5 minutes old. Otherwise do nothing.
2. Do each `event_id` once, and leave out a `sequence` that is not newer than the last one of this purchase.
3. Fulfil **once per purchase**, and only on `recovered`. `stopped` never means "paid", also not with `paid_without_us`: then Razorpay's own event tells the shop.
4. Ask for the permission before a letter, and report what became of it. Both are described below.
5. Answer with status 200 and `{"event_id": "…"}`. Only this confirms the message. Anything else, also another 2xx or a redirect, leads to a repeat (M3-10).

### May the letter leave now? (`DEC-280`)

`recovery.intent` says what was true when it was signed. The shop asks once more, as the last step before its letter: after its own checks and its question to Razorpay. `POST /merchant/delivery-permission`, signed as every request of a shop (section 28).

```json
{"event_id":"11111111-2222-4333-8444-555555555555","question_id":"a new UUID for each question"}
```

| Field of the answer | Meaning |
| --- | --- |
| `event_id`, `question_id` | the same as in the question |
| `answer` | `write`, `do_not_write` (final for this letter) or `ask_again` (it may pass while the shop still waits) |
| `reason` | only without `write`, see below |
| `answered_at`, `valid_until` | our time, and the last moment at which the letter may leave. `valid_until` only with `write` |

- **The end is the earliest of three:** 60 seconds after the answer, 15 minutes before the end of the address, and the last second of the contact hours. So a permission can be shorter than a minute.
- **The answer is signed:** headers `X-ReclaimRail-Timestamp` and `X-ReclaimRail-Signature`, HMAC-SHA256 with the shop's secret over `reclaimrail-letter-permission.v1.` + account + `.` + question + `.` + time + `.` + exact body.
- **One permission, one letter, one try.** The shop stores no permission. It looks at the end again directly before the letter leaves, and counts at most a minute from its own question, also with a clock that nobody can set, so a wrong clock makes nothing longer. If the time is over, nothing leaves and the shop has to ask again.
- **No answer is no permission:** silence, an error, a wrong signature, an answer to another question. The shop waits within the five minutes of our message and then does not write.
- **Asking changes nothing.** The rules are those of the first word to the shop, asked again under the same locks. Only numbers and pauses are left out, because the contact for this very message is counted already. We do not ask Razorpay again: the shop has just done so.
- An unknown event, one of another shop and one that never left give the same 404. With the switch off the answer is 503, so nobody is written to.

| `do_not_write` because | `ask_again` because |
| --- | --- |
| `paid`, `payment_on_its_way`, `address_over`, `too_little_time`, `replaced` (something newer took its place), `already_told` (the outcome is known), `customer_stopped`, `no_permission`, `outside_contact_hours`, `needs_person` (a person has the case, a needed yes is gone, or the customer cannot be recognised), `recovery_over`, `not_allowed` (another lasting rule) | `message_unread` (nobody has read a message that may be a stop), `on_hold` (a hold that can end: an emergency stop, an outage, an open message about money) |

**A limit that stays:** a "stop" that reaches us after `write` can be missed for as long as that permission lasts, at most 60 seconds. So can a payment that began after the shop had asked Razorpay. What the shop itself hears of always counts, and the letter asks whoever has paid not to pay again.

### What became of the letter? (`DEC-281`)

`POST /merchant/delivery-outcome`, signed in the same way, repeated by the shop until it is confirmed.

```json
{"event_id":"11111111-2222-4333-8444-555555555555","outcome":"written","reason":null}
```

| `outcome` | Means | Contact |
| --- | --- | --- |
| `written` | handed over completely, here to the test inbox. **It does not say that it arrived or that somebody read it** | counts |
| `unclear` | it began to leave, and nobody knows the end. The shop never tries it again | counts |
| no report | nobody knows | counts |
| `not_written`, with a `reason` | nothing left, and nothing ever will for this event | given back, if nobody used the address: nobody pressed its button, also not while Razorpay could not answer, and no payment was reported |

Reasons: `paid`, `order_over`, `payment_unclear`, `new_try`, `customer_stopped`, `customer_wrote`, `no_permission`, `replaced`, `address_ended`, `too_old`, `wrong_address`, `not_allowed`.

- **The first word stays.** The same report again gives 200 and changes nothing. Any other one gives 409, is noted once as a contradiction, and changes no outcome. If a contact had been given back, it counts again, a word that is waiting is taken back, and a person gets the case: a second letter never comes from two reports that disagree.
- **A contact given back** leaves the numbers and pauses, and the address closes (`not_written`). The rules look at the case again after 15 minutes (a start value), so that a payment or a stop that kept the shop from writing can reach us first. The try stays counted, so the limit of 3 still ends it. The fingerprints of the customer stay, so a stop still finds them.
- If somebody used the address, it stays as it is until its normal end, and the contact counts.
- A report also proves that the shop has our message. It is not repeated any more.
- Reports are taken with the switch off, too. The case history shows them: `action.pay_address.letter_written`, `…letter_not_written`, `…letter_unclear` and `…letter_reports_disagree`.

**Example to test against.** Secret: 32 times `k`. Account `acc_shop`, event `11111111-2222-4333-8444-555555555555`, time `1798452000`. Body:

```json
{"amount_minor":349900,"created_at":"2026-12-28T10:00:00Z","currency":"INR","event_id":"11111111-2222-4333-8444-555555555555","order_id":"order_Abc123","pay_until":"2026-12-28T11:00:00Z","pay_url":"https://pay.example/r/7VKeRjq4tZoEic2WN_1-t6OMpX6tfXWL7YgppxJ6-M0","purchase_number":"A-1042","sequence":1,"test_mode":true,"type":"recovery.intent","version":1}
```

Signature: `50c66dfba7f88e830420b17536211a6c384f233a2cc1fbf9d3df70f2a51c2305`

**Not in version 1:** money returned after `recovered`, a cancellation by the shop (M10), and what is said in production.

### The page of the customer

`/r/{token}` in the web app (`apps/web/src/components/pay-page.tsx`). Working, not designed; the design is Stage 4.

- **The secret leaves the page before Razorpay's script is loaded** (`DEC-229`). The first request answers 303 to `/r/p-…`, a name made from the token with SHA-256, and puts the token into a cookie: HttpOnly, SameSite strict, one day, only for `/api/pay-addresses`, and Secure outside
  development. The name opens nothing without the cookie. A damaged address, for example with a full stop behind it, gets a plain 404 and is not carried into the address of another page. A browser without cookies reads "Please open the link again". A browser test looks at everything a script can see (address, cookies, referrer, HTML, storage, history, list of requests) and does not find the token.
- **Limit:** Razorpay's script still runs with the rights of this page. It could ask our two entries for this one purchase, as the customer can. It cannot take the address away and use it elsewhere.

- Loading the page asks nothing. A robot that previews the address opens nothing; only a press on "Continue" does.
- Checkout opens with an answer of at most 20 seconds of age, and each answer is good for one Checkout. Trying again **inside** Checkout is switched off, so every try is preceded by our look at Razorpay.
- After a payment the page says "being confirmed" and never "paid" by itself. If the report is lost, it stays with that; it never offers to pay again.
- The page sends only its name; the web app adds the token from the cookie and gives it to our server in the body of a `POST`. The page is sent with `Referrer-Policy: strict-origin`, `Cache-Control: no-store`, no index, and may not be shown inside another page.
- Without a sign-in only this page, `/api/pay-addresses/open` and `/api/pay-addresses/report` can be reached. They pass on the known fields and nothing else, and refuse a request from another site.

### The sample shop

`apps/sample-shop/shop.py`: one file, nothing beside Python, its own storage. It shares no code and no table with ReclaimRail and does what the list above asks. It starts only with a Test Mode key.
It also checks a payment in its own Checkout: the signature, and then Razorpay's word. Until that word comes, and after `needs_attention` or `paid_without_us`, its page offers no payment.
**A closed browser** (T-64): the shop has an entry of its own for Razorpay's events, `POST /razorpay/events`, with its own webhook secret. After the signature it sets the order to "being confirmed", then asks Razorpay itself; only that answer delivers. An event of another account, about another order or about a returned
payment delivers nothing. While Razorpay's list does not show the payment, the shop answers 503, so the event comes again; for a returned payment it asks for a person. Without the secret the entry is closed, and then a closed browser is found only when the customer comes back. **It is an example:** a real shop needs the same.

### What is stored

Three tables. The rules below are kept by PostgreSQL itself, so a mistake in the code above them is refused.

| Table | One row is | The database refuses |
| --- | --- | --- |
| `resume_sessions` | one address, with the SHA-256 of its token | a second address for the same action; a second live address for the same purchase or order; an order that the shop did not report, that is not confirmed and checked, or that has another amount; a purchase that is already paid; every change of state that is not in the table above; a later change of purchase, order, amount, end or hint; a hint without a known cause of the same purchase. `hint` and `hint_diagnosis_id` since migration `e4a91c7d52b8`; going back is refused while one is stored |
| `resume_session_hints` | one sentence that an open page gave, with its diagnosis and time. Since migration `a7d3e95b14c6` | a second row for the same address and diagnosis; a page that is not open; a diagnosis of another purchase or without a known cause; every later change. Going back is refused while one is stored |
| `recovery_credits` | one payment that came back by one of our routes | a second credit for the same purchase, payment or action; a payment that Razorpay has not captured, or with another amount; an address that was never opened; `reported_by_address` for a payment the browser did not report; any later change. Only two things may change: the purchase, when two are joined, and `paid_while_address_open` to `reported_by_address`, when the browser reported this payment |
| `merchant_deliveries` | one message to the shop, with its tries | the same message twice, a second intent for an address, a used `sequence`; a stored address; a changed message; a try that is not counted; "confirmed" without a try; another outcome after the first one; a contact given back without `not_written`, later than that word, or beside a contradiction |

**Three times that never decide for each other**

| Time | Where | When it is over |
| --- | --- | --- |
| End of an address (60 minutes, a first value for Test Mode) | `resume_sessions.expires_at` | this address offers no Checkout. **Nothing else:** the purchase stays unpaid and open, the order stays as it is at Razorpay, and a new address may be made |
| Wait after a failed payment (24 hours) | case and policy, as before | recovery may take its next step, if every other rule allows it |
| Validity of the order | only Razorpay knows it, and it is read fresh at each opening | Razorpay takes no payment on it. We store no guess about it |

**Credit is not extra money.** A credit says how the customer paid. Whether they would have paid without us is estimated only with a control group (`DEC-203`), and the table has no field for it. Refunds stay in the ledger.

**The message without its secret.** `pay_url` holds the token, so it is not stored. The other fields are, with the SHA-256 of the exact bytes. Before each try the address is made again from the session, and the bytes are sent
only if they give the same hash. A changed key or page address therefore stops a repeat instead of sending something else under the same `event_id`.

| State of a message | Means | Next |
| --- | --- | --- |
| `waiting` | due at `next_attempt_at` | `sending`, `needs_person`, `cancelled`; `confirmed` only through a report about its letter |
| `sending` | one worker holds it for a limited time. The shop may have it already | `confirmed`, `waiting`, `needs_person`, `cancelled` |
| `confirmed` | the shop answered as described above, or reported what became of its letter. Final | - |
| `needs_person` | no confirmation after the last try, or too little time for another one | `waiting`, `cancelled`; `confirmed` only through a report about its letter |
| `cancelled` | no longer true, for example its address was closed. Final | - |

If a worker dies, its time runs out and another one takes the message; the late answer of the first changes nothing.

**The action `resume_original_order`** has every rule of a payment link and every rule of a message, because the shop writes to the customer. It needs the same approval as a link (T-41, `DEC-218`). Only the fixed rules can choose it; an answer of a model that names it is refused.
**Going back** to the older version is refused while one of the new tables or values holds a row, or while such an action was allowed.

### Settings

All off or empty by default. With the switch on, one wrong or missing line stops the start and is named, without its value.

| Setting (`RECLAIMRAIL_ORIGINAL_ORDER_…`) | Default | Rule |
| --- | --- | --- |
| `RECOVERY_ENABLED` | `false` | on needs all lines below, a Test Mode key with its secret, the key for "stop" (`CONTACT_FINGERPRINT_KEY`), and no production |
| `EARLY_OPENING_ENABLED` | `false` | **cannot be switched on.** It waits for the owner (`DEC-200`, rule 1) |
| `FEWER_APPROVALS_ENABLED` | `false` | **cannot be switched on.** It waits for the owner (`DEC-200`, rule 2) |
| `LINK_FALLBACK_ENABLED` | `true` | where the original order cannot be used: `true` makes a separate link as before, `false` gives the case to a person |
| `HINTS_ENABLED` | `false` | one more sentence on the page (above). Needs `RECOVERY_ENABLED` and `RECLAIMRAIL_SHADOW_DIAGNOSIS_ENABLED`. Its effect was never measured |
| `NEWEST_HINT_ENABLED` | `false` | after another failure the sentence follows the newest one (above). Needs `HINTS_ENABLED`. Its effect was never measured |
| `ADDRESS_MINUTES` | `60` | 5 minutes to one day. Approved as first value for Test Mode, not as the best one (`DEC-215`) |
| `MINIMUM_MINUTES_LEFT` | `15` | 15 minutes to 12 hours, and shorter than `ADDRESS_MINUTES`. So much must be left when a customer is written to (`DEC-279`) |
| `READS_PER_ADDRESS` | `30` | 1 to 100. How often one address may ask Razorpay |
| `READ_PAUSE_SECONDS` | `3` | 1 to 300. Between two of these reads |
| `CONFIRMATION_WAIT_MINUTES` | `60` | 15 minutes to one day. After that a person looks at a payment that Razorpay does not confirm. It settles nothing and is not the wait after a failed payment |
| `INTENT_PAUSES_MINUTES` | `[1,3,5,10,15]` | pauses between repeats of `recovery.intent`: 1 to 10 numbers, each 1 minute to one day, never getting shorter |
| `RESULT_PAUSES_MINUTES` | `[1,5,15,60,240,720]` | the same for `purchase.result` |
| `ADDRESS_KEY` | empty | at least 32 characters |
| `PAGE_URL` | empty | HTTPS without a path; HTTP only on the same computer |
| `SHOP_ACCOUNT_ID` | empty | the account of our own key, and a shop with a secret in `MERCHANT_MESSAGE_KEYS` |
| `SHOP_NAME` | empty | what customers read |
| `SHOP_URL` | empty | HTTPS; HTTP only on the same computer. No sign-in data, question mark or fragment |

The switch for all shops (`RECOVERY_GENERAL_INTAKE_ENABLED`) must stay off beside it. It asks for evidence that M1 did not give (T-40), and this setup is no way around it. The switch here opens cases
only for failed payments on orders that this one shop reported and Razorpay confirmed (M3-14).

The five values between `ADDRESS_MINUTES` and `ADDRESS_KEY` are start values of ours for Test Mode (`DEC-218`). Nothing measured them. Changing them allows no opening before the 24 hours and no step without its approval.


## 37. Diagnosis, downtimes, control group and learning: tables and places

Since 27 December 2026 (`DEC-222`); filled by B2 and C2, joined with the plan by A3 (`DEC-232`). **All of it runs in the shadow: stored, and it decides nothing.** One thing has a switch of its own to do more: a notice of an outage may pause a recovery, see "An outage that Razorpay announces".
Models: `app/db/models/intelligence.py`, migrations `3d5a9e71c84b`, `9c4e17d2b6a0` and `b7d20c5e9a31`. Places: `app/services/shadow_parts.py`. The columns follow the types that B1 and C1 built (pull requests 36 and 35). `tests/test_joined_parts_integration.py` stores the results of the real rules
and builds them again from the rows; it also shows the smallest correct way from each type to its row.

### Tables

| Table | One row is | The database refuses |
| --- | --- | --- |
| `failure_diagnoses` | the answer of the rules for one purchase, for each change of the facts, numbered 1, 2, 3 | a known cause that is not exactly one; a named cause without a fact behind it; a row that repeats the newest; a number that is left out. Facts may return to what they were |
| `failure_hypotheses` | what a model answered to one diagnosis, apart from the facts | a cause that the rules did not leave open; a cause without a citation; words of an answer that was thrown away. A question that was not needed or not sent has no row |
| `provider_downtimes` | the current record of a downtime, for each shop and origin (live, Test Mode, replay) | a change of shop, origin or ID; an older word; an ended one that begins again |
| `provider_downtime_notices` | one signed event about a downtime and its effect | the same event twice |
| `downtime_read_states` | pace and health of the reads of one shop | counts below zero |
| `learning_settings` | one version of a shop's settings. Defaults: nobody left alone, fixed rule | a share above one half; a new share without a new `generation`, also as first row (a shop without a row is generation 1, share 0); a version that is left out; half a permission |
| `experiment_assignments` | the group of a purchase, drawn once, with share and draw | a second draw; a group that does not follow from the draw; **`in_force` = true** |
| `purchase_outcomes` | what became of an assigned purchase. A later return is a new version | a purchase that was not assigned; a reading before the end of the wait; amounts that contradict the result; another price or currency than at the assignment, so `PurchaseMoney` is built with the price of the assignment; a version that is left out or read earlier than the one before |
| `strategy_choices` | the allowed options with their probabilities in a million **as a list in the order of the draw**, what was drawn, and the settings needed to work it out again (`settings_used`) | a group that was not drawn like this; an option that does not follow from the draw; more than four options; probabilities that do not add up exactly; an option that was not on the list; "fixed" with another option; a choice in the control group; **`in_force` = true** |
| `option_beliefs` | the newest table of beliefs, only for a page | - |
| `shadow_jobs` | something a part should look at | the same thing at the same time twice for one part |
| `decision_looks` | what was known right before one plan: diagnosis, outages, options, draw, faults and time. Its ID is the ID of the plan | any change; another word than `fixed_rule` for who decided |

- `failure_diagnoses`, `failure_hypotheses`, `provider_downtime_notices`, `learning_settings`, `experiment_assignments` and `purchase_outcomes` are never changed after they are written. In `strategy_choices` only the answer of the second policy check is added, once.
- **No foreign key to a table of the product.** Such a key holds the row of the purchase while a part works, and a payment for it waited up to 5 seconds (T-65). So a deleted purchase leaves its rows here behind; `purchase_id` may then name nothing.
- **A shop is needed.** An event or a purchase without an account cannot be stored. The part skips it; it must not raise.
- Rows can still be deleted by hand. No code of the product does it, and it would allow a second draw.
- `in_force` says that a group or a choice had an effect. It becomes possible only with a new migration and the owner's yes. **Rows that are not in force never enter an estimate and teach nothing**, because the customer was treated as today.
- Going back to the older version is refused while one of the tables with records holds a row.
- **Open, for the owner:** which draw counts when two purchases with different draws turn out to be one. C1 proposes the older one.

### Places where a part is joined

A part is one function with a fixed name in a file with a fixed name. **`shadow_parts.py` need not be changed for it.** While the switch is off, or the file is missing or cannot be loaded, nothing is noted and nothing of it runs.

| File, switch | Name | For each | ID it gets |
| --- | --- | --- | --- |
| `app/services/shadow_diagnosis.py` (B2), `RECLAIMRAIL_SHADOW_DIAGNOSIS_ENABLED` | `after_failed_payment` | report about a failed attempt that was stored. A second report about the same attempt comes again | the attempt |
| | `after_downtime_event` | signed event `payment.downtime.*` | the event in `webhook_events` |
| | `diagnosis_every_hour` | hour, for facts that no failure brings: an answer of Razorpay, a new order, a changed downtime | the hour, no row |
| `app/services/shadow_learning.py` (C2), `RECLAIMRAIL_SHADOW_LEARNING_ENABLED` | `after_decision` | new recovery decision | the decision |
| | `learning_every_hour` | hour, for outcomes that are due and purchases that were missed | the hour, no row |

Each is `async def name(session: AsyncSession, subject_id: UUID, happened_at: datetime) -> None`.

- **The part never runs inside a payment or a decision.** Their transaction only adds a row to `shadow_jobs`, inside a savepoint and with at most half a second of waiting. If that fails, the note is lost and logged, and the payment is stored all the same. The hourly function finds what was missed. The worker `recovery-outcome` gives the note to the part within about 10 seconds.
- The part gets a session and a transaction of its own and 5 seconds. Its rows and the note "done" are stored together. A failure takes only its own rows away. After 10 seconds no further job begins in the same round, so the ledger and the check of links are never kept waiting for long; the rest comes in the next round.
- **The 5 seconds cannot stop a calculation that never waits.** Work of more than about a tenth of a second goes into `asyncio.to_thread`.
- After a failure it is tried again after 1, 4, 16 and 64 minutes. After five tries the row stays with the name of the error.
- It may write to and lock rows of the tables above and nothing else. SQL as text, also inside a query, a commit, a lock by `pg_advisory…` and `set_config` are refused too, and a refusal counts as a failure also when the part catches it. **This protects against mistakes, not against intent:** a part that opens a connection of its own is not stopped. Only a database role of its own would do that. It calls no provider and no model.
- Since A3 the look before the plan makes the draw. `after_decision` stays for the decisions that had no look, for example after a fault. Whoever comes second finds the draw and changes nothing.
- `incident-detection` also runs the frequent second look at diagnoses, the reads of downtimes (off) and the comparison with our own detector, behind the switch for the diagnosis.

### The look before a plan

Since A3 (`DEC-232`), `app/services/decision_intelligence.py`. The worker `payment-lab-recovery` asks for it right before it plans a case, when one of the two switches is on. The controlled batch of the Payment Lab has none.

1. **Diagnosis** of the facts of this moment, stored and read back in one transaction. An older one is never taken in its place.
2. **Outages** at the time that the plan is made for: our own detector and Razorpay's notices. So the look and the plan always give the same answer.
3. **Allowed steps** (`options_of_case`), then **draw and choice**, stored before the plan exists.
4. **The plan of the fixed rule.** It gets the ID of the look and nothing else from it.

- Each part has its own transaction and holds no row of a payment, purchase or case. A look has 3 seconds, all looks of a round have 10. A part that is late or fails is stored as `late` or `failed`; the cause is then `unclear`, and the plan goes on.
- The draw asks only what was known at that moment. A purchase that nobody may be contacted for is not drawn.
- A decision without a look uses a stored diagnosis only if it is from before the decision and about the very facts of that moment. A payment, a joined order, an answer or a notice since then makes the cause `unclear`.
- `GET /recovery/dashboard/cases/{id}/looks` shows the looks of a case. `GET /recovery/dashboard/commercial-measurement` shows the counts of the shop **and every reason why no choice may decide yet** (`app/services/learning_activation.py`). Both are for people with the reviewer's token and only read.

**The moment of a plan** is the beginning of the round, or the time at which the newest payment fact of the purchase was stored, if that is later (`failed_payment_recovery_batch.py`, T-80). Orders whose join is on its way count too. A payment stored after this moment was taken is still seen by the plan, which reads the purchase under its lock; then the date of the plan is a little earlier than this payment. A round never replaces a decision that was confirmed after the round began (T-82). Look, plan and decision use the same moment.

### An outage that Razorpay announces

`RECLAIMRAIL_PROVIDER_OUTAGE_PAUSE_ENABLED`, off. It needs a key that begins with `rzp_test_`, no production, and the diagnosis switched on. Off: a notice is stored and shown, and the plan is the same as without it.

- **On, a notice can only pause.** It counts exactly where our own detector counts: plan, policy, approval, and once more right before a link or an address is made. It never starts a step and lifts no other reason to wait.
- It counts only if it is active, as serious as an incident of our own must be (`high`), from the same shop and the same kind of evidence, not invented for a real payment, and **surely** about this way to pay. If Razorpay names a bank and we do not know the bank of the payment, nothing is paused.
- **Silence is no outage, and it ends a pause:** a notice that Razorpay did not repeat for 15 minutes stops counting (`domain/incidents/downtime.py`). So a long outage pauses only while updates come. Regular reads would close this, and they are not allowed (`DEC-225`).
- **Within 60 seconds:** each round of the worker looks for open cases whose shop and method had a notice that changed since the last decision. Only a changed state or severity counts, not a repeated notice.
- Our own detector stays the second source. A case that a notice paused has no incident of ours as its origin.

The way to pay comes from the event of the payment or from Razorpay's API, whichever is stored first (T-83). Of the API's answer we keep the bank and the part of a UPI ID behind the "@"; it names no card network or issuer, so an outage of these is "not sure" until the event comes.

### A payment that only a link names

`app/services/missing_payment_service.py`, table `missing_payment_checks`. **`RECLAIMRAIL_MISSING_PAYMENT_LOOKUP_ENABLED`, off** (`DEC-236`). Off: the gap is noted, counted in the health of the worker and closed if the event comes after all; Razorpay is not asked and no try is used up. On: as follows. If the event of a payment on our link is lost, the link is `paid` and names a payment that we never stored. The worker waits 2 minutes for the event, then reads the orders of the purchase at Razorpay and stores what it finds through the same code as every payment.
At most 9 tries in about 4 days, 5 rows a round, 5 orders a try (the next try takes the next ones), never for an invented purchase. After "too many requests" every question rests for a minute. A fault in one row ends only its own question, and a fault in the whole look never stops the recovery after it. After that the row says why it was given up, and the health of the worker counts it. **A link that names no payment stays unknown.**

An order that Razorpay refuses or answers wrongly does not end a question; the next order is asked. An answer about our key (401, 403, 429), a timeout or a server error ends it. A purchase that names another shop than `RECLAIMRAIL_RAZORPAY_ACCOUNT_ID` is given up as `another_account` without a question. If the event of the payment comes during a question, the row is closed as found.

### The list of allowed options

`permitted_options` in `app/services/recovery_options.py` is the only source of `allowed`, `fixed`, amount and shop for `decide_strategy`. It asks the policy now, and the decision of the product, which knows more reasons to hold back, for example a missing permission to contact. The list is empty when either refuses today's step; then nothing is chosen.
In the shadow the product can be faster than the part: with `duplicate_payment_link` or `pay_address_live` in `guardrails` its step is done already. Then store no choice, because a purchase has only one.
Today it holds two options at most: **today's step** (the original order where it can be used, else the link, never both) **and no contact.** **With `ORIGINAL_ORDER_HINTS_ENABLED`** (section 36) today's step on the original order carries its hint, if there is one, and the same step without it is the third option, so that the two can be compared. A later time and the other route follow when the product can carry them out. `policy_still_allows` asks again after the choice; the answer goes into `policy_answer` as `allow` or `refused`.

### Settings

All off. The switches are above. The origin of a downtime comes from our own key, never from the event: `rzp_test_` is `provider_test_mode`. `RECLAIMRAIL_DOWNTIME_READS_ENABLED` cannot be switched on before the owner allows these reads at Razorpay; signed events need none. `RECLAIMRAIL_PAYMENT_DIAGNOSIS_MODEL` is `off`, `recorded` or `shadow`. `RECLAIMRAIL_RECOVERY_STRATEGIST_MODE` is `off` or `shadow`. Shadow needs a Test Mode key, `RECLAIMRAIL_PAYMENT_AI_PROVIDER`, `RECLAIMRAIL_PAYMENT_AI_MODEL`, the key of the provider and the switch of the diagnosis or the learning; it is refused in production, and **no request leaves without a gate**. `settings_used` of a choice names the strategist when its answer was looked at. `problems` of a look may hold `strategist: …`. **What the customer named** reaches the strategist as two kinds of evidence with closed words only: `named_method` (`upi`, `card`, `netbanking`, `wallet`) and `named_time` (`today`, `evening`, `later_day`), found by `app/domain/customer_messages/named_words.py` in messages since the newest try. It is read only when a strategist is asked. An answer with the reason `customer_named_method` or `customer_named_time` that cites no such evidence gets `reason_without_its_evidence`.
`RECLAIMRAIL_LEARNING_DRAW_KEY` makes the draws. If the reads are allowed one day, the worker `incident-detection` does them; no new process is needed.

## 38. A purchase that ended or costs something else

Since 28 December 2026 (C3 `DEC-237`, A4). Rules: `app/domain/purchase_endings/`. Table `purchase_status_reports`, migration `c3f81a6d2e47`. No switch: only a shop with a key in `RECLAIMRAIL_MERCHANT_MESSAGE_KEYS` can report.

`POST /merchant/purchase-status` on the webhook process, signed as in section 28. No other field is accepted, and an error never repeats what was sent.

| Field | Meaning |
| --- | --- |
| `version` | 1 |
| `event_id` | UUID of this report, the same for each repeat |
| `purchase_number` | the shop's own number. It stands in the body, because the signature does not cover the address |
| `sequence` | the shop counts its reports about one purchase upwards. Gaps are allowed |
| `status` | `cancelled`, `expired` or `amount_changed` |
| `occurred_at` | shown to a person. No rule uses it |
| `amount_minor`, `currency` | exactly for `amount_changed` |

| Answer | Means |
| --- | --- |
| 202 `accepted` | stored |
| 200 `already_known` | the same words are stored already |
| 409 `conflict` | an event or a sequence was used for something else. **It is stored and counts** |
| 401, 413, 422, 429 | wrong signature or old time; too large; not a report; more than 50 reports about one purchase (an end is stored even then) |

The body of 200, 202 and 409 is `{"status", "ended", "purchase_known"}`. `purchase_known` false: we have no order with this number yet. The report counts when it comes.

- **An end is final.** No later report takes it back. A replaced purchase is reported as `cancelled`; the new one has its own number.
- For the amount the highest `sequence` counts. Two amounts with one number are "unclear" and stop everything until a newer one.
- A report is never changed or deleted. The database refuses it.

**What it does.** One question, `why_not_to_ask`, is asked in all these places, from the stored reports and in the same transaction:

| Place | After an end | After another amount |
| --- | --- | --- |
| Plan, policy, approval | nothing is planned or approved; the case ends | waits (`purchase_amount_changed`) |
| Right before a link, an address, a message or a reminder | not done | not done |
| Address of the customer | closes with `purchase_ended` | closes with `amount_changed` |
| Open Payment Link | is cancelled at Razorpay by the same service that cancels a link after a payment (`recovery_compensation_service.py`); a payment that arrives first wins | the same |
| Message to the shop | `stopped`, reason `purchase_ended`. If money came all the same: `needs_attention`, whichever came first, never "recovered". A report after our result brings a new message, up to 7 days after the end of the case | `needs_attention`, reason `amount_changed`, if money came for the old amount |
| Guard (section 42), promise (section 43) | `deny`; the promise ends | `wait` |

An order with a new amount is accepted for a purchase only if it has exactly the newest reported amount. If the order was registered first and refused, it is judged once more when the report comes, in the same transaction.
The case about the old amount ends as soon as that order is confirmed, or 3 days after the report. A payment that fails after that about the new amount may open **one more** case, so each new amount of the shop allows one. The first amount again (A, B, A) allows one only if the newest signed report names it, came after the last case was opened and before the payment failed; two reports with one number, an end or more than 50 reports open nothing. Permission, tries and messages count for the whole purchase. Never two at once. A case that ended for any other reason opens none.
**A link that may exist is never left behind.** Whatever ends the case, it stays open for the service that cancels links until Razorpay has confirmed the cancellation. That also holds for a link whose creation got no answer. If the original order was paid meanwhile, the case waits for the first searches only, about 13 minutes.
**One shop only.** A report reaches a purchase only if the account of the report is the account of the purchase. A payment of another account never joins a purchase, also not with one of our IDs in its notes.

**Money that comes anyway is stored as always.** The worker `recovery-outcome` goes through the reports in pages of 500 and writes it to `late_payments` once per payment: `paid_and_cancelled`, `paid_and_expired`, `paid_another_amount` or `paid_while_amount_unclear`.
`GET /recovery/late-payments` lists it (reviewer). `POST /recovery/late-payments/{id}/close` with `operator_id` and `resolution` (operator) notes once what a person did. **Nothing is refunded by us.**

## 39. Exceptions: a second opinion about approvals

Rule `exceptions.v1` in `app/domain/exceptions/rules.py`, `RECLAIMRAIL_EXCEPTION_SHADOW_ENABLED`, off. **It decides nothing.** The rule of today (`build_recovery_approval_requirement`) decides alone (`DEC-201`, EFF-05).

For each step that waits and asks for money it names, in this order: `possible_double_payment`, `conflicting_evidence`, `dispute`, `customer_message_open`, `amount_above_limit`, `evidence_incomplete`. A fact that nobody knows is `evidence_incomplete`, never "all is well".
With today's answer this gives `both_ask`, `only_today`, `only_shadow` or `neither`. Table `exception_shadow_answers`: one row for each step, facts, limit and rule; the same answer again only moves `looked_at`.
`GET /recovery/exceptions` works the queue out at the moment of the request and stores nothing.

## 40. Notices about approvals

`app/services/approval_notice_service.py`, `RECLAIMRAIL_APPROVAL_NOTICES_ENABLED`, off. Table `approval_notices`. `RECLAIMRAIL_APPROVAL_NOTICE_TRANSPORT` is `simulated`: nothing is sent. `email` exists and waits for the owner's choice of a service and a sender; see "The e-mail transport" below.

1. For each waiting approval the worker makes one notice: number of the approval, amount and a link. It says why a person is asked in fixed words of ours. No name, contact, order or ID stands in it.
2. The link is `{page}#{token}`. The token is an HMAC of the notice with its own key; the database keeps only its SHA-256. The page sends it in a body, never in an address.
3. `POST /recovery/approval-notices/open` with `{"token"}` answers `open` with the question, `already_used` or `not_valid`. `…/decide` adds `decision`, `reviewer_id` and `reason`. **Both need the operator's token:** the link shows the question, it is not a login.
4. Deciding goes through the same function as every approval. All facts are read again. If one changed, the link is not valid, the approval becomes invalid as always (409), and the notice ends.

| State | Means |
| --- | --- |
| `waiting`, `sending` | not sent; held by one worker for 2 minutes |
| `sent` | the transport took it |
| `unclear` | it may have arrived. It is never sent a second time |
| `failed` | refused 4 times (pauses 1, 5 and 30 minutes) |
| `used` | decided through this link, once |
| `ended` | the approval was decided elsewhere, ran out, or its facts are other ones now |

A lost or unclear notice loses no approval: the list of approvals stays as it is.

### The e-mail transport

`app/integrations/resend/approval_notices.py`, made only by `notice_transport` in `app/services/shop_side_jobs.py`. **Off.** Tried with a stand-in server only.

| Setting `RECLAIMRAIL_APPROVAL_NOTICE_…` | Rule |
| --- | --- |
| `TRANSPORT` | `simulated` or `email`. `email` is refused in production and without the four below |
| `EMAIL_KEY` | its own secret, never `RESEND_API_KEY` or another one |
| `EMAIL_SERVER` | HTTPS; no default |
| `EMAIL_FROM`, `EMAIL_TO` | one sender, one receiver |

- **The one receiver is the operator of this installation,** who decides for every shop. The mail names no shop. A receiver for each shop does not exist.
- At most two e-mails a round, ten seconds each. A slow server can delay the other jobs of a round by 20 seconds; it stops none.
- A timeout or an unclear answer is `unclear` and never sent again. A notice that the simulated transport "sent" before is not sent by e-mail later.
- How the real service treats a repeated key was not checked at the service itself.

## 41. Checkouts that were left

`app/domain/abandoned/`, `RECLAIMRAIL_ABANDONED_CHECKOUT_ENABLED`, off. An order that the shop registered, that Razorpay answered for as unpaid and without any try after `…_AFTER_MINUTES` (60, not measured), and whose purchase did not end, becomes one row in `abandoned_checkouts`.
Later facts go one way: `tried`, `ended`, `paid`. `GET /recovery/abandoned-checkouts` lists them. **It is a report. Nobody is written to and no case begins.** A quiet Razorpay gives no row.

## 42. The guard: may another agent collect?

`app/domain/guard/verdict.py` (`collect-guard-v2`), `RECLAIMRAIL_COLLECT_GUARD_ENABLED`, off; without it 503. **It reads and never acts.** Its "allow" means: nothing that we know speaks against it for 120 seconds. It authorizes no payment and replaces no check of the agent.

`POST /guard/v1/collect-check` on the webhook process, signed as in section 28: exactly one of `order_id` and `purchase_number`; `intended_action` (`charge`, `send_payment_link`, `send_reminder`); `channel` for the last two; `agent`; optional `question_id`. The same `question_id` gets the same answer; after its end `this_answer_is_over_ask_with_a_new_question_id`. Without one the signature stands for it. The same signed request once more, also from a second worker in the same second, **never brings an "allow"**: it gets today's "wait" or "deny", or `this_answer_is_over_ask_with_a_new_question_id`. It does not count for the day. An agent that asks more than once in a second gives each question an ID.

The answer: `verdict`, `reason`, `details`, `truth_version`, `evidence_digest`, `answered_at`, `valid_until`, `try_again_at`, `safe_route`, `rules_version`, `visibility` (always `known_orders_only`). The first rule that applies answers.

| Verdict | Reasons |
| --- | --- |
| `allow` | `nothing_known_against_it` |
| `deny` | `purchase_already_paid`, `purchase_was_refunded`, `customer_asked_to_stop`, `customer_disputes`, `shop_ended_the_purchase`, `no_permission_to_contact`, `contact_limit_reached`, `charge_limit_reached`, `recovery_has_ended`, `only_the_product_may_collect_here` |
| `wait` | `purchase_not_known`, `payment_truth_unavailable`, `payment_truth_too_old`, `payment_records_disagree`, `payment_in_progress`, `payment_not_decided`, `possible_double_payment`, `orders_of_the_purchase_are_not_clear`, `amount_of_the_purchase_changed`, `customer_message_waits_for_a_person`, `customer_named_a_day`, `recovery_is_already_running`, `customer_was_contacted_recently`, `another_question_was_just_allowed`, `outside_contact_hours`, `recovery_is_stopped_by_an_operator`, `recovery_rules_say_wait`, `this_answer_is_over_ask_with_a_new_question_id`, `question_could_not_be_recorded` |

- Each answer is stored in `guard_queries` before it is given. Two questions at once: the database numbers each allow of a purchase, so only one can have the next number. If it cannot be stored, the answer is `wait`. An "allow" is stored only if no step of ours began or ended since the facts were read; else it is judged again.
- **Both directions.** An allow of the last 120 seconds, and a charge allow until the payment was checked after it, hold our own plan and our last check back. An allowed message counts as one of our messages. After a charge allow ended, the worker asks for one check of the payment. If 24 hours later there is still no answer about it, our case goes to a person. If other agents have used up the messages of a purchase and no way to pay is open, our case ends.
- Answers other than "allow" are forgotten after 7 days. At most `…_DAILY_QUESTIONS_PER_SHOP` questions per shop and UTC day over both ways, then 429 with `Retry-After`.
- **Payments first.** The guard has 4 database connections of its own, and never one of those for payment events. At most 8 questions of one shop wait at the same time; the next gets 503 (`too_many_at_once` in MCP) at once.

**MCP:** `/guard/mcp` on the webhook process, `RECLAIMRAIL_COLLECT_GUARD_MCP_ENABLED`, off; package `mcp`, streamable HTTP, no session, JSON. `Authorization: Bearer` with the secret of one shop; it is not the secret that signs messages. The shop follows from the secret and never from an argument. An unknown host name gets 421, a body above 64 KB 413.
Tools, all read-only: `may_i_collect`, `get_purchase_truth`, `explain_failure`, `get_recovery_receipt`.

## 43. Days that customers name, and the modes of the AI

**Promises:** `app/domain/promises/promise.py`, table `payment_promises`, `RECLAIMRAIL_PAYMENT_PROMISES_ENABLED`, off. **A person confirms every day (`DEC-238`); the database refuses a waiting day without one.** A promise can only hold contact back. It starts nothing.

| State | Means | Contact |
| --- | --- | --- |
| `needs_person` | a customer named or seems to have named a day | waits |
| `waiting` | a person confirmed the day | waits until it |
| `looking` | the day came; the payments are looked at | waits for an answer from that day |
| `proposed` | only a reading without effect saw it | goes on |
| `paid`, `not_paid`, `overruled`, `replaced`, `refused` | over | the other rules decide |

A stop, a dispute, "I have paid", a payment and an end of the purchase win over every promise. A dispute goes to a person at the next round, whatever makes the case wait: a promise, an unclear failure, an outage and the turns after it, a payment that was only reported, the wait for permission, the night. Contact and new requests for money stay blocked; a Payment Link that is open already stays payable until a person withdraws it. A message to the shop that asks it to write to the customer waits for the day as well; an address that the customer has open does not. Without an answer on the day (5, 10, 20, 40, 60 and 120 minutes) it goes back to a person. An error while the promise is read means wait.
After a signed message was stored the entry looks at once; the worker `recovery-message` catches up with what it did not finish. Between the two lies a moment in which the promise does not hold contact yet; the open message itself does, if it needs a person.
`GET /recovery/promises` lists them; `POST /recovery/promises/{id}/decision` with `account_id`, `expected_version`, `operator_id` and a `day` or none decides once.

**"Stop" that only a reading saw:** it stops nothing by itself (`DEC-241`). `GET /recovery/noticed-stops` shows the words; `POST /recovery/noticed-stops/{message_id}/review` with `stop` or `no_stop` is stored once in `noticed_stop_reviews`. `stop` has the same effect as a stop that the rules found. The reviews are also the evidence that AR-14 lacks.

**Modes:** tables `ai_part_modes` and `ai_part_answers`. Parts: `message_reader`, `promise_reader`, `failure_explanation`, `purchase_investigator`, `recovery_strategist`. Modes: `off`, `recorded`, `shadow`, `assist` (reader of messages only, section 28), `live`.
A setting is the ceiling for each part; a shop can only be set lower:

| Part | Ceiling | Without a choice for the shop | Where it asks for its mode |
| --- | --- | --- | --- |
| `message_reader` | `RECLAIMRAIL_CUSTOMER_MESSAGE_AI_MODE`. **`shadow` and `assist` are still refused:** their gates have not passed | follows `recorded`; under `shadow` and `assist` it is off | the worker that reads messages |
| `promise_reader` | the same setting, `shadow` at most | off | the worker that reads messages |
| `failure_explanation` | `recorded` with `RECLAIMRAIL_PAYMENT_DIAGNOSIS_MODEL=recorded`; `shadow` with `=shadow`. **`shadow` is still refused:** its gate has not passed. Else `off` | off | every look: after a payment, in the frequent and hourly rounds, before a plan. If the mode cannot be read, the rules answer alone |
| `purchase_investigator` | `shadow` with `RECLAIMRAIL_RECOVERY_INVESTIGATOR_ON_REQUEST_ENABLED`, a key and a reviewed model, else `off`. **`shadow` is still refused:** its gate has not passed. Saved answers exist in tests only | off | before it starts and before each turn |
| `recovery_strategist` | `RECLAIMRAIL_RECOVERY_STRATEGIST_MODE`. The tables know it since `e4a91c7d52b8`. `shadow` and `live` are refused with 409 until their gates have passed; none has | off | right before a plan |

**Off means rules alone, never an error.** An investigation that "off" ended is final for its evidence; new evidence may begin a new one (`DEC-251`). The worker `incident-detection` notes what became of each explanation; one that arrived while the part was off is counted apart. A part without saved answers here is refused with 409.
Without a choice for the shop, `message_reader` follows the setting `recorded` (it only compares and has no effect); every other part is off, and so is `message_reader` under `shadow`. A mode that cannot be read is off for each part, and no other job of the worker ends because of it. `in_force` shows what really runs. **`live` is refused by the gates and by the database.** Each answer is stored with its fate, `used`, `refused` or `no_answer`; too many refusals take a part one step back and leave a notice for a person.
`GET /recovery/ai-modes`, `POST /recovery/ai-modes/{part}`, `POST /recovery/ai-modes/{part}/close-notice`.

**How often a stop is missed:** `GET /recovery/missed-stops?account_id=…&days=30` (reviewer; 1 to 92 days). `in_this_shop` counts what a person confirmed; it is "at least so many". `saved_results` are the runs in `apps/api/benchmarks/missed-stops/results/`, each with its source. `status` stays `not_enough_yet` until messages and labels of people outside the project were measured. It switches nothing. No page yet (Stage 4).

## 44. References

- [Razorpay — Validate and Test Webhooks](https://razorpay.com/docs/webhooks/validate-test/)
- [Razorpay — Payments Webhook Events](https://razorpay.com/docs/webhooks/payments/)
- [Razorpay — Set Up Payment Webhooks](https://razorpay.com/docs/webhooks/setup-edit-payments/)
- [Gemini API — Structured Outputs](https://ai.google.dev/gemini-api/docs/structured-output)
- [Gemini API — Function Calling](https://ai.google.dev/gemini-api/docs/function-calling)

## 45. Refunds that are started, returned or failed

`app/domain/payments/refunds.py` (one rule, no database), `app/services/payment_refund_service.py`, table `payment_refund_notices`. No setting. **ReclaimRail refunds nothing.** This part asks Razorpay nothing. The usual checks of a payment begin once more when its state changes, as with every other event; their number is limited.

**Events to switch on in the Razorpay Dashboard:** `refund.created`, `refund.processed`, `refund.failed`. Without `refund.failed` a return that failed stays "returned", as before. `refund.speed_changed` is not needed and is skipped.

| What Razorpay said about one refund | Counts as |
| --- | --- |
| only *created* | started. The money is still with the shop |
| *processed* | returned |
| *failed*, alone or later than *processed* | not returned |
| *processed* later than *failed*, or in the same second | unclear |
| two amounts, another currency, more than the payment, or an event that its own refund denies (`refund.processed` with the state `failed`) | unclear |

Beside that the payment itself names a total. Razorpay does not document when it raises it (refund made, or processed) and whether it lowers it after a failure. So the totals are followed through time:

| The total on the payment | Means |
| --- | --- |
| no refund is known | returned as told. Also for payments from before; those are worked out again only when something new is told |
| goes up | a refund that we know explains it, up to its amount. What none explains was returned by a refund that nobody told us about |
| goes up after a refund had failed and a total was told since | this refund cannot explain it any more |
| goes down | first a refund that failed in just this moment explains it, then one that failed before. It may also belong to a refund that did **not** fail: if the rise before it was given to a refund whose own moment came only after this total, the two change places. What nothing explains is unclear |
| was told at least one second after a refund was processed, and does not contain it | the missing part is unclear, until a total contains it |

- **Time, not arrival.** A signed event counts with its own time. An answer of the API counts with the time at which our round of questions began; it may already contain a refund made up to an hour later. It may also be up to five minutes old: such an answer cannot make a failed refund count again. Everything that was ever said is read again each time, so order and repeats change nothing. Of one second the largest total counts.
- **Old answers in a row.** Answers of the API that are lower than the total told up to five minutes before are left out, however many follow each other, if the first total that cannot be one of them is not lower: a signed event, an answer after the five minutes, or an answer that is back up (T-122). When the total is back, the five minutes begin again. As long as nothing decides, the newest answer counts, and what it does not contain is unclear.
- **One second is not "after".** Razorpay's events name whole seconds, our looks have fractions. A look at 11:05:36.41 without a refund whose event says 11:05:36 may be older than that refund, so it denies nothing. An answer that names less than the event told in the same second is left out; the next look decides (`DEC-250`). If no look ever follows, the event stands.
- **A rise and a fall belong to the refund of their own moment** before one of up to ten seconds later. A signed total may have been read a moment after its time. So it may already contain the next refund, or no longer contain one that fails a moment later (T-134).
- **Unclear wins.** It is neither returned nor kept: the warning about two payments stays, the ledger does not count it as recovered, the shop gets `needs_attention` with `conflicting_evidence` if we had called the purchase recovered, a late payment opens again, and the outcome for learning is unknown.
- **Back to `captured`.** A payment that was `refunded` becomes `captured` again only by this rule, with the reason `refund_not_returned`. The purchase stays paid and contact stays stopped.
- **Nothing is overwritten.** `payment_refund_notices` holds one row for each signed event; the database refuses every change and every deletion except together with the payment. History, ledger observations, receipts and messages to the shop get new entries.

| Place | After a refund failed |
| --- | --- |
| `payment_attempts` | `amount_refunded_minor` (returned), `refund_started_minor`, `refund_unclear_minor` and `…_reason`; `refund_said_minor` and `…_at`: the newest total on the payment; `refund_changed_at` |
| history of the case | `purchase.double_payment_open_again`, also when another payment came; `outcome.recovery_refund_failed` or `…_refund_unclear` |
| ledger | the recovered money is back once, or "possible double payment" |
| result to the shop | a new message with a higher `sequence`, also if the case ended long ago. Seven days count from the moment we learned the news, about a refund or about another payment, not from the time of the payment. `recovered` waits while a full return is started |
| late payments | a **new** row, if a person had closed the old one before the failure. The old decision stays |
| page of the purchase | "Refund of … started, not returned yet", or "Razorpay's records disagree about …" |
| names of the purchase | `possible_double_payment_id` names another payment, see below |

**More than two payments.** The purchase names two payments and there may be more. The warning about two payments is open while more than one payment is still with the shop: every stored payment of the purchase that succeeded and was not returned in full, and a named one that is not among them and was not returned. Unclear counts as kept. An order that was joined keeps its mark, but its payments count only for the purchase that it joined.

- After a double payment was settled, another payment opens the warning again. A payment that only an answer of Razorpay or a joined order names is counted only through its name. So it gets the name before a stored one, and keeps it until it was returned.
- An answer about a paid link may name no payment. That is one payment without a name. The event of a payment on that link gives it the name, and does not count as a second one.
- The history says `found`, then `returned` and `open_again` in turn. The **last** entry decides what comes next, for each purchase alone. The entry holds `kept_payment_ids`, `returned_payment_ids` and, if there are any, `unclear_payment_ids`.
- A row from before still names a payment that went back. The worker `recovery-outcome` corrects at most 50 a round, without an entry in the history.
- After a join the refund of a recovered payment leaves the recovered total also when the payment of another order stands first in the purchase.
- None of this starts a collection, a link, a message to a customer or an approval.

An event with a refund that cannot be read, or that names another payment, is stored as `failed` and changes nothing. One of another account changes nothing either.

**Not known:** when Razorpay really changes the total on the payment. The numbers of the invented stories stand in `apps/api/benchmarks/refund-rule/`, each kind for itself. **Limits:**

- If "failed" never reaches us and no lower total either, a return stays "started" or "returned".
- A refund that failed without the total ever changing afterwards still explains its part. A return of the same amount that nobody told us about is hidden behind it.
- If "processed" never reaches us but "created" did, the refund stays "started", also when the total contains it. The ledger then still counts the money, and an unsent result waits.
- A refund that nobody named, of the same amount and less than an hour before one that we know, is taken for that one until its end is told.
- If Razorpay's API answers with an old total just after "processed", the refund is unclear until the next answer.
- An answer that is **more than five minutes old** and told after a refund is still taken for new. With answers up to 15 minutes old, 74 of 30,000 invented stories counted too much as returned (1,867 before the correction). None of them was right before.
- If a **signed** event itself carries an old total (up to three seconds), too much can count as returned: 752 of 12,000 stories, as before; in another generator 47 of 30,000 (1,200 before).
- With lost events or refunds that nobody named, single stories became worse, although more stories than before are right in each of these rows. Of 30,000 each: 15% of the events lost, 71 worse, 7 of them now count too much; 30% of the refunds unnamed, 83 worse, all too little; signed totals up to three seconds old, 2 worse, both too much.
- The purchase has two places for names. If two payments are known only from answers and the first place is taken by a payment that went back, one of the two is not counted.
- An answer about a paid link that names no payment: if the event of that payment came first, one payment is shown as two; if the order already has two named payments and one went back, the warning is missing. As before this correction.
- An order joined before this correction may have taken such a name with it. That is not found again.
- Two orders with a recovered link each were joined, and the payment that stands first went back: the other one is kept, but the ledger does not show it as recovered. Too little, never too much.
- In a joined purchase the result to the shop still speaks about the payment that stands first. If that one went back, it says `needs_attention` with `payment_returned`, although our payment is kept.

## 46. The second calculation of the money

`app/reconciliation` works out for each purchase what was **paid, returned and credited, from the stored raw events alone** (`webhook_events.payload`), and compares that with payments, purchase, ledger, credits and the last result to the shop. It only reads. Since `DEC-254`.

**Independent.** It imports the standard library, SQLAlchemy and itself, nothing else of the product; only its command also opens the database. It has its own reader of events and its own method for refunds: for each total that Razorpay named it asks which known refunds can add up to it, instead of following the totals through time as section 45 does. `test_reconciliation_independence.py` enforces the imports, also hidden ones, looks at what is really in memory, and allows only `SELECT`. PostgreSQL gets the check as a read-only transaction and refuses any change.

| Verdict | Means |
| --- | --- |
| `matches` | every stored amount and claim follows from the events |
| `difference` | events and stored result cannot both be true. Each finding names what it is about, the calculated and the stored value and the events |
| `cannot_be_checked` | the events are not enough. **Never shown as right** |

One difference makes the purchase a `difference`; else one open point makes it `cannot_be_checked`.

| Compared | Found, for example |
| --- | --- |
| payment | not counted, counted without success, wrong amount, wrong purchase, wrong amount returned, started or unclear |
| purchase | paid without a payment, unpaid with one, second payment not marked or invented, a mark that names a returned payment while two others are kept |
| ledger and credits | wrong amount or currency, no payment, a payment that did not come through us, one payment twice, a return overlooked or invented, credit or entry missing, wrong basis, a prevented payment that never was |
| last result to the shop | recovered, stopped or returned although the events say otherwise, or a result that hides that more than one payment is kept |

Each check has `kept_payments`: how many payments of the purchase succeeded and were not returned in full, counted from the events alone. An unclear one counts as kept. More than one means that the warning has to be open.

**Not enough evidence:** no event of a claimed payment; an event that cannot be read, was refused or contradicts another; refunds that contradict each other; a payment said to be made on our link while no event names the link or its order; work that is not finished. During the first 15 minutes after an event, while an event waits, or while two orders are being joined, a difference is shown as `cannot_be_checked`, because the workers may still be on their way.

**A difference is told to a person and pauses nobody** (`DEC-257`). `app/services/money_difference_monitor.py` runs in the worker `recovery-compensation`, every 30 seconds, for the next 200 purchases. For each difference it writes one error line to the log, `Money difference for a person to look at`, with code, purchase, shop, calculated and stored value and events. Nothing is paused and nothing is corrected. The heartbeat (`GET /health/workers`) has `money_matches`, `money_differences` and `money_cannot_be_checked` of the last whole round, apart from `impossible_states`. All this goes on while a stop is active.

**The impossible states keep their stop.** `recovery_invariant_monitor.py` has the same five checks as before this section, and each pauses its shop, or every shop when nobody knows whose purchase it is. It knows nothing of the money check, and the money check cannot reach the stop; `test_reconciliation_independence.py` enforces both. One fault can be both: then the old check pauses for its own reason. Since Batch 1 the check `action_ran_without_approval` also finds a request, a message, a reminder or a notice to the shop that needed a person and never had an approval (T-144). It reads the payment events again and judges by what was known then; in doubt it is silent: a failure stored less than 5 minutes before, anything older than 8 days, a threshold that nobody stored.

**Evidence to read:** `GET /recovery/money-check?account_id=…` (`purchase_id`, `after`, `limit`), only with the reviewer's token; the purchase of another shop is "not found". Or `python -m app.reconciliation [--account …] [--purchase …] [--all]`, which ends with 1 if there is a difference. The same events give the same `evidence_sha256`. No name, number or address of a customer is in it. The page is Stage 4.

**Limits:**

- **Both calculations read the same stored events. A lost event stays unseen by both.** In 43,213 invented refund stories with every event the true amount was always inside the answer; with 30% of the refund events lost it was outside in 9,312.
- After a failed refund, our own look within five minutes can leave `cannot_be_checked` (`newest_answer_may_be_old`) for good, although every amount is right (T-173). **This stays on purpose:** if another refund was made meanwhile and its events were lost, exactly the same words are stored. A signed total does not prove that every refund event arrived ([`evidence/t-173/`](product/evidence/t-173/README.md), `DEC-287`).
- **The other direction is open (T-174):** an old answer that still names the higher total after a failed refund is taken for a new return, without a doubt. The check then tells a `difference` although the stored amounts may be right. In invented stories with many questions close to the refund events the true amount was outside the answer in 21 of 14,852 if answers are at most a second old, and in 583 if they are up to 290 seconds old ([`evidence/t-173/`](product/evidence/t-173/README.md)).
- A stored refund whose event is missing is a `difference`, not `cannot_be_checked`, as long as other events of that payment exist: that is what an invented refund looks like too.
- Which orders are one purchase is taken from `purchases`. A wrong join is not found.
- An answer of Razorpay about a link is not kept as a raw event. So a credit that rests only on such an answer cannot be checked.
- A payment that no stored event names is not in `kept_payments`. The finding `payment_not_in_events` stands beside it.
- 200 purchases took 0.25 seconds beside 100,000 stored events (simulation, one computer). The time grows with the events; an index was not needed.

**Limits of the watching:**

- **A difference is not always a fault.** The 15 minutes count from the arrival of an event, not from its processing. If an event waited longer than that, the purchase is a `difference` from its processing until the ledger follows.
- A difference stays and is told again in each round, until the money is right. Nobody can mark it as known.
- The place in the round stands only in memory. A restart begins at the first purchase again, so with many restarts the last ones are reached late or never.
- If a page cannot be read, the worker shows a failure and tries the same page again after 30 seconds. The round stands still until it works. The impossible states are looked at before it, so they are not held back.
- 200 purchases every 30 seconds are 24,000 in an hour. A new difference is seen when its turn comes, and it is in the heartbeat only after the round has ended.
- A purchase without an account is in the log and in the command without `--account`. The entry of a shop cannot show it.
