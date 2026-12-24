"""Play one approved plan with a real model.

uv run python -m app.evaluation.messages.pilot FOLDER --check         connection and limits
uv run python -m app.evaluation.messages.pilot FOLDER --messages 5    the first five
uv run python -m app.evaluation.messages.pilot FOLDER                 all, or what is left
uv run python -m app.evaluation.messages.pilot FOLDER --report        scores from the saved files

FOLDER holds ``plan.json``. ``responses.jsonl`` keeps every request and answer, ``results.jsonl``
one line per reading. The report needs no key and calls nobody.
"""

import argparse
import asyncio
import json
import os
import subprocess
import time
from collections import Counter
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any, Final

import httpx2
from pydantic import SecretStr

from app.core.config import Settings
from app.evaluation.messages.criteria import judge
from app.evaluation.messages.dataset import Dataset, load_development, load_second
from app.evaluation.messages.gate import RequestGate
from app.evaluation.messages.live import (
    MOST_CALLS,
    LiveLimits,
    LivePlan,
    check_approval,
    live_approaches,
)
from app.evaluation.messages.runner import (
    Result,
    StopRunError,
    read_log,
    rules_approach,
    run,
)
from app.evaluation.messages.scoring import (
    hidden_evidence,
    language_holds,
    score,
    shadow_settlements,
)
from app.integrations.groq.evidence_investigator import GROQ_BASE_URL

# Lower than the published free limits, so that a rough token estimate does no harm.
REQUESTS_PER_MINUTE: Final = 8
TOKENS_PER_MINUTE: Final = 7_200
# At the start. The largest message needs 14.
SPARE_REQUESTS: Final = 20
# The gate itself may repeat a request after a short wait.
SPARE_FOR_REPEATS: Final = 2
# A message is started only with this much left, so that a limit does not cut it off halfway. It
# then stays unfinished and can be read later. One call, twice; one reading with four lookups.
TOKENS_TO_START: Final = {"single_call": 7_500, "step_by_step": 35_000}
# Waiting for the provider's limits is our choice and is not counted as latency. The product
# allows 30 seconds; the report says how many readings were slower.
LONGEST_READING: Final = timedelta(minutes=15)


def chosen(plan: LivePlan) -> Dataset:
    known = load_second() if plan.dataset == "development-v2" else load_development()
    by_id = {example.id: example for example in known.examples}
    examples = tuple(by_id[name] for name in plan.example_ids)
    return Dataset(known.version, known.sha256, known.provenance, examples)


def _settings() -> Settings:
    # In a cloud session the network adds the key itself and replaces this word.
    key = os.environ.get("GROQ_API_KEY") or "added-by-the-network"
    return Settings(groq_api_key=SecretStr(key))


def gate_for(
    plan: LivePlan, folder: Path, *, most_tokens: int | None = None, **options: Any
) -> RequestGate:
    """``most_tokens`` can only lower the plan's limit, for a day that is partly used."""
    return RequestGate(
        folder / "responses.jsonl",
        most_requests=plan.max_calls,
        most_tokens=min(plan.max_tokens, most_tokens or plan.max_tokens),
        requests_per_minute=REQUESTS_PER_MINUTE,
        tokens_per_minute=TOKENS_PER_MINUTE,
        names={example.text: example.id for example in chosen(plan).examples},
        **options,
    )


async def check(plan: LivePlan, settings: Settings, gate: RequestGate) -> dict[str, str]:
    """Two small requests: is the model there, and which limits does this account have?"""
    assert settings.groq_api_key is not None
    key = settings.groq_api_key.get_secret_value()
    async with httpx2.AsyncClient(
        base_url=GROQ_BASE_URL,
        headers={"Authorization": f"Bearer {key}"},
        timeout=20.0,
        transport=gate,
    ) as client:
        models = await client.get("/models")
        if models.status_code != 200 or plan.model not in models.text:
            raise StopRunError(f"The model is not available (status {models.status_code})")
        ping = await client.post(
            "/chat/completions",
            json={
                "model": plan.model,
                "messages": [{"role": "user", "content": "ping"}],
                "max_completion_tokens": 16,
            },
        )
        if ping.status_code != 200:
            raise StopRunError(f"The model did not answer (status {ping.status_code})")
    require_room(plan, gate)
    return gate.headers


def require_room(plan: LivePlan, gate: RequestGate, needed: int = SPARE_REQUESTS) -> None:
    left = gate.headers.get("x-ratelimit-remaining-requests", "")
    if gate.closed or "x-ratelimit-limit-tokens" not in gate.headers or not left.isdigit():
        raise StopRunError(gate.closed or "The account's limits are unknown")
    if int(left) < needed:
        raise StopRunError("Too few requests are left today")


async def play(
    plan: LivePlan, folder: Path, settings: Settings, gate: RequestGate, messages: int
) -> str:
    known = chosen(plan)
    part = Dataset(known.version, known.sha256, known.provenance, known.examples[:messages])
    approaches = live_approaches(plan, settings, transport=gate)
    limits = LiveLimits(plan, sleep=lambda seconds: None)
    log = folder / "results.jsonl"
    if log.exists():
        limits.resume(read_log(log)[1])

    def before(approach: str) -> None:
        if gate.closed:
            raise StopRunError(gate.closed)
        if not gate.has_tokens_for(TOKENS_TO_START[approach]):
            raise StopRunError("The next message could go over the allowed tokens")
        if gate.headers:
            require_room(plan, gate, MOST_CALLS[approach] + SPARE_FOR_REPEATS)
        limits.calls = gate.requests
        limits.before_each(approach)

    try:
        await run(
            part,
            approaches,
            log=log,
            before_each=before,
            after_each=limits.after_each,
            clock=lambda: time.perf_counter() - gate.waited,
            timeout=LONGEST_READING,
            configuration=plan.fingerprint(),
        )
    except StopRunError as reason:
        return f"stopped: {reason}"
    return "finished"


