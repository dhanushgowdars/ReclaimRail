"""The same demo without containers: the same processes, files and stories on this computer.

It needs PostgreSQL and Redis, and makes a database of its own there. Run it with the Python of the
API, from the root of the repository:

    python -m demo.local start --database-url URL --redis-url URL    Ctrl+C ends it
    python -m demo.local play
    python -m demo.local reset --database-url URL --redis-url URL

``--database-url`` names any database of the server, only to get in. ``--redis-url`` names an empty
one with its number, for example redis://127.0.0.1:6379/15.
"""

import argparse
import asyncio
import contextlib
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
API, WEB = ROOT / "apps/api", ROOT / "apps/web"
DATABASE = "reclaimrail_simulated_demo"
# On the database, in Redis and in the folder. Nothing without this mark is ever emptied or deleted.
# Behind it stands which run it belongs to, so that no two runs are mixed.
MARK = "Made by the simulated demo of ReclaimRail. The demo may delete it."
MARK_KEY = "reclaimrail-simulated-demo"
# Longer than any end of a process. After it the number belongs to nobody again.
MARK_STAYS_SECONDS = 300
MARK_FILE = "made-by-the-simulated-demo.txt"
LOGS = ("razorpay", "shop", "api", "webhook", "capture", "workers", "web", "door")
KEPT = ("razorpay.json", "shop.sqlite3", *(f"{name}.log" for name in LOGS))
# The letters of the sample shop. Nothing is sent from there.
INBOX = "inbox"
CLOSED = "http://127.0.0.1:9"
# Ports of the processes behind the door. Only this computer sees them.
INSIDE = {
    "DEMO_WEB_INSIDE_PORT": 4300,
    "DEMO_API_INSIDE_PORT": 9300,
    "DEMO_WEBHOOK_INSIDE_PORT": 9301,
    "DEMO_SHOP_INSIDE_PORT": 9310,
    "DEMO_RAZORPAY_INSIDE_PORT": 9320,
}


def values(name: str) -> dict[str, str]:
    lines = (ROOT / "demo" / name).read_text(encoding="utf-8").splitlines()
    pairs = [line.partition("=") for line in lines if line and not line.startswith("#")]
    return {key: value for key, _, value in pairs}


def ports() -> dict[str, int]:
    given: dict[str, int | str] = {**INSIDE, **values("ports.env")}
    return {name: int(os.environ.get(name) or value) for name, value in given.items()}


def base() -> dict[str, str]:
    """Nothing of the settings of this computer gets in, and no way leads outside."""
    kept = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG")
    return {name: os.environ[name] for name in kept if name in os.environ} | {
        "PYTHONPATH": os.pathsep.join((str(ROOT), str(API))),
        "PYTHONUNBUFFERED": "1",
        "HTTP_PROXY": CLOSED,
        "HTTPS_PROXY": CLOSED,
        "NO_PROXY": "127.0.0.1,localhost",
        "NEXT_TELEMETRY_DISABLED": "1",
    }


def play_environment() -> dict[str, str]:
    at = ports()
    found = {
        "DEMO_API_URL": f"http://127.0.0.1:{at['DEMO_API_PORT']}",
        "DEMO_SHOP_URL": f"http://127.0.0.1:{at['DEMO_SHOP_PORT']}",
        "DEMO_RAZORPAY_URL": f"http://127.0.0.1:{at['DEMO_RAZORPAY_INSIDE_PORT']}",
        "DEMO_SHOWN_WEB_URL": f"http://localhost:{at['DEMO_WEB_PORT']}",
        "DEMO_SHOWN_SHOP_URL": f"http://localhost:{at['DEMO_SHOP_PORT']}",
    }
    if web_is_built():
        found["DEMO_WEB_URL"] = f"http://127.0.0.1:{at['DEMO_WEB_PORT']}"
    return base() | values("api.env") | values("shop.env") | found


def web_is_built() -> bool:
    return (WEB / ".next/BUILD_ID").exists() and (WEB / "node_modules/next").exists()


async def _database(url: str, *statements: str) -> list[Any]:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            found: list[Any] = []
            for statement in statements:
                result = await connection.execute(text(statement))
                found = list(result.scalars()) if result.returns_rows else []
            return found
    finally:
        await engine.dispose()


