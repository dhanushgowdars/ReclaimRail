# ReclaimRail Safety Invariants

These rules are architectural constraints, not prompt suggestions. Runtime,
workers, provider adapters, AI planners and operator interfaces must preserve
them. A phase cannot be marked complete while its tests violate an invariant.

## Payment truth

1. `OUTCOME_UNKNOWN` is never treated as payment failure.
2. A recovery action uses a versioned truth snapshot built from stored evidence.
3. Evidence preserves source identity, event time, observation time, verification
   state, freshness and a content hash.
4. Conflicting sources produce `SOURCE_CONFLICT` or escalation; source order alone
   cannot silently resolve the conflict.
5. New material evidence creates a new truth version and makes older plans stale.
   Rule 30 below adds how a failure reason is read.

## AI authority

6. The AI may investigate evidence and propose a typed recovery intent; it cannot
   authorize or execute a money-changing action.
7. Every factual AI claim cites one or more stored evidence identifiers.
8. The model cannot choose the amount, customer coordinates, provider resource ID,
   provider URL, retry limit, policy threshold or approval result.
9. Unsupported claims, invalid evidence identifiers, malformed output and model
   unavailability fail closed to deterministic fallback, abstention or escalation.
10. Untrusted provider, merchant and customer text is data, never instruction.
    What a customer writes is a claim, never payment truth and never a permission. A reader of messages,
    rules or AI, can only add care: stop contact, ask for a payment check, or pause until a person has read it.
    An AI reader cannot even write the stop; it asks a person.

## Policy and approval

11. Deterministic policy evaluates the latest case and truth versions.
12. Approval binds case version, truth version, action, backend-resolved amount,
    evidence digest, approver and expiry.
13. New material evidence invalidates an older approval before execution.
14. A human approval cannot override completed payment, duplicate-payment, stale
    evidence, ownership or hard amount safety rules.

## Provider execution

15. No provider-changing call occurs before a durable action intent is committed.
16. Every provider-changing action has a deterministic idempotency key and
    concurrency protection.
17. A lost or ambiguous provider response becomes `IN_FLIGHT` or
    `RECONCILIATION_REQUIRED`; it is not treated as failure and blindly retried.
18. Reconciliation happens before retry. An empty search is not proof that no link exists.
19. Provider action success is verified against provider state before it can become
    an attributed recovery outcome.
20. Amounts are positive integer minor units; currency and case ownership are
    validated by trusted backend data.

## Evidence and evaluation

21. Recovery receipts bind truth, evidence, decision, approval, execution and
    outcome using tamper-evident hashes.
22. Action success, payment success and attributed recovery are separate metrics.
23. Synthetic, simulated and Test Mode results remain clearly labelled and cannot
    be presented as production revenue.
24. Missing denominators produce unavailable metrics, not invented zeroes or
    percentages.
25. Deterministic fallback is visible and is never reported as a Gemini decision.

## Contact with customers

26. No recovery link is made for a customer and no message is sent without a recorded
    permission for that purchase and channel. A permission that cannot be checked counts as no.
27. A stop is always stronger than an earlier permission and works at once. It also cancels a link that
    was planned but not made. An explicit stop never waits for an AI provider.
28. A purchase gets at most two messages: one first message and one reminder. A reminder
    never creates a link, and everything is checked again just before it is sent.
29. A message whose delivery is unknown is never sent again.
30. A failed payment counts as over only for an exact reason on the short "definite" list. A vague,
    new or missing reason is treated like an uncertain one: wait, then a person decides. "Over" never
    means "the customer was not debited".
31. No message leaves without a fresh read of our link and of every order we know for the purchase,
    compared with the stored facts under lock. An error, a timeout, a missing payment, an unknown
    state or an old answer never counts as "not paid". The record says that only known orders were
    checked, never that the customer has not paid.

Rules 30 and 31 were approved by the owner on 23 December 2026 (`DEC-080`, `DEC-081`). They do not
cover an order the shop has not reported to us: that gap stays open. A shop can report its orders since
24 December 2026 (`DEC-126`). A report never counts as payment, and a reported order is one
of the "orders we know" of rule 31, proved in `test_order_registration_integration.py`.

Recovery decisions change no rule here. That a paid or held purchase never gets an active suggestion, and that a model cannot change the decision,
is proved in `test_recovery_intervention.py` and `test_recovery_decision_integration.py`; outages in `test_incident_lifecycle_integration.py`
and `test_outage_resumption_integration.py`. A turn after an outage only makes a purchase wait; it permits nothing.

Hours for messages change no rule here. A message that waited for the morning is judged again from the beginning (rules 13, 26, 27 and 31), and
no approval or link is extended: `test_contact_hours_integration.py`. Connections between records never say "not paid": `test_evidence_connections.py`.
A model that an operator asked can change no payment, contact or approval: `test_requested_investigation_integration.py`.

The end of a payment link, an order without a receipt and a word that goes on after a harmless message change no rule here (`DEC-276` to `DEC-278`).
Before each contact the end that Razorpay names is compared as well (rule 31): `test_the_link_ends_when_it_must_integration.py`. That a stop, a payment, a missing or
old yes and the hours still win over "harmless" (rules 12, 13, 26 and 27): `test_a_harmless_message_ends_the_wait_integration.py`.

