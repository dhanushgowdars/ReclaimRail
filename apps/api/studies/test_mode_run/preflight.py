"""Says what is missing or wrong in the owner's settings before a Test Mode run.

It reads the three settings files and looks into the databases **on this computer**. It contacts
nobody else, and names settings and never their values.
"""

import asyncio
import importlib.util
import ipaddress
import re
import sys
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings, is_web_address
from studies.test_mode_run.own_files import API, ROOT, SHOP, WEB

State = Literal["ok", "WRONG", "LOOK"]
HERE = {"127.0.0.1", "localhost", "::1"}
SWITCH = "original_order_recovery_enabled"
# Every other switch must stand as the product has it by default. A new switch is covered too.
SWITCHES = {SWITCH: True, "original_order_link_fallback_enabled": False}
SWITCHES["recovery_reminder_enabled"] = False
MODES = {
    "customer_message_ai_mode": "off",
    "payment_diagnosis_model": "off",
    "approval_notice_transport": "simulated",
}
# With one of these something could reach a model, a mailbox or another agent.
EMPTY = (
    "groq_api_key",
    "gemini_api_key",
    "resend_api_key",
    "payment_lab_demo_email_recipient",
    "approval_notice_email_key",
    "approval_notice_email_to",
    "collect_guard_mcp_tokens",
)
# Rules about safety that a run must not soften. The run is worth nothing with other values.
UNCHANGED = (
    "recovery_approval_threshold_minor",
    "recovery_approval_ttl_seconds",
    "new_order_hold_minutes",
    "original_order_address_minutes",
    "original_order_minimum_minutes_left",
    "original_order_confirmation_wait_minutes",
    "recovery_action_max_attempts",
    "recovery_outcome_batch_size",
    "recovery_outcome_poll_interval_seconds",
)
SECRETS = {
    "razorpay_webhook_secret": 16,
    "reviewer_access_token": 16,
    "recovery_operator_access_token": 16,
    "payment_lab_access_token": 16,
    "original_order_address_key": 32,
    "contact_fingerprint_key": 32,
}


@dataclass(frozen=True)
class Found:
    state: State
    what: str


