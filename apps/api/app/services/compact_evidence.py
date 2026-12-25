"""A short form of a lookup result for a model, with a proof that it says the same.

Every column name once instead of once per row. ``expand`` turns the table back, and
``shorten`` uses the short form only when that gives the original again. A list in which "left
out" and "empty" both occur cannot be told apart in a table, so it stays long.
"""

import json
from typing import Any, Final

# What the short form adds or renames. Everything else in it is the payload itself.
_FRAME: Final = frozenset({"tool", "outcome", "columns", "rows", "gaps_left"})


def tokens(value: object) -> int:
    """An estimate: one token for four characters of the JSON that would be sent."""
    return len(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)) // 4


def compact(observation: dict[str, Any]) -> dict[str, Any]:
    """The same result with every column name once and no evidence ID twice."""
    payload = dict(observation["payload"])
    items = payload.pop("items", [])
    columns = list(dict.fromkeys(key for item in items for key in item))
    return {
        "tool": observation["tool"],
        "outcome": observation["outcome"],
        **payload,
        "columns": columns,
        "rows": [[item.get(key) for key in columns] for item in items],
        # Only the names. What must be said is in the first message already.
        "gaps_left": [gap["gap"] for gap in observation["gaps_left"]],
    }


def expand(short: dict[str, Any]) -> dict[str, Any]:
    """The payload that a table was made from. An empty cell is a field that was left out."""
    payload = {key: value for key, value in short.items() if key not in _FRAME}
    payload["items"] = [
        {key: value for key, value in zip(short["columns"], row, strict=True) if value is not None}
        for row in short["rows"]
    ]
    return payload


def _plain(value: object) -> object:
    return json.loads(json.dumps(value, default=str))


def says_the_same(observation: dict[str, Any], short: dict[str, Any]) -> bool:
    """Every value and every ID that may be cited can be read back from the short form."""
    payload = {"items": [], **observation["payload"]}
    text = json.dumps(short, default=str)
    return (
        _plain(expand(short)) == _plain(payload)
        and (short["tool"], short["outcome"]) == (observation["tool"], observation["outcome"])
        and all(json.dumps(item)[1:-1] in text for item in observation["evidence_ids"])
        and short["gaps_left"] == [gap["gap"] for gap in observation["gaps_left"]]
    )


def shorten(observation: dict[str, Any]) -> dict[str, Any]:
    """The short form, or the long one when anything would be lost."""
    if _FRAME & set(observation["payload"]):
        return observation
    short = compact(observation)
    return short if says_the_same(observation, short) else observation
