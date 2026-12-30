import json
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from enum import StrEnum
from typing import Final
from urllib.parse import quote, urlparse

import httpx2
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from app.core.config import Settings
from app.integrations.razorpay.test_mode import (
    NOT_TEST_MODE,
    is_test_mode_key,
    test_mode_credentials,
)

RAZORPAY_API_BASE_URL: Final = "https://api.razorpay.com"
RAZORPAY_PAYMENT_LINK_PATH: Final = "/v1/payment_links"
MAXIMUM_RETRY_AFTER: Final = timedelta(days=7)


def _safe_provider_error_code(response: httpx2.Response) -> str | None:
    """Return Razorpay's short machine code without retaining its message/body."""
    try:
        payload = json.loads(response.content)
    except (json.JSONDecodeError, TypeError):
        return None

    error = payload.get("error") if isinstance(payload, dict) else None
    code = error.get("code") if isinstance(error, dict) else None

    if not isinstance(code, str):
        return None

    normalized = code.strip()
    return normalized[:80] if normalized else None


def _names_used_reference(response: httpx2.Response) -> bool:
    """Whether Razorpay refused the request because the reference already has a link.

    Only the yes or no answer leaves this function. The wording is matched loosely
    because Razorpay does not document a separate code for it.
    """
    try:
        error = json.loads(response.content).get("error")
        description = error.get("description") if isinstance(error, dict) else None
    except (json.JSONDecodeError, TypeError, AttributeError):
        return False
    text = description.casefold() if isinstance(description, str) else ""
    return "reference" in text and ("exist" in text or "unique" in text or "already" in text)


def parse_retry_after(value: str | None, *, received_at: datetime) -> timedelta | None:
    """How long a provider asks us to wait: seconds or an HTTP date. Nonsense counts as absent."""
    text = (value or "").strip()
    if text.isascii() and text.isdigit():
        wait = timedelta(seconds=min(int(text[:12]), int(MAXIMUM_RETRY_AFTER.total_seconds())))
    else:
        try:
            until = parsedate_to_datetime(text)
        except ValueError:
            return None
        if until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        wait = min(until - received_at, MAXIMUM_RETRY_AFTER)
    return wait if wait > timedelta(0) else None


class RazorpayPaymentLinkStatus(StrEnum):
    CREATED = "created"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class RazorpayPaymentLinkRequest(BaseModel):
    """A bounded Razorpay Payment Link request.

    Customer contact fields are transient. They are excluded from normal
    representation and serialization so callers must not persist or log them.
    """

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    amount_minor: int = Field(gt=0)
    currency: str = Field(
        min_length=3,
        max_length=3,
    )
    reference_id: str = Field(
        min_length=1,
        max_length=40,
    )
    description: str = Field(
        min_length=1,
        max_length=2048,
    )
    expire_by: datetime | None = None
    notes: dict[str, str] = Field(
        default_factory=dict,
        max_length=15,
    )

    customer_email: str | None = Field(
        default=None,
        max_length=320,
        repr=False,
        exclude=True,
    )
    customer_contact: str | None = Field(
        default=None,
        max_length=32,
        repr=False,
        exclude=True,
    )
    notify_email: bool = False
    notify_sms: bool = False

    @field_validator("currency")
    @classmethod
    def normalize_currency(
        cls,
        value: str,
    ) -> str:
        return value.upper()

    @field_validator(
        "reference_id",
        "description",
    )
    @classmethod
    def normalize_required_text(
        cls,
        value: str,
    ) -> str:
        if not value:
            raise ValueError("Value cannot be empty")

        return value

    @field_validator(
        "customer_email",
        "customer_contact",
        mode="before",
    )
    @classmethod
    def normalize_optional_customer_value(
        cls,
        value: object,
    ) -> object:
        if isinstance(value, str):
            normalized = value.strip()
            return normalized or None

        return value

    @field_validator("expire_by")
    @classmethod
    def require_aware_expiry(
        cls,
        value: datetime | None,
    ) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError(
                "Payment-link expiry must be timezone-aware",
            )

        return value

    @field_validator("notes")
    @classmethod
    def normalize_notes(
        cls,
        value: dict[str, str],
    ) -> dict[str, str]:
        normalized: dict[str, str] = {}

        for raw_key, raw_value in value.items():
            key = raw_key.strip()
            note_value = raw_value.strip()

            if not key or not note_value:
                raise ValueError(
                    "Payment-link notes cannot contain empty keys or values",
                )

            if len(key) > 256 or len(note_value) > 256:
                raise ValueError(
                    ("Payment-link note keys and values cannot exceed 256 characters"),
                )

            normalized[key] = note_value

        return normalized

    @model_validator(mode="after")
    def validate_notification_targets(
        self,
    ) -> "RazorpayPaymentLinkRequest":
        if self.notify_email and self.customer_email is None:
            raise ValueError(
                "Email notification requires a transient customer email",
            )

        if self.notify_sms and self.customer_contact is None:
            raise ValueError(
                "SMS notification requires a transient customer contact",
            )

        return self

    def to_provider_payload(
        self,
    ) -> dict[str, object]:
        payload: dict[str, object] = {
            "amount": self.amount_minor,
            "currency": self.currency,
            "accept_partial": False,
            "reference_id": self.reference_id,
            "description": self.description,
            "reminder_enable": False,
        }

        customer: dict[str, str] = {}

        if self.customer_email is not None:
            customer["email"] = self.customer_email

        if self.customer_contact is not None:
            customer["contact"] = self.customer_contact

        if customer:
            payload["customer"] = customer

        if self.notify_email or self.notify_sms:
            payload["notify"] = {
                "email": self.notify_email,
                "sms": self.notify_sms,
            }

        if self.expire_by is not None:
            payload["expire_by"] = int(self.expire_by.timestamp())

        if self.notes:
            payload["notes"] = self.notes

        return payload


