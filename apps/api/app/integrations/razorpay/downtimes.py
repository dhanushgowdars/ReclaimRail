"""Razorpay's downtime notices: the five events and the two reads.

Written from the published pages, read on 27 December 2026. It was never run against Razorpay:
every test uses a made-up transport or a sample of these pages.

- https://razorpay.com/docs/webhooks/payloads/payments-downtime/
- https://razorpay.com/docs/api/payments/downtime/

The pages show the same thing in more than one spelling (``card_type`` and ``type``, a handle with
and without ``@``), so both are read. A part of a notice that we do not know is remembered by its
name: it could narrow the notice, so such a notice never counts as a sure match.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Annotated, Final

import httpx2
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import Settings
from app.domain.incidents.downtime import (
    DowntimeSeverity,
    DowntimeStatus,
    Instrument,
    NoticeOrigin,
    PaymentRail,
    ProviderDowntime,
)
from app.integrations.razorpay.orders import (
    RAZORPAY_API_BASE_URL,
    RazorpayProviderFailureKind,
    _status_failure_kind,
    _transport_failure_kind,
)
from app.integrations.razorpay.webhooks import RazorpayWebhookEnvelope

DOWNTIMES_PATH: Final = "/v1/payments/downtimes"
ENTITY: Final = "payment.downtime"
# One page shows the collection inside another object.
_COLLECTION: Final = "payment_downtime"
DOWNTIME_EVENTS: Final[Mapping[str, DowntimeStatus]] = MappingProxyType(
    {f"{ENTITY}.{status.value}": status for status in DowntimeStatus}
)
_LATEST: Final = 253_402_300_799
_Moment = Annotated[int, Field(strict=True, gt=0, le=_LATEST)]
_Id = Annotated[str, Field(pattern=r"^down_[A-Za-z0-9]{1,64}$")]

# How the pages write a card network in a notice and in a payment.
_NETWORKS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "mc": "mastercard",
        "amex": "american express",
        "dicl": "diners club",
        "visa": "visa",
        "rupay": "rupay",
    }
)
_INSTRUMENT_FIELDS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "bank": "bank",
        "issuer": "issuer",
        "network": "network",
        "card_type": "card_type",
        "type": "card_type",
        "vpa_handle": "vpa_handle",
        "psp": "psp",
        "flow": "flow",
    }
)


class DowntimeUnreadableError(ValueError):
    """The notice has a form that the published pages do not show."""


class _Entity(BaseModel):
    """Only what we use. A notice holds no data of a customer."""

    model_config = ConfigDict(extra="ignore")

    id: _Id
    method: str = Field(min_length=1, max_length=64)
    begin: _Moment
    end: _Moment | None = None
    status: DowntimeStatus
    scheduled: bool = False
    severity: DowntimeSeverity
    instrument: dict[str, object] = Field(default_factory=dict)
    created_at: _Moment | None = None
    updated_at: _Moment | None = None


def _time(seconds: int) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


def _word(value: object) -> str | None:
    word = value.strip().casefold() if isinstance(value, str) else ""
    return word or None


def _instrument(given: Mapping[str, object]) -> tuple[Instrument, tuple[str, ...]]:
    found: dict[str, str] = {}
    unknown: list[str] = []
    for name, value in given.items():
        if value is None or value == "":
            continue
        field, word = _INSTRUMENT_FIELDS.get(name), _word(value)
        if field is None or word is None:
            unknown.append(str(name)[:64])
            continue
        if field == "vpa_handle":
            word = word.rpartition("@")[2] or None
        elif field == "network":
            word = _NETWORKS.get(word, word)
        if word is None or found.setdefault(field, word) != word:
            # Two spellings of one field that say different things.
            unknown.append(name)
    return Instrument(**found), tuple(sorted(unknown))


def read_downtime(
    entity: object,
    *,
    heard_at: datetime,
    origin: NoticeOrigin,
    account_id: str | None = None,
    event_status: DowntimeStatus | None = None,
) -> ProviderDowntime:
    """One downtime in our own words. ``heard_at``: when Razorpay said it."""
    try:
        item = _Entity.model_validate(entity)
    except ValidationError as error:
        # The error of pydantic repeats the values, so only the names of the fields go on.
        names = sorted(
            {str(part["loc"][0]) if part["loc"] else "entity" for part in error.errors()}
        )
        raise DowntimeUnreadableError(f"Unreadable downtime: {', '.join(names)}") from None
    status = item.status
    if event_status in {DowntimeStatus.RESOLVED, DowntimeStatus.CANCELLED}:
        # The event is about the end, also when the copy inside it is a moment older.
        status = event_status
    instrument, unknown = _instrument(item.instrument)
    updated_at = item.updated_at or item.created_at
    return ProviderDowntime(
        downtime_id=item.id,
        method=item.method.strip().casefold(),
        instrument=instrument,
        status=status,
        severity=item.severity,
        scheduled=item.scheduled,
        begins_at=_time(item.begin),
        ends_at=_time(item.end) if item.end is not None else None,
        updated_at=_time(updated_at) if updated_at is not None else heard_at,
        confirmed_at=heard_at,
        origin=origin,
        account_id=account_id,
        unknown_fields=unknown,
    )


def read_downtime_event(
    envelope: RazorpayWebhookEnvelope, *, received_at: datetime, origin: NoticeOrigin
) -> ProviderDowntime | None:
    """A verified event as a downtime. None: the event is about something else.

    The caller has checked the signature. An event that was delivered late confirms the downtime
    for the moment it was made, not for the moment it came.
    """
    status = DOWNTIME_EVENTS.get(envelope.event)
    if status is None:
        return None
    wrapper = envelope.payload.get(ENTITY)
    entity = wrapper.get("entity") if isinstance(wrapper, dict) else None
    if not isinstance(entity, dict):
        raise DowntimeUnreadableError("Unreadable downtime: payload")
    heard_at = min(received_at, _time(envelope.created_at))
    found = read_downtime(
        entity,
        heard_at=heard_at,
        origin=origin,
        account_id=envelope.account_id,
        event_status=status,
    )
    if found.status is DowntimeStatus.RESOLVED and found.ends_at is None:
        # One published sample names no end. Then the event itself is the best that we know.
        return replace(found, ends_at=heard_at)
    return found


def rail_of_payment(
    entity: Mapping[str, object], *, account_id: str | None = None, simulated: bool = False
) -> PaymentRail:
    """Which way a payment took, from Razorpay's payment entity.

    Of a UPI ID only the part behind the @ is read. The part before it belongs to the
    customer. Of a payment that was read from the API only that part is stored, as `vpa_handle`.
    """
    card, upi = entity.get("card"), entity.get("upi")
    card = card if isinstance(card, dict) else {}
    upi = upi if isinstance(upi, dict) else {}
    network, address = _word(card.get("network")), _word(entity.get("vpa")) or _word(upi.get("vpa"))
    before, at, handle = (address or "").rpartition("@")
    return PaymentRail(
        method=_word(entity.get("method")),
        instrument=Instrument(
            bank=_word(entity.get("bank")),
            issuer=_word(card.get("issuer")),
            network=_NETWORKS.get(network, network) if network else None,
            card_type=_word(card.get("type")),
            vpa_handle=handle if before and at and handle else _word(entity.get("vpa_handle")),
            flow=_word(upi.get("flow")),
        ),
        account_id=account_id,
        simulated=simulated,
    )


class DowntimeReadError(RuntimeError):
    """Razorpay gave no usable answer. It never means that a downtime is over."""

    def __init__(self, kind: RazorpayProviderFailureKind, *, unknown_id: bool = False) -> None:
        super().__init__(f"Razorpay's downtimes could not be read: {kind.value}")
        self.kind = kind
        # Razorpay's own error says that there is no downtime with this ID.
        self.unknown_id = unknown_id


# The published error for an ID that Razorpay does not know. A 400 can mean other things too.
_UNKNOWN_ID: Final = "id provided does not exist"


def _says_unknown_id(response: httpx2.Response) -> bool:
    if response.status_code not in {400, 404}:
        return False
    try:
        body = json.loads(response.content)
        return _UNKNOWN_ID in str(body["error"]["description"]).casefold()
    except (ValueError, KeyError, TypeError):
        return False


@dataclass(frozen=True, slots=True)
class ActiveDowntimes:
    """Razorpay's list of what is going on now."""

    downtimes: tuple[ProviderDowntime, ...]
    # Entries that we could not read. They are counted, never taken for "nothing".
    unreadable: int = 0


