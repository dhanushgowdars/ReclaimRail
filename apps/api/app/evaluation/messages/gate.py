"""The only way to the provider during a real run: counts, waits, refuses and writes down.

Both readers send every request through it, so the limits hold for repeats and lookups too. A
request is written down before it is sent. After a crash it still counts.
"""

import asyncio
import hashlib
import json
import os
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any, Final

import httpx2

SECONDS_PER_WINDOW: Final = 60.0
# A longer wait is a used-up daily allowance, not a short pause.
LONGEST_WAIT_SECONDS: Final = 90.0
KEPT_HEADERS: Final = re.compile(r"^(x-ratelimit-.*|retry-after)$")
# Names of accounts and anything like a key never reach the log.
PRIVATE: Final = re.compile(r"\b(org|gsk|project|proj|req)_[A-Za-z0-9]+")
# The largest allowance of the free plan. Paid plans start far above it.
FREE_REQUESTS_PER_DAY: Final = 1_000
FREE_TOKENS_PER_MINUTE: Final = 8_000


class GateClosedError(RuntimeError):
    """This request was not sent."""


def _seconds(value: str | None) -> float | None:
    """Reads "7.66s", "2m59.56s", "120ms" and plain seconds."""
    if value is None:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", value):
        return float(value)
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)", value)
    if not parts or "".join(a + b for a, b in parts) != value:
        return None
    unit = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}
    return sum(float(amount) * unit[name] for amount, name in parts)


