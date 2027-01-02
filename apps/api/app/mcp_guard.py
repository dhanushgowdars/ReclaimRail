"""The four read-only tools for agents that speak MCP. Without the package ``mcp``.

``GuardTools`` belongs to one shop: whoever starts the server fixes the shop, and no argument of a
tool can name another. ``TOOLS`` describes each tool in the form the package wants, so the runtime
part only has to register them. A tool never raises for a missing record: an agent reads "wait" or
"not available" more safely than an error.
"""

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.routes.collect_guard import CollectAnswer, CollectQuestion, wrong_fields
from app.domain.guard.verdict import was_refunded
from app.domain.purchase_investigation.facts import ORDER_VISIBILITY, PaymentStatus
from app.services.blind_messages import receipt_waits
from app.services.collect_guard_service import (
    Clock,
    CollectGuard,
    FactsSource,
    PurchaseName,
    QuestionConflictError,
    UnknownPurchaseError,
    find_purchase_id,
    read_only,
)
from app.services.payment_intelligence import load_diagnosis_evidence
from app.services.recovery_receipt_service import load_receipt

Result = dict[str, object]


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PurchaseArguments(_Arguments):
    order_id: str | None = Field(default=None, pattern=r"^order_[A-Za-z0-9_]{1,120}$")
    purchase_number: str | None = Field(default=None, pattern=r"^[^\x00-\x1f]{1,200}$")

    @model_validator(mode="after")
    def names_one_purchase(self) -> "PurchaseArguments":
        if (self.order_id is None) == (self.purchase_number is None):
            raise ValueError("Name the purchase by order_id or by purchase_number")
        return self

    @property
    def name(self) -> PurchaseName:
        return PurchaseName(self.order_id, self.purchase_number)


class ReceiptArguments(_Arguments):
    receipt_id: UUID


@dataclass(frozen=True, slots=True)
class ToolDescription:
    name: str
    description: str
    arguments: type[BaseModel]

    @property
    def input_schema(self) -> dict[str, object]:
        return self.arguments.model_json_schema()

    @property
    def annotations(self) -> dict[str, bool]:
        """In the words of MCP."""
        return {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}


TOOLS: Final = (
    ToolDescription(
        "may_i_collect",
        "Ask before you charge a customer or send a payment link or reminder. The answer is allow, "
        "wait or deny and ends after 120 seconds. Act only on allow, before valid_until, and only "
        "on the order in safe_route. On wait ask again at try_again_at. On deny do nothing. The "
        "same question_id repeats an answer until valid_until; every new question needs a new one.",
        CollectQuestion,
    ),
    ToolDescription(
        "get_purchase_truth",
        "What is known about the payments of one purchase. It is no permission to collect.",
        PurchaseArguments,
    ),
    ToolDescription(
        "explain_failure",
        "Why the payment of one purchase failed, as far as the records show it. 'unknown' is an "
        "answer. It is no permission to collect.",
        PurchaseArguments,
    ),
    ToolDescription(
        "get_recovery_receipt",
        "One receipt of a recovery with its hash. A newer version may exist: see newest_version.",
        ReceiptArguments,
    ),
)


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


def _unavailable(reason: str) -> Result:
    return {"available": False, "reason": reason}


