"""Makes the three settings files of the run, and puts the owner's own ones back afterwards.

It fills in what can be made up here: secrets that only our own processes share, and the switches of
the run. The Razorpay key and its secret stay empty; the owner types them into the files. No value
is ever printed.
"""

import json
import re
import secrets
from pathlib import Path
from urllib.parse import quote

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[4]
DATABASE = "reclaimrail_test_mode_run"
REDIS_NUMBER = 5
MARK = "# Made for one Test Mode run by studies.test_mode_run. Its clean-up deletes this file."
BEFORE = ".before-test-mode-run"
EVIDENCE = ".runtime/test-mode-run/evidence.jsonl"
INBOX = "inbox/test-mode-run"
PAY_PAGE = "http://127.0.0.1:3000"
API, WEB, SHOP = "apps/api/.env", "apps/web/.env.local", "apps/sample-shop/.env"
EXAMPLES = {
    API: "apps/api/.env.example",
    WEB: "apps/web/.env.example",
    SHOP: "apps/sample-shop/.env.example",
}


class NotDone(RuntimeError):
    """Nothing was changed. The text says why."""


def _filled(example: str, values: dict[str, str]) -> str:
    """The example with these values. Everything else stays as the example has it."""
    lines, left = [MARK], dict(values)
    for line in example.splitlines():
        name = line.partition("=")[0]
        lines.append(f"{name}={left.pop(name)}" if name in left else line)
    if left:
        raise NotDone(f"The example does not know {', '.join(sorted(left))}")
    return "\n".join(lines) + "\n"


def _secret() -> str:
    return secrets.token_hex(24)


def contents(account: str, database_url: str, redis_url: str) -> dict[str, dict[str, str]]:
    """What the run needs beside the examples. New secrets each time."""
    shared, reviewer, operator, lab = _secret(), _secret(), _secret(), _secret()
    return {
        API: {
            "RECLAIMRAIL_DATABASE_URL": database_url,
            "RECLAIMRAIL_REDIS_URL": redis_url,
            "RECLAIMRAIL_RAZORPAY_ACCOUNT_ID": account,
            "RECLAIMRAIL_RAZORPAY_WEBHOOK_SECRET": _secret(),
            "RECLAIMRAIL_REVIEWER_ACCESS_TOKEN": reviewer,
            "RECLAIMRAIL_RECOVERY_OPERATOR_ACCESS_TOKEN": operator,
            "RECLAIMRAIL_PAYMENT_LAB_ACCESS_TOKEN": lab,
            "RECLAIMRAIL_ORIGINAL_ORDER_RECOVERY_ENABLED": "true",
            "RECLAIMRAIL_ORIGINAL_ORDER_LINK_FALLBACK_ENABLED": "false",
            "RECLAIMRAIL_ORIGINAL_ORDER_ADDRESS_KEY": _secret(),
            "RECLAIMRAIL_ORIGINAL_ORDER_PAGE_URL": PAY_PAGE,
            "RECLAIMRAIL_ORIGINAL_ORDER_SHOP_URL": "http://127.0.0.1:8100/reclaimrail/messages",
            "RECLAIMRAIL_ORIGINAL_ORDER_SHOP_ACCOUNT_ID": account,
            "RECLAIMRAIL_ORIGINAL_ORDER_SHOP_NAME": "Sample Shop",
            "RECLAIMRAIL_CONTACT_FINGERPRINT_KEY": _secret(),
            "RECLAIMRAIL_RECOVERY_REMINDER_ENABLED": "false",
            "RECLAIMRAIL_MERCHANT_MESSAGE_KEYS": json.dumps({account: shared}),
        },
        WEB: {
            "RECLAIMRAIL_REVIEWER_ACCESS_TOKEN": reviewer,
            "RECLAIMRAIL_RECOVERY_OPERATOR_ACCESS_TOKEN": operator,
            "RECLAIMRAIL_PAYMENT_LAB_ACCESS_TOKEN": lab,
            "RECLAIMRAIL_REVIEWER_ACCESS_CODE": secrets.token_hex(8),
            "RECLAIMRAIL_REVIEWER_SESSION_SECRET": _secret(),
        },
        SHOP: {
            "SAMPLE_SHOP_RAZORPAY_ACCOUNT_ID": account,
            "SAMPLE_SHOP_RAZORPAY_WEBHOOK_SECRET": _secret(),
            "SAMPLE_SHOP_SHARED_SECRET": shared,
            "SAMPLE_SHOP_STAFF_PASSWORD": _secret(),
            "SAMPLE_SHOP_DATABASE": "test-mode-run.sqlite3",
            "SAMPLE_SHOP_TEST_INBOX": INBOX,
            "SAMPLE_SHOP_PAY_PAGE_URL": PAY_PAGE,
        },
    }