class FromTheFile(Settings):
    """The settings of the file alone, so that this window cannot hide what is in it."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return init_settings, dotenv_settings


def name_of(setting: str) -> str:
    return f"RECLAIMRAIL_{setting.upper()}"


def value(settings: Settings, name: str) -> str:
    found = getattr(settings, name)
    if isinstance(found, SecretStr):
        found = found.get_secret_value()
    return str(found or "").strip()


def refused(error: ValidationError) -> list[Found]:
    """Why the product would not start. The type of an error, never what was typed."""
    found = []
    for item in error.errors(include_url=False, include_context=False, include_input=False):
        if item["loc"]:
            where = ".".join(str(part) for part in item["loc"][:1])
            found.append(Found("WRONG", f"{name_of(where)} cannot be read ({item['type']})"))
        else:
            # Written by our own rules, which name settings only.
            found.append(Found("WRONG", item["msg"].removeprefix("Value error, ")))
    return found


def _on(text_: str | None) -> bool:
    return (text_ or "").strip().casefold() in {"1", "true", "t", "yes", "y", "on"}


def check_product(settings: Settings, now: datetime) -> list[Found]:
    found: list[Found] = []

    def say(right: bool, good: str, bad: str) -> None:
        found.append(Found("ok", good) if right else Found("WRONG", bad))

    key = value(settings, "razorpay_key_id")
    name = name_of("razorpay_key_id")
    if not key:
        found.append(Found("WRONG", f"{name} is missing"))
    elif key.startswith("rzp_live_"):
        found.append(Found("WRONG", f"{name} is a LIVE key. Take it out of the file now"))
    else:
        say(
            re.fullmatch(r"rzp_test_[A-Za-z0-9]{8,40}", key) is not None,
            "the key ID has the form of a Test Mode key",
            f"{name} is not a Test Mode key: rzp_test_ and then only letters and digits",
        )
    secret = value(settings, "razorpay_key_secret")
    say(
        len(secret) >= 12 and not re.search(r"\s", secret) and not secret.startswith("rzp_"),
        "the key secret is there",
        f"{name_of('razorpay_key_secret')} is missing, too short, or is a key ID",
    )
    account = settings.razorpay_account_id or ""
    say(
        re.fullmatch(r"acc_[A-Za-z0-9]{6,40}", account) is not None,
        "the account ID has the right form",
        f"{name_of('razorpay_account_id')} must be acc_ and then letters and digits",
    )
    for setting, length in SECRETS.items():
        word = value(settings, setting)
        say(
            len(word) >= length and not re.search(r"\s", word),
            f"{name_of(setting)} is there",
            f"{name_of(setting)} is missing or shorter than {length} characters",
        )
    words = [value(settings, each) for each in (*SECRETS, "razorpay_key_secret")]
    words += [each.get_secret_value() for each in settings.merchant_message_keys.values()]
    words = [each for each in words if each]
    say(
        len(words) == len(set(words)),
        "every secret of the product is used for one thing only",
        "two secrets in apps/api/.env are the same. Each needs its own value",
    )

    problems = settings.original_order_problems()
    found += [Found("WRONG", f"paying on the original order: {each}") for each in problems]
    if not problems:
        found.append(Found("ok", "the product accepts the settings for the original order"))
    shop_url = settings.original_order_shop_url or ""
    say(
        is_web_address(shop_url, path_allowed=True)
        and urlsplit(shop_url).path == "/reclaimrail/messages",
        "the address of the shop for signed messages is usable",
        f"{name_of('original_order_shop_url')} must end with /reclaimrail/messages",
    )

    fields = Settings.model_fields
    wrong = 0
    for each, field in fields.items():
        if field.annotation is not bool:
            continue
        wanted = SWITCHES.get(each, field.default)
        if getattr(settings, each) is not wanted:
            wrong += 1
            found.append(Found("WRONG", f"{name_of(each)} must be {str(wanted).lower()}"))
    for each, mode in MODES.items():
        if getattr(settings, each) != mode:
            wrong += 1
            found.append(Found("WRONG", f"{name_of(each)} must be {mode}"))
    for each in EMPTY:
        if getattr(settings, each) and value(settings, each):
            wrong += 1
            found.append(Found("WRONG", f"{name_of(each)} must be empty"))
    if not wrong:
        found.append(Found("ok", "every switch that must stay off is off. No model, no e-mail"))
    say(
        settings.app_env == "development",
        "the environment is development",
        f"{name_of('app_env')} must be development",
    )
    say(
        settings.recovery_approval_ttl_seconds == 86_400,
        "a question to a person stays open for 86400 seconds",
        f"{name_of('recovery_approval_ttl_seconds')} must be 86400",
    )
    for each in UNCHANGED:
        if (
            each != "recovery_approval_ttl_seconds"
            and getattr(settings, each) != fields[each].default
        ):
            found.append(Found("WRONG", f"{name_of(each)} must be {fields[each].default}"))

    hours = settings.contact_hours.of(account)
    if hours.is_open(now):
        found.append(Found("ok", "now is inside the contact hours"))
    else:
        found.append(
            Found(
                "LOOK",
                "now is outside the contact hours, so the shop gets no address before they begin. "
                f"Wait, or set {name_of('contact_hours_start')}=0 and "
                f"{name_of('contact_hours_end')}=24 for this run",
            )
        )
    return found


def _sample_shop() -> Any:
    place = ROOT / "apps/sample-shop/shop.py"
    found = importlib.util.spec_from_file_location("sample_shop_of_the_run", place)
    assert found is not None and found.loader is not None
    module = sys.modules[found.name] = importlib.util.module_from_spec(found)
    found.loader.exec_module(module)
    return module


def check_shop(settings: Settings, shop: Mapping[str, str | None], folder: Path) -> list[Found]:
    """The shop's own rules, and that both sides hold the same values. ``folder``: of the shop."""
    names = {name: text_ or "" for name, text_ in shop.items()}
    found = []
    try:
        config = _sample_shop().Config.from_environment(names)
    except ValueError as error:
        # The shop names what is missing. A number that is none would be repeated in the text.
        said = "one of its numbers is no number" if "invalid literal" in str(error) else str(error)
        return [Found("WRONG", f"sample shop: {said}")]
    account = settings.razorpay_account_id or ""
    shared = settings.merchant_message_keys.get(account)
    for right, what in (
        (config.account_id == account, "the same account"),
        (config.key_id == value(settings, "razorpay_key_id"), "the same key ID"),
        (config.key_secret == value(settings, "razorpay_key_secret"), "the same key secret"),
        (
            shared is not None and config.shared_secret == shared.get_secret_value(),
            "the same secret between shop and product",
        ),
        (
            len(config.webhook_secret) >= 16
            and config.webhook_secret != value(settings, "razorpay_webhook_secret"),
            "a webhook secret of its own for the shop",
        ),
        (bool(config.staff_password), "a password for the page of the staff"),
        (config.order_lifetime_minutes == 0, "orders that do not expire by themselves"),
        (config.reclaimrail_url == "http://127.0.0.1:8001", "the product on port 8001"),
        (config.port == 8100, "the shop on port 8100"),
        (
            config.test_inbox is not None
            and config.pay_page_url == (settings.original_order_page_url or "").rstrip("/"),
            "a test inbox, and the page for payments of the product",
        ),
        (
            config.test_inbox is None or not any((folder / config.test_inbox).glob("*")),
            "an empty test inbox",
        ),
        (not (folder / config.database).exists(), "a database of its own that is new"),
    ):
        found.append(Found("ok" if right else "WRONG", f"sample shop: needs {what}"))
    return found


