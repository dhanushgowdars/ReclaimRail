import argparse
import asyncio
import logging
from datetime import UTC, datetime, timedelta

from app.core.cache import close_redis
from app.core.config import get_settings
from app.core.database import close_database, get_session_factory
from app.domain.recovery import RecoveryPlannerPolicy
from app.integrations.gemini import (
    create_gemini_evidence_investigator,  # noqa: F401
    create_gemini_recovery_plan_provider,  # noqa: F401
)
from app.integrations.razorpay.orders import create_razorpay_order_provider
from app.services.contact_permission_service import contact_key
from app.services.decision_intelligence import decision_intelligence
from app.services.failed_payment_recovery_batch import run_failed_payment_recovery_batch
from app.services.missing_payment_service import MissingPaymentResult, find_missing_payments
from app.services.order_registration_service import (
    OrderRegistrationCheckResult,
    check_registered_orders,
)
from app.services.original_order_service import original_order_rules
from app.services.outage_resumption import lifecycle_policy_of
from app.services.payment_lab_provider_verification import (
    verify_payment_lab_provider_evidence_batch,
)
from app.services.payment_lab_recovery_batch import (
    PaymentLabRecoveryBatchResult,
    run_payment_lab_recovery_batch,
)
from app.services.payment_truth_reconciliation import reconcile_payment_truth_batch
from app.services.recovery_decision_service import record_changed_cases
from app.services.recovery_receipt_service import ReceiptBatchResult, issue_due_receipts
from app.services.requested_investigation_service import investigation_budgets
from app.services.shop_identity_service import (
    UnnamedShopResult,
    look_after_unnamed_shops,
    own_account_if_not_contradicted,
)
from app.services.worker_supervision_service import (
    WorkerName,
    create_worker_heartbeat_reporter,
)

LOGGER = logging.getLogger("reclaimrail.payment-lab-recovery-worker")


def utc_now() -> datetime:
    return datetime.now(UTC)


def log_batch_result(result: PaymentLabRecoveryBatchResult) -> None:
    LOGGER.info(
        (
            "Payment Lab recovery batch completed: "
            "discovered=%d started=%d already_running=%d "
            "already_planned=%d gemini_plans=%d "
            "deterministic_plans=%d fallback_plans=%d "
            "retryable_failures=%d permanent_failures=%d skipped=%d"
        ),
        result.discovered,
        result.started,
        result.already_running,
        result.already_planned,
        result.gemini_plans,
        result.deterministic_plans,
        result.fallback_plans,
        result.retryable_failures,
        result.permanent_failures,
        result.skipped,
    )

    for failure in result.failures:
        LOGGER.warning(
            ("Payment Lab recovery failed: run_id=%s error_type=%s retryable=%s"),
            failure.payment_lab_run_id,
            failure.error_type,
            failure.retryable,
        )


