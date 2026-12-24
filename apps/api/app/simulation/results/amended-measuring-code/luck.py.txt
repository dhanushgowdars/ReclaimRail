"""Repeatable chance.

Every draw is named, for example (seed, purchase 7, "opens message", 1). The same name
gives the same number whatever happened before it, so all approaches meet the same
customers with the same luck.
"""

from dataclasses import dataclass
from hashlib import sha256
from math import exp, log

from app.simulation.assumptions import Band


@dataclass(frozen=True, slots=True)
class Luck:
    seed: str

    def number(self, *name: object) -> float:
        """A number from 0 up to, but not including, 1."""
        text = "|".join((self.seed, *map(str, name)))
        return int.from_bytes(sha256(text.encode()).digest()[:8], "big") / 2**64

    def happens(self, chance: float, *name: object) -> bool:
        return self.number(*name) < chance

    def between(self, low: float, high: float, *name: object) -> float:
        return low + (high - low) * self.number(*name)

    def minutes(self, bands: tuple[Band, ...], *name: object) -> float:
        """Pick a band by its share, then a moment inside it. Short times are likelier."""
        pick, inside = self.number(*name, "band"), self.number(*name, "inside")
        for share, low, high in bands:
            if pick < share:
                return exp(log(low) + (log(high) - log(low)) * inside)
            pick -= share
        _, low, high = bands[-1]
        return exp(log(low) + (log(high) - log(low)) * inside)