def mark_of_database(url: str) -> str | None:
    """None: there is no such database. An empty text: it is not ours."""
    found = asyncio.run(
        _database(
            url,
            "SELECT coalesce(shobj_description(oid, 'pg_database'), '') FROM pg_database "
            f"WHERE datname = '{DATABASE}'",  # noqa: S608
        )
    )
    return found[0] if found else None


def own_address(url: str) -> str:
    from sqlalchemy.engine import make_url

    return make_url(url).set(database=DATABASE).render_as_string(hide_password=False)


def place_of_redis(url: str) -> str:
    from redis.connection import parse_url

    found: dict[str, Any] = dict(parse_url(url))  # type: ignore[no-untyped-call]
    host = str(found.get("host", "127.0.0.1")).replace("localhost", "127.0.0.1").replace("'", "")
    return f"Redis {host}, port {found.get('port', 6379)}, number {found.get('db', 0)}"


def mark_of_folder(folder: Path) -> str | None:
    """None: nothing is in it. An empty text: it holds files that are not ours."""
    if (folder / MARK_FILE).is_file():
        return (folder / MARK_FILE).read_text(encoding="utf-8")
    return "" if folder.exists() and any(folder.iterdir()) else None


def mark_of_redis(redis: Any) -> str | None:
    """None: it is empty. An empty text: it holds data that is not ours."""
    if redis.exists(MARK_KEY):
        return str(redis.get(MARK_KEY).decode())
    return "" if redis.dbsize() else None


def prepare(database_url: str, redis_url: str, folder: Path) -> None:
    """Takes what is free or what belongs to the same run. First all is looked at, then marked."""
    from redis import Redis

    of_database, of_folder = mark_of_database(database_url), mark_of_folder(folder)
    with contextlib.closing(Redis.from_url(redis_url)) as redis:
        of_redis = mark_of_redis(redis)
        for mark, what in (
            (of_database, f"the database {DATABASE}"),
            (of_folder, f"the folder {folder}"),
            (of_redis, "this Redis database"),
        ):
            if mark is not None and not mark.startswith(MARK):
                raise SystemExit(f"Not started: {what} holds data that this demo did not make.")
        # An empty Redis is no other run: it may have been started again without its data.
        run = of_folder or f"{MARK} Run {uuid4().hex}. {place_of_redis(redis_url)}"
        if of_database != of_folder or of_redis not in (None, MARK, run):
            raise SystemExit(
                "Not started: the database, the Redis database and the folder are not of the same "
                "run of the demo. Use the ones that belong together, or reset first."
            )
        folder.mkdir(parents=True, exist_ok=True)
        (folder / MARK_FILE).write_text(run, encoding="utf-8")
        redis.set(MARK_KEY, run)
    if of_database is None:
        asyncio.run(
            _database(
                database_url,
                f'CREATE DATABASE "{DATABASE}"',
                f"COMMENT ON DATABASE \"{DATABASE}\" IS '{run}'",
            )
        )


def port_in_use() -> int | None:
    for port in ports().values():
        with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), 1):
            return port
    return None


def reset(database_url: str, redis_url: str, folder: Path) -> int:
    """Empties what carries the mark, names what it left alone, and then does not end with 0."""
    from redis import Redis

    if port := port_in_use():
        print(f"SIMULATED | Not reset: something still answers on port {port}. End the demo first.")
        return 1
    left: list[str] = []
    of_database, of_folder = mark_of_database(database_url), mark_of_folder(folder)
    place = place_of_redis(redis_url)
    for mark in {of_database, of_folder} - {None, "", MARK}:
        used = str(mark).partition(". Redis ")[2]
        if used and f"Redis {used}" != place:
            left.append(f"Redis {used}: the demo used this one, and you named another ({place})")
    if of_database is not None and of_database.startswith(MARK):
        asyncio.run(_database(database_url, f'DROP DATABASE "{DATABASE}" WITH (FORCE)'))
    elif of_database is not None:
        left.append(f"the database {DATABASE}: the demo did not make it")
    with contextlib.closing(Redis.from_url(redis_url)) as redis:
        of_redis = mark_of_redis(redis)
        if of_redis is not None and of_redis.startswith(MARK):
            redis.flushdb()
            # A worker that is just ending may still write a sign of life. It must not look like the
            # data of somebody else, so the mark stays for a while. It names no run: the next start
            # may take it. It ends by itself, or a later reset would empty data of somebody else.
            redis.set(MARK_KEY, MARK, ex=MARK_STAYS_SECONDS)
        elif of_redis is not None:
            left.append(f"{place}: it holds data without the mark of the demo")
    if of_folder is not None and not of_folder.startswith(MARK):
        left.append(f"the folder {folder}: it holds files without the mark of the demo")
    elif of_folder is None and of_database is not None and of_database.startswith(MARK):
        left.append(f"the files of the demo: they are not in {folder}, so another folder has them")
    elif of_folder is not None and left:
        left.append(f"the folder {folder}: it stays until the rest is reset")
    elif of_folder is not None:
        for name in (*KEPT, MARK_FILE):
            (folder / name).unlink(missing_ok=True)
        for letter in (folder / INBOX).glob("A-*.eml"):
            letter.unlink()
        with contextlib.suppress(OSError):
            (folder / INBOX).rmdir()  # Only when nothing else lies in it.
    if left:
        for each in left:
            print(f"SIMULATED | Not touched: {each}.")
        print("SIMULATED | The demo is NOT empty.")
        return 1
    print("SIMULATED | The demo is empty again.")
    return 0