class RazorpayDowntimeClient:
    """Reads only. It holds no retry and no pause: the caller stores both."""

    def __init__(
        self,
        *,
        key_id: str,
        key_secret: str,
        origin: NoticeOrigin,
        # The same as in the shop's events. Otherwise the two can never be one record.
        account_id: str | None,
        base_url: str = RAZORPAY_API_BASE_URL,
        timeout_seconds: float = 10.0,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        if not key_id.strip() or not key_secret.strip():
            raise ValueError("The downtime client needs a key and its secret")
        if not base_url.startswith("https://") or timeout_seconds <= 0:
            raise ValueError("The downtime client needs HTTPS and a time limit")
        self._auth = httpx2.BasicAuth(key_id.strip(), key_secret.strip())
        self._base_url, self._timeout = base_url.rstrip("/"), timeout_seconds
        self._origin, self._account_id, self._transport = origin, account_id, transport

    async def _get(self, path: str) -> object:
        try:
            async with httpx2.AsyncClient(
                base_url=self._base_url,
                auth=self._auth,
                timeout=httpx2.Timeout(self._timeout),
                transport=self._transport,
            ) as client:
                response = await client.get(path, headers={"Accept": "application/json"})
        except httpx2.RequestError as error:
            raise DowntimeReadError(_transport_failure_kind(error)) from None
        if response.status_code != 200:
            kind = (
                _status_failure_kind(response.status_code)
                if response.status_code >= 400
                else RazorpayProviderFailureKind.MALFORMED_RESPONSE
            )
            raise DowntimeReadError(kind, unknown_id=_says_unknown_id(response))
        try:
            return json.loads(response.content)
        except ValueError:
            raise DowntimeReadError(RazorpayProviderFailureKind.MALFORMED_RESPONSE) from None

    def _read(self, entity: object, heard_at: datetime) -> ProviderDowntime:
        return read_downtime(
            entity, heard_at=heard_at, origin=self._origin, account_id=self._account_id
        )

    async def fetch_active(self, *, now: datetime) -> ActiveDowntimes:
        """What has started and is not over. Planned downtimes are not in this answer."""
        body = await self._get(DOWNTIMES_PATH)
        if isinstance(body, dict) and _COLLECTION in body:
            body = body[_COLLECTION]
        items = body.get("items") if isinstance(body, dict) else None
        if not isinstance(items, list):
            raise DowntimeReadError(RazorpayProviderFailureKind.MALFORMED_RESPONSE)
        found, unreadable = [], 0
        for item in items:
            try:
                found.append(self._read(item, now))
            except DowntimeUnreadableError:
                unreadable += 1
        return ActiveDowntimes(tuple(found), unreadable)

    async def fetch(self, downtime_id: str, *, now: datetime) -> ProviderDowntime | None:
        """One downtime. None only when Razorpay answers that it does not know this ID."""
        if not downtime_id.isascii() or not downtime_id.replace("_", "").isalnum():
            raise ValueError("This is not the ID of a downtime")
        try:
            body = await self._get(f"{DOWNTIMES_PATH}/{downtime_id}")
        except DowntimeReadError as error:
            if error.unknown_id:
                return None
            raise
        try:
            found = self._read(body, now)
        except DowntimeUnreadableError:
            raise DowntimeReadError(RazorpayProviderFailureKind.MALFORMED_RESPONSE) from None
        if found.downtime_id != downtime_id:
            raise DowntimeReadError(RazorpayProviderFailureKind.MALFORMED_RESPONSE)
        return found


def create_downtime_client(
    settings: Settings,
    *,
    account_id: str | None,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> RazorpayDowntimeClient | None:
    """None without a Test Mode key. A live key is never used."""
    if settings.razorpay_key_id is None or settings.razorpay_key_secret is None:
        return None
    key_id = settings.razorpay_key_id.get_secret_value().strip()
    key_secret = settings.razorpay_key_secret.get_secret_value().strip()
    if not key_id.startswith("rzp_test_") or not key_secret:
        return None
    return RazorpayDowntimeClient(
        key_id=key_id,
        key_secret=key_secret,
        origin=NoticeOrigin.PROVIDER_TEST_MODE,
        account_id=account_id,
        transport=transport,
    )
