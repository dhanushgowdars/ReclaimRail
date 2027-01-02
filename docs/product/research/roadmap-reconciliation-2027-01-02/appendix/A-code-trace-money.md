# Appendix A. Code trace: money and recovery

Raw working note of 2 January 2027: webhook to ledger, refunds, disputes, shops, security. Written by a reading helper of Session C, kept as it came. Only a local folder path was taken out. Code: `main` at `873c38a`, read and not run. Where it differs from the report, the report is right; corrections stand in [`README.md`](../README.md).

---

Code trace of commit 873c38a. Read-only: no tests, no network, nothing changed. Paths are under `apps/api/app/` unless they start with `web/` (= `apps/web/src/`) or `shop.py` (= `apps/sample-shop/shop.py`). Everything is FACT (seen in code) unless marked INFERENCE. "Not found" and "no caller" results come from grep.

## 1. Webhook -> reconciliation
- **Ingest:** `api/routes/webhooks.py:121`. One `razorpay_webhook_secret` (config:70, default None -> 503). `services/webhook_ingestion.py:42-159` writes event, outbox row and delivery in one commit.
- **Transport:** `services/outbox_dispatcher.py:151` -> Redis -> `services/payment_stream_consumer.py:308-430` -> `services/payment_webhook_processor.py:103`.
- **Projection and truth:** `services/payment_projector.py:414-539`.
- **Reconciliation:** runs in `workers/payment_lab_recovery_worker.py:136-188` (despite its name) -> `services/payment_truth_reconciliation.py:365-441`. Only payments with an order_id. It ends 7 days after creation unless recovery is active (`domain/payments/check_schedule.py:10-44`).
- **Handled** (`integrations/razorpay/payment_events.py:38-62`):
  - payment.authorized / captured / failed / refunded
  - refund.created / processed / failed
  - payment_link.created / partially_paid / paid / expired / cancelled
- **payment.downtime.\*:** shadow job only, if `shadow_diagnosis_enabled` (config:286, False).
- **payment.dispute.\*:** SKIPPED by the processor, but the stored event is read elsewhere (see 7).
- **Dropped:** order.paid and all other events: stored, SKIPPED, error None (processor:244-251). Signed events older than 7 days are not projected (:129-140).
- **BROKEN:** `services/payment_event_replay.py:25` (dead-letter replay) has no caller. Only the queue depth is visible.
- **Off:** missing-payment lookup (config:298). Downtime reads cannot be enabled (config:725-733).

## 2. Failed payment, all defaults
- Projected, truth recorded, checked for 7 days. **No case opens**: intake needs `recovery_general_intake_enabled` (config:236, False) or original order (config:243, False) (worker:282).
- **Three ways to open a case:**
  - Payment Lab run (`services/payment_lab_recovery_batch.py:148`).
  - General intake (`services/failed_payment_recovery_batch.py:230-276, 620`). Also needs an evidence ref and a fingerprint key (config:570-580).
  - Original-order switch, only for verified registered orders of one shop (:136-148).
- General intake and original order exclude each other (config:756-758).
- Without stored permission a case waits about 24 h, then ends as EXHAUSTED (:330-412).

## 3. Payment-link route
- **Plan:** `domain/recovery/planner.py:263` -> policy -> approval at >= 1,000,000 minor (config:439) -> `workers/recovery_action_worker.py:122` -> `services/recovery_action_executor.py:1559-1680`.
- **Contact:** the link is created with notify off (:1547). Then `services/recovery_message_executor.py:1095-1267` re-checks Razorpay and calls **Razorpay notify_by SMS/e-mail**. Resend is used only for Lab runs, to one demo address (:661-683, 1170-1197). One reminder (config:398, True).
- **Delivery status:** only provider acceptance is stored (`notified_*`, `direct_email_accepted`, :968, :1194). MISSING: delivered/bounced status and any delivery webhook.
- **Outcome:** signed link webhook or polling -> `services/recovery_outcome_reconciler.py:537-705` -> recovery_outcomes -> RECOVERED. `recovery_credits` is not written on this route.
- **Result to shop:** the code exists (`services/shop_delivery_service.py:883-889`, PAID_ON_LINK), but it runs only with `original_order_recovery_enabled`, for that shop's registered orders (`workers/recovery_message_worker.py:174-185, 246`). **With general intake on, no shop ever gets a result.**

## 4. Original order (default off)
- **Order:** POST /merchant/orders (`api/routes/order_registrations.py:46`) -> verified -> `services/original_order_service.py:250-430` makes an address (60 min).
- **Shop:** signed POST with retries, then NEEDS_PERSON (`shop_delivery_service.py:170-322`). The shop asks permission and reports the letter (`api/routes/shop_letters.py:60-123`).
- **Page:** web `/r/[page]` -> `api/routes/pay_addresses.py:72-99`. The browser report is only a hint.
- **Credit and ledger:** `services/original_order_credit.py:94-135` -> `services/recovery_outcome_batch.py:433-532` -> result with `receipt_sha256`.
- **GAP:** the shop receipt endpoint (`api/routes/recovery_receipts.py:277`) is mounted in `main.py:94`, not in `webhook_main.py:42-47`. INFERENCE: a shop that reaches only the public app cannot verify its receipt.
- The sample shop writes letters to a test folder, sends no e-mail (`shop.py:1048-1051`), and needs a test key (:291).