def _wire(folder: Path) -> dict[str, object]:
    """What really went over the network, from the saved requests and answers."""
    entries = [json.loads(x) for x in (folder / "responses.jsonl").read_text("utf-8").splitlines()]
    sent = [e for e in entries if e["event"] == "request"]
    answers = [e for e in entries if e["event"] == "answer"]
    usage = [(e["body"].get("usage") or {}) for e in answers if isinstance(e["body"], dict)]
    tools = Counter(
        call["function"]["name"]
        for e in answers
        if isinstance(e["body"], dict)
        for choice in e["body"].get("choices", [])
        for call in choice["message"].get("tool_calls") or []
    )
    return {
        "requests": len(sent),
        "requests_by_reader": dict(Counter(e["reader"] for e in sent)),
        "answers_by_status": dict(Counter(str(e["status"]) for e in answers)),
        "requests_without_answer": sum(e["event"] == "no_answer" for e in entries),
        "input_tokens": sum(u.get("prompt_tokens", 0) for u in usage),
        "output_tokens": sum(u.get("completion_tokens", 0) for u in usage),
        "functions_called": dict(tools),
        "last_limits": next((e["limits"] for e in reversed(answers) if e["limits"]), {}),
    }


async def report(plan: LivePlan, folder: Path) -> dict[str, object]:
    from app.evaluation.messages.runner import read_example

    header, results = read_log(folder / "results.jsonl")
    dataset = chosen(plan)
    names = [str(name) for name in plan.approaches]
    by_reader = {n: {r.example_id: r for r in results if r.approach == n} for n in names}
    # The rules answer in under a millisecond. Timing them here would make the report unrepeatable.
    rules = {
        e.id: await read_example(rules_approach(), e, clock=lambda: 0.0) for e in dataset.examples
    }
    prices = {name: plan.price for name in names}

    def scores(ids: set[str], readers: Sequence[str]) -> dict[str, object] | None:
        examples = [e for e in dataset.examples if e.id in ids]
        mine: list[Result] = [by_reader[n][e.id] for n in readers for e in examples]
        mine += [rules[e.id] for e in examples]
        return score(examples, mine, prices=prices) if examples else None

    attempted = {name: set(by_reader[name]) for name in names}
    answered = {n: {i for i in ids if not by_reader[n][i].failure} for n, ids in attempted.items()}
    matched = set.intersection(*answered.values())
    both = set.intersection(*attempted.values())
    missing = {i for n in names for i in plan.ids_for(n) if i not in attempted[n]}
    done: dict[str, object] = {
        "run": header,
        "plan": plan.model_dump(mode="json", exclude=plan.unused()),
        "planned": len(dataset.examples),
        "attempted": {name: len(ids) for name, ids in attempted.items()},
        "answered": {name: len(ids) for name, ids in answered.items()},
        "not_attempted": sorted(missing),
        "over_the_network": _wire(folder),
        "slower_than_the_product_allows": {
            n: sorted(i for i, r in by_reader[n].items() if r.latency_ms > 30_000) for n in names
        },
        "all_attempted": {n: (scores(attempted[n], [n]) or {}).get(n) for n in names},
        "matched_and_answered_by_both": scores(matched, names),
        "language_holds": language_holds(
            [e for e in dataset.examples if e.id in both],
            [r for n in names for i, r in by_reader[n].items() if i in both]
            + [rules[i] for i in both],
        ),
    }
    if plan.dataset == "development-v1":
        return done  # Pilot 1 is closed. Its report stays as it was.
    done["rules_on_all_planned"] = (scores(set(plan.example_ids), []) or {}).get("rules")
    done["shadow_settlements"] = shadow_settlements(dataset.examples, results)
    done["hidden_evidence"] = hidden_evidence(dataset.examples, results)
    done["criteria"] = judge(plan, dataset.examples, [*results, *rules.values()])
    return done


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation.messages.pilot")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--messages", type=int, default=10_000)
    parser.add_argument("--most-tokens", type=int, help="less than the plan allows")
    parser.add_argument("--report", action="store_true")
    options = parser.parse_args(arguments)
    folder: Path = options.folder
    plan = LivePlan.model_validate_json((folder / "plan.json").read_text("utf-8"))
    if options.report:
        text = json.dumps(asyncio.run(report(plan, folder)), ensure_ascii=False, indent=2)
        (folder / "report.json").write_text(text + "\n", "utf-8")
        return 0
    check_approval(plan)
    settings, gate = _settings(), gate_for(plan, folder, most_tokens=options.most_tokens)
    if options.check:
        code = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        try:
            limits = asyncio.run(check(plan, settings, gate))
        except StopRunError as reason:
            print(f"Stopped after {gate.requests} requests: {reason}")
            return 2
        start = {"code": code, "limits": limits, "requests": gate.requests}
        (folder / "start.json").write_text(json.dumps(start, indent=2) + "\n", "utf-8")
        print(json.dumps(start))
        return 0
    if not (folder / "start.json").exists():
        print("Run --check first")
        return 2
    print(asyncio.run(play(plan, folder, settings, gate, options.messages)))
    print(f"{gate.requests} requests, {gate.tokens} tokens")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