def _made_here(path: Path) -> bool:
    return path.is_file() and path.read_text(encoding="utf-8-sig").startswith(MARK)


def _write(path: Path, text: str) -> None:
    path.touch(mode=0o600)
    path.write_text(text, encoding="utf-8", newline="\n")


def places(root: Path) -> tuple[str, str]:
    """The databases of `compose.yaml`, with a database and a number of our own."""
    known = dotenv_values(root / ".env", interpolate=False)
    user, word = known.get("POSTGRES_USER"), known.get("POSTGRES_PASSWORD")
    if not user or not word:
        raise NotDone("The .env in the main folder has no POSTGRES_USER or POSTGRES_PASSWORD")
    at = f"127.0.0.1:{known.get('POSTGRES_PORT') or 5432}"
    return (
        f"postgresql+asyncpg://{quote(user, safe='')}:{quote(word, safe='')}@{at}/{DATABASE}",
        f"redis://127.0.0.1:{known.get('REDIS_PORT') or 6379}/{REDIS_NUMBER}",
    )


def prepare(account: str, root: Path = ROOT) -> list[str]:
    if not re.fullmatch(r"acc_[A-Za-z0-9]{6,40}", account):
        raise NotDone("The account must look like acc_ and then letters and digits, without spaces")
    if "MERCHANTID" in account:
        raise NotDone("Put your own account ID behind --account")
    if (root / EVIDENCE).exists():
        raise NotDone(f"{EVIDENCE} is of an earlier run. Move its folder away first")
    for name in EXAMPLES:
        if _made_here(root / name):
            raise NotDone(f"{name} is already made for a run. Use it, or run 'restore' first")
        if (root / f"{name}{BEFORE}").exists():
            raise NotDone(f"{name}{BEFORE} already exists. Move it away by hand first")
    said = []
    if not (root / ".env").exists():
        example = (root / ".env.example").read_text(encoding="utf-8")
        word = secrets.token_hex(16)
        _write(root / ".env", example.replace("replace-with-local-password", word))
        said.append("Made .env in the main folder, with a new password for the local database")
    given = contents(account, *places(root))
    texts = {
        name: _filled((root / example).read_text(encoding="utf-8"), given[name])
        for name, example in EXAMPLES.items()
    }
    for name, text in texts.items():
        path = root / name
        if path.exists():
            path.rename(root / f"{name}{BEFORE}")
            said.append(f"Kept your old file as {name}{BEFORE}")
        _write(path, text)
        said.append(f"Made {name}")
    return said


def restore(root: Path = ROOT) -> list[str]:
    said = []
    for name in EXAMPLES:
        path, before = root / name, root / f"{name}{BEFORE}"
        if _made_here(path):
            path.unlink()
            said.append(f"Deleted {name} of the run")
        elif path.exists() and before.exists():
            said.append(
                f"NOT touched: {name} was not made for the run. Look at both files yourself"
            )
            continue
        if before.exists():
            before.rename(path)
            said.append(f"Your old {name} is back")
    return said or ["There was nothing to put back"]
