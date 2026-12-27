"""The two answers for people who check: a shop without data, no shop, an unknown case (A3)."""

from collections.abc import AsyncIterator
from uuid import uuid4

import httpx2
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.api.reviewer_access import require_reviewer_access
from app.core.config import Settings, get_settings
from app.core.database import get_database_session
from app.main import create_app


@pytest_asyncio.fixture
async def ask() -> AsyncIterator[tuple[httpx2.AsyncClient, Settings]]:
    configured = get_settings()
    if configured.database_url is None:
        pytest.skip("Database URL is not configured")
    engine = create_async_engine(configured.database_url.get_secret_value())
    application = create_app()
    settings = configured.model_copy(update={"razorpay_account_id": f"acc_{uuid4().hex[:12]}"})

    async def session() -> AsyncIterator[AsyncSession]:
        async with AsyncSession(engine) as opened:
            yield opened

    application.dependency_overrides[get_database_session] = session
    application.dependency_overrides[get_settings] = lambda: settings
    application.dependency_overrides[require_reviewer_access] = lambda: None
    transport = httpx2.ASGITransport(app=application)
    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, settings
    await engine.dispose()


@pytest.mark.asyncio
async def test_a_shop_without_data_gets_no_number_and_every_reason(
    ask: tuple[httpx2.AsyncClient, Settings],
) -> None:
    client, settings = ask
    answer = (await client.get("/recovery/dashboard/commercial-measurement")).json()
    assert answer["measurement"]["extra_money"] == []
    assert len(answer["blockers"]) == 4
    settings.razorpay_account_id = None
    refused = await client.get("/recovery/dashboard/commercial-measurement")
    assert (refused.status_code, refused.json()) == (409, {"detail": "No shop is set up"})


@pytest.mark.asyncio
async def test_the_looks_of_an_unknown_case_are_not_found(
    ask: tuple[httpx2.AsyncClient, Settings],
) -> None:
    client, _ = ask
    assert (await client.get(f"/recovery/dashboard/cases/{uuid4()}/looks")).status_code == 404
