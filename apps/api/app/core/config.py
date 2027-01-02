import re
from functools import lru_cache
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.recovery.contact_hours import DEFAULT_TIMEZONE, ContactHours, ContactHoursPolicy

_THIS_COMPUTER = {"localhost", "127.0.0.1", "::1"}


def is_web_address(value: str | None, *, path_allowed: bool) -> bool:
    """HTTPS, or HTTP on this computer. Without sign-in data, question mark or fragment."""
    if not value or "\\" in value or any(character.isspace() for character in value):
        return False
    try:
        parts = urlsplit(value)
        _ = parts.port  # Refuses a port that is no number.
    except ValueError:
        return False
    return (
        bool(parts.hostname)
        and (
            parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _THIS_COMPUTER)
        )
        and "@" not in parts.netloc
        and "?" not in value
        and "#" not in value
        and (path_allowed or parts.path in {"", "/"})
    )


# One plain address. No name beside it, no list and no line break: exactly one person gets it.
_ONE_EMAIL_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
_EMAIL_SENDER = re.compile(r"(?:[A-Za-z0-9 ._-]{1,60} <([^<>]+)>|([^<>]+))")


def is_one_email_address(value: str | None) -> bool:
    return value is not None and len(value) <= 254 and bool(_ONE_EMAIL_ADDRESS.fullmatch(value))


def is_email_sender(value: str | None) -> bool:
    """One address, or a name and one address: ``ReclaimRail <notices@shop.example>``."""
    found = _EMAIL_SENDER.fullmatch(value or "")
    return found is not None and is_one_email_address(found[1] or found[2])


class MerchantContactHours(BaseModel):
    """One shop's own hours. What is left out comes from the general settings."""

    model_config = ConfigDict(extra="forbid")

    timezone: str | None = None
    earliest_hour: int | None = None
    latest_hour: int | None = None