## 5. Unclear failure
- **Hold:** 24 h (`domain/payments/failures.py:56-58, 98`). Then always a person (`services/recovery_approval_service.py:155-170, 256-300`).
- **Notices:** `approval_notices_enabled` False (config:304). The default transport is "simulated" (config:311) and marks notices SENT although nothing leaves (`services/approval_notice_service.py:378`).
- **Decision:** `api/routes/recovery_approvals.py:134`, and web /reviews works. The notice open/decide API (`api/routes/approval_notices.py:114,132`) has **no web page**, so the e-mail's link has no target in our web app.

## 6. Late success, duplicates, second order
- **Late success:** `services/recovery_compensation_service.py:542-854` cancels the link and closes the case. If the link was already paid -> ESCALATED (:759-793).
- **Duplicates:** flagged (`services/purchase_service.py:89-161`) and audited (`recovery_outcome_batch.py:541-681`). The shop gets POSSIBLE_DOUBLE_PAYMENT, subject to the limits in 3. No automatic refund; no refund API call found.
- **Second order:** joined by order note or registration (`purchase_service.py:418-932`).
- Late payments after a shop ended a purchase: API only (`api/routes/shop_events.py:148,168`), no UI.

## 7. Refunds and disputes
**Refunds**
- `services/payment_refund_service.py:96-153` -> `recovery_outcome_batch.py:301-406`: ledger REVERSED or `reversed_minor`. The receipt shows it (`services/recovery_receipt_builder.py:151, 561`).
- Result: full refund -> PAYMENT_RETURNED, unclear -> CONFLICTING_EVIDENCE (`shop_delivery_service.py:872-877`). **A partial refund still reads RECOVERED.**
- INFERENCE: a refund event lost after polling ends is never noticed.

**Disputes**
- Six payment.dispute.* events are matched by querying stored `webhook_events` (`services/recovery_limits.py:72-75, 368-387`). Before payment this works: waiting cases go to a person, messages are re-judged (`failed_payment_recovery_batch.py:287-311, 415-441`), pay addresses close (`services/original_order_address.py:159`), and an ESCALATED case gives result NEEDS_ATTENTION/DISPUTE (`shop_delivery_service.py:897-900`).
- Any dispute event counts for good: won and closed do not clear it, and amount and phase are not stored in their own columns.
- **MISSING after recovery:** the RECOVERED branch (:857-896) never checks disputes, and the ledger and refund settlement do not read them. A charged-back sale stays RECOVERED in ledger and result. I found no dispute field in the receipt builder.

## 8. Onboarding, tenants, roles
- Environment only: one key pair, one webhook secret, one account id (config:68-73). No shop/credential API, page or table. So one Razorpay account for API calls, and original order is one shop (config:763-767).
- Signed shop endpoints are bound to the account (`api/routes/customer_messages.py:55-94`). Reviewer reads use one shared token and can name any shop (`api/reviewer_access.py:13-40`).
- One shared operator token. `reviewer_id` is free text from the client (`recovery_approvals.py:71-73`), so who decided is not authenticated.
- Web: one shared access code, and the server adds the operator token (`web/lib/operator-proxy.ts:25-85`). Anyone with the code can decide. No users table.

## 9. Retention
- **Deleted:** customer message text after 30 days (config:372; `services/customer_message_service.py:1550`, called by `workers/incident_detection_worker.py:237`), old guard questions without an ALLOW (`services/guard_query_store.py:182`), old usage counters (`services/customer_message_limits.py:144`).
- **Never deleted:** webhook payloads, raw deliveries (including rejected ones), outbox. INFERENCE: these can hold customer phone/e-mail.

## 10. Security
- **Rate limit:** none found in the API or webhook app. Only the web login has one, in memory (`web/app/api/reviewer/session/route.ts:13-57`). INFERENCE: unsigned callers can fill `webhook_deliveries`, up to 1 MiB each.
- **Correlation IDs:** none.
- **Redaction:** customer messages before storage (`customer_message_service.py:495`) and investigator input. No global log filter. Secrets are SecretStr with `hide_input_in_errors` (config:659).
- **Security audit:** only rejected Razorpay webhooks are stored. Bad shop signatures, bad tokens and failed logins are neither stored nor logged by our code. Case audit is a hash chain.

## Live-key and production refusals
- **Factories return None without rzp_test_:** orders.py:374, downtimes.py:353, and via `test_mode.py:25-31` payment_links.py:668, payment_customers.py:203, payment_link_notifications.py:161 (all `integrations/razorpay/`).
- **Workers raise at start:** recovery_action:85, recovery_message:150, recovery_compensation:66, recovery_outcome:105. In `workers/all_workers.py:53-61, 86-89` one stop stops all, so a live key also stops ingestion processing there. Run separately, projection continues but reconciliation is silently off.
- **Refused with app_env=production:** original order (config:746), approval notices (:813), outage pause (:883), AI shadow parts (:686), recorded answers (:611, 619), incident drill (`api/routes/recovery_incidents.py:149`).
- The webhook endpoint does not distinguish live from test events.

## APIs with no web UI found
promises, noticed/missed stops, AI modes, exceptions, late payments, abandoned checkouts, receipts, money check, outages, customer-message review, approval notices, health/queues. Caveat: a path built dynamically could escape my grep.

## Biggest breaks
1. No case opens by default.
2. No shop result with general intake.
3. Chargeback after recovery is ignored.
4. Live keys are refused everywhere.
5. Dead-letter replay has no caller.
6. The approval notice link has no page.
7. Decisions carry no authenticated identity.
