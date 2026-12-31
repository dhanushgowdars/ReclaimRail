import json
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchasePaidSource, PurchaseStatus
from app.services import (
    payment_projector,
    purchase_service,
    recovery_action_batch,
    recovery_action_executor,
    recovery_approval_service,
    recovery_case_service,
    recovery_compensation_batch,
    recovery_compensation_service,
    recovery_incident_context,
    recovery_message_executor,
    recovery_outcome_batch,
    recovery_outcome_reconciler,
    recovery_plan_service,
)
from app.services.recovery_incident_context import Rail
from app.services.recovery_limits import PurchaseRecoveryLimits

# Measured in CI: the mean of the runs 52282468450 and 52282476946 of 28 December 2026. To
# `test_whole_runtime_integration.py` the 65 seconds of its newest test were added. A wrong or
# missing number makes a part longer. It never loses a test.
SECONDS_OF_FILES: dict[str, float] = json.loads(
    Path(__file__).with_name("seconds_of_test_files.json").read_text(encoding="utf-8")
)
SECONDS_OF_A_NEW_FILE = 15.0


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--part",
        default="1/1",
        help="Run one part of the test files, for example 2/4. All parts together run every test.",
    )


def files_of_part(files: Iterable[str], part: str) -> set[str]:
    """Every file is in exactly one part, and whole files stay together. The longest file goes
    first, each to the part with the least to do so far. The same files give the same parts."""
    number, _, count = part.partition("/")
    if not (number.isdecimal() and count.isdecimal() and 1 <= int(number) <= int(count)):
        raise pytest.UsageError(f"--part must look like 2/4, not {part!r}")
    seconds = {name: SECONDS_OF_FILES.get(name, SECONDS_OF_A_NEW_FILE) for name in set(files)}
    parts: list[list[str]] = [[] for _ in range(int(count))]
    for name in sorted(seconds, key=lambda name: (-seconds[name], name)):
        min(parts, key=lambda names: sum(seconds[other] for other in names)).append(name)
    return set(parts[int(number) - 1])


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    part = config.getoption("--part")
    chosen = files_of_part((item.path.name for item in items), part)
    config.hook.pytest_deselected(items=[item for item in items if item.path.name not in chosen])
    items[:] = [item for item in items if item.path.name in chosen]


def pytest_terminal_summary(terminalreporter: Any, config: pytest.Config) -> None:
    """What the files took here. The lines of a green CI run replace SECONDS_OF_FILES."""
    if config.getoption("--part") == "1/1":
        return
    seconds: dict[str, float] = {}
    for reports in terminalreporter.stats.values():
        for report in reports:
            if isinstance(report, pytest.TestReport):
                name = Path(report.location[0]).name
                seconds[name] = seconds.get(name, 0.0) + report.duration
    measured = {name: round(took, 1) for name, took in sorted(seconds.items())}
    terminalreporter.write_line(f"seconds of each file: {json.dumps(measured)}")


PURCHASE_LOCKING_MODULES = (
    payment_projector,
    recovery_action_executor,
    recovery_approval_service,
    recovery_case_service,
    recovery_compensation_service,
    recovery_message_executor,
    recovery_outcome_reconciler,
    recovery_plan_service,
)

