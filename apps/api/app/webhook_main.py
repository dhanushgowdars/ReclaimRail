import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext

from fastapi import FastAPI

from app.api.routes.collect_guard import router as collect_guard_router
from app.api.routes.customer_messages import merchant_router
from app.api.routes.order_registrations import merchant_orders_router
from app.api.routes.purchase_status import merchant_status_router
from app.api.routes.shop_letters import merchant_letters_router
from app.api.routes.webhooks import router as webhook_router
from app.core.cache import close_redis
from app.core.config import get_settings
from app.core.database import close_database


@asynccontextmanager
async def webhook_lifespan(application: FastAPI) -> AsyncIterator[None]:
    agents = application.state.guard_mcp
    try:
        async with agents.running() if agents is not None else nullcontext():
            yield
    finally:
        await asyncio.gather(
            close_database(),
            close_redis(),
        )


def create_webhook_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=f"{settings.app_name} Webhook Ingress",
        version=settings.app_version,
        description="Signed Razorpay webhooks, signed reports of shops and questions of agents.",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=webhook_lifespan,
    )
    application.include_router(webhook_router)
    application.include_router(merchant_router)
    application.include_router(merchant_orders_router)
    application.include_router(merchant_status_router)
    application.include_router(merchant_letters_router)
    application.include_router(collect_guard_router)
    application.state.guard_mcp = None
    if settings.collect_guard_mcp_enabled:
        # Loaded only now: this process takes the events of payments, and a package for agents
        # must not be able to slow down or stop its start while nobody uses it.
        from app.api.guard_mcp import guard_mcp, join

        application.state.guard_mcp = guard_mcp(settings)
        join(application, application.state.guard_mcp)
    return application


app = create_webhook_app()