Rules 12 and 13 for a yes about a message are proved in `test_ended_plans_integration.py`: `test_a_yes_to_a_message_ends_when_its_facts_change`.

Rule 10 for customer messages, and the stop before a link (rule 27), are proved in `test_customer_message_integration.py`:
`test_hostile_text_can_only_bring_a_person_in`, `test_the_database_refuses_a_permission_from_a_message`,
`test_a_reader_can_add_caution_but_not_write_a_stop`, `test_a_reader_cannot_take_caution_away`,
`test_a_stop_ends_contact_at_once_without_any_ai`, `test_a_model_that_believes_the_customer_changes_no_fact`,
`test_real_evidence_of_another_shop_is_neither_shown_nor_accepted`, `test_a_stop_stays_when_the_model_fails`.

Rule 6 for the investigator of a whole purchase is proved in `test_purchase_investigation_integration.py`:
`test_a_suggested_action_needs_the_policy_and_changes_nothing`, `test_another_shop_cannot_be_reached`,
`test_a_customers_word_is_not_a_payment`, `test_an_outdated_approval_is_seen_and_not_used`,
`test_instructions_in_stored_text_never_reach_the_investigator`.

Deadlines, limits and the shadow comparison keep these rules, proved in `test_customer_message_ai_integration.py`:
`test_a_language_pause_moves_up_twice_and_never_ends_by_itself`, `test_the_database_refuses_a_pause_that_ended_without_a_person`,
`test_a_stop_works_however_many_messages_came_before`, `test_the_ai_cannot_take_back_a_stop_or_settle_a_payment`.

Tests that prove these six rules (`apps/api/tests/`; each name was checked against the code on
23 December 2026):

| Rule | Tests |
| --- | --- |
| 26 | `test_purchase_recovery_integration.py`: `test_a_message_is_planned_only_with_recorded_permission`. `test_recovery_reminder_integration.py`: `test_no_permission_means_no_link_and_a_later_yes_starts_recovery`, `test_recovery_without_permission_ends_after_a_day`, `test_without_the_key_nobody_is_contacted`. `test_payment_check_schedule_integration.py`: `test_an_order_without_the_note_gives_no_permission`. `test_contact_permission.py`: `test_a_yes_is_for_one_channel_and_a_no_for_all`, `test_only_named_channels_in_the_order_are_a_yes` |
| 27 | `test_contact_permission.py`: `test_the_last_answer_counts_and_a_shop_note_never_undoes_a_no`, `test_a_persons_no_beats_a_yes_for_this_purchase`. `test_recovery_reminder_integration.py`: `test_a_stop_during_the_first_message_stops_that_message_too`, `test_a_stop_covers_the_same_person_on_every_purchase`, `test_a_yes_in_the_order_does_not_undo_a_stop`, `test_a_stop_under_an_older_key_stops_everyone`. `test_recovery_safety_endpoints_integration.py`: `test_a_stop_is_recorded_shown_and_covers_every_channel` |
| 28 | `test_recovery_policy.py`: `test_a_purchase_gets_at_most_two_messages`. `test_recovery_reminder_integration.py`: `test_one_reminder_goes_out_in_the_morning_for_the_same_link`, `test_two_workers_send_one_reminder`, `test_the_database_refuses_a_second_reminder`, `test_a_reason_that_stays_ends_the_reminder`, `test_a_change_while_razorpay_is_being_asked_stops_the_reminder`. `test_ended_plans_integration.py`: `test_after_a_return_the_customer_gets_one_first_message`, `test_a_leftover_message_of_an_older_version_never_runs_beside_another` |
| 29 | `test_recovery_reminder_integration.py`: `test_a_reminder_is_tried_once_whatever_happens`, `test_a_first_message_cut_off_by_a_crash_is_settled`. `test_recovery_message_executor.py`: `test_already_succeeded_action_does_not_send_duplicate_message` |
| 30 | `test_payment_failures.py`: `test_an_unknown_missing_or_vague_reason_waits_with_every_code`, `test_only_an_exact_known_reason_is_definite`, `test_no_failure_is_treated_less_carefully_than_before`, `test_a_second_failure_never_shortens_an_earlier_hold`, `test_the_product_waits_24_hours_and_a_session_uses_only_its_own_policy`. `test_safe_core_integration.py`: `test_weak_failure_evidence_never_leads_to_an_immediate_link`, `test_a_weak_second_failure_stops_a_link_that_was_already_planned`. The failure that comes after the plan, during the request or after the link: `test_unclear_failure_after_planning_integration.py`, `test_approval_enforcement_integration.py`, `test_unclear_failure_after_the_link_integration.py`; that the monitor would notice: `test_monitor_missing_approval_integration.py` |
| 31 | `test_pre_contact_check_integration.py`: `test_a_payment_without_a_notice_stops_the_first_message`, `test_a_payment_on_a_second_known_order_stops_both_messages`, `test_silence_and_half_answers_never_count_as_not_paid`, `test_a_payment_without_an_order_can_never_be_called_checked`, `test_a_change_while_razorpay_is_asked_stops_the_first_message`, `test_an_old_answer_is_not_used`, `test_two_workers_send_one_first_message`, `test_an_order_nobody_told_us_about_stays_invisible_and_we_say_so` |

The Payment Lab is the one place where permission comes from the person starting the run.