def commands(database_url: str, redis_url: str, folder: Path) -> dict[str, tuple[Any, ...]]:
    """Each process with its arguments and environment, in the order of their start."""
    at = {name: str(port) for name, port in ports().items()}
    razorpay = f"127.0.0.1:{at['DEMO_RAZORPAY_INSIDE_PORT']}"
    shop = f"127.0.0.1:{at['DEMO_SHOP_INSIDE_PORT']}"
    webhook = f"127.0.0.1:{at['DEMO_WEBHOOK_INSIDE_PORT']}"
    product = (
        base()
        | values("api.env")
        | {
            "RECLAIMRAIL_DATABASE_URL": own_address(database_url),
            "RECLAIMRAIL_REDIS_URL": redis_url,
            "RECLAIMRAIL_ORIGINAL_ORDER_PAGE_URL": f"http://localhost:{at['DEMO_WEB_PORT']}",
            "SIMULATED_HOSTS": f'{{"api.razorpay.com": "{razorpay}", "shop.example": "{shop}"}}',
        }
    )
    guarded = ("-m", "tests.start_simulated")
    here = ("--host", "127.0.0.1", "--port")
    found: dict[str, tuple[Any, ...]] = {
        "razorpay": (
            [sys.executable, "-m", "demo.razorpay", at["DEMO_RAZORPAY_INSIDE_PORT"]],
            base()
            | values("api.env")
            | {
                "DEMO_RAZORPAY_FILE": str(folder / "razorpay.json"),
                "DEMO_WEBHOOK_URL": f"http://{webhook}/webhooks/razorpay",
            },
        ),
        "shop": (
            [sys.executable, "-m", "demo.shop"],
            base()
            | values("shop.env")
            | {
                "DEMO_RAZORPAY_URL": f"http://{razorpay}",
                "SAMPLE_SHOP_RECLAIMRAIL_URL": f"http://{webhook}",
                "SAMPLE_SHOP_DATABASE": str(folder / "shop.sqlite3"),
                "SAMPLE_SHOP_PORT": at["DEMO_SHOP_INSIDE_PORT"],
                "SAMPLE_SHOP_TEST_INBOX": str(folder / INBOX),
                "SAMPLE_SHOP_PAY_PAGE_URL": f"http://localhost:{at['DEMO_WEB_PORT']}",
                "SAMPLE_SHOP_OWN_URL": f"http://localhost:{at['DEMO_SHOP_PORT']}",
            },
        ),
        "api": (
            [sys.executable, *guarded, "uvicorn", "app.main:app", *here]
            + [at["DEMO_API_INSIDE_PORT"]],
            product,
        ),
        "webhook": (
            [sys.executable, *guarded, "uvicorn", "app.webhook_main:app", *here]
            + [at["DEMO_WEBHOOK_INSIDE_PORT"]],
            product,
        ),
        "workers": ([sys.executable, *guarded, "app.workers.all_workers"], product),
    }
    doors = {
        at["DEMO_API_PORT"]: f"127.0.0.1:{at['DEMO_API_INSIDE_PORT']}",
        at["DEMO_SHOP_PORT"]: shop,
    }
    if web_is_built():
        doors[at["DEMO_WEB_PORT"]] = f"127.0.0.1:{at['DEMO_WEB_INSIDE_PORT']}"
        found["web"] = (
            ["node", str(WEB / "node_modules/next/dist/bin/next"), "start", str(WEB)]
            + ["--hostname", "127.0.0.1", "--port", at["DEMO_WEB_INSIDE_PORT"]],
            base()
            | values("web.env")
            | {"RECLAIMRAIL_API_BASE_URL": f"http://127.0.0.1:{at['DEMO_API_INSIDE_PORT']}"},
        )
    found["door"] = (
        [sys.executable, "-m", "demo.door"],
        base() | {"DEMO_DOORS": ",".join(f"{port}={target}" for port, target in doors.items())},
    )
    return found


