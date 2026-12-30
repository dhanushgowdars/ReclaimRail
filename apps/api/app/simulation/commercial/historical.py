"""ReclaimRail as it was measured before: its real services, links, the 24-hour wait, no AI.

Nothing about recovery is decided here. Two things differ from the older adapter: messages keep the
contact hours, as the workers of the product do, and the person on duty is the one that all
strategies share, who can refuse, answer late or never answer.
Runs of this approach must follow one another in one process: the hours are set through the module.
"""

from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import Any, cast
from unittest.mock import patch
from uuid import UUID

from app.domain.recovery.contact_hours import ContactHoursPolicy
from app.services.recovery_approval_service import (
    RecoveryApprovalConflictError,
    RecoveryApprovalDecision,
    RecoveryApprovalStateError,
    decide_recovery_approval,
)
from app.services.recovery_message_batch import run_recovery_message_batch
from app.services.recovery_reminder_service import run_recovery_reminder_batch
from app.simulation import reclaimrail as adapter
from app.simulation.commercial.link_ends import links_that_end
from app.simulation.commercial.tools import Answer, CommercialTools
from app.simulation.tools import ShopTools
from app.simulation.world import moment


class _WorkIsCountedByTheTicket:
    """The older adapter books the work itself. Here the shared person has booked it already."""

    def __init__(self, tools: CommercialTools) -> None:
        self._tools = tools

    def __getattr__(self, name: str) -> Any:
        return getattr(self._tools, name)

    def person_works(self, payment_id: str, task: str, minutes: float) -> None:
        pass


@dataclass(slots=True)
class HistoricalReclaimRail(adapter.ReclaimRail):
    tickets: dict[UUID, str] = field(default_factory=dict)
    link_ends: dict[str, datetime | None] = field(default_factory=dict)

    async def start(self, tools: ShopTools) -> None:
        self._tools = cast(ShopTools, _WorkIsCountedByTheTicket(cast(CommercialTools, tools)))

    async def tick(self, now: float) -> None:
        hours = ContactHoursPolicy()
        with (
            links_that_end(self.link_ends),
            patch.object(
                adapter,
                "run_recovery_message_batch",
                partial(run_recovery_message_batch, contact_hours=hours),
            ),
            patch.object(
                adapter,
                "run_recovery_reminder_batch",
                partial(run_recovery_reminder_batch, contact_hours=hours),
            ),
        ):
            await adapter.ReclaimRail.tick(self, now)

    def _person_is_ready(self, question: UUID, payment_id: str, kind: str, now: float) -> bool:
        tools = cast(CommercialTools, self._tools)
        if question not in self.tickets:
            self.tickets[question] = tools.ask_person(
                tools.reference_of(payment_id), kind.replace(" ", "_")
            )
        return tools.person_answer(self.tickets[question]) is not Answer.WAITING

    async def _approve(self, approval_id: UUID, version: int, payment_id: str, now: float) -> None:
        tools = cast(CommercialTools, self._tools)
        yes = tools.person_answer(self.tickets[approval_id]) is Answer.YES
        try:
            async with self._sessions.begin() as session:
                await decide_recovery_approval(
                    session,
                    approval_id=approval_id,
                    decision=(
                        RecoveryApprovalDecision.APPROVE if yes else RecoveryApprovalDecision.REJECT
                    ),
                    reviewer_id="simulated-person",
                    reason="Simulated answer",
                    expected_version=version,
                    decided_at=moment(now),
                )
        except (RecoveryApprovalConflictError, RecoveryApprovalStateError):
            pass  # The facts changed while the person was deciding.
