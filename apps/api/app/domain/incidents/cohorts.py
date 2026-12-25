"""Who is affected: one customer, one bank, one method, or every method.

The same question is asked again without the group that failed most. If the rest looks normal, the
trouble belongs to that group alone. If too little is left to tell, the wider conclusion stays,
because a pause that is too wide costs time and a pause that is too narrow can charge twice.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from app.domain.incidents.detector import (
    BaselineProfile,
    IncidentDetectionDecision,
    IncidentDetectionOutcome,
    IncidentDetectorPolicy,
    IncidentScope,
    PaymentWindowMetrics,
    build_baseline_profile,
    detect_payment_degradation,
)
from app.domain.payments.failures import DEFAULT_FAILURE_POLICY

ALL_METHODS: Final = "all-methods"
LISTED: Final = 10


class OutageExtent(StrEnum):
    NONE = "no_outage"
    TOO_LITTLE_DATA = "too_little_data"
    # Many failures, but of too few customers, or normal without the one who failed most.
    INDIVIDUAL_CUSTOMERS = "individual_customers"
    ONE_SHOP = "one_shop"
    ONE_BANK = "one_bank"
    SOME_METHODS = "some_methods"
    WHOLE_METHOD = "whole_method"
    ALL_METHODS = "all_methods"


@dataclass(frozen=True, slots=True)
class PaymentOutcome:
    """The first answer about one payment."""

    occurred_at: datetime
    amount_minor: int
    failed: bool
    purchase: str
    method: str
    bank: str | None = None
    shop: str | None = None
    simulated: bool = False
    error_code: str | None = None
    error_reason: str | None = None


@dataclass(frozen=True, slots=True)
class CohortKey:
    scope: IncidentScope
    value: str
    shop: str | None = None
    simulated: bool = False

    @property
    def method(self) -> str | None:
        return None if self.scope is IncidentScope.GLOBAL else self.value.partition(":")[0]

    @property
    def bank(self) -> str | None:
        return self.value.partition(":")[2] if self.scope is IncidentScope.BANK else None


@dataclass(frozen=True)
class CohortFinding:
    key: CohortKey
    metrics: PaymentWindowMetrics
    baseline: BaselineProfile
    decision: IncidentDetectionDecision
    extent: OutageExtent
    # What was compared. Counts only: a finding about several shops names none of them.
    comparison: Mapping[str, object] = field(default_factory=dict)

    @property
    def is_outage(self) -> bool:
        return self.decision.outcome is IncidentDetectionOutcome.INCIDENT


@dataclass(frozen=True, slots=True)
class WindowPlan:
    end: datetime
    size: timedelta
    baseline_count: int

    @property
    def start(self) -> datetime:
        return self.end - self.size * (self.baseline_count + 1)

    def index(self, moment: datetime) -> int | None:
        if not self.start <= moment < self.end:
            return None
        return (moment - self.start) // self.size

    @property
    def current(self) -> int:
        return self.baseline_count


def _windows(
    outcomes: Iterable[PaymentOutcome], key: CohortKey, plan: WindowPlan
) -> list[PaymentWindowMetrics]:
    buckets: list[list[PaymentOutcome]] = [[] for _ in range(plan.baseline_count + 1)]
    for outcome in outcomes:
        index = plan.index(outcome.occurred_at)
        if index is not None:
            buckets[index].append(outcome)
    windows = []
    for index, bucket in enumerate(buckets):
        failed = [outcome for outcome in bucket if outcome.failed]
        windows.append(
            PaymentWindowMetrics(
                scope=key.scope,
                dimension_value=key.value,
                window_start=plan.start + index * plan.size,
                window_end=plan.start + (index + 1) * plan.size,
                total_attempts=len(bucket),
                failed_attempts=len(failed),
                total_amount_minor=sum(outcome.amount_minor for outcome in bucket),
                failed_amount_minor=sum(outcome.amount_minor for outcome in failed),
                failed_purchases=len({outcome.purchase for outcome in failed}),
                shop=key.shop,
                simulated=key.simulated,
            )
        )
    return windows


@dataclass(frozen=True)
class _Look:
    """One group of payments, judged by the detector."""

    outcomes: tuple[PaymentOutcome, ...]
    metrics: PaymentWindowMetrics
    baseline: BaselineProfile
    decision: IncidentDetectionDecision
    now: tuple[PaymentOutcome, ...]

    @property
    def outcome(self) -> IncidentDetectionOutcome:
        return self.decision.outcome

    @property
    def bad(self) -> bool:
        return self.outcome is IncidentDetectionOutcome.INCIDENT

    @property
    def normal(self) -> bool:
        return self.outcome is IncidentDetectionOutcome.NORMAL

    def counts(self, name: str) -> dict[str, object]:
        return {
            "group": name,
            "attempts": self.metrics.total_attempts,
            "failed": self.metrics.failed_attempts,
            "failed_purchases": self.metrics.failed_purchases,
            "failure_rate": round(self.metrics.failure_rate, 4),
            "usual_failure_rate": round(self.baseline.median_failure_rate, 4),
            "verdict": self.outcome.value,
        }


@dataclass(frozen=True)
class CohortComparer:
    outcomes: Sequence[PaymentOutcome]
    plan: WindowPlan
    policy: IncidentDetectorPolicy

    def _look(self, outcomes: Iterable[PaymentOutcome], key: CohortKey) -> _Look:
        kept = tuple(outcomes)
        windows = _windows(kept, key, self.plan)
        baseline = build_baseline_profile(windows[:-1])
        return _Look(
            outcomes=kept,
            metrics=windows[-1],
            baseline=baseline,
            decision=detect_payment_degradation(windows[-1], baseline, self.policy),
            now=tuple(o for o in kept if self.plan.index(o.occurred_at) == self.plan.current),
        )

    def _without(
        self, look: _Look, key: CohortKey, part: Callable[[PaymentOutcome], object], *left: object
    ) -> _Look:
        return self._look((o for o in look.outcomes if part(o) not in left), key)

    @staticmethod
    def _most_failures(look: _Look, part: Callable[[PaymentOutcome], object]) -> object:
        # The value breaks a tie, so that the same payments always give the same answer.
        counted = Counter(part(o) for o in look.now if o.failed)
        return max(counted, key=lambda item: (counted[item], str(item)))

    def _enough_elsewhere(self, look: _Look) -> bool:
        return (look.metrics.failed_purchases or 0) >= self.policy.minimum_failed_purchases and (
            look.metrics.failure_rate >= self.policy.minimum_failure_rate
        )

    def _judge(
        self, look: _Look, key: CohortKey, extent: OutageExtent
    ) -> tuple[_Look, OutageExtent, dict[str, object]]:
        """Take one customer and one shop out before believing an outage."""
        told: dict[str, object] = {"left_out": []}
        if look.bad:
            customer = self._most_failures(look, lambda o: o.purchase)
            rest = self._without(look, key, lambda o: o.purchase, customer)
            if rest.normal:
                return rest, OutageExtent.INDIVIDUAL_CUSTOMERS, {"left_out": ["one_customer"]}
            shops = {o.shop for o in look.now}
            if key.shop is None and len(shops) > 1:
                shop = self._most_failures(look, lambda o: o.shop)
                rest = self._without(look, key, lambda o: o.shop, shop)
                told["shops_compared"] = len(shops)
                if not self._enough_elsewhere(rest):
                    # That shop has a finding of its own. The others are not paused for it.
                    left = {**told, "left_out": ["one_shop"]}
                    return _not_an_outage(rest), OutageExtent.ONE_SHOP, left
            return look, extent, told
        if look.normal:
            return look, OutageExtent.NONE, told
        few = (look.metrics.failed_purchases or 0) < self.policy.minimum_failed_purchases
        if few and look.metrics.failed_attempts >= self.policy.minimum_failed_attempts:
            return look, OutageExtent.INDIVIDUAL_CUSTOMERS, told
        return look, OutageExtent.TOO_LITTLE_DATA, told

    def _finding(
        self, look: _Look, key: CohortKey, extent: OutageExtent, comparison: Mapping[str, object]
    ) -> CohortFinding:
        return CohortFinding(
            key=key,
            metrics=look.metrics,
            baseline=look.baseline,
            decision=look.decision,
            extent=extent,
            comparison={"extent": extent.value, **comparison, **_failures(look.now)},
        )

    def _method(
        self, outcomes: Sequence[PaymentOutcome], key: CohortKey, watched: Collection[CohortKey]
    ) -> tuple[_Look, list[CohortFinding]]:
        """One method and its banks. Returns the method as judged, and every conclusion."""
        whole = self._look(outcomes, key)
        names = sorted({o.bank for o in whole.now if o.bank is not None})
        names += sorted(
            other.bank
            for other in watched
            if other.bank is not None
            and other.bank not in names
            and other.method == key.value
            and (other.shop, other.simulated) == (key.shop, key.simulated)
        )
        banks: dict[str, tuple[CohortKey, _Look]] = {}
        for name in names:
            bank_key = replace(key, scope=IncidentScope.BANK, value=f"{key.value}:{name}")
            banks[name] = (bank_key, self._look((o for o in outcomes if o.bank == name), bank_key))
        table = [look.counts(name) for name, (_, look) in banks.items()]
        table.sort(key=lambda row: (-int(str(row["failed"])), str(row["group"])))
        without_bank = sum(o.bank is None for o in whole.now)

        judged, extent, told = self._judge(whole, key, OutageExtent.WHOLE_METHOD)
        bad = [name for name, (_, look) in banks.items() if look.bad]
        if judged.bad and bad:
            rest = self._without(judged, key, lambda o: o.bank, *bad)
            if rest.normal:
                judged, extent = rest, OutageExtent.ONE_BANK
                told = {**told, "left_out": ["the_banks_that_fail"]}
            else:
                told["rest_of_the_method"] = rest.counts("other_banks")
        told |= {"banks": table[:LISTED], "attempts_without_a_bank": without_bank}
        findings = [self._finding(judged, key, extent, told)]
        for name, (bank_key, look) in banks.items():
            # While the whole method is out, a record for each bank would only repeat it.
            if bank_key in watched or (look.bad and not judged.bad):
                seen, reach, why = self._judge(look, bank_key, OutageExtent.ONE_BANK)
                others = self._look((o for o in outcomes if o.bank != name), key)
                why["rest_of_the_method"] = others.counts("other_banks")
                findings.append(self._finding(seen, bank_key, reach, why))
        return judged, findings

    def _every_method(
        self,
        outcomes: Sequence[PaymentOutcome],
        key: CohortKey,
        methods: Mapping[str, _Look],
    ) -> CohortFinding:
        look = self._look(outcomes, key)
        table = [look.counts(name) for name, look in sorted(methods.items())]
        judged, extent, told = self._judge(look, key, OutageExtent.ALL_METHODS)
        told["methods"] = table
        if judged.bad:
            if any(method.normal for method in methods.values()):
                # Contradicting evidence: one method works, so it is not everything.
                judged, extent = _not_an_outage(judged, normal=True), OutageExtent.SOME_METHODS
            else:
                most = self._most_failures(judged, lambda o: o.method)
                rest = self._without(judged, key, lambda o: o.method, most)
                if not self._enough_elsewhere(rest):
                    judged, extent = _not_an_outage(judged), OutageExtent.TOO_LITTLE_DATA
        return self._finding(judged, key, extent, told)

    def compare(self, watched: Collection[CohortKey] = ()) -> tuple[CohortFinding, ...]:
        """Judge every group with payments in the newest window, and every group in ``watched``.

        A known outage is watched even when nobody pays any more: silence must be on record too.
        """
        findings: list[CohortFinding] = []
        views: dict[tuple[str | None, bool], list[PaymentOutcome]] = defaultdict(list)
        shops: dict[bool, set[str | None]] = defaultdict(set)
        for outcome in self.outcomes:
            shops[outcome.simulated].add(outcome.shop)
            if outcome.shop is not None:
                views[outcome.shop, outcome.simulated].append(outcome)
        for simulated, known in shops.items():
            # One shop alone says nothing about the others.
            if len(known) > 1 or None in known:
                views[None, simulated] = [o for o in self.outcomes if o.simulated is simulated]
        for watch in watched:
            shared = [o for o in self.outcomes if o.simulated is watch.simulated]
            views.setdefault((watch.shop, watch.simulated), shared if watch.shop is None else [])

        for (shop, simulated), outcomes in sorted(
            views.items(), key=lambda item: (item[0][0] or "", item[0][1])
        ):
            mine = [key for key in watched if (key.shop, key.simulated) == (shop, simulated)]
            by_method: dict[str, list[PaymentOutcome]] = defaultdict(list)
            for outcome in outcomes:
                by_method[outcome.method].append(outcome)
            wanted = {
                o.method for o in outcomes if self.plan.index(o.occurred_at) == self.plan.current
            } | {key.method for key in mine if key.method is not None}
            looks: dict[str, _Look] = {}
            for method in sorted(wanted):
                key = CohortKey(IncidentScope.PAYMENT_METHOD, method, shop, simulated)
                looks[method], found = self._method(by_method[method], key, mine)
                findings += found
            everything = CohortKey(IncidentScope.GLOBAL, ALL_METHODS, shop, simulated)
            if looks:
                finding = self._every_method(outcomes, everything, looks)
                if finding.is_outage or everything in mine:
                    findings.append(finding)
            elif everything in mine:
                findings.append(self._every_method(outcomes, everything, {}))
        return tuple(findings)


def _not_an_outage(look: _Look, *, normal: bool = False) -> _Look:
    """The numbers stay as they were counted. Only the conclusion is not drawn."""
    if not look.bad:
        return look
    outcome = (
        IncidentDetectionOutcome.NORMAL if normal else IncidentDetectionOutcome.INSUFFICIENT_DATA
    )
    return replace(
        look, decision=replace(look.decision, outcome=outcome, severity=None, reason_codes=())
    )


def _failures(outcomes: Sequence[PaymentOutcome]) -> dict[str, object]:
    """How the failures were explained. Shown to people; no conclusion is drawn from it.

    Whether Razorpay fills these fields reliably is not proven in Test Mode yet, so a window full
    of "wrong PIN" still counts as an outage when its numbers say so.
    """
    failed = [o for o in outcomes if o.failed]
    kinds = Counter(
        DEFAULT_FAILURE_POLICY.classify(
            error_code=o.error_code, error_reason=o.error_reason, method=o.method
        ).value
        for o in failed
    )
    reasons = Counter((o.error_reason or o.error_code or "not_given").casefold() for o in failed)
    return {
        "failure_reasons": [
            {"reason": reason, "failed": count}
            for reason, count in sorted(reasons.items(), key=lambda item: (-item[1], item[0]))[
                :LISTED
            ]
        ],
        "failure_kinds": dict(sorted(kinds.items())),
    }
