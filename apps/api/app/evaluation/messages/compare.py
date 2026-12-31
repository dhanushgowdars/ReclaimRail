"""Several model candidates over the same messages, on the way the product uses. Not run yet.

python -m app.evaluation.messages.compare estimate             requests, tokens and cost at most
python -m app.evaluation.messages.compare rehearse             the whole way with invented answers
python -m app.evaluation.messages.compare run PLAN FOLDER      real models: refused today
python -m app.evaluation.messages.compare report PLAN FOLDER   from the saved files

``estimate`` and ``rehearse`` need no key and contact nobody. ``run`` needs the hash of exactly
its plan in ``live.APPROVED_PLAN``, the one lock of every real run, and in the plan the prices and
limits that the owner has read. It can be ended with Ctrl+C and started again; a plan has one
folder. For messages of other people
``run`` and ``report`` also get ``--external THEIR_FOLDER --seal seal.json``. The protected ones
have a second lock, ``protected.PROTECTED_SET_OPEN``, and are handed over with ``handover``.
"""

import argparse
import asyncio
import json
import tempfile
from collections.abc import Sequence
from pathlib import Path

from app.core.config import Settings
from app.evaluation.messages.compare_plan import DRAFT, check_approval, estimate, load_plan
from app.evaluation.messages.compare_run import (
    play,
    play_external,
    rehearse,
    report,
    report_external,
    seal_sha256,
)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.evaluation.messages.compare",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("estimate", "rehearse"):
        command = commands.add_parser(name)
        command.add_argument("plan", type=Path, nargs="?", default=DRAFT)
        if name == "estimate":
            command.add_argument("--seal", type=Path, help="also print its hash for a plan")
    for name in ("run", "report"):
        command = commands.add_parser(name)
        command.add_argument("plan", type=Path)
        command.add_argument("folder", type=Path)
        command.add_argument("--external", type=Path)
        command.add_argument("--seal", type=Path)
    chosen = parser.parse_args(arguments)
    plan = load_plan(chosen.plan)
    if chosen.command == "estimate":
        found = estimate(plan)
        if chosen.seal is not None:
            found["seal_sha256"] = seal_sha256(json.loads(chosen.seal.read_text("utf-8")))
    elif chosen.command == "rehearse":
        with tempfile.TemporaryDirectory() as folder:
            found = asyncio.run(rehearse(plan, Path(folder)))
    else:
        if chosen.command == "run":
            check_approval(plan)  # Before a key is read.
        others = {}
        if plan.seal_sha256 is not None:
            if chosen.external is None or chosen.seal is None:
                parser.error("this plan needs --external and --seal")
            others = {
                "external": chosen.external,
                "sealed": json.loads(chosen.seal.read_text("utf-8")),
            }
        if chosen.command == "run":
            asking = play_external if plan.dataset == "external" else play
            keys = Settings().ai_provider_keys()
            try:
                ended = asyncio.run(asking(plan, chosen.folder, keys, **others))
            except KeyboardInterrupt:
                ended = "stopped: by hand. What was asked is counted. The same command goes on"
            print(ended)
            return 0 if ended == "finished" else 2
        found = (
            report_external(plan, chosen.folder, **others)
            if plan.dataset == "external"
            else asyncio.run(report(plan, chosen.folder, **others))
        )
    print(json.dumps(found, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
