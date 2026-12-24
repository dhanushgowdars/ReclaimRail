"""Play the development purchases with one version of the product and save the logs.

Start it from the `apps/api` folder of the version to measure. It uses only functions that
exist in the first locked version too, so both versions are run by the same script:

    PYTHONPATH=. python <this file> --out logs.json.gz --setups '[["do_nothing", {}]]'

It needs RECLAIMRAIL_DATABASE_URL. Temporary databases are created and removed next to it.
Final and after-AI purchases are refused.
"""

import argparse
import asyncio
import gzip
import json
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.simulation.purchases import SPLIT_SEEDS, SPLIT_SIZES, Split, build_purchases
from app.simulation.runner import RunResult, Setup, run_all
from app.simulation.tuning import MEASURING_FILES, SIMULATION_FOLDER, _hash_files, product_hash

LOCKED = {seed for split, seeds in SPLIT_SEEDS.items() if split != Split.BUILD for seed in seeds}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--setups", type=json.loads, required=True)
    parser.add_argument("--seeds", nargs="*", default=[])
    parser.add_argument("--size", type=int, default=120)
    parser.add_argument("--build-set", action="store_true")
    parser.add_argument("--processes", type=int, default=4)
    arguments = parser.parse_args()
    if refused := LOCKED & set(arguments.seeds):
        raise SystemExit(f"These purchases stay closed: {sorted(refused)}")
    database_url = get_settings().database_url
    if database_url is None:
        raise SystemExit("Set RECLAIMRAIL_DATABASE_URL")

    sizes = {seed: arguments.size for seed in arguments.seeds}
    if arguments.build_set:
        sizes |= {seed: SPLIT_SIZES[Split.BUILD] for seed in SPLIT_SEEDS[Split.BUILD]}
    turns = asyncio.Semaphore(arguments.processes)

    async def play(seed: str, setup: Setup) -> RunResult:
        async with turns:
            (result,) = await run_all(
                [setup],
                build_purchases(seed, sizes[seed]),
                database_url.get_secret_value(),
                processes=1,
            )
        print(f"{seed}: {setup.label}, {len(result.problems)} problems", flush=True)
        return result

    results = await asyncio.gather(
        *(
            play(seed, Setup(approach, settings))
            for seed in sorted(sizes, key=lambda item: -sizes[item])
            for approach, settings in arguments.setups
        )
    )
    runs: list[dict[str, Any]] = [
        {
            "seed": result.seed,
            "size": sizes[result.seed],
            "approach": result.setup.approach,
            "settings": dict(result.setup.settings),
            "log": list(result.log),
            "log_sha256": result.log_sha256,
            "problems": list(result.problems),
        }
        for result in results
    ]
    saved = {
        "product_code_sha256": product_hash(),
        "measuring_code_sha256": _hash_files([SIMULATION_FOLDER / n for n in MEASURING_FILES]),
        "runs": runs,
    }
    arguments.out.write_bytes(gzip.compress(json.dumps(saved, sort_keys=True).encode(), mtime=0))


if __name__ == "__main__":
    asyncio.run(main())
