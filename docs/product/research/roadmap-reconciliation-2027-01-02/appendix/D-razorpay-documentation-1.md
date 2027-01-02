# Appendix D. Provider documentation, first read

Raw working note of 2 January 2027: the official Razorpay pages about downtime, disputes, refunds, late payments, links and limits. Written by a reading helper of Session C, kept as it came. Only a local folder path was taken out. Code: `main` at `873c38a`, read and not run. Where it differs from the report, the report is right; corrections stand in [`README.md`](../README.md).

---

Report (Razorpay items 1-8 answered; items 9-12 failed at DNS, not retried). Quotes are verbatim and short.

**Razorpay**

1. Downtime
- Methods: card, netbanking, upi; the entity page also lists emandate. "Downtime communication for the payment methods such as cards, netbanking and UPI is available." Source: https://razorpay.com/docs/payments/payment-gateway/rainy-day/downtime.md
- Webhooks: payment.downtime.started, payment.downtime.resolved, payment.downtime.updated, plus payment.downtime.scheduled and payment.downtime.cancelled (same page).
- API: yes. "To retrieve details of payment downtimes, see this endpoint" (fetch-all), plus fetch-by-ID. Same page.
- Test Mode: a downtime simulator exists, India only. "Use the downtime simulator to trigger test events without making a test transaction." Source: https://razorpay.com/docs/webhooks/validate-test.md. Also read: https://razorpay.com/docs/api/payments/downtime/entity.md

2. Disputes
- Webhooks: payment.dispute.created, .won, .lost, .closed, .under_review, .action_required (https://razorpay.com/docs/webhooks/disputes.md).
- Phases (https://razorpay.com/docs/payments/disputes.md): Fraud, Retrieval, Chargeback, Pre-Arbitration, Arbitration. Statuses: Open, Under Review, Won, Lost, Closed.
- Test Mode creation or simulation: not stated in either page. validate-test.md covers only the downtime simulator and says test webhooks fire on "a transaction done in the Test mode."

3. Late authorisation (https://razorpay.com/docs/payments/payments/late-authorisation.md)
- Quote: "Late authorisation is a situation that arises when a payment is interrupted by external factors".
- Timing: the payment shows Created for 10 minutes, then Failed on timeout. "Razorpay polls the bank at various intervals for 3 days" from creation. If the bank reports Successful, the payment becomes Authorized. Average under 0.5% of payments.
- So a failed payment is not final for up to 3 days.

4. Refunds
- Events (https://razorpay.com/docs/webhooks/refunds.md): refund.created, refund.processed, refund.failed, refund.speed_changed. Auto-refunds also fire these; check payload.payment.entity.captured (false for auto-refund).
- Refund API (https://razorpay.com/docs/api/refunds.md): "You can initiate refunds only on those payments that are in captured state." Auto-refund after 3 days if an authorized payment is not captured.
- Refund failure in Test Mode: not stated.

5. Payment Links
- SMS/email in Test Mode: not stated (FAQ and create pages read).
- Test Mode limit (https://razorpay.com/docs/api/payments/payment-links/create-standard.md): "In test mode, you can create up to 30 Payment Links per business."
- Automatic reminders: yes, if enabled. Account-level or per-link toggle; up to 3 reminders. "Reminders are sent only between 11AM–12PM and 3PM–5PM." Reminders are "enabled by default during Payment Link creation" via API; bulk-created links default to off. Source: https://razorpay.com/docs/payments/payment-links/reminders.md

6. Abandoned carts
- Only an India-only Magic Checkout abandoned-cart webhook that posts drop-off data to your URL: "By enabling the abandoned cart webhook, you can track when a customer drops off." No built-in recovery flow. Source: https://razorpay.com/docs/payments/magic-checkout/abandoned-cart.md

7. Partner OAuth
- Yes, for Technology Partners (marketplaces/platforms). Steps include "Integrate with our APIs using Razorpay OAuth." Source: https://razorpay.com/docs/partners/technology-partners.md
- Service partners only refer and do not manage transactions (https://razorpay.com/docs/partners.md).

8. Rate limits
- https://razorpay.com/docs/api/rate-limits.md returned 404. https://razorpay.com/docs/api/understand.md (read) gives no numbers: it says to "watch for HTTP status code 429" and use exponential backoff. It does not state a limit.

**Third parties (not fetched)**
- 9 Groq (console.groq.com), 10 Resend (resend.com, both URLs), 11 Render (render.com), 12 Railway (railway.com) and fly.io (tried as a fallback for 12): all failed with getaddrinfo ENOTFOUND. These hosts are not resolvable from this session. Fetching again will fail the same way until the hosts are allowed in the session's network settings.