class RazorpayPaymentLink(BaseModel):
    """Sanitised Payment Link state from Razorpay.

    We intentionally parse only recovery evidence. Customer details and the
    provider's full payment objects are ignored, so this model cannot carry
    persistent customer PII.
    """

    model_config = ConfigDict(
        extra="ignore",
        populate_by_name=True,
        str_strip_whitespace=True,
    )

    payment_link_id: str = Field(
        alias="id",
        min_length=1,
        max_length=128,
    )
    short_url: str = Field(
        min_length=1,
        max_length=2048,
    )
    status: RazorpayPaymentLinkStatus
    amount_minor: int = Field(
        alias="amount",
        gt=0,
    )
    amount_paid_minor: int = Field(
        default=0,
        alias="amount_paid",
        ge=0,
    )
    currency: str = Field(
        min_length=3,
        max_length=3,
    )
    reference_id: str = Field(
        min_length=1,
        max_length=40,
    )
    provider_updated_at: int | None = Field(
        default=None,
        alias="updated_at",
        ge=0,
    )
    provider_expires_at: datetime | None = Field(
        default=None,
        alias="expire_by",
    )
    order_id: str | None = Field(default=None, max_length=128)
    # Razorpay payment IDs only. The rest of each payment object is discarded.
    payment_ids: tuple[str, ...] = Field(default=(), alias="payments")

    @field_validator("payment_ids", mode="before")
    @classmethod
    def keep_payment_ids_only(
        cls,
        value: object,
    ) -> object:
        if value is None:
            return ()
        items = [value] if isinstance(value, dict) else value
        if not isinstance(items, list | tuple):
            return ()
        payment_ids: list[str] = []
        for item in items:
            payment_id = item.get("payment_id") if isinstance(item, dict) else item
            if isinstance(payment_id, str) and 0 < len(payment_id) <= 128:
                payment_ids.append(payment_id)
        return tuple(dict.fromkeys(payment_ids))

    @field_validator("short_url")
    @classmethod
    def require_https_short_url(
        cls,
        value: str,
    ) -> str:
        parsed = urlparse(value)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError(
                "Razorpay Payment Link URL must use HTTPS",
            )
        return value

    @field_validator("provider_expires_at", mode="before")
    @classmethod
    def zero_is_no_deadline(cls, value: object) -> object:
        """Not the first second of 1970: that would read as a link that is over."""
        return None if value == 0 else value

    @field_validator("provider_expires_at")
    @classmethod
    def require_aware_provider_expiry(
        cls,
        value: datetime | None,
    ) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError(
                "Razorpay Payment Link expiry must be timezone-aware",
            )
        return value

    @field_validator("currency")
    @classmethod
    def normalize_currency(
        cls,
        value: str,
    ) -> str:
        return value.upper()

    @model_validator(mode="after")
    def validate_paid_amount(
        self,
    ) -> "RazorpayPaymentLink":
        if self.amount_paid_minor > self.amount_minor:
            raise ValueError(
                "Razorpay Payment Link paid amount cannot exceed link amount",
            )

        return self

    def ends_by(self, deadline: datetime | None) -> bool:
        """Razorpay itself says that it takes no money after this moment. Silence says nothing."""
        return (
            deadline is not None
            and self.provider_expires_at is not None
            and self.provider_expires_at <= deadline
        )


