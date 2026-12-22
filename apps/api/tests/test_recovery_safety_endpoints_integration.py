"""The safety endpoints, over HTTP and against PostgreSQL."""

from collections.abc import AsyncIterator
from uuid import uuid4

import httpx2
import pytest
import pytest_asyncio

from app.core.config import get_settings
from app.core.database import close_database, get_database_session
from app.main import app
from tests.test_purchase_recovery_integration import AMOUNT, Shop, shop
from tests.test_safe_core_integration import lose_answer, run_worker, waiting_for_approval

__all__ = ["shop"]

REVIEWER = {"X-ReclaimRail-Reviewer-Token": "reviewer-secret"}
OPERATOR = {"X-ReclaimRail-Operator-Token": "operator-secret"}
WHO = {"operator_id": "operator-1", "reason": "Checked by hand"}


@pytest_asyncio.fixture
async def client(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx2.AsyncClient]:
    monkeypatch.setenv("RECLAIMRAIL_RECOVERY_OPERATOR_ACCESS_TOKEN", "operator-secret")
    get_settings.cache_clear()

    async def session() -> AsyncIterator[object]:
        async with shop.sessions() as database_session:
            yield database_session

    app.dependency_overrides[get_database_session] = session
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http
    app.dependency_overrides.clear()
    get_settings.cache_clear()
    await close_database()


@pytest.mark.asyncio
async def test_every_safety_endpoint_needs_the_right_token(client: httpx2.AsyncClient) -> None:
    some_id = uuid4()
    for path in (
        "/recovery/stops",
        f"/recovery/dashboard/cases/{some_id}/purchase",
        "/recovery/dashboard/ledger?entry=recovered",
    ):
        assert (await client.get(path)).status_code == 401
    for path, body in (
        ("/recovery/stops", WHO),
        (f"/recovery/stops/{some_id}/release", WHO),
        (
            f"/recovery/actions/{some_id}/unconfirmed-link",
            WHO | {"decision": "confirm_no_link"},
        ),
    ):
        for headers in ({}, REVIEWER, {"X-ReclaimRail-Operator-Token": "wrong"}):
            assert (await client.post(path, json=body, headers=headers)).status_code in {401, 403}


@pytest.mark.asyncio
async def test_a_stop_can_be_set_seen_and_released_once(
    client: httpx2.AsyncClient, shop: Shop
) -> None:
    body = WHO | {"account_id": shop.account_id}
    created = await client.post("/recovery/stops", json=body, headers=OPERATOR)
    assert created.status_code == 201, created.text
    stop = created.json()
    assert (stop["scope"], stop["account_id"]) == ("account", shop.account_id)
    again = await client.post("/recovery/stops", json=body, headers=OPERATOR)
    assert again.status_code == 409

    listed = (await client.get("/recovery/stops", headers=REVIEWER)).json()["stops"]
    assert stop["stop_id"] in {item["stop_id"] for item in listed}

    release = f"/recovery/stops/{stop['stop_id']}/release"
    assert (await client.post(release, json=WHO, headers=OPERATOR)).json()["released_at"]
    assert (await client.post(release, json=WHO, headers=OPERATOR)).status_code == 409
    missing = await client.post(f"/recovery/stops/{uuid4()}/release", json=WHO, headers=OPERATOR)
    assert missing.status_code == 404
    blank = await client.post("/recovery/stops", json=body | {"reason": "    "}, headers=OPERATOR)
    assert blank.status_code == 422


@pytest.mark.asyncio
async def test_case_page_data_shows_every_attempt_and_the_approval(
    client: httpx2.AsyncClient, shop: Shop
) -> None:
    case_id, action_id = await waiting_for_approval(shop)
    await shop.webhook("b", "failed", 2.5)

    response = await client.get(f"/recovery/dashboard/cases/{case_id}/purchase", headers=REVIEWER)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["status"], body["amount_minor"], body["order_count"]) == ("unpaid", AMOUNT, 1)
    assert [item["provider_payment_id"] for item in body["attempts"]] == [
        shop.payment_id("a"),
        shop.payment_id("b"),
    ]
    assert [item["started_recovery"] for item in body["attempts"]] == [True, False]
    (approval,) = body["approvals"]
    assert approval["recovery_action_id"] == str(action_id)
    assert approval["usable"] is False
    assert approval["not_usable_reason"]
    missing = await client.get(f"/recovery/dashboard/cases/{uuid4()}/purchase", headers=REVIEWER)
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_person_decides_about_an_unconfirmed_link(
    client: httpx2.AsyncClient, shop: Shop
) -> None:
    case_id, action_id = await lose_answer(shop, link_was_created=False)
    path = f"/recovery/actions/{action_id}/unconfirmed-link"
    body = WHO | {"decision": "confirm_no_link"}
    assert (await client.post(path, json=body, headers=OPERATOR)).status_code == 409
    for minute in (4, 10, 30):
        await run_worker(shop, minute)
    view = await client.get(f"/recovery/dashboard/cases/{case_id}/purchase", headers=REVIEWER)
    link = view.json()["unconfirmed_link"]
    assert (link["empty_searches"], link["needs_person"]) == (3, True)

    decided = await client.post(path, json=body, headers=OPERATOR)

    assert (decided.status_code, decided.json()["status"]) == (200, "failed")
    assert (await client.post(path, json=body, headers=OPERATOR)).status_code == 409
    missing = f"/recovery/actions/{uuid4()}/unconfirmed-link"
    assert (await client.post(missing, json=body, headers=OPERATOR)).status_code == 404


@pytest.mark.asyncio
async def test_approving_changed_facts_answers_with_a_conflict(
    client: httpx2.AsyncClient, shop: Shop
) -> None:
    _, action_id = await waiting_for_approval(shop)
    await shop.webhook("b", "captured", 2.5)
    listed = (await client.get("/recovery/approvals", headers=OPERATOR)).json()["approvals"]
    (approval,) = [item for item in listed if item["recovery_action_id"] == str(action_id)]

    response = await client.post(
        f"/recovery/approvals/{approval['approval_id']}/decision",
        json={
            "decision": "approve",
            "reviewer_id": "reviewer-1",
            "reason": "Looks fine",
            "expected_version": approval["version"],
        },
        headers=OPERATOR,
    )

    assert response.status_code == 409, response.text
    assert (await shop.action(action_id)).status == "cancelled"
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_each_ledger_total_opens_to_its_purchases(
    client: httpx2.AsyncClient, shop: Shop
) -> None:
    case_id, action_id = await shop.case_with_link()
    shop.links.pay(shop.payment_id("link"))
    await shop.reconcile(case_id, action_id, 5)

    response = await client.get(
        "/recovery/dashboard/ledger?entry=recovered&limit=100", headers=REVIEWER
    )

    mine = [i for i in response.json()["items"] if i["recovery_case_id"] == str(case_id)]
    assert [item["amount_minor"] for item in mine] == [AMOUNT]
    bad = await client.get("/recovery/dashboard/ledger?entry=guess", headers=REVIEWER)
    assert bad.status_code == 422