def answers(url: str) -> bool:
    try:
        with build_opener(ProxyHandler({})).open(url, timeout=3) as answer:
            return bool(answer.status == 200)
    except HTTPError as error:
        # The entry for notices has no address for this. A "not found" is an answer too.
        return error.code < 500
    except OSError:
        return False


@contextlib.contextmanager
def running(
    database_url: str,
    redis_url: str,
    folder: Path,
    arrange: Callable[[dict[str, tuple[Any, ...]]], dict[str, tuple[Any, ...]]] = dict,
) -> Iterator[dict[str, Any]]:
    """``arrange`` may look at the empty places and change the processes before they start."""
    prepare(database_url, redis_url, folder)
    wanted = arrange(commands(database_url, redis_url, folder))
    # From a folder without a .env, so that the owner's file is never read.
    product = wanted["api"][1]
    subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", "-c", str(API / "alembic.ini"), "upgrade", "head"],
        cwd=folder,
        env=product,
        check=True,
        capture_output=True,
    )
    processes: dict[str, subprocess.Popen[bytes]] = {}

    def start(name: str) -> None:
        arguments, environment = wanted[name]
        with (folder / f"{name}.log").open("ab") as log:
            processes[name] = subprocess.Popen(  # noqa: S603
                arguments, cwd=folder, env=environment, stdout=log, stderr=log
            )

    try:
        for name in wanted:
            start(name)
        at = ports()
        needed = [f"http://127.0.0.1:{at['DEMO_API_PORT']}/health/ready"]
        needed += [f"http://127.0.0.1:{at['DEMO_SHOP_PORT']}/health"]
        needed += [f"http://127.0.0.1:{at['DEMO_WEBHOOK_INSIDE_PORT']}/"]
        if web_is_built():
            needed += [f"http://127.0.0.1:{at['DEMO_WEB_PORT']}/access"]
        deadline = time.monotonic() + 90
        while not all(answers(url) for url in needed):
            ended = [name for name, process in processes.items() if process.poll() is not None]
            if ended or time.monotonic() > deadline:
                raise SystemExit(f"The demo did not start: {ended or needed}. Logs: {folder}")
            time.sleep(0.5)
        yield {"processes": processes, "start": start}
    finally:
        for process in processes.values():
            process.terminate()
        for process in processes.values():
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()


def play() -> int:
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "demo.play"], env=play_environment(), check=False
    ).returncode


def main() -> int:
    asked = argparse.ArgumentParser(description="The simulated demo without containers")
    asked.add_argument("what", choices=("start", "play", "reset"))
    asked.add_argument("--database-url")
    asked.add_argument("--redis-url")
    asked.add_argument("--folder", type=Path, default=ROOT / ".runtime/demo")
    given = asked.parse_args()
    if given.what == "play":
        return play()
    if not given.database_url or not given.redis_url:
        asked.error("start and reset need --database-url and --redis-url")
    folder = given.folder.resolve()
    if given.what == "reset":
        return reset(given.database_url, given.redis_url, folder)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with (
        contextlib.suppress(KeyboardInterrupt),
        running(given.database_url, given.redis_url, folder) as found,
    ):
        print("SIMULATED | The demo runs. In another window: python -m demo.local play", flush=True)
        print("SIMULATED | Ctrl+C ends it.", flush=True)
        while all(process.poll() is None for process in found["processes"].values()):
            time.sleep(1)
        print(f"SIMULATED | A process ended by itself. Logs: {folder}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