class Settings(BaseSettings):
    app_name: str = "ReclaimRail API"
    app_version: str = "0.1.0"
    app_env: Literal["development", "test", "production"] = "development"

    database_url: SecretStr | None = None
    redis_url: SecretStr | None = None

    razorpay_key_id: SecretStr | None = None
    razorpay_key_secret: SecretStr | None = None
    razorpay_webhook_secret: SecretStr | None = None
    # The Razorpay account ("acc_...") that our API key belongs to. Razorpay's orders do not say
    # whose they are, so without it a registered order waits until a signed event names its shop.
    razorpay_account_id: str | None = Field(default=None, max_length=128)
    gemini_api_key: SecretStr | None = None
    gemini_model_name: str = Field(
        default="gemini-3.6-flash",
        min_length=1,
        max_length=128,
    )
    gemini_fallback_model_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
    )
    gemini_thinking_level: Literal["minimal", "low", "medium", "high"] = "minimal"
    gemini_temperature: float = Field(
        default=0.1,
        ge=0.0,
        le=1.0,
    )
    gemini_max_output_tokens: int = Field(
        default=4096,
        ge=256,
        le=4096,
    )
    gemini_request_timeout_seconds: float = Field(
        default=8.0,
        ge=1.0,
        le=60.0,
    )
    groq_api_key: SecretStr | None = None
    groq_model_name: str | None = Field(default=None, min_length=1, max_length=128)
    groq_max_output_tokens: int = Field(default=4096, ge=256, le=4096)
    groq_request_timeout_seconds: float = Field(default=60.0, ge=1.0, le=60.0)
    # After a shop registers a new order the customer is not asked to pay for this long. A
    # provisional default that nobody has measured. It can be changed, but not switched off.
    new_order_hold_minutes: int = Field(default=30, ge=10, le=24 * 60)
    recovery_investigator_provider_order: str = "groq"
    # An operator may ask for one investigation of one case. No worker ever starts a model. Even
    # when this is true, nothing leaves without the key above, and the answer stays advice.
    recovery_investigator_on_request_enabled: bool = False
    # For all shops together, in 24 hours.
    recovery_investigator_daily_requests: int = Field(default=20, ge=1, le=500)
    recovery_investigator_max_tool_calls: int = Field(default=8, ge=1, le=20)
    recovery_investigator_max_model_retries: int = Field(default=2, ge=0, le=5)
    recovery_investigator_retry_base_seconds: float = Field(default=0.5, ge=0.0, le=30.0)
    recovery_investigator_retry_max_seconds: float = Field(default=4.0, ge=0.0, le=60.0)
    recovery_investigator_retry_jitter_ratio: float = Field(default=0.2, ge=0.0, le=1.0)
    recovery_investigator_max_total_tokens: int = Field(default=12_000, ge=256, le=100_000)
    recovery_investigator_max_duration_seconds: int = Field(default=30, ge=1, le=300)

    outbox_stream_name: str = "reclaimrail:webhook-events:v1"
    outbox_batch_size: int = Field(
        default=25,
        ge=1,
        le=100,
    )
    outbox_poll_interval_seconds: float = Field(
        default=1.0,
        ge=0.1,
        le=60.0,
    )
    outbox_claim_timeout_seconds: int = Field(
        default=60,
        ge=5,
        le=3600,
    )
    outbox_max_attempts: int = Field(
        default=5,
        ge=1,
        le=20,
    )
    outbox_retry_base_seconds: float = Field(
        default=2.0,
        ge=0.1,
        le=300.0,
    )
    outbox_retry_max_seconds: float = Field(
        default=300.0,
        ge=1.0,
        le=3600.0,
    )
    outbox_retry_jitter_ratio: float = Field(default=0.2, ge=0.0, le=1.0)
    outbox_stream_max_length: int = Field(
        default=10_000,
        ge=100,
        le=1_000_000,
    )

    payment_consumer_group_name: str = "reclaimrail:payment-projectors:v1"
    payment_consumer_batch_size: int = Field(
        default=25,
        ge=1,
        le=100,
    )
    payment_consumer_block_milliseconds: int = Field(
        default=1000,
        ge=1,
        le=60_000,
    )
    payment_consumer_claim_idle_milliseconds: int = Field(
        default=60_000,
        ge=1000,
        le=3_600_000,
    )
    payment_consumer_error_retry_seconds: float = Field(
        default=2.0,
        ge=0.1,
        le=300.0,
    )
    payment_consumer_dead_letter_stream_name: str = "reclaimrail:payment-events:dead-letter:v1"
    payment_consumer_dead_letter_stream_max_length: int = Field(
        default=10_000,
        ge=100,
        le=1_000_000,
    )
    payment_consumer_max_processing_attempts: int = Field(default=5, ge=1, le=20)

    incident_payment_methods: tuple[str, ...] = (
        "upi",
        "card",
        "netbanking",
        "wallet",
    )
    incident_currency: str = Field(
        default="INR",
        min_length=3,
        max_length=3,
    )
    incident_window_minutes: int = Field(
        default=5,
        ge=1,
        le=60,
    )
    incident_baseline_window_count: int = Field(
        default=12,
        ge=6,
        le=288,
    )
    incident_poll_interval_seconds: float = Field(
        default=60.0,
        ge=1.0,
        le=3600.0,
    )
    # A window is judged only this long after it ended, because reports arrive late, above all
    # in an outage.
    incident_settle_seconds: int = Field(default=60, ge=0, le=600)
    # Starting values that nobody has measured yet (DEC-152). One good window can be luck, and
    # one customer is never an outage, so neither can be set to one.
    incident_good_windows_to_resume: int = Field(default=2, ge=2, le=12)
    incident_minimum_failed_purchases: int = Field(default=3, ge=2, le=20)
    # How recovery starts again after an outage. Each step is twice as large as the one before.
    outage_resume_first_step_cases: int = Field(default=5, ge=1, le=100)
    outage_resume_largest_step_cases: int = Field(default=100, ge=1, le=1_000)
    outage_resume_step_minutes: int = Field(default=10, ge=1, le=120)
    incident_test_drill_enabled: bool = False
    recovery_incident_recheck_delay_seconds: int = Field(
        default=900,
        ge=5,
        le=3600,
    )

    # Off until Test Mode confirms how payments on our own links are marked. Turning
    # it on also needs a reference to the recorded evidence, so it cannot be switched
    # on by accident.
    recovery_general_intake_enabled: bool = False
    recovery_general_intake_evidence_ref: str | None = Field(default=None, max_length=300)

    # Finishing a purchase on its original order instead of a second one (M3, DEC-200, DEC-211).
    # Test Mode and one shop only. It also opens a case for a failed payment on an order that
    # this shop reported, and for no other. The rules for a start stand in
    # "original_order_problems" below.
    original_order_recovery_enabled: bool = False
    # These two wait for a decision of the owner (DEC-200). Until then the product refuses to
    # start with them: an original order keeps today's 24 hours and today's approvals.
    original_order_early_opening_enabled: bool = False
    original_order_fewer_approvals_enabled: bool = False
    # Where the original order cannot be used, the shop's customer gets a payment link as before.
    # Off: a person takes over instead.
    original_order_link_fallback_enabled: bool = True
    # Whether our page adds one fixed sentence when Razorpay's documentation names one cause and
    # advises that step (T-159). It changes no order, amount, time, approval or message. It needs
    # the switch above and the diagnosis, and its effect on sales was never measured.
    original_order_hints_enabled: bool = False
    # Whether that sentence follows a newer failure of the customer. Off: it only disappears. Needs
    # the switch above. Never measured.
    original_order_newest_hint_enabled: bool = False
    # Count what only an outage holds back, for a report (AR-09). It changes no answer and no step.
    outage_hold_count_enabled: bool = False
    # Keep which payment each reading of a customer's message means, for comparing readers (AR-17).
    # It changes no pause, permission, plan or message.
    customer_message_links_enabled: bool = False
    # Ask a person about each marked message and one in ten others, and show what a model without
    # an effect read only after the first answer. Being asked about holds nothing back.
    customer_message_decisions_enabled: bool = False
    # How long a customer can use an address. A start value that nobody has measured.
    original_order_address_minutes: int = Field(default=60, ge=5, le=24 * 60)
    # So much of that time must be left when a customer is written to (the owner, DEC-279). Not
    # less than 15 minutes, and always shorter than the time above.
    original_order_minimum_minutes_left: int = Field(default=15, ge=15, le=12 * 60)
    # Four start values for Test Mode that nobody has measured (DEC-218). One address asks Razorpay
    # at most this often, and not faster than this pause.
    original_order_reads_per_address: int = Field(default=30, ge=1, le=100)
    original_order_read_pause_seconds: int = Field(default=3, ge=1, le=300)
    # A payment that was reported or authorised, and that Razorpay does not confirm for this long,
    # goes to a person. It never settles anything, and it is not the wait after a failed payment.
    original_order_confirmation_wait_minutes: int = Field(default=60, ge=15, le=24 * 60)
    # The pause after each try to reach the shop without a confirmation. One more try than pauses,
    # then a person takes over. The first message has no use after the end of its address.
    original_order_intent_pauses_minutes: tuple[int, ...] = (1, 3, 5, 10, 15)
    original_order_result_pauses_minutes: tuple[int, ...] = (1, 5, 15, 60, 240, 720)
    # Makes the secret part of each address. Only a hash of the result is stored.
    original_order_address_key: SecretStr | None = Field(default=None, min_length=32)
    # Where our page for customers is reached, without a path.
    original_order_page_url: str | None = Field(default=None, max_length=300)
    # The one shop: its Razorpay account, its name for customers, and where it gets our messages.
    original_order_shop_account_id: str | None = Field(default=None, max_length=128)
    original_order_shop_name: str | None = Field(default=None, max_length=80)
    original_order_shop_url: str | None = Field(default=None, max_length=500)
    # Diagnosis, downtimes and learning run in the shadow (contracts, section 37), each with its own
    # switch. On means: worked out and stored. Nothing decides with it either way.
    shadow_diagnosis_enabled: bool = False
    shadow_learning_enabled: bool = False
    # Asking Razorpay for its list of downtimes waits for the owner. Its signed events need no such
    # call.
    downtime_reads_enabled: bool = False
    # Whether a recovery waits while Razorpay itself says that this way to pay has a serious outage
    # (AR-09). It can only hold a step back, never start one. Test Mode only: no real notice has
    # been seen yet, and the owner has not switched it on. The rules stand in
    # "outage_pause_problems" below.
    provider_outage_pause_enabled: bool = False
    # Whether a payment that only our recovery link names may be looked up at Razorpay. A new read,
    # so it waits for the owner. Off: the gap is noted and counted, and Razorpay is not asked.
    missing_payment_lookup_enabled: bool = False
    # A second opinion about which waiting steps need a person (contracts, section 39). It is stored
    # and counted, and the rule that decides never reads it.
    exception_shadow_enabled: bool = False
    # Notices with a link that works once, for approvals that wait (section 40). As long as the
    # transport is simulated, nothing leaves this computer.
    approval_notices_enabled: bool = False
    approval_notice_key: SecretStr | None = Field(default=None, min_length=32)
    # The page of the operator that opens such a link.
    approval_notice_page_url: str | None = Field(default=None, max_length=500)
    # "email" sends each notice to the one address below: the operator of this installation, who
    # decides for all its shops. The four values have no default. The owner has not chosen a
    # service or a sender yet.
    approval_notice_transport: Literal["simulated", "email"] = "simulated"
    approval_notice_email_key: SecretStr | None = None
    approval_notice_email_server: str | None = Field(default=None, max_length=500)
    approval_notice_email_from: str | None = Field(default=None, max_length=320)
    approval_notice_email_to: str | None = Field(default=None, max_length=254)
    # Notes checkouts that were left before the first try to pay (section 41). It writes to nobody.
    abandoned_checkout_enabled: bool = False
    # A start value that nobody has measured. From five minutes to six days.
    abandoned_checkout_after_minutes: int = Field(default=60, ge=5, le=6 * 24 * 60)
    # Whether another agent of a shop may ask before it collects (section 42). An "allow" is no
    # permission to skip the agent's own checks.
    collect_guard_enabled: bool = False
    # The same guard for agents that speak MCP, on the process for webhooks, with its own secrets.
    collect_guard_mcp_enabled: bool = False
    # One secret per Razorpay account, as JSON. Not the ones that sign messages: an agent that may
    # ask must not be able to speak as the shop.
    collect_guard_mcp_tokens: dict[str, SecretStr] = Field(default_factory=dict)
    # The names under which that address is reached, as JSON: ["guard.example.com"].
    collect_guard_mcp_hosts: tuple[str, ...] = ("127.0.0.1:*", "localhost:*")
    # For one UTC day, over both ways to ask.
    collect_guard_daily_questions_per_shop: int = Field(default=20_000, ge=1, le=10_000_000)
    # Whether a day that a customer names for paying is put before a person (section 43). A person
    # confirms every day, and a promise can only hold contact back.
    payment_promises_enabled: bool = False
    # Who may guess where the rules leave more than one cause open. "recorded" plays saved answers.
    # "shadow" is built and may ask nobody, like the reader of messages below: the budget gate has
    # not passed, and no setting passes it. Its answer would be stored beside the rules.
    payment_diagnosis_model: Literal["off", "recorded", "shadow"] = "off"
    # Whether a model may say, before a plan, which of the steps that the policy allows it would
    # take. Built, and it may ask nobody either. The fixed rule carries out every step.
    recovery_strategist_mode: Literal["off", "shadow"] = "off"
    # For these two alone. Without a default, so that nobody asks a model that was not chosen.
    # Calls and tokens count against the limits "customer_message_ai_daily_..." for all parts.
    payment_ai_provider: Literal["groq", "gemini"] | None = None
    payment_ai_model: str | None = Field(default=None, min_length=1, max_length=128)
    payment_ai_max_output_tokens: int = Field(default=2_048, ge=256, le=4_096)
    payment_ai_timeout_seconds: float = Field(default=20.0, ge=1.0, le=60.0)
    # Makes the draws of control group and choice repeatable. A new one changes every later draw.
    learning_draw_key: SecretStr | None = Field(default=None, min_length=32)

    # Where a shop writes its own purchase number, so several Razorpay orders for one
    # purchase share one recovery. Razorpay says that a receipt must be unique, so a receipt
    # can name one order but can never join two orders of one purchase. Keep this off: it
    # only gives a purchase with exactly one order its receipt as a name.
    merchant_purchase_note_key: str = Field(default="purchase_id", min_length=1, max_length=256)
    merchant_purchase_from_receipt: bool = False
    # The order note in which a shop says that this customer agreed to be contacted about
    # this purchase: "sms", "email" or "sms,email".
    contact_permission_note_key: str = Field(
        default="recovery_contact",
        min_length=1,
        max_length=256,
    )
    # Turns a phone number or email address into a fingerprint, so a "stop" can be kept
    # without keeping the contact. Without it nobody outside the Payment Lab is contacted.
    contact_fingerprint_key: SecretStr | None = Field(default=None, min_length=32)
    # One signing secret per Razorpay account that may send us its customers' messages, as JSON:
    # {"acc_...": "a long random secret"}. Empty means that the entry is closed.
    # The same secrets sign the orders that a shop registers.
    merchant_message_keys: dict[str, SecretStr] = Field(default_factory=dict)
    # After this many days the text of a customer message is deleted. What was done stays.
    customer_message_retention_days: int = Field(default=30, ge=1, le=180)
    # A pause that only language or an AI caused is moved up for a person after this time, and
    # marked overdue after the same time again. It never ends by itself.
    customer_message_pause_hours: int = Field(default=24, ge=1, le=168)
    # Limits for one UTC day. A clear stop always takes effect, whatever the limits say.
    customer_message_daily_limit_per_purchase: int = Field(default=20, ge=1, le=1_000)
    customer_message_daily_limit_per_shop: int = Field(default=5_000, ge=1, le=1_000_000)
    # "recorded" compares the rules with saved answers to invented messages, without a network.
    # "shadow" compares, "assist" may add care. Neither may ask anybody: no gate has passed, and no
    # setting passes one. Nothing leaves, whatever key and model stand here. There is no "live".
    customer_message_ai_mode: Literal["off", "recorded", "shadow", "assist"] = "off"
    # Only for shadow and assist. Without a default, so nobody asks a model that was not chosen.
    customer_message_ai_provider: Literal["groq", "gemini"] | None = None
    # Longer names do not fit the version that is stored with each reading.
    customer_message_ai_model: str | None = Field(default=None, min_length=1, max_length=51)
    customer_message_ai_max_output_tokens: int = Field(default=4_096, ge=256, le=4_096)
    customer_message_ai_daily_calls_per_purchase: int = Field(default=6, ge=1, le=100)
    customer_message_ai_daily_calls_per_shop: int = Field(default=60, ge=1, le=100_000)
    customer_message_ai_daily_tokens_per_shop: int = Field(default=120_000, ge=1_000)
    customer_message_ai_daily_calls_per_provider: int = Field(default=90, ge=1, le=1_000_000)
    customer_message_ai_daily_tokens_per_provider: int = Field(default=180_000, ge=1_000)
    customer_message_ai_max_attempts: int = Field(default=3, ge=1, le=5)
    customer_message_ai_timeout_seconds: float = Field(default=20.0, ge=1.0, le=60.0)
    customer_message_ai_give_up_minutes: int = Field(default=60, ge=1, le=1_440)
    customer_message_worker_poll_seconds: float = Field(default=5.0, ge=0.1, le=300.0)
    # At most one reminder per purchase, for the link the customer already has.
    recovery_reminder_enabled: bool = True
    # When a customer may be written to: first messages and the reminder. Local hours, from and up
    # to. A provisional product policy that nobody has measured. Outside these hours a message
    # waits, and everything is checked again before it may leave.
    contact_hours_start: int = Field(default=9, ge=0, le=23)
    contact_hours_end: int = Field(default=21, ge=1, le=24)
    contact_hours_timezone: str = DEFAULT_TIMEZONE
    # Other hours for single shops, as JSON:
    # {"acc_...": {"timezone": "Asia/Dubai", "earliest_hour": 10, "latest_hour": 20}}.
    # What an entry leaves out is taken from the three settings above.
    merchant_contact_hours: dict[str, MerchantContactHours] = Field(default_factory=dict)
    recovery_general_intake_settle_seconds: int = Field(
        default=60,
        ge=5,
        le=3600,
    )
    recovery_action_batch_size: int = Field(
        default=25,
        ge=1,
        le=100,
    )
    recovery_action_poll_interval_seconds: float = Field(
        default=2.0,
        ge=0.1,
        le=300.0,
    )
    recovery_action_claim_timeout_seconds: int = Field(
        default=120,
        ge=10,
        le=3600,
    )
    recovery_action_max_attempts: int = Field(
        default=3,
        ge=1,
        le=20,
    )
    recovery_payment_link_expiry_hours: int = Field(
        default=24,
        ge=1,
        le=168,
    )
    recovery_approval_threshold_minor: int = Field(
        default=1_000_000,
        ge=100,
        le=100_000_000,
    )
    recovery_approval_ttl_seconds: int = Field(
        default=86_400,
        ge=60,
        le=86_400,
    )
    # Server-to-server credential for reviewer-safe reads and diagnostics.
    # This is separate from the stronger operator and Payment Lab mutation tokens.
    reviewer_access_token: SecretStr | None = None
    recovery_operator_access_token: SecretStr | None = None

    # The fallback for lost events: so many open links are read at Razorpay in one round, and so
    # long is the pause after it. The worker never goes faster than its own limit (AR-21).
    recovery_outcome_batch_size: int = Field(
        default=1,
        ge=1,
        le=100,
    )
    recovery_outcome_poll_interval_seconds: float = Field(
        default=120.0,
        ge=5.0,
        le=3600.0,
    )

    payment_lab_access_token: SecretStr | None = None
    # Test-only, allowlisted recipient for the controlled notification demo.
    # Keep the value in the local .env file; it must never be committed.
    payment_lab_demo_email_recipient: SecretStr | None = None
    # Direct transactional-email credential for the controlled Test Mode demo.
    # Keep this local-only. A missing key retains Razorpay's provider notification path.
    resend_api_key: SecretStr | None = None
    payment_lab_guided_amount_minor: int = Field(
        default=349_900,
        ge=100,
        le=5_000_000,
    )
    payment_lab_min_amount_minor: int = Field(
        default=100,
        ge=10,
        le=5_000_000,
    )
    payment_lab_max_amount_minor: int = Field(
        default=5_000_000,
        ge=100,
        le=100_000_000,
    )
    payment_lab_hourly_run_limit: int = Field(
        default=20,
        ge=1,
        le=1000,
    )
    payment_lab_max_active_runs: int = Field(
        default=5,
        ge=1,
        le=100,
    )
    payment_lab_checkout_timeout_seconds: int = Field(
        default=600,
        ge=60,
        le=1800,
    )
    payment_lab_recovery_batch_size: int = Field(
        default=25,
        ge=1,
        le=100,
    )
    payment_lab_recovery_poll_interval_seconds: float = Field(
        default=1.0,
        ge=0.1,
        le=300.0,
    )
    payment_lab_recovery_claim_timeout_seconds: int = Field(
        default=60,
        ge=10,
        le=3600,
    )
    payment_truth_reconciliation_retry_base_seconds: float = Field(
        default=15.0,
        ge=1.0,
        le=300.0,
    )
    payment_truth_reconciliation_retry_max_seconds: float = Field(
        default=300.0,
        ge=1.0,
        le=3600.0,
    )
    payment_truth_reconciliation_max_attempts: int = Field(
        default=5,
        ge=1,
        le=20,
    )
    payment_truth_reconciliation_circuit_failure_threshold: int = Field(
        default=3,
        ge=1,
        le=20,
    )
    payment_truth_reconciliation_circuit_open_seconds: float = Field(
        default=300.0,
        ge=1.0,
        le=3600.0,
    )

    worker_heartbeat_interval_seconds: float = Field(
        default=5.0,
        ge=1.0,
        le=60.0,
    )
    worker_heartbeat_ttl_seconds: int = Field(
        default=30,
        ge=10,
        le=300,
    )
    worker_delayed_after_seconds: float = Field(
        default=15.0,
        ge=2.0,
        le=180.0,
    )
    worker_degraded_failure_threshold: int = Field(
        default=3,
        ge=1,
        le=20,
    )

    @model_validator(mode="after")
    def validate_worker_supervision_intervals(self) -> Self:
        if self.recovery_investigator_provider_order != "groq":
            raise ValueError("Phase 17B active investigator provider order must be groq")
        if (
            self.recovery_general_intake_enabled
            and not (self.recovery_general_intake_evidence_ref or "").strip()
        ):
            raise ValueError(
                "General recovery intake needs recorded Razorpay Test Mode evidence first",
            )
        if self.recovery_general_intake_enabled and self.contact_fingerprint_key is None:
            raise ValueError(
                "General recovery intake needs a contact fingerprint key to honour stops",
            )
        if problems := self.original_order_problems():
            raise ValueError(f"Recovery on the original order cannot start: {'; '.join(problems)}")
        if problems := self.outage_pause_problems():
            raise ValueError(f"Notices of outages cannot pause recovery: {'; '.join(problems)}")
        if problems := self.approval_notice_problems():
            raise ValueError(f"Notices about approvals cannot start: {'; '.join(problems)}")
        if problems := self.collect_guard_problems():
            raise ValueError(f"The question about collecting cannot start: {'; '.join(problems)}")
        if any(not account.strip() for account in self.merchant_contact_hours):
            raise ValueError("Contact hours of a shop need its account")
        for name, pauses in (
            ("original_order_intent_pauses_minutes", self.original_order_intent_pauses_minutes),
            ("original_order_result_pauses_minutes", self.original_order_result_pauses_minutes),
        ):
            if (
                not 1 <= len(pauses) <= 10
                or list(pauses) != sorted(pauses)
                or not 1 <= pauses[0] <= pauses[-1] <= 24 * 60
            ):
                raise ValueError(
                    f"{name} needs 1 to 10 pauses of 1 minute to one day that never get shorter"
                )
        _ = self.contact_hours  # Refuses unknown time zones and empty ranges at the start.
        if any(
            not account.strip() or len(key.get_secret_value()) < 32
            for account, key in self.merchant_message_keys.items()
        ):
            raise ValueError("Every merchant message key needs an account and 32 characters")
        if self.outage_resume_first_step_cases > self.outage_resume_largest_step_cases:
            raise ValueError("The first step after an outage must not be the largest")
        if self.customer_message_ai_mode == "recorded" and self.app_env == "production":
            raise ValueError("Recorded answers are for invented messages, not for production")
        if problems := self.message_shadow_problems():
            raise ValueError(f"The reader of messages cannot start: {'; '.join(problems)}")
        if problems := self.payment_ai_problems():
            raise ValueError(
                f"A model beside the payment rules cannot start: {'; '.join(problems)}"
            )
        if self.payment_diagnosis_model == "recorded" and self.app_env == "production":
            raise ValueError("Recorded answers are for invented payments, not for production")
        if self.worker_heartbeat_ttl_seconds <= self.worker_heartbeat_interval_seconds * 2:
            raise ValueError(
                "Worker heartbeat TTL must exceed two heartbeat intervals",
            )
        if self.worker_delayed_after_seconds >= self.worker_heartbeat_ttl_seconds:
            raise ValueError(
                "Worker delayed threshold must be lower than heartbeat TTL",
            )
        if (
            self.payment_truth_reconciliation_retry_max_seconds
            < self.payment_truth_reconciliation_retry_base_seconds
        ):
            raise ValueError(
                "Payment truth reconciliation retry maximum must not be lower than base",
            )
        if (
            self.recovery_investigator_retry_max_seconds
            < self.recovery_investigator_retry_base_seconds
        ):
            raise ValueError(
                "Recovery investigator retry maximum must not be lower than base",
            )
        if (
            self.payment_truth_reconciliation_circuit_failure_threshold
            > self.payment_truth_reconciliation_max_attempts
        ):
            raise ValueError(
                "Payment truth reconciliation circuit threshold must fit the retry budget",
            )
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="RECLAIMRAIL_",
        case_sensitive=False,
        extra="ignore",
        # A refused start is written to the log. It must not repeat the settings, which hold keys.
        hide_input_in_errors=True,
    )

    @field_validator(
        "original_order_address_key",
        "contact_fingerprint_key",
        "learning_draw_key",
        "approval_notice_key",
        "approval_notice_email_key",
        "customer_message_ai_provider",
        "customer_message_ai_model",
        "payment_ai_provider",
        "payment_ai_model",
        mode="before",
    )
    @classmethod
    def _an_empty_line_is_no_key(cls, value: object) -> object:
        """The example file lists every key without a value. A copy of it must start."""
        return None if value == "" else value

    def ai_provider_keys(self) -> dict[str, SecretStr | None]:
        return {"groq": self.groq_api_key, "gemini": self.gemini_api_key}

    def _asking_problems(self, prefix: str, provider: str | None, model: str | None) -> list[str]:
        """What every part that would ask a provider needs. It names settings, never values."""
        key, own = self.razorpay_key_id, self.ai_provider_keys().get(provider or "")
        rules = {
            "it is not for production": self.app_env != "production",
            "razorpay_key_id must be a Test Mode key": (
                key is not None and key.get_secret_value().strip().startswith("rzp_test_")
            ),
            f"{prefix}_provider is missing": provider is not None,
            f"{prefix}_model is missing": bool((model or "").strip()),
            f"the API key of {prefix}_provider is missing": (
                own is not None and bool(own.get_secret_value().strip())
            ),
        }
        return [problem for problem, fulfilled in rules.items() if not fulfilled]

    def message_shadow_problems(self) -> list[str]:
        """Why a reader that asks a provider may not start. Passing here is not enough: whether a
        request may leave, and whether an answer may add care, is decided by the gates."""
        if self.customer_message_ai_mode not in {"shadow", "assist"}:
            return []
        return self._asking_problems(
            "customer_message_ai", self.customer_message_ai_provider, self.customer_message_ai_model
        )

    def payment_ai_problems(self) -> list[str]:
        """The same for the two parts beside the rules for payments. Each one needs the switch
        under which its rules are worked out, or it would look switched on and do nothing."""
        explains = self.payment_diagnosis_model == "shadow"
        chooses = self.recovery_strategist_mode == "shadow"
        if not (explains or chooses):
            return []
        problems = self._asking_problems(
            "payment_ai", self.payment_ai_provider, self.payment_ai_model
        )
        if explains and not self.shadow_diagnosis_enabled:
            problems.append("payment_diagnosis_model needs shadow_diagnosis_enabled")
        if chooses and not self.shadow_learning_enabled:
            problems.append("recovery_strategist_mode needs shadow_learning_enabled")
        return problems

    def original_order_problems(self) -> list[str]:
        """Why these settings may not start. It names settings, never their values."""
        waiting = [
            f"{name} waits for a decision of the owner"
            for name in (
                "original_order_early_opening_enabled",
                "original_order_fewer_approvals_enabled",
                "downtime_reads_enabled",
            )
            if getattr(self, name)
        ]
        if self.original_order_hints_enabled:
            waiting += [
                f"original_order_hints_enabled needs {name}"
                for name in ("original_order_recovery_enabled", "shadow_diagnosis_enabled")
                if not getattr(self, name)
            ]
        if self.original_order_newest_hint_enabled and not self.original_order_hints_enabled:
            waiting.append("original_order_newest_hint_enabled needs original_order_hints_enabled")
        if not self.original_order_recovery_enabled:
            return waiting
        account = self.original_order_shop_account_id
        rules = {
            "it is not for production": self.app_env != "production",
            "razorpay_key_id must be a Test Mode key": (
                self.razorpay_key_id is not None
                and self.razorpay_key_id.get_secret_value().strip().startswith("rzp_test_")
            ),
            "razorpay_key_secret is missing": (
                self.razorpay_key_secret is not None
                and bool(self.razorpay_key_secret.get_secret_value().strip())
            ),
            # The switch for all shops has its own rule about evidence. M1 is not it (T-40).
            "recovery_general_intake_enabled must stay off beside it": (
                not self.recovery_general_intake_enabled
            ),
            "contact_fingerprint_key is needed to honour a stop": (
                self.contact_fingerprint_key is not None
            ),
            "original_order_address_key is missing": self.original_order_address_key is not None,
            "original_order_shop_account_id must be the account of our key": (
                account is not None
                and account.startswith("acc_")
                and account == self.razorpay_account_id
            ),
            "merchant_message_keys has no key for this shop": account in self.merchant_message_keys,
            "original_order_shop_name is missing": bool(
                (self.original_order_shop_name or "").strip()
            ),
            "original_order_page_url must be an HTTPS address without a path": is_web_address(
                self.original_order_page_url, path_allowed=False
            ),
            "original_order_shop_url must be an HTTPS address": is_web_address(
                self.original_order_shop_url, path_allowed=True
            ),
            "original_order_minimum_minutes_left must be shorter than the time of an address": (
                self.original_order_minimum_minutes_left < self.original_order_address_minutes
            ),
        }
        return waiting + [problem for problem, fulfilled in rules.items() if not fulfilled]

    def _other_secrets(self) -> set[str]:
        """Every secret that does not sign links and is not for agents. Each has one purpose."""
        single = (
            self.original_order_address_key,
            self.contact_fingerprint_key,
            self.learning_draw_key,
            self.razorpay_key_secret,
            self.razorpay_webhook_secret,
            self.reviewer_access_token,
            self.recovery_operator_access_token,
            self.payment_lab_access_token,
            self.gemini_api_key,
            self.groq_api_key,
            self.resend_api_key,
            self.approval_notice_email_key,
        )
        return {
            item.get_secret_value()
            for item in (*single, *self.merchant_message_keys.values())
            if item is not None
        }

    def approval_notice_problems(self) -> list[str]:
        """Why no notice may be made. It names settings, never values."""
        if not self.approval_notices_enabled:
            return []
        key = self.approval_notice_key
        rules = {
            # Not before the owner chose a service and its delivery was accepted (EFF-08).
            "they are not for production yet": self.app_env != "production",
            "approval_notice_key is missing": key is not None,
            "approval_notice_key is used for something else": (
                key is None
                or key.get_secret_value() not in self._other_secrets()
                and all(
                    key.get_secret_value() != token.get_secret_value()
                    for token in self.collect_guard_mcp_tokens.values()
                )
            ),
            "approval_notice_page_url must be an HTTPS address": is_web_address(
                self.approval_notice_page_url, path_allowed=True
            ),
        }
        if self.approval_notice_transport == "email":
            email = self.approval_notice_email_key
            word = email.get_secret_value() if email is not None else ""
            others = self.model_copy(update={"approval_notice_email_key": None})._other_secrets()
            rules |= {
                "approval_notice_email_key is missing or unusable": (
                    word.isascii() and word.isprintable() and bool(word) and " " not in word
                ),
                "approval_notice_email_key is used for something else": word not in others,
                "approval_notice_email_server must be an HTTPS address without a path": (
                    is_web_address(self.approval_notice_email_server, path_allowed=False)
                ),
                "approval_notice_email_from must be one address": is_email_sender(
                    self.approval_notice_email_from
                ),
                "approval_notice_email_to must be exactly one address": is_one_email_address(
                    self.approval_notice_email_to
                ),
            }
        return [problem for problem, fulfilled in rules.items() if not fulfilled]

    def collect_guard_problems(self) -> list[str]:
        """Why the guard may not answer. It names settings, never values."""
        if not (self.collect_guard_enabled or self.collect_guard_mcp_enabled):
            return []
        tokens = [item.get_secret_value() for item in self.collect_guard_mcp_tokens.values()]
        rules = {
            "contact_fingerprint_key is needed to see a stop": (
                self.contact_fingerprint_key is not None
            ),
        }
        if self.collect_guard_mcp_enabled:
            rules |= {
                "collect_guard_mcp_enabled needs collect_guard_enabled": self.collect_guard_enabled,
                "collect_guard_mcp_tokens has no shop": bool(tokens),
                "every one of collect_guard_mcp_tokens needs an account and 32 characters": (
                    all(account.strip() for account in self.collect_guard_mcp_tokens)
                    and all(len(token) >= 32 and token.isascii() for token in tokens)
                ),
                "two shops have the same one of collect_guard_mcp_tokens": (
                    len(set(tokens)) == len(tokens)
                ),
                "one of collect_guard_mcp_tokens is used for something else": (
                    self._other_secrets().isdisjoint(tokens)
                ),
                "collect_guard_mcp_hosts is empty": bool(self.collect_guard_mcp_hosts)
                and all(host.strip() for host in self.collect_guard_mcp_hosts),
            }
        return [problem for problem, fulfilled in rules.items() if not fulfilled]

    def outage_pause_problems(self) -> list[str]:
        """Why notices of outages may not pause anything yet. It names settings, never values."""
        if not self.provider_outage_pause_enabled:
            return []
        key = self.razorpay_key_id
        rules = {
            "it is not for production": self.app_env != "production",
            "razorpay_key_id must be a Test Mode key": (
                key is not None and key.get_secret_value().strip().startswith("rzp_test_")
            ),
            "shadow_diagnosis_enabled stores the notices and must be on": (
                self.shadow_diagnosis_enabled
            ),
        }
        return [problem for problem, fulfilled in rules.items() if not fulfilled]

    @property
    def contact_hours(self) -> ContactHoursPolicy:
        default = ContactHours(
            self.contact_hours_timezone, self.contact_hours_start, self.contact_hours_end
        )

        def own(shop: MerchantContactHours) -> ContactHours:
            return ContactHours(
                shop.timezone if shop.timezone is not None else default.timezone,
                shop.earliest_hour if shop.earliest_hour is not None else default.earliest_hour,
                shop.latest_hour if shop.latest_hour is not None else default.latest_hour,
            )

        return ContactHoursPolicy(
            default,
            {account: own(shop) for account, shop in self.merchant_contact_hours.items()},
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