def check_web(settings: Settings, web: Mapping[str, str | None]) -> list[Found]:
    found = []
    for each in (
        "reviewer_access_token",
        "recovery_operator_access_token",
        "payment_lab_access_token",
    ):
        same = (web.get(name_of(each)) or "").strip() == value(settings, each) != ""
        found.append(
            Found(
                "ok" if same else "WRONG", f"pages: {name_of(each)} must be the one of the product"
            )
        )
    for name, length in (
        ("RECLAIMRAIL_REVIEWER_ACCESS_CODE", 8),
        ("RECLAIMRAIL_REVIEWER_SESSION_SECRET", 32),
    ):
        right = len((web.get(name) or "").strip()) >= length
        found.append(
            Found("ok" if right else "WRONG", f"pages: {name} needs {length} characters or more")
        )
    return found


def check_public_address(address: str | None) -> Found:
    if not address:
        return Found("WRONG", "no public address. Start the tunnel, then add --public-url")
    host = (urlsplit(address).hostname or "") if is_web_address(address, path_allowed=False) else ""
    try:
        private = not ipaddress.ip_address(host).is_global
    except ValueError:
        private = "." not in host or host.endswith((".local", ".internal", ".localhost"))
    if not address.startswith("https://") or not host or private:
        return Found("WRONG", "the public address must be https://, a public name and no path")
    return Found("ok", "the public address has the right form. Nobody asked whether it answers")


