"""Run approaches over a set of purchases and keep every case."""

import asyncio
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from json import dumps
from typing import Any
from unittest.mock import patch

import httpx
import httpx2

from app.simulation.approaches import BasicAgent, DoNothing, SimpleRules
from app.simulation.database import SimulationDatabases
from app.simulation.purchases import PurchaseSet
from app.simulation.reclaimrail import ReclaimRail
from app.simulation.scoring import CaseScore, score_cases
from app.simulation.tools import Approach
from app.simulation.world import World

APPROACHES = ("do_nothing", "simple_rules", "basic_agent", "reclaimrail")


@dataclass(frozen=True, slots=True)
class Setup:
    """One approach with its settings."""

    approach: str
    settings: Mapping[str, float] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return ", ".join([self.approach, *(f"{k}={v:g}" for k, v in self.settings.items())])


@dataclass(frozen=True, slots=True)
class RunResult:
    setup: Setup
    seed: str
    log: tuple[Mapping[str, Any], ...]
    cases: tuple[CaseScore, ...]
    problems: tuple[str, ...]

    @property
    def log_sha256(self) -> str:
        return digest(self.log)


class NetworkUsedError(RuntimeError):
    pass


def digest(value: object) -> str:
    return sha256(dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


async def _refuse(*_: object, **__: object) -> None:
    raise NetworkUsedError("The simulation tried to use the network")


def _refuse_now(*_: object, **__: object) -> None:
    raise NetworkUsedError("The simulation tried to use the network")


class _NetworkGuard:
    """Shared by runs that overlap: the first one blocks HTTP, the last one gives it back."""

    def __init__(self) -> None:
        self.users = 0
        self.patches: list[Any] = [
            patch.object(httpx2.AsyncClient, "send", _refuse),
            patch.object(httpx2.Client, "send", _refuse_now),
            patch.object(httpx.AsyncClient, "send", _refuse),
            patch.object(httpx.Client, "send", _refuse_now),
        ]

    def block(self) -> None:
        if self.users == 0:
            for item in self.patches:
                item.start()
        self.users += 1

    def give_back(self) -> None:
        self.users -= 1
        if self.users == 0:
            for item in self.patches:
                item.stop()


_guard = _NetworkGuard()


@contextmanager
def no_network() -> Iterator[None]:
    """Make any HTTP call fail loudly. Razorpay and AI clients all use these two libraries."""
    _guard.block()
    try:
        yield
    finally:
        _guard.give_back()


async def run_setup(
    setup: Setup, purchases: PurchaseSet, databases: SimulationDatabases | None = None
) -> RunResult:
    async def play(approach: Approach) -> tuple[Mapping[str, Any], ...]:
        return tuple(await World(purchases).run(approach))

    problems: Sequence[str] = ()
    with no_network():
        if setup.approach == "reclaimrail":
            if databases is None:
                raise ValueError("ReclaimRail needs a simulation database")
            async with databases.engine() as engine:
                reclaimrail = ReclaimRail(
                    engine,
                    purchases.seed,
                    hold_hours=setup.settings["hold_hours"],
                    settle_minutes=setup.settings["settle_minutes"],
                    reminder=bool(setup.settings.get("reminder", 0)),
                )
                log = await play(reclaimrail)
                problems = reclaimrail.problems
        elif setup.approach == "simple_rules":
            log = await play(SimpleRules(wait_minutes=setup.settings["wait_minutes"]))
        elif setup.approach == "basic_agent":
            log = await play(BasicAgent())
        elif setup.approach == "do_nothing":
            log = await play(DoNothing())
        else:
            raise ValueError(f"Unknown approach '{setup.approach}'")
    errors = [entry["error"] for entry in log if entry["what"] == "approach_error"]
    return RunResult(
        setup=setup,
        seed=purchases.seed,
        log=log,
        cases=score_cases(purchases, log),
        problems=(*problems, *errors),
    )


def _run_in_process(
    setup: Setup, purchases: PurchaseSet, databases: SimulationDatabases
) -> RunResult:
    return asyncio.run(run_setup(setup, purchases, databases))


async def run_all(
    setups: Sequence[Setup], purchases: PurchaseSet, server_url: str, *, processes: int = 4
) -> tuple[RunResult, ...]:
    """Run several setups at the same time, each with its own database and world."""
    loop = asyncio.get_running_loop()
    async with SimulationDatabases(server_url).ready() as databases:
        with ProcessPoolExecutor(max_workers=processes) as pool:
            return tuple(
                await asyncio.gather(
                    *(
                        loop.run_in_executor(pool, _run_in_process, setup, purchases, databases)
                        for setup in setups
                    )
                )
            )
