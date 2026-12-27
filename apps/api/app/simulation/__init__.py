"""Simulated shop used to compare recovery approaches (Stage 2).

Nothing in the product imports this package. It never contacts Razorpay or an AI
provider, and its money is never added to real totals.
"""

import sys
from contextlib import suppress

# The library that checks drand's signature raises the recursion limit of the whole process from
# 1,000 to 100,000 when it is loaded. After that, deeply nested JSON from outside no longer gives an
# error but ends the process. Loaded here once, with the limit put back, it cannot do that later.
# `randomness.py` itself stays as it is: the lock of the final evaluation holds its hash.
_limit = sys.getrecursionlimit()
try:
    with suppress(ImportError):  # a development tool, not a part of the product
        import py_ecc  # noqa: F401
finally:
    sys.setrecursionlimit(_limit)
del _limit
