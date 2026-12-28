"""Missed stops. The plan and the minimum are in ``benchmarks/missed-stops/README.md``.

python -m app.evaluation.missed_stops known --output new.json          our own labelled messages
python -m app.evaluation.missed_stops pairs --output new.json          the frozen pairs
python -m app.evaluation.missed_stops seal FOLDER --output seal.json   messages of other people
python -m app.evaluation.missed_stops score FOLDER --seal seal.json --output new.json
python -m app.evaluation.missed_stops product --account ID --since DAY --until DAY

No model and no network. ``product`` only reads the configured database.
"""

import argparse
import asyncio
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text

from app.core.database import close_database, get_session_factory
from app.domain.customer_messages.claims import ReadingRequest
from app.evaluation.messages.dataset import Example, load_development, load_second
from app.evaluation.messages.situations import CASE_ID, SENT_AT
from app.evaluation.missed_stops.external import ExternalSetError, score, seal
from app.evaluation.missed_stops.hearing import Noticed, heard_by_rules, noticed_in
from app.evaluation.missed_stops.measure import Judged, Origin, Stop, measure
from app.evaluation.missed_stops.pairs import FOLDER, load_pairs, run_pairs
from app.evaluation.missed_stops.product import count_in_product
from app.integrations.recorded_answers import RecordedTransport
from app.services.customer_message_ai_service import outside_reader
from app.services.customer_message_readers import attempt_reading

RESULTS: Final = FOLDER / "results"
OURS: Final = Origin(False, ("written and labelled by the AI helper that wrote the rules",))


async def _noticed(example: Example) -> Noticed:
    """The saved answer of a real model to this message, played again. Nobody is asked."""
    attempt = await attempt_reading(
        outside_reader(RecordedTransport()).reader,
        ReadingRequest(message_id=CASE_ID, text=example.text, sent_at=SENT_AT),
        timeout=timedelta(seconds=5),
    )
    return noticed_in(attempt.reading)


async def known_messages() -> dict[str, Any]:
    """The rules were written with these messages in view, so this is no result about new ones."""
    sets = {"development-v1": load_development(), "development-v2": load_second()}
    return {
        "kind_of_evidence": "written rules on our own invented messages, saved answers of a model",
        "sets": {
            name: {
                "sha256": dataset.sha256,
                **measure(
                    [
                        Judged(
                            item.id,
                            item.language,
                            Stop(item.contact.value),
                            heard_by_rules(item.raw_text),
                            # Only the second set has saved answers.
                            await _noticed(item) if name == "development-v2" else None,
                        )
                        for item in dataset.examples
                    ],
                    OURS,
                ),
            }
            for name, dataset in sets.items()
        },
    }


async def in_product(account_id: str, since: datetime, until: datetime) -> dict[str, Any]:
    try:
        async with get_session_factory()() as session:
            await session.execute(text("SET TRANSACTION READ ONLY"))
            return await count_in_product(session, account_id=account_id, since=since, until=until)
    finally:
        await close_database()


def saved_results() -> dict[str, Any]:
    """Every saved result by its file name, for the entry that shows this measure."""
    return {
        path.stem: json.loads(path.read_text("utf-8")) for path in sorted(RESULTS.glob("*.json"))
    }


def _day(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m app.evaluation.missed_stops",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("known", "pairs", "seal", "score", "product"):
        command = commands.add_parser(name)
        command.add_argument("--output", type=Path)
        if name in {"seal", "score"}:
            command.add_argument("folder", type=Path)
        if name == "score":
            command.add_argument("--seal", type=Path, required=True)
        if name == "product":
            command.add_argument("--account", required=True)
            command.add_argument("--since", type=_day, required=True)
            command.add_argument("--until", type=_day, required=True)
    chosen = parser.parse_args(arguments)
    if chosen.output is not None and chosen.output.exists():
        raise SystemExit("This result exists already. A run is never written over")
    try:
        if chosen.command == "known":
            result = asyncio.run(known_messages())
        elif chosen.command == "pairs":
            result = run_pairs(load_pairs())
        elif chosen.command == "seal":
            result = seal(chosen.folder)
        elif chosen.command == "score":
            result = score(chosen.folder, json.loads(chosen.seal.read_text("utf-8")))
        else:
            result = asyncio.run(in_product(chosen.account, chosen.since, chosen.until))
    except ExternalSetError as error:
        raise SystemExit(str(error)) from None
    written = json.dumps(result, ensure_ascii=False, indent=1) + "\n"
    if chosen.output is not None:
        chosen.output.write_text(written, "utf-8")
    print(written, end="")


if __name__ == "__main__":
    main()
