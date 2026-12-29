"""Only a Test Mode key may ask Razorpay for anything. A live key moves real money.

Nothing here prints a key, also not a part of it.
"""

from typing import Final

from pydantic import SecretStr

from app.core.config import Settings

TEST_MODE_START: Final = "rzp_test_"
NOT_TEST_MODE: Final = "Razorpay Key ID is not a Test Mode key"


def is_test_mode_key(key_id: str) -> bool:
    return key_id.startswith(TEST_MODE_START)


def _text(settings: Settings, name: str) -> str:
    value = getattr(settings, name, None)
    return value.get_secret_value().strip() if isinstance(value, SecretStr) else ""


def test_mode_credentials(settings: Settings) -> tuple[str, str] | None:
    """The key and its secret, or None when one is missing or the key is not for Test Mode."""
    key_id = _text(settings, "razorpay_key_id")
    key_secret = _text(settings, "razorpay_key_secret")
    if not key_secret or not is_test_mode_key(key_id):
        return None
    return key_id, key_secret


def why_razorpay_cannot_be_asked(settings: Settings, who: str) -> str:
    """For a process that cannot work without Razorpay. It names settings, never their values."""
    key_id = _text(settings, "razorpay_key_id")
    problems = []
    if not key_id:
        problems.append("RECLAIMRAIL_RAZORPAY_KEY_ID is missing")
    elif not is_test_mode_key(key_id):
        problems.append(
            f"RECLAIMRAIL_RAZORPAY_KEY_ID is not a Test Mode key ({TEST_MODE_START}...)"
        )
    if not _text(settings, "razorpay_key_secret"):
        problems.append("RECLAIMRAIL_RAZORPAY_KEY_SECRET is missing")
    needed = f"Razorpay Key ID and Key Secret of Test Mode are required for {who}"
    return ": ".join([needed, ", ".join(problems)] if problems else [needed])