class GuardTools:
    def __init__(
        self,
        account_id: str,
        *,
        guard: CollectGuard,
        facts: FactsSource,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Clock,
    ) -> None:
        if not account_id.strip():
            raise ValueError("The tools belong to one shop")
        self._account_id, self._guard, self._facts = account_id, guard, facts
        self._sessions, self._clock = session_factory, clock

    async def call(self, name: str, arguments: Mapping[str, object] | None = None) -> Result:
        """The one entry for a server. It answers in plain JSON values."""
        tool = next((item for item in TOOLS if item.name == name), None)
        if tool is None:
            return _unavailable("no_such_tool")
        try:
            asked = tool.arguments.model_validate({} if arguments is None else arguments)
        except ValidationError as error:
            return _unavailable(f"not_a_valid_question: {wrong_fields(error, tool.arguments)}")
        try:
            if isinstance(asked, CollectQuestion):
                return await self.may_i_collect(asked)
            if isinstance(asked, ReceiptArguments):
                return await self.get_recovery_receipt(asked)
            assert isinstance(asked, PurchaseArguments)
            if name == "explain_failure":
                return await self.explain_failure(asked)
            return await self.get_purchase_truth(asked)
        except UnknownPurchaseError:
            return _unavailable("purchase_not_known")
        except QuestionConflictError:
            return _unavailable("question_id_was_used_for_another_question")
        except Exception:
            # Nothing of the error is given away. The agent learns that it does not know.
            return _unavailable("records_cannot_be_read")

    async def may_i_collect(self, asked: CollectQuestion) -> Result:
        answer = await self._guard.ask(asked.of(self._account_id))
        return CollectAnswer.of(answer).model_dump(mode="json")

    async def get_purchase_truth(self, asked: PurchaseArguments) -> Result:
        facts = await self._facts.load(self._account_id, asked.name, channel=None)
        states = {item.status for item in facts.payments}
        if was_refunded(states):
            says = "refunded"
        elif facts.marked_paid or PaymentStatus.CAPTURED in states:
            says = "paid"
        elif states == {PaymentStatus.FAILED}:
            # Never "not paid": the customer may have paid on an order that we do not know.
            says = "every_known_payment_failed"
        else:
            says = "not_decided"
        return {
            "available": True,
            "purchase": says,
            "truth_version": facts.truth_version,
            "facts_digest": facts.digest,
            "read_at": _iso(facts.as_of),
            "visibility": ORDER_VISIBILITY,
            "amount_minor": facts.amount_minor,
            "currency": facts.currency,
            "payments": [
                {
                    "payment_id": item.payment_id,
                    "order_id": item.order_id,
                    "status": item.status.value,
                    "truth_version": item.truth_version,
                    "last_verified_at": _iso(item.last_verified_at),
                }
                for item in facts.payments
            ],
            "permission_to_collect": "ask may_i_collect",
        }

    async def explain_failure(self, asked: PurchaseArguments) -> Result:
        async with self._sessions() as session:
            await read_only(session)
            purchase_id = await find_purchase_id(
                session, account_id=self._account_id, purchase=asked.name
            )
            found = await load_diagnosis_evidence(
                session, purchase_id=purchase_id, as_of=self._clock()
            )
        if found is None:
            return _unavailable("not_diagnosed_yet")
        if not found.current:
            # Something changed since. An old reason is not passed on as today's.
            return _unavailable("facts_changed_since_the_last_diagnosis")
        return {
            "available": True,
            "answer": found.answer.value,
            "reason": found.reason.value,
            "causes": [item.value for item in found.causes],
            "favoured": found.favoured.value if found.favoured is not None else None,
            "facts": [asdict(item) for item in found.facts],
            "missing": [item.value for item in found.gaps],
            "as_of": _iso(found.as_of),
            "simulated": found.simulated,
            "rules_version": found.rules_version,
        }

    async def get_recovery_receipt(self, asked: ReceiptArguments) -> Result:
        async with self._sessions() as session:
            await read_only(session)
            receipt = await load_receipt(
                session, receipt_id=asked.receipt_id, account_id=self._account_id
            )
            waits = receipt is not None and await receipt_waits(session, receipt.id)
        if receipt is None:
            return _unavailable("receipt_not_found")
        if waits:
            return _unavailable("a_person_decides_about_a_message_first")
        return {
            "available": True,
            "receipt_id": str(receipt.id),
            "receipt_number": receipt.receipt_number,
            "kind": receipt.kind,
            "stage": receipt.stage,
            "missing": list(receipt.missing),
            "issued_at": _iso(receipt.issued_at),
            "document_sha256": receipt.document_sha256,
            "newest_version": receipt.superseded_at is None,
            # Read, not checked. The shop's own address for receipts checks the hashes.
            "verified_now": False,
            "document": receipt.document,
        }
