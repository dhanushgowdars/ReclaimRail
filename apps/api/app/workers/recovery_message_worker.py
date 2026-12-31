import argparse
import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.cache import close_redis
from app.core.config import Settings, get_settings
from app.core.database import (
    close_database,
    get_session_factory,
)
from app.domain.customer_messages.ai_modes import AIMode
from app.domain.recovery import DEFAULT_REMINDER_POLICY
from app.integrations.razorpay.orders import create_razorpay_order_provider
from app.integrations.razorpay.payment_customers import (
    create_razorpay_payment_customer_provider,
)
from app.integrations.razorpay.payment_link_notifications import (
    create_razorpay_payment_link_notification_provider,
)
from app.integrations.razorpay.payment_links import create_razorpay_payment_link_provider
from app.integrations.razorpay.test_mode import why_razorpay_cannot_be_asked
from app.integrations.resend.recovery_email import (
    create_resend_recovery_email_provider,
)
from app.integrations.shop_messages import ShopMessenger
from app.services.awaited_readings import hold_what_is_still_to_be_read
from app.services.contact_permission_service import contact_key
from app.services.customer_message_ai_service import hand_over_abandoned_readings
from app.services.original_order_address import AddressLookResult, look_after_addresses
from app.services.original_order_service import original_order_limits, original_order_rules
from app.services.pre_contact_check import PreContactProviders
from app.services.recovery_message_batch import (
    RecoveryMessageBatchResult,
    run_recovery_message_batch,
)
from app.services.recovery_reminder_service import (
    RecoveryReminderBatchResult,
    ReminderProviders,
    run_recovery_reminder_batch,
)
from app.services.shop_delivery_service import (
    ShopDeliveryResult,
    ShopDeliveryTools,
    deliver_shop_messages,
)
from app.services.worker_supervision_service import (
    WorkerName,
    create_worker_heartbeat_reporter,
)