async def run_payment_lab_recovery_worker(*, run_once: bool = False) -> None:
    settings = get_settings()
    # Groq-only Phase 17B must not invoke the unrelated legacy Gemini planner.
    provider = None
    # Planning stores what the rules see. No worker asks a model: the investigator did not pass
    # its pilot, so only an operator can ask for an investigation (DEC-170).
    order_provider = create_razorpay_order_provider(settings)
    session_factory = get_session_factory()
    heartbeat = create_worker_heartbeat_reporter(
        settings,
        worker_name=WorkerName.PAYMENT_LAB_RECOVERY,
    )

    LOGGER.info(
        (
            "Payment Lab recovery worker started: batch_size=%d "
            "poll_interval_seconds=%s planner=%s mode=%s"
        ),
        settings.payment_lab_recovery_batch_size,
        settings.payment_lab_recovery_poll_interval_seconds,
        "gemini_with_deterministic_fallback" if provider is not None else "deterministic",
        "once" if run_once else "continuous",
    )
    claim_timeout = timedelta(
        seconds=settings.payment_lab_recovery_claim_timeout_seconds,
    )
    planner_policy = RecoveryPlannerPolicy(
        incident_recheck_delay=timedelta(
            seconds=settings.recovery_incident_recheck_delay_seconds,
        ),
    )
    # Razorpay's answers name no shop. They come through our key, so they are about its account.
    configured_account_id = (settings.razorpay_account_id or "").strip() or None
    investigator_budgets = investigation_budgets(settings)
    original_order = original_order_rules(settings)
    # The switch for the original order opens cases only for the orders its one shop reported.
    only_orders_of = (
        None
        if settings.recovery_general_intake_enabled or original_order is None
        else original_order.account_id
    )

    await heartbeat.start()
    try:
        while True:
            reconciliation = None
            registrations = OrderRegistrationCheckResult()
            missing = MissingPaymentResult()
            missing_payments_failed = False
            shops = UnnamedShopResult()
            unnamed_shops_failed = False
            receipts = ReceiptBatchResult()
            try:
                if order_provider is not None:
                    own_account_id = await own_account_if_not_contradicted(
                        session_factory, configured_account_id
                    )
                    # First, so that a payment on a new order is known before anything is planned.
                    registrations = await check_registered_orders(
                        session_factory,
                        provider=order_provider,
                        reference_time=utc_now(),
                        own_account_id=own_account_id,
                        batch_size=settings.payment_lab_recovery_batch_size,
                        retry_base_delay=timedelta(
                            seconds=settings.payment_truth_reconciliation_retry_base_seconds,
                        ),
                        retry_maximum_delay=timedelta(
                            seconds=settings.payment_truth_reconciliation_retry_max_seconds,
                        ),
                        max_attempts=settings.payment_truth_reconciliation_max_attempts,
                        failure_threshold=(
                            settings.payment_truth_reconciliation_circuit_failure_threshold
                        ),
                    )
                    if registrations.checked > 0:
                        LOGGER.info(
                            "Registered orders checked=%d provider_calls=%d verified=%d "
                            "refused=%d payments_stored=%d unavailable=%d",
                            registrations.checked,
                            registrations.provider_calls,
                            registrations.verified,
                            registrations.refused,
                            registrations.payments_stored,
                            registrations.unavailable,
                        )
                    reconciliation = await reconcile_payment_truth_batch(
                        session_factory,
                        provider=order_provider,
                        reference_time=utc_now(),
                        batch_size=settings.payment_lab_recovery_batch_size,
                        retry_base_delay=timedelta(
                            seconds=(settings.payment_truth_reconciliation_retry_base_seconds),
                        ),
                        retry_maximum_delay=timedelta(
                            seconds=(settings.payment_truth_reconciliation_retry_max_seconds),
                        ),
                        max_attempts=settings.payment_truth_reconciliation_max_attempts,
                        circuit_failure_threshold=(
                            settings.payment_truth_reconciliation_circuit_failure_threshold
                        ),
                        circuit_open_duration=timedelta(
                            seconds=(settings.payment_truth_reconciliation_circuit_open_seconds),
                        ),
                        own_account_id=own_account_id,
                    )
                    if reconciliation.checked > 0:
                        LOGGER.info(
                            (
                                "Payment truth reconciliation checked=%d projected=%d "
                                "provider_calls=%d unavailable=%d deferred=%d exhausted=%d "
                                "synthetic_blocked=%d cooling_controls=%d "
                                "open_circuit_controls=%d exhausted_controls=%d "
                                "synthetic_blocked_controls=%d persistence_failures=%d "
                                "not_stored_controls=%d "
                                "circuit_opened=%s"
                            ),
                            reconciliation.checked,
                            reconciliation.projected,
                            reconciliation.provider_calls,
                            reconciliation.unavailable,
                            reconciliation.deferred,
                            reconciliation.exhausted,
                            reconciliation.synthetic_blocked,
                            reconciliation.cooling_down_controls,
                            reconciliation.open_circuit_controls,
                            reconciliation.exhausted_controls,
                            reconciliation.synthetic_blocked_controls,
                            reconciliation.persistence_failures,
                            reconciliation.not_stored_controls,
                            reconciliation.circuit_opened,
                        )
                    try:
                        missing = await find_missing_payments(
                            session_factory,
                            provider=(
                                order_provider if settings.missing_payment_lookup_enabled else None
                            ),
                            own_account_id=configured_account_id,
                            now=utc_now(),
                        )
                    except Exception:
                        # It only completes our records. Recovery goes on without it.
                        LOGGER.exception("The look for missing payments failed")
                        missing_payments_failed = True
                    if missing.asked or missing.given_up:
                        LOGGER.info(
                            "Payments that only a link names: asked=%d found=%d given_up=%d",
                            missing.asked,
                            missing.found,
                            missing.given_up,
                        )
                    verification = await verify_payment_lab_provider_evidence_batch(
                        session_factory,
                        provider=order_provider,
                        reference_time=utc_now(),
                        batch_size=settings.payment_lab_recovery_batch_size,
                        own_account_id=own_account_id,
                    )
                    if verification.projected > 0:
                        LOGGER.info(
                            "Payment Lab provider verification projected=%d checked=%d",
                            verification.projected,
                            verification.checked,
                        )
                try:
                    shops = await look_after_unnamed_shops(
                        session_factory, reference_time=utc_now()
                    )
                except Exception:
                    # The purchases stay held, so the round can go on without it.
                    LOGGER.exception("Purchases without a shop could not be looked at")
                    unnamed_shops_failed = True
                if shops.named or shops.given_to_person:
                    LOGGER.info(
                        "Purchases without a shop: named=%d cases_given_to_a_person=%d",
                        shops.named,
                        shops.given_to_person,
                    )
                result = await run_payment_lab_recovery_batch(
                    session_factory,
                    reference_time=utc_now(),
                    provider=provider,
                    investigator_budgets=investigator_budgets,
                    batch_size=settings.payment_lab_recovery_batch_size,
                    claim_timeout=claim_timeout,
                    approval_threshold_minor=(settings.recovery_approval_threshold_minor),
                    approval_window=timedelta(
                        seconds=settings.recovery_approval_ttl_seconds,
                    ),
                    planner_policy=planner_policy,
                )
                await record_changed_cases(
                    session_factory,
                    reference_time=utc_now(),
                    batch_size=settings.payment_lab_recovery_batch_size,
                    approval_threshold_minor=settings.recovery_approval_threshold_minor,
                    contact_hours=settings.contact_hours,
                )
                if settings.recovery_general_intake_enabled or original_order is not None:
                    intake = await run_failed_payment_recovery_batch(
                        session_factory,
                        reference_time=utc_now(),
                        provider=provider,
                        investigator_budgets=investigator_budgets,
                        batch_size=settings.payment_lab_recovery_batch_size,
                        settle_delay=timedelta(
                            seconds=settings.recovery_general_intake_settle_seconds,
                        ),
                        claim_timeout=claim_timeout,
                        approval_threshold_minor=settings.recovery_approval_threshold_minor,
                        approval_window=timedelta(
                            seconds=settings.recovery_approval_ttl_seconds,
                        ),
                        planner_policy=planner_policy,
                        contact_key=contact_key(settings),
                        lifecycle_policy=lifecycle_policy_of(settings),
                        contact_hours=settings.contact_hours,
                        original_order=original_order,
                        only_orders_of=only_orders_of,
                        intelligence=decision_intelligence(session_factory),
                    )
                    if intake.opened_case_ids or intake.planned_case_ids or intake.failed_ids:
                        LOGGER.info(
                            "Failed-payment intake opened=%d planned=%d failed=%d",
                            len(intake.opened_case_ids),
                            len(intake.planned_case_ids),
                            len(intake.failed_ids),
                        )
                # Last, so that a receipt shows what this pass decided.
                receipts = await issue_due_receipts(
                    session_factory,
                    reference_time=utc_now(),
                    batch_size=settings.payment_lab_recovery_batch_size,
                )
                if receipts.issued or receipts.failed:
                    LOGGER.info(
                        "Recovery receipts issued=%d unchanged=%d failed=%d",
                        receipts.issued,
                        receipts.unchanged,
                        receipts.failed,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                await heartbeat.record_failure(error)
                LOGGER.exception("Payment Lab recovery batch failed")

                if run_once:
                    raise

                await asyncio.sleep(
                    settings.payment_lab_recovery_poll_interval_seconds,
                )
                continue

            await heartbeat.record_success(
                {
                    "discovered": result.discovered,
                    "started": result.started,
                    "retryable_failures": result.retryable_failures,
                    "receipts_issued": receipts.issued,
                    "receipts_failed": receipts.failed,
                    "registered_orders_checked": registrations.checked,
                    "registered_orders_provider_calls": registrations.provider_calls,
                    "registered_orders_unavailable": registrations.unavailable,
                    "registered_orders_waiting_for_person": registrations.waiting_for_person,
                    "missing_payment_lookup_enabled": settings.missing_payment_lookup_enabled,
                    "missing_payments_failed": missing_payments_failed,
                    "unnamed_shops_failed": unnamed_shops_failed,
                    "unproven_shop_cases_given_to_person": shops.given_to_person,
                    "missing_payments_waiting": missing.waiting,
                    "missing_payments_given_up": missing.given_up_in_all,
                    "truth_reconciliation_enabled": order_provider is not None,
                    "truth_reconciliation_checked": (
                        reconciliation.checked if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_provider_calls": (
                        reconciliation.provider_calls if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_unavailable": (
                        reconciliation.unavailable if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_deferred": (
                        reconciliation.deferred if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_exhausted": (
                        reconciliation.exhausted if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_synthetic_blocked": (
                        reconciliation.synthetic_blocked if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_circuit_opened": (
                        reconciliation.circuit_opened if reconciliation is not None else False
                    ),
                    "truth_reconciliation_cooling_controls": (
                        reconciliation.cooling_down_controls if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_open_circuit_controls": (
                        reconciliation.open_circuit_controls if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_exhausted_controls": (
                        reconciliation.exhausted_controls if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_finished_controls": (
                        reconciliation.finished_controls if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_undecided_controls": (
                        reconciliation.undecided_controls if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_persistence_failures": (
                        reconciliation.persistence_failures if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_not_stored_controls": (
                        reconciliation.not_stored_controls if reconciliation is not None else 0
                    ),
                    "truth_reconciliation_synthetic_blocked_controls": (
                        reconciliation.synthetic_blocked_controls
                        if reconciliation is not None
                        else 0
                    ),
                },
            )

            if result.discovered > 0:
                log_batch_result(result)

            if run_once:
                return

            if result.discovered == 0:
                await asyncio.sleep(
                    settings.payment_lab_recovery_poll_interval_seconds,
                )
    finally:
        await heartbeat.stop()
        await asyncio.gather(close_redis(), close_database())
        LOGGER.info("Payment Lab recovery worker stopped")


def parse_run_once() -> bool:
    parser = argparse.ArgumentParser(
        description="Start bounded recovery for verified Payment Lab failures.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Process at most one Payment Lab recovery batch and exit.",
    )
    return bool(parser.parse_args().once)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    try:
        asyncio.run(run_payment_lab_recovery_worker(run_once=parse_run_once()))
    except KeyboardInterrupt:
        LOGGER.info("Payment Lab recovery worker interrupted")


if __name__ == "__main__":
    main()
