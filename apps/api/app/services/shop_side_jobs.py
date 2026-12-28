"""What the outcome worker does beside the ledger: endings, late payments, notices, shadow looks.

Each job has its own transaction and its own time limit. One that fails is counted and shows in
the health of the worker; the ledger and the other jobs go on.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from time import monotonic
from typing import Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models.recovery import RecoveryApproval, RecoveryApprovalStatus
from app.services.abandoned_checkout_service import look_for_abandoned_checkouts
from app.services.approval_notice_service import (
    NoticeRules,
    NoticeTransport,
    Question,
    SimulatedTransport,
    load_question,
    prepare_notice,
    send_due_notices,
)
from app.services.approval_notice_store import StoredNotices, StoredShadowAnswers
from app.services.exception_queue_service import look_at_waiting_steps
from app.services.purchase_ending_effects import withdraw_reported_recoveries
from app.services.purchase_ending_service import look_for_late_payments
from app.services.purchase_report_store import StoredAbandoned, StoredReports

LOGGER = logging.getLogger("reclaimrail.shop-side-jobs")
Counts = Mapping[str, int]
SECONDS_FOR_A_JOB: Final = 30.0
# These read many rows, and nobody waits for them in the second.
SLOW_PAUSE: Final = 60.0
APPROVALS_A_ROUND: Final = 200


def notice_rules(settings: Settings) -> NoticeRules | None:
    """None while the switch is off. ``Settings`` refuses to start with a missing part."""
    key, page = settings.approval_notice_key, settings.approval_notice_page_url
    if not settings.approval_notices_enabled or key is None or page is None:
        return None
    return NoticeRules(key=key.get_secret_value(), page_url=page)


@dataclass
class ShopSideJobs:
    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings
    clock: Callable[[], datetime]
    # Nothing leaves this computer. A real one waits for the owner.
    transport: Callable[[], NoticeTransport] = SimulatedTransport
    slow_pause: float = SLOW_PAUSE
    _slow_due_at: float = field(default=0.0, init=False)

    async def run(self) -> dict[str, int]:
        jobs: list[tuple[str, Callable[[], Awaitable[Counts]]]] = [
            ("endings", self._withdraw),
            ("late_payments", self._late_payments),
        ]
        slow = monotonic() >= self._slow_due_at
        if slow:
            self._slow_due_at = monotonic() + self.slow_pause
            if self.settings.exception_shadow_enabled:
                jobs.append(("exceptions", self._exceptions))
            if self.settings.abandoned_checkout_enabled:
                jobs.append(("abandoned", self._abandoned))
        rules = notice_rules(self.settings)
        if rules is not None:
            jobs.append(("notices", lambda: self._notices(rules, prepare=slow)))
        counts: dict[str, int] = {}
        for name, job in jobs:
            try:
                async with asyncio.timeout(SECONDS_FOR_A_JOB):
                    counts |= await job()
            except Exception as error:
                counts[f"{name}_failed"] = 1
                # The type only: a database error may repeat stored values.
                LOGGER.error("The job %s failed: %s", name, type(error).__name__)
        return counts

    async def _withdraw(self) -> Counts:
        done = await withdraw_reported_recoveries(self.session_factory, now=self.clock())
        return {"endings_withdrawn": done.withdrawn, "endings_failed": done.failed}

    async def _late_payments(self) -> Counts:
        async with self.session_factory.begin() as session:
            look = await look_for_late_payments(
                session, store=StoredReports(session), now=self.clock()
            )
        return {"late_payments_opened": len(look.newly_open)}

    async def _exceptions(self) -> Counts:
        async with self.session_factory.begin() as session:
            queue = await look_at_waiting_steps(
                session,
                store=StoredShadowAnswers(session),
                now=self.clock(),
                limit_minor=self.settings.recovery_approval_threshold_minor,
            )
        return {
            "exception_steps": queue.counts.steps,
            "exceptions_incomplete": int(queue.incomplete),
        }

    async def _abandoned(self) -> Counts:
        async with self.session_factory.begin() as session:
            look = await look_for_abandoned_checkouts(
                session,
                store=StoredAbandoned(session),
                endings=StoredReports(session),
                after=timedelta(minutes=self.settings.abandoned_checkout_after_minutes),
                now=self.clock(),
            )
        return {"abandoned_noticed": len(look.newly_noticed)}

    async def ask(self, approval_id: UUID) -> Question | None:
        async with self.session_factory() as session:
            return await load_question(
                session,
                approval_id=approval_id,
                now=self.clock(),
                limit_minor=self.settings.recovery_approval_threshold_minor,
            )

    async def _notices(self, rules: NoticeRules, *, prepare: bool) -> Counts:
        store, failed = StoredNotices(self.session_factory), 0
        if prepare:
            async with self.session_factory() as session:
                waiting = (
                    await session.scalars(
                        select(RecoveryApproval.id)
                        .where(
                            RecoveryApproval.status == RecoveryApprovalStatus.PENDING.value,
                            RecoveryApproval.expires_at > self.clock(),
                        )
                        .order_by(RecoveryApproval.expires_at, RecoveryApproval.id)
                        .limit(APPROVALS_A_ROUND)
                    )
                ).all()
            for approval_id in waiting:
                try:
                    await prepare_notice(
                        store, approval_id, ask=self.ask, rules=rules, now=self.clock()
                    )
                except Exception as error:
                    failed += 1
                    LOGGER.error("No notice for %s: %s", approval_id, type(error).__name__)
        # A new one each round: the simulated transport keeps every message it gets.
        sent = await send_due_notices(
            store, transport=self.transport(), ask=self.ask, rules=rules, clock=self.clock
        )
        return {
            "notices_not_prepared": failed,
            **{f"notices_{state.value}": number for state, number in sent.items()},
        }