async def check_database(settings: Settings) -> Found:
    if settings.database_url is None:
        return Found("WRONG", f"{name_of('database_url')} is missing")
    try:
        url = make_url(settings.database_url.get_secret_value())
    except (SQLAlchemyError, ValueError):
        return Found("WRONG", f"{name_of('database_url')} is no address of a database")
    if url.host not in HERE:
        return Found("WRONG", f"{name_of('database_url')} is not on this computer. Not looked at")
    engine = create_async_engine(url, connect_args={"timeout": 5})
    try:
        async with engine.connect() as connection:
            tables = await connection.scalars(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
            full = []
            for table in sorted(set(tables) - {"alembic_version"}):
                quoted = table.replace('"', '""')
                if await connection.scalar(text(f'SELECT EXISTS (SELECT 1 FROM "{quoted}")')):  # noqa: S608
                    full.append(table)
    except Exception as error:  # noqa: BLE001 - its text can hold the address with the password
        if "InvalidCatalogName" in repr(error):
            return Found("WRONG", "the database of the run does not exist yet. Create it")
        if "InvalidPassword" in repr(error) or "InvalidAuthorization" in repr(error):
            return Found("WRONG", "the database refuses this user or password")
        return Found("WRONG", "the database on this computer does not answer. Is Docker running?")
    finally:
        await engine.dispose()
    if full:
        return Found("WRONG", f"the database is not empty: {len(full)} tables hold rows")
    return Found("ok", "the database is empty")


def check_redis(settings: Settings, known: Collection[str]) -> Found:
    from redis import Redis, RedisError

    if settings.redis_url is None:
        return Found("WRONG", f"{name_of('redis_url')} is missing")
    try:
        if urlsplit(settings.redis_url.get_secret_value()).hostname not in HERE:
            return Found("WRONG", f"{name_of('redis_url')} is not on this computer. Not looked at")
        redis = Redis.from_url(settings.redis_url.get_secret_value(), socket_timeout=5)
        try:
            held = int(redis.dbsize()) - sum(int(redis.exists(each)) for each in known)
        finally:
            redis.close()
    except (RedisError, ValueError, OSError):
        return Found("WRONG", "Redis on this computer does not answer. Is Docker running?")
    if held:
        return Found("WRONG", "this number of Redis is not empty. Empty it, or take another number")
    return Found("ok", "Redis is empty")


def check(
    root: Path,
    public_address: str | None,
    now: datetime,
    window: Mapping[str, str],
    known_in_redis: Collection[str] = (),
) -> list[Found]:
    """``window``: the variables of this window. They would win over the file in the product."""
    missing = [name for name in (API, WEB, SHOP) if not (root / name).is_file()]
    if missing:
        return [Found("WRONG", f"{name} is missing. Run 'prepare' first") for name in missing]
    found = [
        Found("WRONG", f"{name} is set in this window and wins over the file. Open a new window")
        for name in sorted(window)
        if name.upper().startswith(("RECLAIMRAIL_", "SAMPLE_SHOP_"))
    ]
    typed = {
        name.upper(): each
        for name, each in dotenv_values(root / API, interpolate=False, encoding="utf-8-sig").items()
    }
    # First without the switch: then the product reads everything else, and each problem is named.
    try:
        settings: Settings = FromTheFile(
            _env_file=root / API, original_order_recovery_enabled=False
        )
    except ValidationError as error:
        return [
            *found,
            *refused(error),
            Found("WRONG", "the rest was not looked at. Correct this first"),
        ]
    settings = settings.model_copy(update={SWITCH: _on(typed.get(name_of(SWITCH)))})
    shop = dotenv_values(root / SHOP, interpolate=False, encoding="utf-8-sig")
    web = dotenv_values(root / WEB, interpolate=False, encoding="utf-8-sig")
    return [
        *found,
        *check_product(settings, now),
        *check_shop(settings, shop, (root / SHOP).parent),
        *check_web(settings, web),
        check_public_address(public_address),
        asyncio.run(check_database(settings)),
        check_redis(settings, known_in_redis),
    ]


CANNOT_SAY = (
    "Not looked at, because nobody was asked: whether Razorpay accepts the key, whether both "
    "webhooks exist with the right secrets and events, whether the tunnel leads here, and whether "
    "the account captures payments by itself."
)


def report(found: list[Found]) -> tuple[list[str], bool]:
    lines = [f"{each.state:<5} {each.what}" for each in found]
    wrong = sum(each.state == "WRONG" for each in found)
    lines += [CANNOT_SAY]
    lines += [f"NOT READY: {wrong} to correct." if wrong else "READY. Nobody was contacted."]
    return lines, not wrong
