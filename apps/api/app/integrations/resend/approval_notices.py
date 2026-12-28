"""Sends the notice about a waiting approval as one plain e-mail, to one address that is configured.

**Not used by anything that runs.** Nobody makes this transport in the product, and it has no
default address to send to: whoever makes it names the server. Switching it on needs the owner's
choice of a sender and settings (contracts, section 40).

What it promises to ``send_due_notices``:

* ``ACCEPTED`` only when the server took the e-mail and named it.
* ``REFUSED`` only when the e-mail was certainly not taken. Only then may it be tried again.
* ``UNCLEAR`` for everything else. Then it is never sent again. A person finds the approval in the
  list anyway, so one e-mail too few does less harm than the same question twice.

Every try of one notice carries the same key and the same words, so a server that knows the key
sends it once at most. That is a second protection. Nothing here relies on it.
"""

import asyncio
import json
import re
from typing import Final

import httpx2

from app.core.config import is_web_address
from app.services.approval_notice_service import HOLD, Delivered, NoticeMessage

EMAIL_PATH: Final = "/emails"
# One plain address. No name beside it, no list and no line break: exactly one person gets it.
_ONE_ADDRESS: Final = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
_SENDER: Final = re.compile(r"(?:[A-Za-z0-9 ._-]{1,60} <([^<>]+)>|([^<>]+))")
# The server read the request and says no to it. 409 is missing on purpose: it speaks of an
# earlier request with the same key, and that one may have been sent.
CERTAINLY_REFUSED: Final = frozenset({400, 401, 403, 404, 405, 413, 415, 422, 429})
LONGEST_WAIT_SECONDS: Final = 30.0
_LARGEST_ANSWER: Final = 64 * 1024


def _is_one_address(value: str) -> bool:
    return len(value) <= 254 and _ONE_ADDRESS.fullmatch(value) is not None


class EmailNoticeTransport:
    """A ``NoticeTransport``. The address of the person is a setting and never part of a notice."""

    def __init__(
        self,
        *,
        api_key: str,
        server: str,
        sender: str,
        recipient: str,
        timeout_seconds: float = 10.0,
    ) -> None:
        # The problems name the setting, never its value.
        if not api_key or not api_key.isascii() or any(c.isspace() for c in api_key):
            raise ValueError("The key of the e-mail server is missing or unusable")
        if not is_web_address(server, path_allowed=False):
            raise ValueError("The e-mail server needs a plain https address")
        found = _SENDER.fullmatch(sender)
        if found is None or not _is_one_address(found[1] or found[2]):
            raise ValueError("The sender of notices must be one e-mail address")
        if not _is_one_address(recipient):
            raise ValueError("Notices go to exactly one e-mail address")
        # Its worker may hold a notice for HOLD. The answer has to be known well before.
        if not 0 < timeout_seconds <= min(LONGEST_WAIT_SECONDS, HOLD.total_seconds() / 2):
            raise ValueError(f"An e-mail may take at most {LONGEST_WAIT_SECONDS:.0f} seconds")
        self._api_key, self._server = api_key, server.rstrip("/")
        self._sender, self._recipient = sender, recipient
        self._timeout = timeout_seconds

    def __repr__(self) -> str:
        return "EmailNoticeTransport()"  # No key and no address in a log.

    async def send(self, message: NoticeMessage) -> Delivered:
        # Text only: without HTML there is no picture and no counted link in it.
        body = {
            "from": self._sender,
            "to": [self._recipient],
            "subject": message.subject,
            "text": message.text,
        }
        try:
            async with (
                asyncio.timeout(self._timeout),
                httpx2.AsyncClient(timeout=self._timeout, follow_redirects=False) as client,
                client.stream(
                    "POST",
                    self._server + EMAIL_PATH,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Idempotency-Key": f"approval-notice/{message.notice_id}",
                    },
                    json=body,
                ) as response,
            ):
                if response.status_code in CERTAINLY_REFUSED:
                    return Delivered.REFUSED
                if not 200 <= response.status_code < 300:
                    return Delivered.UNCLEAR
                answer = b""
                async for part in response.aiter_bytes():
                    answer += part
                    if len(answer) > _LARGEST_ANSWER:
                        return Delivered.UNCLEAR
        except (httpx2.ConnectError, httpx2.ConnectTimeout):
            return Delivered.REFUSED  # There was no connection, so nothing left.
        except (httpx2.RequestError, TimeoutError):
            return Delivered.UNCLEAR  # It may have been read before the line broke.
        return Delivered.ACCEPTED if _names_the_email(answer) else Delivered.UNCLEAR


def _names_the_email(answer: bytes) -> bool:
    try:
        found = json.loads(answer)
    except ValueError:
        return False
    return isinstance(found, dict) and isinstance(found.get("id"), str) and bool(found["id"])
