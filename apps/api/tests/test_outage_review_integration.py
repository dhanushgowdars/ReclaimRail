"""One outage on one page: reading it, and nothing else."""

from uuid import uuid4

import httpx2
import pytest

from app.db.models.recovery import RecoveryApproval
from app.main import app
from app.services.outage_review_service import list_outages, load_outage_review
from tests.test_outage_resumption_integration import BAD, Outages, rail
from tests.test_purchase_recovery_integration import at, shop
from tests.test_recovery_safety_endpoints_integration import REVIEWER, client

__all__ = ["client", "rail", "shop"]
PATH = "/recovery/dashboard/outages"


@pytest.mark.asyncio
async def test_an_active_outage_shows_whom_it_holds_and_why(rail: Outages) -> None:
    case_id = await rail.case("a", 0)
    other = await rail.case("b", 0.1)
    result = await rail.see(0, BAD, account=rail.shop.account_id)
    assert result.incident_id is not None
    await rail.shop.replan(case_id, 7)
    # Another shop has the same trouble. Its page must not list the cases of this one.
    foreign = await rail.see(0, BAD, account=f"acc_other_{uuid4().hex}")
    assert foreign.incident_id is not None

    async with rail.shop.sessions() as session:
        review = await load_outage_review(session, incident_id=result.incident_id, now=at(8))
        listed = await list_outages(session, now=at(8), currency="inr", state="active", limit=100)
        elsewhere = await load_outage_review(session, incident_id=foreign.incident_id, now=at(8))

    assert {result.incident_id, foreign.incident_id} <= {item.id for item in listed}
    assert (review.outage.state, review.outage.pauses_recovery) == ("active", True)
    assert review.outage.label == "Measured from payments that Razorpay reported"
    assert [case.recovery_case_id for case in review.cases] == [case_id, other]
    first = review.cases[0]
    assert (first.intervention, first.hold, first.step) == ("pause_recovery", "outage", None)
    assert review.by_intervention == {"pause_recovery": 1, "not_decided": 1}
    assert (review.case_count, review.waiting_minor) == (2, 2 * first.amount_minor)
    assert [event.kind for event in review.history] == ["opened"]
    assert (elsewhere.case_count, elsewhere.cases) == (0, ())


@pytest.mark.asyncio
async def test_an_ended_outage_shows_the_steps_and_each_approval_alone(
    rail: Outages, client: httpx2.AsyncClient
) -> None:
    for number in range(3):
        await rail.case(f"c{number}", number / 10)
    incident_id = await rail.end()
    await rail.shop.replan(rail.cases[0], 17, approval_threshold_minor=1)

    assert (await client.get(f"{PATH}/{incident_id}")).status_code == 401
    answer = (await client.get(f"{PATH}/{incident_id}", headers=REVIEWER)).json()

    assert (answer["outage"]["state"], answer["outage"]["ended_because"]) == (
        "ended",
        "recovered_in_good_windows",
    )
    assert [(step["step"], step["cases"]) for step in answer["steps"]] == [(0, 2), (1, 1)]
    assert [case["step"] for case in answer["cases"]] == [0, 0, 1]
    assert [window["outcome"] for window in answer["windows"]] == ["incident", "normal", "normal"]
    assert answer["approvals_waiting"] == 1
    assert answer["cases"][0]["approval_id"]
    assert answer["can_be_approved_together"] is False

    async with rail.shop.sessions() as session:
        approval = await session.get_one(RecoveryApproval, answer["cases"][0]["approval_id"])
    assert (approval.status, approval.decided_at) == ("pending", None)
    ended = await client.get(PATH, params={"state": "ended", "limit": 100}, headers=REVIEWER)
    assert str(incident_id) in {item["id"] for item in ended.json()}


@pytest.mark.asyncio
async def test_an_unknown_outage_is_not_found(client: httpx2.AsyncClient) -> None:
    assert (await client.get(f"{PATH}/{uuid4()}", headers=REVIEWER)).status_code == 404
    assert (await client.get(PATH, params={"state": "x"}, headers=REVIEWER)).status_code == 422


def test_no_route_changes_several_cases_of_an_outage() -> None:
    methods = {
        method
        for path, operations in app.openapi()["paths"].items()
        if path.startswith(PATH)
        for method in operations
    }
    assert methods == {"get"}
