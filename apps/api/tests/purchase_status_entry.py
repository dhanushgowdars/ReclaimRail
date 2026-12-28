"""The entry for `POST /merchant/purchase-status`, as batch A4 has to build it. For tests only.

It is no part of the product. The signature is checked by the product's own code, and the reports go
to the store in memory. It shows that the sample shop and the service understand each other.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Response
from pydantic import SecretStr

from app.api.routes.customer_messages import signed_shop_body
from app.core.config import Settings, get_settings
from app.services.purchase_ending_service import (
    HTTP_STATUS,
    NotAReportError,
    PurchaseReportStore,
    read_report,
    take_report,
)

PATH = "/merchant/purchase-status"


def entry(store: PurchaseReportStore, *, account_id: str, secret: str) -> FastAPI:
    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: Settings(
        merchant_message_keys={account_id: SecretStr(secret)}
    )

    @app.post(PATH)
    async def purchase_status(
        signed: Annotated[tuple[str, bytes], Depends(signed_shop_body)], response: Response
    ) -> dict[str, str | None]:
        account, body = signed
        try:
            report = read_report(body)
        except NotAReportError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        receipt = await take_report(
            store, account_id=account, report=report, received_at=datetime.now(UTC)
        )
        response.status_code = HTTP_STATUS[receipt.disposition]
        return {"status": receipt.disposition.value, "ended": receipt.standing.ended}

    return app
