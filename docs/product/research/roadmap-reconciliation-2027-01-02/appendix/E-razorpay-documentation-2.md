# Appendix E. Provider documentation, second read

Raw working note of 2 January 2027: test disputes, the Buildathon page, several payments on one order, the downtime simulator. Written by a reading helper of Session C, kept as it came. Only a local folder path was taken out. Code: `main` at `873c38a`, read and not run. Where it differs from the report, the report is right; corrections stand in [`README.md`](../README.md).

---

Results for the five items. Pages read: https://razorpay.com/docs/payments/disputes/test-integration.md, https://razorpay.com/buildathon/, https://razorpay.com/docs/payments/payments/late-authorisation/handle.md, https://razorpay.com/docs/webhooks/validate-test.md. Failed: both refund URLs returned HTTP 404 (not retried).

1. Disputes in Test Mode (https://razorpay.com/docs/payments/disputes/test-integration.md)
- Creating: you don't create one. "Your Test Mode account comes with test disputes already created." Fetch them with Fetch All Disputes. Test disputes are A (full amount of a ₹100 payment), B (₹40 partial), C (pre-arbitration), D (deadline passed), E (already won).
- Events: subscribe to all six `payment.dispute.*` events. Available in test: `payment.dispute.under_review` (on contest submit) and `payment.dispute.lost` (on accept or lost). Live only: `created`, `action_required`, `won`, `closed`.
- Requirements: Test Mode API keys; for partner requests, the `X-Razorpay-Account` header, or you get 401 `Authentication failed`.
- Limits: contest or accept only while `open` and before `respond_by`. Contest summary max 1000 characters. Accept is irreversible. Test disputes have `deduct_at_onset: false`. Live-only behaviour includes the bank's decision and requests for more evidence.

2. Buildathon (https://razorpay.com/buildathon/)
- Submission window or deadline: none stated on the page.
- Open status: not stated. The only action is a link labelled "Apply now" (https://forms.gle/d9r2gvxp8cmoZhon9).
- Deliverables: "show your work (a public repo, a 5 minute pitch video, the architecture)". Four steps: pick a track, build, show work, then get called in.
- Judging criteria: no scoring rubric. Each track has a "The bar" line. Shortlisted builders go to a panel with no aptitude test or group discussion.
- Track 03 ("AI Revenue Recovery"): "Build an agent that detects revenue at risk, determines the right intervention, and executes a bounded recovery workflow". Example directions include payment degradation, checkout drop-off, failed-subscription recovery, B2B receivables chaser, and mandate retry sequencer. Its bar: "Show measured money recovered across a batch, with compliant escalation, stopping rules, and an audit trail."

3. Refund failure testing
- Not answered. Both refund pages returned 404, so I could not check them.

4. Late authorisation with several payments on one order (https://razorpay.com/docs/payments/payments/late-authorisation/handle.md)
- Orders API: "It clubs multiple payment attempts against the same order." If one succeeds and another is late authorised, "the late authorised payment is refunded immediately, and only successful payment is marked against the Order."
- Without Orders API, late-authorised payments that stay `Authorized` are auto-refunded within 5 working days.
- Webhook `payment.authorized` fires when an expected late payment reaches Authorized.

5. Downtime simulator (https://razorpay.com/docs/webhooks/validate-test.md)
- Requirements: India only ("Available in India only"). Test mode. A webhook URL. Subscribe to all five payment downtime events under Payment. The page does not say how a webhook gets a public URL beyond the general localhost notes. Blacklisted hosts include `webhook.site`, `ngrok.io` and `localhost`.
- Triggers: Dashboard > Developers > Webhooks > "Test Downtime Webhooks" > "Trigger Webhook". Pick a payment method, instrument and event.
- Sends: `payment.downtime.*` events carrying the instrument, status and `down_` ID. Each delivery's signature must be checked with `X-Razorpay-Signature`.
- Lifecycle: "Create a downtime as `started` or `scheduled`." Scheduled can go to `updated`, `started` or `cancelled`. Active goes to `started`, optional `updated`, then `resolved`. Severity defaults to `high`.
- Retries: "The simulator allows up to 20 retries per event." Each manual retry gets a new `x-razorpay-event-id`.
- Live mode: subscribe to `payment.downtime.scheduled` alongside `updated` or `cancelled` to receive edits or cancellations.
