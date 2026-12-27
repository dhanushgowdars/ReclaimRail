"""Chance that can be repeated: the same names always give the same number.

A crash or a second worker therefore cannot draw again. The secret keeps a shop from choosing a
purchase number that ends in the group it wants. Every use has its own purpose, so the draw for
the control group says nothing about the draw of an option.
"""

import hashlib
import hmac
import json
from typing import Final

# Probabilities are whole parts per million, so they can add up to exactly one.
ONE: Final = 1_000_000
MIN_SECRET: Final = 32


def draw_below(limit: int, *, secret: str, purpose: str, names: tuple[str, ...]) -> int:
    """A whole number from 0 up to, but not including, `limit`. All are equally likely."""
    if len(secret) < MIN_SECRET:
        raise ValueError(f"The secret for draws needs at least {MIN_SECRET} characters")
    if limit < 1 or not purpose or not all(names):
        raise ValueError("A draw needs a limit, a purpose and names")
    # JSON keeps ("a", "bc") and ("ab", "c") apart. 256 bits make the remainder's bias
    # smaller than one in 10^70.
    text = json.dumps(["reclaimrail.draw.v1", purpose, *names], ensure_ascii=True)
    return int.from_bytes(hmac.digest(secret.encode(), text.encode(), hashlib.sha256)) % limit
