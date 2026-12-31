"""The tools for one Razorpay Test Mode run: python -m studies.test_mode_run --help

Runbook: docs/product/TEST-MODE-RUN.md. Only `look` asks Razorpay anything, and it only reads.
`reopen` opens a page on which a person can pay.
"""

import argparse
import asyncio
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from app.core.config import Settings
from studies.test_mode_run import answers, capture, look, own_files, preflight, store, verify


def parse(arguments: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m studies.test_mode_run")
    commands = parser.add_subparsers(dest="command", required=True)
    made = commands.add_parser("prepare", help="make the three settings files; asks nobody")
    made.add_argument("--account", required=True, help="your account ID: acc_...")
    checked = commands.add_parser("check", help="what is missing or wrong; asks nobody")
    checked.add_argument("--public-url", help="the https:// address of your tunnel")
    commands.add_parser("door", help=f"take the events on port {capture.PORT} and pass them on")
    commands.add_parser("list", help="what the door has seen; asks nobody")
    looked = commands.add_parser("look", help="ask Razorpay about P1, L1, O1 or R1; only reads")
    looked.add_argument("label")
    looked.add_argument("moment", nargs="?", choices=look.MOMENTS)
    again = commands.add_parser("reopen", help="a page that opens Checkout for a known order")
    again.add_argument("label")
    commands.add_parser(
        "answers", help="what the evidence says about T-135, T-137, T-173 and T-174"
    )
    commands.add_parser("verify", help="do ledger, receipts and shop agree; asks nobody")
    commands.add_parser("restore", help="delete the files of the run and put yours back")
    return parser.parse_args(arguments)


def root() -> Path:
    """The rehearsal has files of its own. A real run never sets these two variables."""
    simulated = os.environ.get("SIMULATED_RUN_ROOT")
    return Path(simulated) if simulated and "SIMULATED_HOSTS" in os.environ else own_files.ROOT


def reopen(kept: store.Store, settings: Settings, label: str) -> None:
    """The page of the same-order proof, for one order that the product made."""
    import uvicorn

    from app.integrations.razorpay.test_mode import test_mode_credentials
    from studies.same_order_proof.__main__ import PORT
    from studies.same_order_proof.page import build_app
    from studies.same_order_proof.proof import Log

    name = kept.known().get(label)
    credentials = test_mode_credentials(settings)
    if name is None or not label.startswith("O") or credentials is None:
        raise look.NotAsked(f"{label} is no known order, or there is no Test Mode key")
    log = Log(evidence=kept.folder / "reopened" / label, state=kept.folder / "reopened" / label)
    log.remember_order(label, name)
    print(f"Open http://127.0.0.1:{PORT}   Stop with Ctrl+C", flush=True)
    uvicorn.run(build_app(log, credentials[0]), host="127.0.0.1", port=PORT, log_level="warning")


def door(kept: store.Store, settings: Settings) -> None:
    from dotenv import dotenv_values

    shop = dotenv_values(root() / own_files.SHOP, interpolate=False, encoding="utf-8-sig")
    own = preflight.value(settings, "razorpay_webhook_secret")
    other = (shop.get("SAMPLE_SHOP_RAZORPAY_WEBHOOK_SECRET") or "").strip()
    if not own or not other:
        raise look.NotAsked("A webhook secret is missing. Run 'check'")
    server = capture.serve(
        capture.Door(kept, capture.ways(own, other), settings.razorpay_account_id or "")
    )
    print(f"{kept.kind} | The door is open on http://127.0.0.1:{capture.PORT}. Ctrl+C closes it")
    print(f"{kept.kind} | Copies without personal data: {kept.evidence}", flush=True)
    server.serve_forever()


def run(options: argparse.Namespace) -> int:
    if options.command in {"prepare", "restore"}:
        said = (
            own_files.prepare(options.account)
            if options.command == "prepare"
            else own_files.restore()
        )
        print("\n".join(said))
        return 0
    if options.command == "check":
        found = preflight.check(
            own_files.ROOT, options.public_url, datetime.now(UTC), dict(os.environ)
        )
        lines, ready = preflight.report(found)
        print("\n".join(lines))
        return 0 if ready else 1
    settings = preflight.FromTheFile(_env_file=root() / own_files.API)
    kept = store.Store(root() / store.FOLDER, store.kind_of(settings))
    if options.command == "door":
        door(kept, settings)
    elif options.command == "reopen":
        reopen(kept, settings, options.label.upper())
    elif options.command == "look":
        print("\n".join(look.ask(kept, settings, options.label.upper(), options.moment)))
    elif options.command == "verify":
        result, path = asyncio.run(verify.verify(kept, settings, root()))
        print("\n".join(f"{kept.kind} | {line}" for line in verify.lines_of(result)))
        print(f"{kept.kind} | Kept without personal data: {path}")
        return 1 if any(row["problems"] for row in result["purchases"]) else 0
    elif options.command == "answers":
        print("\n".join(answers.answers(kept.lines(), verify.kept_results(kept))))
    else:
        for line in kept.lines():
            if line["what"] == "event":
                named = ", ".join(f"{k} {v}" for k, v in line["labels"].items() if v)
                print(f"{line['at'][11:19]} UTC  {line['redacted_copy']['event']}: {named}")
    return 0


def main() -> int:
    try:
        return run(parse(None))
    except (own_files.NotDone, look.NotAsked) as stop:
        print(f"Not done: {stop}", file=sys.stderr)
        return 2
    except ValidationError:
        # Its text can repeat what was typed into the file.
        print("Not done: the settings are not usable yet. Run 'check'", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
    except OSError as error:
        print(f"Not done: {type(error).__name__}. Is this port already in use?", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
