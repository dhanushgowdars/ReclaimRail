"""Checks the money of every purchase, or of one shop or purchase, and prints the result as JSON.

``python -m app.reconciliation [--account acc_1] [--purchase <id>] [--all]``. It reads the database
of the settings and nothing else: no question to Razorpay, no change. It ends with 1 when there is a
difference.
"""

import argparse
import asyncio
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from uuid import UUID

from app.core.database import close_database, get_session_factory
from app.reconciliation.check import check_page, check_purchase, read_only
from app.reconciliation.compare import PurchaseCheck, Verdict
from app.reconciliation.report import LIMIT, as_report


async def _check(account_id: str | None, purchase_id: UUID | None) -> list[PurchaseCheck]:
    now, after = datetime.now(UTC), None
    found: list[PurchaseCheck] = []
    try:
        async with read_only(get_session_factory()) as connection:
            if purchase_id is not None:
                one = await check_purchase(connection, purchase_id, checked_at=now)
                return [one] if one is not None else []
            while True:
                page = await check_page(
                    connection, checked_at=now, account_id=account_id, after=after
                )
                found.extend(page.checks)
                after = page.next_after
                if after is None:
                    return found
    finally:
        await close_database()


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the stored money against the raw events.")
    parser.add_argument("--account", help="Only the purchases of this Razorpay account")
    parser.add_argument("--purchase", type=UUID, help="Only this purchase, by its ID")
    parser.add_argument("--all", action="store_true", help="Also list what matches")
    chosen = parser.parse_args()
    found = asyncio.run(_check(chosen.account, chosen.purchase))
    counted = Counter(item.verdict for item in found)
    shown = [item for item in found if chosen.all or item.verdict is not Verdict.MATCHES]
    result = {
        "purchases": {verdict.value: counted[verdict] for verdict in Verdict},
        "limit": LIMIT,
        "checks": [as_report(item) for item in shown],
    }
    print(json.dumps(result, indent=1, ensure_ascii=False))
    return 1 if counted[Verdict.DIFFERENCE] else 0


if __name__ == "__main__":
    sys.exit(main())