class RazorpayPaymentLinkCollection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    payment_links: tuple[
        RazorpayPaymentLink,
        ...,
    ] = ()


class RazorpayPaymentLinkProviderError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        retryable: bool,
        status_code: int | None = None,
        provider_error_code: str | None = None,
        reference_already_used: bool = False,
        retry_after: timedelta | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code
        self.provider_error_code = provider_error_code
        self.reference_already_used = reference_already_used
        self.retry_after = retry_after


class RazorpayPaymentLinkProvider:
    def __init__(
        self,
        *,
        key_id: str,
        key_secret: str,
        base_url: str = RAZORPAY_API_BASE_URL,
        timeout_seconds: float = 10.0,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        normalized_key_id = key_id.strip()
        normalized_key_secret = key_secret.strip()
        normalized_base_url = base_url.strip().rstrip("/")

        if not normalized_key_id:
            raise ValueError("Razorpay Key ID cannot be empty")
        if not is_test_mode_key(normalized_key_id):
            raise ValueError(NOT_TEST_MODE)

        if not normalized_key_secret:
            raise ValueError("Razorpay Key Secret cannot be empty")

        if not normalized_base_url.startswith("https://"):
            raise ValueError("Razorpay API base URL must use HTTPS")

        if timeout_seconds <= 0:
            raise ValueError("Razorpay API timeout must be positive")

        self._key_id = normalized_key_id
        self._key_secret = normalized_key_secret
        self._base_url = normalized_base_url
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    @staticmethod
    def _normalize_reference_id(
        reference_id: str,
    ) -> str:
        normalized = reference_id.strip()

        if not normalized:
            raise ValueError(
                "Razorpay Payment Link reference ID cannot be empty",
            )

        if len(normalized) > 40:
            raise ValueError(
                "Razorpay Payment Link reference ID cannot exceed 40 characters",
            )

        return normalized

    @staticmethod
    def _normalize_payment_link_id(
        payment_link_id: str,
    ) -> str:
        normalized = payment_link_id.strip()

        if not normalized:
            raise ValueError(
                "Razorpay Payment Link ID cannot be empty",
            )

        if len(normalized) > 128:
            raise ValueError(
                "Razorpay Payment Link ID cannot exceed 128 characters",
            )

        return normalized

    async def _request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, object] | None = None,
        params: dict[str, str] | None = None,
    ) -> httpx2.Response:
        try:
            async with httpx2.AsyncClient(
                base_url=self._base_url,
                auth=httpx2.BasicAuth(
                    self._key_id,
                    self._key_secret,
                ),
                timeout=httpx2.Timeout(self._timeout_seconds),
                transport=self._transport,
            ) as client:
                if payload is None:
                    response = await client.request(
                        method,
                        path,
                        params=params,
                        headers={"Accept": "application/json"},
                    )
                else:
                    response = await client.request(
                        method,
                        path,
                        params=params,
                        json=payload,
                        headers={"Accept": "application/json"},
                    )
        except httpx2.RequestError as error:
            raise RazorpayPaymentLinkProviderError(
                (f"Razorpay Payment Links request failed: {type(error).__name__}"),
                retryable=True,
            ) from error

        if response.status_code >= 400:
            retryable = response.status_code == 429 or response.status_code >= 500
            provider_error_code = _safe_provider_error_code(response)

            raise RazorpayPaymentLinkProviderError(
                "Razorpay Payment Links API rejected the request",
                retryable=retryable,
                status_code=response.status_code,
                provider_error_code=provider_error_code,
                reference_already_used=_names_used_reference(response),
                retry_after=parse_retry_after(
                    response.headers.get("retry-after"),
                    received_at=datetime.now(UTC),
                ),
            )

        return response

    @staticmethod
    def _parse_payment_link(
        response: httpx2.Response,
    ) -> RazorpayPaymentLink:
        try:
            response_payload = json.loads(response.content)

            return RazorpayPaymentLink.model_validate(response_payload)
        except (
            json.JSONDecodeError,
            ValidationError,
            TypeError,
        ) as error:
            raise RazorpayPaymentLinkProviderError(
                "Razorpay Payment Links API returned an invalid response",
                retryable=False,
                status_code=response.status_code,
            ) from error

    async def create_payment_link(
        self,
        request: RazorpayPaymentLinkRequest,
    ) -> RazorpayPaymentLink:
        response = await self._request(
            "POST",
            RAZORPAY_PAYMENT_LINK_PATH,
            payload=request.to_provider_payload(),
        )

        return self._parse_payment_link(response)

    async def fetch_payment_link(
        self,
        payment_link_id: str,
    ) -> RazorpayPaymentLink:
        """Fetch current provider state using a known Payment Link ID."""
        normalized_payment_link_id = self._normalize_payment_link_id(
            payment_link_id,
        )
        encoded_payment_link_id = quote(
            normalized_payment_link_id,
            safe="",
        )

        response = await self._request(
            "GET",
            f"{RAZORPAY_PAYMENT_LINK_PATH}/{encoded_payment_link_id}",
        )

        return self._parse_payment_link(response)

    async def find_payment_link_by_reference(
        self,
        reference_id: str,
    ) -> RazorpayPaymentLink | None:
        normalized_reference_id = self._normalize_reference_id(
            reference_id,
        )

        response = await self._request(
            "GET",
            RAZORPAY_PAYMENT_LINK_PATH,
            params={"reference_id": normalized_reference_id},
        )

        try:
            response_payload = json.loads(response.content)

            collection = RazorpayPaymentLinkCollection.model_validate(
                response_payload,
            )
        except (
            json.JSONDecodeError,
            ValidationError,
            TypeError,
        ) as error:
            raise RazorpayPaymentLinkProviderError(
                ("Razorpay Payment Links API returned an invalid collection response"),
                retryable=False,
                status_code=response.status_code,
            ) from error

        if len(collection.payment_links) > 1:
            raise RazorpayPaymentLinkProviderError(
                "Razorpay Payment Links API returned duplicate reference matches",
                retryable=False,
                status_code=response.status_code,
            )

        if not collection.payment_links:
            return None

        return collection.payment_links[0]

    async def cancel_payment_link(
        self,
        payment_link_id: str,
    ) -> RazorpayPaymentLink:
        normalized_payment_link_id = self._normalize_payment_link_id(
            payment_link_id,
        )
        encoded_payment_link_id = quote(
            normalized_payment_link_id,
            safe="",
        )

        response = await self._request(
            "POST",
            f"{RAZORPAY_PAYMENT_LINK_PATH}/{encoded_payment_link_id}/cancel",
        )

        return self._parse_payment_link(response)


def create_razorpay_payment_link_provider(
    settings: Settings,
    *,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> RazorpayPaymentLinkProvider | None:
    credentials = test_mode_credentials(settings)
    if credentials is None:
        return None
    key_id, key_secret = credentials

    return RazorpayPaymentLinkProvider(
        key_id=key_id,
        key_secret=key_secret,
        transport=transport,
    )
