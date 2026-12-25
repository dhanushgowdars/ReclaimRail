"""One invented purchase with ReclaimRail and with another approach, from saved simulations.

Nothing here is stored in the database, played again or asked of Razorpay.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel, ConfigDict

from app.api.reviewer_access import require_reviewer_access
from app.evaluation.two_futures import (
    Order,
    Result,
    Rival,
    TwoFuturesError,
    UnknownScenarioError,
    list_scenarios,
    overview,
    scenario,
)

LOGGER = logging.getLogger(__name__)

router = APIRouter(
    prefix="/recovery/two-futures",
    tags=["two-futures-simulation"],
    dependencies=[Depends(require_reviewer_access)],
)
Against = Annotated[Rival, Query(description="The other approach. The default is the baseline.")]


class SimulationModel(BaseModel):
    """Every answer carries the label, so that a part of it cannot be taken for real evidence."""

    model_config = ConfigDict(extra="forbid")

    label: Literal["SIMULATION"]
    contract: str
    not_claimed: list[str]


class ApproachResponse(BaseModel):
    approach: str
    how_it_works: str
    totals: dict[str, int]


class OnlyOneSoldResponse(BaseModel):
    sold_by: str
    why_the_other_did_not: str
    purchases: int
    sales_minor: int


class ScenarioCounts(BaseModel):
    all: int
    better: int
    worse: int
    equal: int


class ComparisonResponse(BaseModel):
    against: Rival
    scenarios: ScenarioCounts
    # ReclaimRail minus the other approach, in paise.
    difference_minor: int
    difference_by_part_minor: dict[str, int]
    only_one_sold: list[OnlyOneSoldResponse]


class SourceResponse(BaseModel):
    experiment: str
    file: str
    declaration_sha256: str
    product_code_sha256: str
    measuring_code_sha256: str
    used: list[str]
    check: str


class OverviewResponse(SimulationModel):
    relevant_baseline: Rival
    purchases: int
    approaches: list[ApproachResponse]
    reclaimrail_waited_without_need: int
    comparisons: list[ComparisonResponse]
    assumptions: dict[str, object]
    sources: list[SourceResponse]
    saved_sha256: str


class ScenarioSummary(BaseModel):
    scenario_id: str
    against: Rival
    result: Result
    difference_minor: int
    amount_minor: int
    currency: str
    method: str
    error_reason: str
    failure_is_unclear: bool
    contact_allowed: bool
    reclaimrail_paid: bool
    other_paid: bool
    reclaimrail_waited_without_need: bool
    # Why the side that did not sell lost the sale. None when both or neither sold.
    why: str | None


class ScenarioListResponse(SimulationModel):
    against: Rival
    # Of the whole comparison, whatever the filter shows.
    all_scenarios: ScenarioCounts
    matching: int
    scenarios: list[ScenarioSummary]


class CircumstancesResponse(BaseModel):
    order_id: str
    payment_id: str
    amount_minor: int
    method: str
    error_code: str
    error_reason: str
    contact_allowed: bool
    minute_of_the_simulated_day: float


class HiddenResponse(BaseModel):
    kind_of_failure: str
    first_payment_succeeds_after_minutes: float | None
    customer_tries_again_after_minutes: float | None
    that_try_succeeds: bool | None
    customer_leaves_after_minutes: float
    goods_come_back_after_minutes: float | None


class TimelineEvent(BaseModel):
    minutes_after_failure: float
    event: str
    says: str
    details: dict[str, object]


class DerivedDecision(BaseModel):
    minutes_after_failure: float | None
    decision: str
    why: str
    # The logs hold no decision records, so each decision says what it was derived from.
    basis: Literal["rule_of_the_approach", "saved_log"]


class MessagesResponse(BaseModel):
    sent: int
    without_permission: int
    after_payment: int


class OutcomeResponse(BaseModel):
    paid: bool
    paid_through: str | None
    goods_returned: bool
    kept_minor: int


class DoublePaymentResponse(BaseModel):
    happened: int
    caused_by_recovery: int
    link_was_out_while_a_payment_could_still_succeed: bool


class ReviewResultResponse(BaseModel):
    task: str
    result: str


class HumanReviewResponse(BaseModel):
    tasks: int
    recorded_minutes: int
    results: list[ReviewResultResponse]


class FutureResponse(BaseModel):
    approach: str
    timeline: list[TimelineEvent]
    decisions: list[DerivedDecision]
    messages: MessagesResponse
    links_created: int
    outcome: OutcomeResponse
    double_payment: DoublePaymentResponse
    human_review: HumanReviewResponse
    costs_minor: dict[str, int]
    net_minor: int


class DifferenceResponse(BaseModel):
    net_minor: int
    parts_minor: dict[str, int]
    reasons: list[str]


class ScenarioResponse(SimulationModel, ScenarioSummary):
    circumstances: CircumstancesResponse
    known_only_to_the_simulation: HiddenResponse
    # ReclaimRail first, then the other approach.
    futures: list[FutureResponse]
    difference: DifferenceResponse
    assumptions: str
    sources: list[SourceResponse]


async def _read(question: Callable[[], dict[str, object]]) -> str:
    """The first question reads the saved files, which must not hold up other requests."""
    try:
        return json.dumps(await asyncio.to_thread(question))
    except UnknownScenarioError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Scenario not found") from error
    except TwoFuturesError as error:
        LOGGER.exception("The saved simulation cannot be used")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "The saved simulation is missing or was changed",
        ) from error


@router.get(
    "",
    response_model=OverviewResponse,
    summary="SIMULATION: all purchases with ReclaimRail and with each other approach",
)
async def get_overview() -> OverviewResponse:
    return OverviewResponse.model_validate_json(await _read(overview))


@router.get(
    "/scenarios",
    response_model=ScenarioListResponse,
    summary="SIMULATION: matched purchases, the ones where ReclaimRail does worse included",
)
async def get_scenarios(
    against: Against = Rival.SIMPLE_RULES,
    result: Annotated[Result | None, Query()] = None,
    unclear_failure: Annotated[bool | None, Query()] = None,
    waited_without_need: Annotated[bool | None, Query()] = None,
    order: Annotated[Order, Query()] = Order.AS_DRAWN,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ScenarioListResponse:
    return ScenarioListResponse.model_validate_json(
        await _read(
            lambda: list_scenarios(
                against,
                result=result,
                unclear_failure=unclear_failure,
                waited_without_need=waited_without_need,
                order=order,
                offset=offset,
                limit=limit,
            )
        )
    )


@router.get(
    "/scenarios/{scenario_id}",
    response_model=ScenarioResponse,
    summary="SIMULATION: both futures of one purchase, side by side",
)
async def get_scenario(
    scenario_id: Annotated[str, Path(max_length=64)],
    against: Against = Rival.SIMPLE_RULES,
) -> ScenarioResponse:
    return ScenarioResponse.model_validate_json(await _read(lambda: scenario(scenario_id, against)))
