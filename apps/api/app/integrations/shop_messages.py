"""Hands one signed message to the one configured address of a shop. No redirect is followed."""

from collections.abc import Mapping
from dataclasses import dataclass

import httpx2

TIMEOUT_SECONDS = 10.0
# The shop answers with our event ID. More than this is not that answer.
ANSWER_LIMIT_BYTES = 4_096


@dataclass(frozen=True, slots=True)
class ShopAnswer:
    """``status_code`` None: no answer. The shop may have the message all the same."""

    status_code: int | None
    body: bytes = b""


class ShopMessenger:
    def __init__(
        self,
        url: str,
        *,
        timeout_seconds: float = TIMEOUT_SECONDS,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = url
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    async def send(self, *, headers: Mapping[str, str], body: bytes) -> ShopAnswer:
        answer = bytearray()
        try:
            async with (
                httpx2.AsyncClient(
                    timeout=httpx2.Timeout(self._timeout_seconds),
                    transport=self._transport,
                    follow_redirects=False,
                ) as client,
                client.stream("POST", self._url, headers=dict(headers), content=body) as response,
            ):
                async for chunk in response.aiter_bytes():
                    answer += chunk
                    if len(answer) > ANSWER_LIMIT_BYTES:
                        return ShopAnswer(response.status_code)
                return ShopAnswer(response.status_code, bytes(answer))
        except httpx2.HTTPError:
            return ShopAnswer(None)