# Lookups added for the whole purchase. A scripted mock session cannot answer them, so
# unit tests get the answer for an ordinary, unrestricted purchase. Their real behaviour
# is proven against PostgreSQL in the integration tests.
SCRIPTED_ANSWERS: tuple[tuple[Any, str, Any], ...] = (
    (recovery_plan_service, "load_purchase_recovery_limits", PurchaseRecoveryLimits()),
    (recovery_action_executor, "load_purchase_recovery_limits", PurchaseRecoveryLimits()),
    (recovery_message_executor, "load_purchase_recovery_limits", PurchaseRecoveryLimits()),
    (recovery_incident_context, "load_rail", Rail()),
    (recovery_plan_service, "load_approval_facts", {"purchase.status": "unpaid"}),
    (recovery_action_executor, "lock_action_approval", None),
    (recovery_action_executor, "razorpay_is_being_asked", False),
    (recovery_action_executor, "lock_against_other_agents", None),
    (recovery_message_executor, "lock_against_other_agents", None),
    (recovery_action_executor, "attach_recovery_link_order", None),
    (recovery_outcome_reconciler, "attach_recovery_link_order", None),
    (recovery_compensation_service, "attach_recovery_link_order", None),
    (recovery_approval_service, "_recheck_before_approving", True),
    (recovery_action_batch, "discover_due_link_search_ids", ()),
    (recovery_action_batch, "discover_due_original_order_actions", ()),
    (recovery_outcome_batch, "_note_check", None),
    (recovery_outcome_batch, "settle_original_order_credits", 0),
    (recovery_outcome_batch, "settle_recovery_refunds", 0),
    (recovery_compensation_batch, "discover_pending_purchase_joins", ()),
)


def _is_scripted(session: object) -> bool:
    """A mock session, or a factory that hands one out."""
    return isinstance(session, Mock) or type(session).__module__.startswith("test")


def _scripted(real: Callable[..., Awaitable[Any]], answer: Any) -> Callable[..., Awaitable[Any]]:
    async def call(session: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        return answer if _is_scripted(session) else await real(session, *args, **kwargs)

    return call


@pytest.fixture(autouse=True)
def configured_reviewer_access(monkeypatch: pytest.MonkeyPatch):
    """Give endpoint tests an explicit non-production reviewer credential."""

    monkeypatch.setenv("RECLAIMRAIL_REVIEWER_ACCESS_TOKEN", "reviewer-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def purchase_for_scripted_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer purchase lookups for unit tests whose session is a scripted mock.

    Tests with a real database session always use the real purchase service.
    """
    real_lock_purchase = purchase_service.lock_purchase_for_attempt
    real_lock_actions: Callable[..., Awaitable[None]] = (
        recovery_compensation_service.lock_actions_before_case
    )

    async def lock_purchase(
        session: AsyncSession,
        payment_attempt: PaymentAttempt,
        *,
        observed_at: datetime,
    ) -> Purchase:
        if not isinstance(session, Mock):
            return await real_lock_purchase(session, payment_attempt, observed_at=observed_at)
        purchase = Purchase(id=uuid4(), status=PurchaseStatus.UNPAID.value, version=0)
        if purchase_service.payment_attempt_succeeded(payment_attempt):
            purchase_service.record_purchase_success(
                purchase,
                source=PurchasePaidSource.CUSTOMER_PAYMENT,
                provider_payment_ids=(payment_attempt.provider_payment_id,),
                paid_at=observed_at,
            )
        return purchase

    async def lock_actions(session: AsyncSession, recovery_case_id: UUID) -> None:
        if not isinstance(session, Mock):
            await real_lock_actions(session, recovery_case_id)

    real_lock_payment = payment_projector.lock_payment_after_its_recovery

    async def lock_payment(
        session: AsyncSession,
        *,
        lock_payment: Callable[[], Awaitable[PaymentAttempt]],
        **which: Any,
    ) -> PaymentAttempt | None:
        if isinstance(session, Mock):
            return await lock_payment()
        return await real_lock_payment(session, lock_payment=lock_payment, **which)

    monkeypatch.setattr(payment_projector, "lock_payment_after_its_recovery", lock_payment)
    for module in PURCHASE_LOCKING_MODULES:
        monkeypatch.setattr(module, "lock_purchase_for_attempt", lock_purchase)
    monkeypatch.setattr(recovery_compensation_service, "lock_actions_before_case", lock_actions)

    for module, name, answer in SCRIPTED_ANSWERS:
        monkeypatch.setattr(module, name, _scripted(getattr(module, name), answer))
