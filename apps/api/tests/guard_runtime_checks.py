"""Only the checks at Razorpay of ``payment_lab_recovery_worker``, without its planning.

The invented agent of ``guard_runtime_world.py`` needs our own recovery to be down, and the checks
live in the same process. Run 1 missed them. No part of the product. Started like its workers.
"""

import asyncio
from datetime import UTC, datetime

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.integrations.razorpay.orders import create_razorpay_order_provider
from app.services.order_registration_service import check_registered_orders
from app.services.payment_truth_reconciliation import reconcile_payment_truth_batch


async def main() -> None:
    settings, sessions = get_settings(), get_session_factory()
    provider = create_razorpay_order_provider(settings)
    assert provider is not None
    size = settings.payment_lab_recovery_batch_size
    while True:
        await check_registered_orders(
            sessions,
            provider=provider,
            reference_time=datetime.now(UTC),
            own_account_id=settings.razorpay_account_id,
            batch_size=size,
        )
        await reconcile_payment_truth_batch(
            sessions, provider=provider, reference_time=datetime.now(UTC), batch_size=size
        )
        await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