class RequestGate(httpx2.AsyncBaseTransport):
    def __init__(
        self,
        log: Path,
        *,
        most_requests: int,
        most_tokens: int,
        requests_per_minute: int,
        tokens_per_minute: int,
        names: Mapping[str, str],
        send: Callable[[httpx2.Request], Awaitable[httpx2.Response]] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._log, self._names = log, names
        self._most_requests, self._most_tokens = most_requests, most_tokens
        self._gap = SECONDS_PER_WINDOW / requests_per_minute
        self._tokens_per_minute = tokens_per_minute
        self._send, self._sleep, self._clock = send or self._over_the_network, sleep, clock
        self._recent: list[tuple[float, int]] = []
        self._last_sent: float | None = None
        self.waited = 0.0
        self.closed: str | None = None
        self.requests = self.tokens = 0
        self.headers: dict[str, str] = {}
        for line in log.read_text("utf-8").splitlines() if log.exists() else ():
            entry = json.loads(line)
            if entry["event"] == "request":
                self.requests += 1
            elif entry["event"] == "answer":
                self.tokens += entry["tokens"]
            elif entry["event"] == "no_answer":
                self.tokens += entry.get("tokens", 0)

    @staticmethod
    async def _over_the_network(request: httpx2.Request) -> httpx2.Response:
        # A client of its own, so that the proxy and certificates of the environment are used.
        async with httpx2.AsyncClient(follow_redirects=False) as client:
            return await client.send(request)

    def _write(self, entry: dict[str, object]) -> None:
        self._log.parent.mkdir(parents=True, exist_ok=True)
        text = PRIVATE.sub(r"\1_[removed]", json.dumps(entry, ensure_ascii=False, sort_keys=True))
        with self._log.open("a", encoding="utf-8") as file:
            file.write(text + "\n")
            file.flush()
            os.fsync(file.fileno())

    def _describe(self, body: dict[str, Any]) -> dict[str, object]:
        """Which reader and message, and what was sent apart from the fixed instructions."""
        messages = body.get("messages", [])
        reader = "step_by_step" if "tools" in body else "single_call"
        example = None
        for message in messages[1:2]:
            text = str(message.get("content"))
            if "{" in text:
                said = json.loads(text[text.index("{") :]).get("customer_message")
                example = self._names.get(said)
        return {
            "reader": reader if example else "check",
            "example_id": example,
            "settings": {k: v for k, v in body.items() if k not in {"messages", "tools"}}
            | ({"response_format": "json_schema"} if "response_format" in body else {}),
            "messages": messages[1:],
        }

    def has_tokens_for(self, needed: int) -> bool:
        return self.tokens + needed <= self._most_tokens

    async def _wait(self, seconds: float) -> None:
        if seconds > 0:
            self.waited += seconds
            await self._sleep(seconds)

    async def _make_room(self, needed: int) -> None:
        if self._last_sent is not None:
            await self._wait(self._last_sent + self._gap - self._clock())
        while True:
            now = self._clock()
            self._recent = [(at, n) for at, n in self._recent if at > now - SECONDS_PER_WINDOW]
            used = sum(n for _, n in self._recent)
            if not self._recent or used + needed <= self._tokens_per_minute:
                return
            await self._wait(self._recent[0][0] + SECONDS_PER_WINDOW - now + 0.1)

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        """Send, and once more if the provider names a short wait."""
        response = await self._once(request)
        wait = _seconds(response.headers.get("retry-after"))
        if response.status_code != 429:
            return response
        if wait is None or wait > LONGEST_WAIT_SECONDS:
            self.closed = "The provider's allowance is used up"
            return response
        await self._wait(wait + 1)
        response = await self._once(request)
        if response.status_code == 429:
            self.closed = "The provider refused twice because of its limits"
        return response

    async def _once(self, request: httpx2.Request) -> httpx2.Response:
        if self.closed is not None:
            raise GateClosedError(self.closed)
        raw = await request.aread()
        body = json.loads(raw) if raw else {}
        # Three characters a token is on the careful side. The answer counts in full.
        expected = len(raw.decode()) // 3 + int(body.get("max_completion_tokens") or 0)
        # Refused before it is sent, so the limit holds for the last request too.
        if self.requests >= self._most_requests or self.tokens + expected > self._most_tokens:
            self.closed = "The allowed number of requests or tokens is used up"
            raise GateClosedError(self.closed)
        await self._make_room(min(expected, self._tokens_per_minute))
        self.requests += 1
        number, began = self.requests, self._clock()
        self._last_sent = began
        self._write(
            {
                "event": "request",
                "number": number,
                "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "path": request.url.path,
                "body_sha256": hashlib.sha256(raw).hexdigest(),
                **(self._describe(body) if body else {"reader": "check"}),
            }
        )
        try:
            answer = await self._send(request)
        except httpx2.HTTPError as error:
            self._recent.append((began, expected))
            # Nobody says what it used, so the most it could have used counts.
            self.tokens += expected
            self._write(
                {
                    "event": "no_answer",
                    "number": number,
                    "kind": type(error).__name__,
                    "tokens": expected,
                }
            )
            raise
        headers = {k.lower(): v for k, v in answer.headers.items() if KEPT_HEADERS.match(k.lower())}
        try:
            content: Any = answer.json()
        except ValueError:
            content = answer.text[:2000]
        usage = content.get("usage") if isinstance(content, dict) else None
        tokens = int((usage or {}).get("total_tokens") or 0)
        self.tokens += tokens
        self._recent.append((began, tokens))
        self.headers |= headers
        if "/chat/" not in request.url.path:
            # The list of models is long and says nothing about the messages.
            content = (
                {"models": [m.get("id") for m in content.get("data", [])]}
                if usage is None and isinstance(content, dict) and "data" in content
                else content
            )
        self._write(
            {
                "event": "answer",
                "number": number,
                "status": answer.status_code,
                "seconds": round(self._clock() - began, 3),
                "tokens": tokens,
                "limits": headers,
                "body": content,
            }
        )
        if answer.status_code in {401, 403}:
            self.closed = "The key or the connection was refused"
        elif not self.looks_free():
            self.closed = "The limits are not those of the free plan, so a cost is possible"
        return httpx2.Response(
            answer.status_code, headers=headers, content=answer.content, request=request
        )

    def looks_free(self) -> bool:
        """Only a contradiction closes the gate here. The start check also needs the headers."""
        day = self.headers.get("x-ratelimit-limit-requests", "0")
        minute = self.headers.get("x-ratelimit-limit-tokens", "0")
        return (
            day.isdigit()
            and minute.isdigit()
            and int(day) <= FREE_REQUESTS_PER_DAY
            and int(minute) <= FREE_TOKENS_PER_MINUTE
        )
