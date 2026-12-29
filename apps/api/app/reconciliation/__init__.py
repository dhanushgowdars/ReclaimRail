"""A second, independent calculation of the money (docs/contracts.md, section 46).

It reads the stored raw events and works out alone what was paid, returned and credited for each
purchase. Then it compares that with what the product stored and told the shop. It only reads, and
it imports nothing from the code that it checks: ``tests/test_reconciliation_independence.py``
enforces that.
"""

from app.reconciliation.check import PageOfPurchases, check_page, check_purchase, read_only
from app.reconciliation.compare import Finding, PurchaseCheck, Verdict
from app.reconciliation.report import LIMIT, as_report

__all__ = [
    "LIMIT",
    "Finding",
    "PageOfPurchases",
    "PurchaseCheck",
    "Verdict",
    "as_report",
    "check_page",
    "check_purchase",
    "read_only",
]
