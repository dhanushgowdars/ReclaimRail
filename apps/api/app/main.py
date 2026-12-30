import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.approval_notices import router as approval_notices_router
from app.api.routes.collect_guard import router as collect_guard_router
from app.api.routes.customer_messages import merchant_router, operator_router
from app.api.routes.evaluations import router as evaluations_router
from app.api.routes.health import router as health_router
from app.api.routes.money_check import router as money_check_router
from app.api.routes.order_registrations import merchant_orders_router, order_operator_router
from app.api.routes.pay_addresses import router as pay_addresses_router
from app.api.routes.payment_lab import router as payment_lab_router
from app.api.routes.payment_lab_status import router as payment_lab_status_router
from app.api.routes.promises import router as promises_router
from app.api.routes.purchase_status import merchant_status_router
from app.api.routes.recovery_approvals import router as recovery_approvals_router
from app.api.routes.recovery_case_detail import router as recovery_case_detail_router
from app.api.routes.recovery_dashboard import router as recovery_dashboard_router
from app.api.routes.recovery_decisions import router as recovery_decisions_router
from app.api.routes.recovery_incidents import router as recovery_incidents_router
from app.api.routes.recovery_intelligence import router as recovery_intelligence_router
from app.api.routes.recovery_investigations import request_router as investigation_request_router
from app.api.routes.recovery_investigations import router as recovery_investigations_router
from app.api.routes.recovery_outages import router as recovery_outages_router
from app.api.routes.recovery_outcomes import router as recovery_outcomes_router
from app.api.routes.recovery_receipts import merchant_receipts_router
from app.api.routes.recovery_receipts import router as recovery_receipts_router
from app.api.routes.recovery_safety import router as recovery_safety_router
from app.api.routes.shop_events import router as shop_events_router
from app.api.routes.shop_letters import merchant_letters_router
from app.api.routes.two_futures import router as two_futures_router
from app.api.routes.webhooks import router as webhook_router
from app.core.cache import close_redis
from app.core.config import get_settings
from app.core.database import close_database


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await asyncio.gather(
            close_database(),
            close_redis(),
        )


def create_app() -> FastAPI:
    settings = get_settings()

    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Incident-aware, policy-bounded payment recovery orchestrator.",
        lifespan=lifespan,
    )

    # Local Next.js frontend may call the FastAPI recovery API during development.
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:3000",
            "http://localhost:3000",
        ],
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    application.include_router(health_router)
    application.include_router(payment_lab_router)
    application.include_router(payment_lab_status_router)
    application.include_router(recovery_dashboard_router)
    application.include_router(recovery_case_detail_router)
    application.include_router(recovery_investigations_router)
    application.include_router(investigation_request_router)
    application.include_router(recovery_decisions_router)
    application.include_router(recovery_intelligence_router)
    application.include_router(recovery_receipts_router)
    application.include_router(recovery_approvals_router)
    application.include_router(recovery_incidents_router)
    application.include_router(recovery_outages_router)
    application.include_router(recovery_outcomes_router)
    application.include_router(recovery_safety_router)
    application.include_router(money_check_router)
    application.include_router(merchant_router)
    application.include_router(pay_addresses_router)
    application.include_router(merchant_orders_router)
    application.include_router(merchant_receipts_router)
    application.include_router(merchant_status_router)
    application.include_router(merchant_letters_router)
    application.include_router(collect_guard_router)
    application.include_router(approval_notices_router)
    application.include_router(shop_events_router)
    application.include_router(promises_router)
    application.include_router(operator_router)
    application.include_router(order_operator_router)
    application.include_router(evaluations_router)
    application.include_router(two_futures_router)
    application.include_router(webhook_router)

    return application


app = create_app()
