"""What the outcome worker does beside the ledger: endings, late payments, notices, shadow looks.

Each job has its own transaction and its own time limit. One that fails is counted and shows in
the health of the worker; the other jobs go on. The ledger does not wait for any of them.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from time import monotonic
from typing import Final
from uuid import UUID

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models.approval_notice import ApprovalNoticeRecord
from app.db.models.recovery import RecoveryApproval, RecoveryApprovalStatus
from app.domain.exceptions.rules import ShadowAnswer
from app.integrations.resend.approval_notices import EmailNoticeTransport
from app.services.abandoned_checkout_service import look_for_abandoned_checkouts
from app.services.approval_notice_service import (
    OPEN_STATES,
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
from app.services.purchase_ending_service import PurchaseKey, look_for_late_payments
from app.services.purchase_report_store import StoredAbandoned, StoredReports

LOGGER = logging.getLogger("reclaimrail.shop-side-jobs")
Counts = Mapping[str, int]
SECONDS_FOR_A_JOB: Final = 30.0
# These read many rows, and nobody waits for them in the second.
SLOW_PAUSE: Final = 60.0
APPROVALS_A_ROUND: Final = 200
# Each may take ten seconds. A round has thirty, and what is cut off in the middle stays unclear.
EMAILS_A_ROUND: Final = 2


def notice_rules(settings: Settings) -> NoticeRules | None:
    """None while the switch is off. ``Settings`` refuses to start with a missing part."""
    key, page = settings.approval_notice_key, settings.approval_notice_page_url
    if not settings.approval_notices_enabled or key is None or page is None:
        return None
    return NoticeRules(key=key.get_secret_value(), page_url=page)


def notice_transport(settings: Settings) -> NoticeTransport:
    """The simulated one unless the settings name the other. ``Settings`` checked its values."""
    if settings.approval_notice_transport == "simulated":
        return SimulatedTransport()
    key = settings.approval_notice_email_key
    return EmailNoticeTransport(
        api_key=key.get_secret_value() if key is not None else "",
        server=settings.approval_notice_email_server or "",
        sender=settings.approval_notice_email_from or "",
        recipient=settings.approval_notice_email_to or "",
    )


class _EachAnswerAlone(StoredShadowAnswers):
    """An answer about a step holds a small lock on it. Kept one by one, nobody waits for a list."""

    def __init__(
        self, session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        super().__init__(session)
        self._sessions = session_factory

    async def save(self, answer: ShadowAnswer) -> bool:
        async with self._sessions.begin() as session:
            return await StoredShadowAnswers(session).save(answer)


@dataclass
class ShopSideJobs:
    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings
    clock: Callable[[], datetime]
    slow_pause: float = SLOW_PAUSE
    _slow_due_at: float = field(default=0.0, init=False)
    # The look for late payments goes through all reports in rounds.
    _late_after: PurchaseKey | None = field(default=None, init=False)
    # The numbers of the slow jobs stay until these run again. Otherwise the health of the worker
    # would show them, and that one of them fails, for one short round only.
    _slow_counts: dict[str, int] = field(default_factory=dict, init=False)
    # What the last round did, for the health of the worker.
    last: Counts = field(default_factory=dict, init=False)

    async def run_beside(self, *, pause: float) -> None:
        """Round after round until it is cancelled."""
        while True:
            try:
                self.last = await self.run()
            except Exception as error:
                self.last = {"side_jobs_failed": 1}
                LOGGER.error("The jobs beside could not run: %s", type(error).__name__)
            await asyncio.sleep(pause)

    async def run(self) -> dict[str, int]:
        on = self.settings
        counts = await self._each(
            ("endings", self._withdraw), ("late_payments", self._late_payments)
        )
        if monotonic() >= self._slow_due_at:
            self._slow_due_at = monotonic() + self.slow_pause
            self._slow_counts = await self._each(
                *((("exceptions", self._exceptions),) if on.exception_shadow_enabled else ()),
                *((("abandoned", self._abandoned),) if on.abandoned_checkout_enabled else ()),
                *((("new_notices", self._new_notices),) if on.approval_notices_enabled else ()),
            )
        if on.approval_notices_enabled:
            counts |= await self._each(("notices", self._due_notices))
        return self._slow_counts | counts

    @staticmethod
    async def _each(*jobs: tuple[str, Callable[[], Awaitable[Counts]]]) -> dict[str, int]:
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
                session, store=StoredReports(session), now=self.clock(), after=self._late_after
            )
        # Only now: what was not stored is looked at again.
        self._late_after = look.go_on_after
        return {"late_payments_opened": len(look.newly_open), "late_payments_unread": look.failed}

    async def _exceptions(self) -> Counts:
        async with self.session_factory() as session:
            queue = await look_at_waiting_steps(
                session,
                store=_EachAnswerAlone(session, self.session_factory),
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

    async def _approvals_to_look_at(self) -> Sequence[UUID]:
        """Those that wait, first the ones without a notice, and those that were decided or ran
        out while a notice was still open."""
        noticed = exists().where(
            ApprovalNoticeRecord.approval_id == RecoveryApproval.id,
            ApprovalNoticeRecord.state.in_([state.value for state in OPEN_STATES]),
        )
        waits = and_(
            RecoveryApproval.status == RecoveryApprovalStatus.PENDING.value,
            RecoveryApproval.expires_at > self.clock(),
        )
        async with self.session_factory() as session:
            return (
                await session.scalars(
                    select(RecoveryApproval.id)
                    .where(or_(waits, noticed))
                    # In any order behind the new ones, so that no end of the list is left out.
                    .order_by(
                        noticed,
                        case((noticed, func.random()), else_=0.0),
                        RecoveryApproval.expires_at,
                    )
                    .limit(APPROVALS_A_ROUND)
                )
            ).all()

    async def _new_notices(self) -> Counts:
        rules = notice_rules(self.settings)
        assert rules is not None
        store, failed = StoredNotices(self.session_factory), 0
        for approval_id in await self._approvals_to_look_at():
            try:
                await prepare_notice(
                    store, approval_id, ask=self.ask, rules=rules, now=self.clock()
                )
            except Exception as error:
                failed += 1
                LOGGER.error("No notice for %s: %s", approval_id, type(error).__name__)
        return {"notices_not_prepared": failed}

    async def _due_notices(self) -> Counts:
        rules = notice_rules(self.settings)
        assert rules is not None
        # A new one each round: the simulated transport keeps every message it gets.
        transport = notice_transport(self.settings)
        sent = await send_due_notices(
            StoredNotices(self.session_factory),
            transport=transport,
            ask=self.ask,
            rules=rules,
            clock=self.clock,
            at_most=20 if isinstance(transport, SimulatedTransport) else EMAILS_A_ROUND,
        )
        return {f"notices_{state.value}": number for state, number in sent.items()}