LOGGER = logging.getLogger(
    "reclaimrail.recovery-message-worker",
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def log_batch_result(
    result: RecoveryMessageBatchResult,
) -> None:
    LOGGER.info(
        (
            "Recovery message batch completed: "
            "discovered=%d succeeded=%d "
            "already_succeeded=%d policy_denied=%d "
            "retryable_failures=%d "
            "permanent_failures=%d skipped=%d"
        ),
        result.discovered,
        result.succeeded,
        result.already_succeeded,
        result.policy_denied,
        result.retryable_failures,
        result.permanent_failures,
        result.skipped,
    )

    for failure in result.failures:
        LOGGER.warning(
            ("Recovery message failed: action_id=%s error_type=%s retryable=%s"),
            failure.action_id,
            failure.error_type,
            failure.retryable,
        )


def _log_original_order(addresses: AddressLookResult, messages: ShopDeliveryResult) -> None:
    if addresses.closed or addresses.expired or addresses.given_to_person or addresses.failed:
        LOGGER.info(
            "Addresses: closed=%d expired=%d given_to_person=%d failed=%d",
            addresses.closed,
            addresses.expired,
            addresses.given_to_person,
            addresses.failed,
        )
    if messages.written or messages.confirmed or messages.repeated or messages.needs_person:
        LOGGER.info(
            "Messages to the shop: written=%d confirmed=%d repeated=%d needs_person=%d",
            messages.written,
            messages.confirmed,
            messages.repeated,
            messages.needs_person,
        )


async def hand_over(session_factory: async_sessionmaker[AsyncSession], settings: Settings) -> int:
    """What no model read in time goes to a person. Here too: the other worker may be gone.

    If this fails, contact with these customers goes on waiting, and everything else goes on.
    """
    if AIMode(settings.customer_message_ai_mode).adds_care:
        # Before anything is sent in this round, and if it fails nothing is.
        await hold_what_is_still_to_be_read(session_factory)
    try:
        return await hand_over_abandoned_readings(
            session_factory,
            now=utc_now(),
            pause_limit=timedelta(hours=settings.customer_message_pause_hours),
        )
    except Exception as error:
        LOGGER.error("Unread messages were not handed over: %s", type(error).__name__)
        return 0


async def run_recovery_message_worker(
    *,
    run_once: bool = False,
) -> None:
    settings = get_settings()

    customer_provider = create_razorpay_payment_customer_provider(
        settings,
    )
    notification_provider = create_razorpay_payment_link_notification_provider(
        settings,
    )
    link_provider = create_razorpay_payment_link_provider(settings)
    order_provider = create_razorpay_order_provider(settings)
    direct_email_provider = create_resend_recovery_email_provider(settings)
    demo_recipient = getattr(settings, "payment_lab_demo_email_recipient", None)
    direct_email_recipient = (
        demo_recipient.get_secret_value().strip() if demo_recipient is not None else None
    )

    if (
        customer_provider is None
        or notification_provider is None
        or link_provider is None
        or order_provider is None
    ):
        raise RuntimeError(
            why_razorpay_cannot_be_asked(settings, "the recovery message worker"),
        )

    session_factory = get_session_factory()
    heartbeat = create_worker_heartbeat_reporter(
        settings,
        worker_name=WorkerName.RECOVERY_MESSAGE,
    )

    claim_timeout = timedelta(
        seconds=settings.recovery_action_claim_timeout_seconds,
    )
    key = contact_key(settings)
    reminder_policy = DEFAULT_REMINDER_POLICY if settings.recovery_reminder_enabled else None
    payment_providers = PreContactProviders(links=link_provider, orders=order_provider)
    original_order = original_order_rules(settings)
    address_limits = original_order_limits(settings)
    shop_tools = (
        ShopDeliveryTools(
            rules=original_order,
            messenger=ShopMessenger(original_order.shop_url),
            providers=payment_providers,
            customers=customer_provider,
            contact_key=key,
            contact_hours=settings.contact_hours,
        )
        if original_order is not None
        else None
    )
    reminder_providers = ReminderProviders(
        links=link_provider,
        orders=order_provider,
        customers=customer_provider,
        notifications=notification_provider,
        direct_email=direct_email_provider,
        direct_email_recipient=direct_email_recipient,
    )

    LOGGER.info(
        (
            "Recovery message worker started: "
            "batch_size=%d "
            "claim_timeout_seconds=%d "
            "maximum_attempts=%d mode=%s"
        ),
        settings.recovery_action_batch_size,
        settings.recovery_action_claim_timeout_seconds,
        settings.recovery_action_max_attempts,
        "once" if run_once else "continuous",
    )

    await heartbeat.start()
    try:
        while True:
            try:
                handed_over = await hand_over(session_factory, settings)
                result = await run_recovery_message_batch(
                    session_factory,
                    customer_provider=customer_provider,
                    notification_provider=notification_provider,
                    payment_providers=payment_providers,
                    direct_email_provider=direct_email_provider,
                    direct_email_recipient=direct_email_recipient,
                    reference_time=utc_now(),
                    clock=utc_now,
                    batch_size=settings.recovery_action_batch_size,
                    claim_timeout=claim_timeout,
                    maximum_attempts=settings.recovery_action_max_attempts,
                    contact_key=key,
                    reminder_policy=reminder_policy,
                    contact_hours=settings.contact_hours,
                )
                reminders = RecoveryReminderBatchResult()
                if reminder_policy is not None:
                    reminders = await run_recovery_reminder_batch(
                        session_factory,
                        providers=reminder_providers,
                        reference_time=utc_now(),
                        clock=utc_now,
                        batch_size=settings.recovery_action_batch_size,
                        policy=reminder_policy,
                        contact_hours=settings.contact_hours,
                        contact_key=key,
                    )
                # Also while the switch is off: an address made before must still end.
                addresses = await look_after_addresses(
                    session_factory, now=utc_now(), limits=address_limits
                )
                shop_messages = ShopDeliveryResult()
                if shop_tools is not None:
                    shop_messages = await deliver_shop_messages(
                        session_factory,
                        tools=shop_tools,
                        clock=utc_now,
                        batch_size=settings.recovery_action_batch_size,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                await heartbeat.record_failure(error)
                LOGGER.exception(
                    "Recovery message batch failed",
                )

                if run_once:
                    raise

                await asyncio.sleep(
                    settings.recovery_action_poll_interval_seconds,
                )
                continue

            await heartbeat.record_success(
                {
                    "discovered": result.discovered,
                    "succeeded": result.succeeded,
                    "retryable_failures": result.retryable_failures,
                    "postponed": result.postponed,
                    "reminders_checked": reminders.checked,
                    "reminders_sent": reminders.sent,
                    "reminders_postponed": reminders.postponed,
                    "reminders_skipped": reminders.skipped,
                    "addresses_ended": addresses.closed + addresses.expired,
                    "addresses_given_to_person": addresses.given_to_person,
                    "addresses_failed": addresses.failed,
                    "shop_messages_confirmed": shop_messages.confirmed,
                    "shop_messages_repeated": shop_messages.repeated,
                    "shop_messages_needs_person": shop_messages.needs_person,
                    "shop_messages_failed": shop_messages.failed,
                    "readings_given_to_person": handed_over,
                },
            )

            if result.discovered > 0:
                log_batch_result(result)

            if reminders.checked > 0:
                LOGGER.info(
                    "Reminders: checked=%d sent=%d postponed=%d skipped=%d not_accepted=%d",
                    reminders.checked,
                    reminders.sent,
                    reminders.postponed,
                    reminders.skipped,
                    reminders.not_accepted,
                )

            _log_original_order(addresses, shop_messages)

            if run_once:
                return

            if result.discovered == 0:
                await asyncio.sleep(
                    settings.recovery_action_poll_interval_seconds,
                )
    finally:
        await heartbeat.stop()
        await asyncio.gather(close_redis(), close_database())

        LOGGER.info(
            "Recovery message worker stopped",
        )


def parse_run_once() -> bool:
    parser = argparse.ArgumentParser(
        description=("Send ReclaimRail policy-controlled recovery messages."),
    )

    parser.add_argument(
        "--once",
        action="store_true",
        help=("Process at most one recovery-message batch and exit."),
    )

    arguments = parser.parse_args()

    return bool(arguments.once)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    try:
        asyncio.run(
            run_recovery_message_worker(
                run_once=parse_run_once(),
            ),
        )
    except KeyboardInterrupt:
        LOGGER.info(
            "Recovery message worker interrupted",
        )


if __name__ == "__main__":
    main()
