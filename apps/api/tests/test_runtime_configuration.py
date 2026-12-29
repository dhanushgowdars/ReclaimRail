"""The files that people copy and start must match the code. They have drifted apart before."""

import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import SecretStr

from app.core.config import Settings
from app.services.recovery_approval_service import DEFAULT_APPROVAL_WINDOW
from app.services.worker_supervision_service import WorkerName
from app.workers.all_workers import WORKERS
from tests.conftest import SECONDS_OF_A_NEW_FILE, SECONDS_OF_FILES, files_of_part

ROOT = Path(__file__).resolve().parents[3]
PREFIX = "RECLAIMRAIL_"
# Where the example deliberately differs from the default in the code, and why.
DIFFERENT = {
    "database_url": "a pattern to fill in",
    "redis_url": "a pattern to fill in",
    "gemini_fallback_model_name": "a model name does nothing without the key",
    "groq_model_name": "a model name does nothing without the key",
}


def example(path: str) -> dict[str, str]:
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    pairs = [line.partition("=") for line in lines if line and not line.startswith("#")]
    names = [name for name, _, _ in pairs]
    assert len(names) == len(set(names)), "a setting is listed twice"
    return {name: value for name, _, value in pairs}


API = {name.removeprefix(PREFIX).lower(): v for name, v in example("apps/api/.env.example").items()}


def manifest() -> list[dict[str, object]]:
    found = json.loads((ROOT / "ops/local-processes.json").read_text(encoding="utf-8"))
    return list(found["processes"])


def test_the_example_lists_every_setting_and_no_other() -> None:
    # The name and version of the product are not settings.
    assert set(API) == set(Settings.model_fields) - {"app_name", "app_version"}


def test_the_example_can_be_copied_without_changing_any_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(f"{PREFIX}{name.upper()}", raising=False)
    code = Settings(_env_file=None)
    for name, value in API.items():
        # Also the empty ones: they stand in the copy too, and once stopped the start (T-56).
        monkeypatch.setenv(f"{PREFIX}{name.upper()}", value)
    copied = Settings(_env_file=None)

    changed = {
        name
        for name in Settings.model_fields
        if getattr(copied, name) != getattr(code, name) and API.get(name) != ""
    }
    # An empty line means "not given", as text or as a secret.
    for name in (name for name, value in API.items() if value == ""):
        given = getattr(copied, name)
        assert not (given.get_secret_value() if isinstance(given, SecretStr) else given), name
    assert changed <= set(DIFFERENT)


def test_an_approval_ends_after_24_hours_everywhere() -> None:
    assert Settings(_env_file=None).recovery_approval_ttl_seconds == 86_400
    assert timedelta(seconds=86_400) == DEFAULT_APPROVAL_WINDOW
    for path in (
        "apps/api/.env.example",
        "README.md",
        "docs/operations/local-control-plane.md",
    ):
        text = (ROOT / path).read_text(encoding="utf-8")
        assert re.findall(r"RECOVERY_APPROVAL_TTL_SECONDS=(\d+)", text) == ["86400"], path


def test_no_example_holds_a_secret_and_outside_ai_is_off() -> None:
    settings = Settings(_env_file=None)
    secrets = [
        name
        for name, field in Settings.model_fields.items()
        if "SecretStr" in str(field.annotation)
    ]
    assert "groq_api_key" in secrets and "razorpay_key_secret" in secrets
    for name in secrets:
        assert API[name] in {"", "{}"} or name in DIFFERENT, name
    for path in (".env.example", "apps/web/.env.example"):
        for name, value in example(path).items():
            if re.search("PASSWORD|TOKEN|SECRET$|CODE", name):
                assert value in {"", "replace-with-local-password"}, name
    assert settings.groq_api_key is None and settings.gemini_api_key is None
    assert settings.customer_message_ai_mode == "off"
    assert settings.recovery_investigator_on_request_enabled is False
    assert not settings.recovery_general_intake_enabled
    assert not settings.incident_test_drill_enabled
    # Every new read at Razorpay waits for the owner.
    assert not settings.missing_payment_lookup_enabled and not settings.downtime_reads_enabled
    assert settings.recovery_investigator_max_total_tokens == 12_000


def test_every_worker_is_started_and_supervised() -> None:
    workers = [item for item in manifest() if item["kind"] == "worker"]
    assert sorted(str(item["worker_name"]) for item in workers) == sorted(WorkerName)
    modules = {str(item["arguments"][-1]) for item in workers}  # type: ignore[index]
    files = {
        f"app.workers.{path.stem}" for path in (ROOT / "apps/api/app/workers").glob("*_worker.py")
    }
    assert modules == files


def test_all_workers_in_one_process_are_the_same_workers() -> None:
    assert set(WORKERS) == set(WorkerName)
    started = {
        item["worker_name"]: item["arguments"][-1] for item in manifest() if "worker_name" in item
    }  # type: ignore[index]
    assert {name: run.__module__ for name, run in WORKERS.items()} == started


def test_the_containers_start_the_same_product() -> None:
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    app = yaml.safe_load((ROOT / "compose.app.yaml").read_text(encoding="utf-8"))
    # The Windows script starts compose.yaml and expects only the databases there.
    assert set(compose["services"]) == {"postgres", "redis"}
    services = app["services"]
    assert set(services) == {"migrate", "api", "webhook", "workers", "web", "sample-shop"}
    assert services["workers"]["command"][-1] == "app.workers.all_workers"
    assert services["sample-shop"]["profiles"] == ["shop"], "the example starts only when asked"
    for name, service in services.items():
        # Nothing is open to other computers, and every service waits for the one before it.
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), name
        folder = service.get("build")
        if folder is not None:
            dockerfile = (ROOT / folder / "Dockerfile").read_text(encoding="utf-8")
            assert re.search(r"^USER (nobody|node)$", dockerfile, re.MULTILINE), name
    asked = set(re.findall(r"\$\{(\w+)", (ROOT / "compose.app.yaml").read_text(encoding="utf-8")))
    assert asked <= set(example(".env.example"))
    given = set(services["api"]["environment"])
    assert given == {f"{PREFIX}DATABASE_URL", f"{PREFIX}REDIS_URL"}, (
        "no rule differs in a container"
    )


def demo_compose() -> dict[str, Any]:
    found: dict[str, Any] = yaml.safe_load((ROOT / "compose.demo.yaml").read_text(encoding="utf-8"))
    return found


def test_the_demo_starts_the_same_product_and_no_other_databases() -> None:
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    app = yaml.safe_load((ROOT / "compose.app.yaml").read_text(encoding="utf-8"))
    demo = demo_compose()["services"]
    for name in ("postgres", "redis"):
        assert demo[name]["image"] == compose["services"][name]["image"]
    for name in ("migrate", "web"):
        assert demo[name]["build"] == app["services"][name]["build"]
    assert demo["razorpay"]["build"] == app["services"]["sample-shop"]["build"]
    # The same start, only behind the client that reaches nothing but the stand-ins.
    guard = ["python", "-m", "tests.start_simulated"]
    assert demo["workers"]["command"] == guard + app["services"]["workers"]["command"][2:]
    assert demo["webhook"]["command"] == guard + app["services"]["webhook"]["command"]
    assert demo["api"]["command"][:5] == [*guard, "uvicorn", "app.main:app"]


def test_the_demo_has_no_way_outside_and_is_apart_from_the_owners_data() -> None:
    demo = demo_compose()
    assert demo["networks"]["inside"] == {"internal": True}
    for name, service in demo["services"].items():
        assert "network_mode" not in service and "extra_hosts" not in service, name
        assert service["networks"] == (["inside", "outside"] if name == "door" else ["inside"]), (
            name
        )
        assert ("ports" in service) == (name == "door"), name
        # A folder of the repository is only read. Everything written goes to a volume of the demo.
        for volume in service.get("volumes", []):
            assert volume.endswith(":ro") or volume.split(":")[0] in demo["volumes"], name
    for port in demo["services"]["door"]["ports"]:
        assert port.startswith("127.0.0.1:${DEMO_")
    others = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    assert demo["name"] != others["name"]
    text = (ROOT / "compose.demo.yaml").read_text(encoding="utf-8")
    assert set(re.findall(r"\$\{(\w+)", text)) == set(example("demo/ports.env"))
    images = {service["image"] for service in demo["services"].values() if "build" in service}
    assert all(image.startswith("reclaimrail-demo-") for image in images)
    lines = re.findall(r"^\s+env_file: (.*)$", text, re.MULTILINE)
    files = {name for line in lines for name in line.strip("[]").split(", ")}
    assert files == {"demo/api.env", "demo/web.env", "demo/shop.env"}


def test_the_demo_uses_existing_switches_and_changes_no_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(f"{PREFIX}{name.upper()}", raising=False)
    code = Settings(_env_file=None)
    page = {f"{PREFIX}ORIGINAL_ORDER_PAGE_URL": "http://localhost:3300"}
    given = example("demo/api.env") | page
    assert {name.removeprefix(PREFIX).lower() for name in given} <= set(Settings.model_fields)
    for name, value in given.items():
        monkeypatch.setenv(name, value)
    demo = Settings(_env_file=None)
    changed = {name for name in Settings.model_fields if getattr(demo, name) != getattr(code, name)}
    names_and_keys = {
        name
        for name in changed
        if name.startswith("original_order_")
        and name != "original_order_recovery_enabled"
        or name.endswith(("_token", "_key", "_keys", "_key_id", "_key_secret", "_account_id"))
        or name == "razorpay_webhook_secret"
    }
    # Anything else would be another rule than in the product. A new line here needs a reason.
    assert changed - names_and_keys == {
        "app_env",
        "original_order_recovery_enabled",
        # So that it also works at night. The README names both for a demo.
        "contact_hours_start",
        "contact_hours_end",
        # Only how often a worker looks.
        "outbox_poll_interval_seconds",
        "recovery_action_poll_interval_seconds",
    }
    assert set(example("demo/shop.env")) <= set(example("apps/sample-shop/.env.example"))
    assert set(example("demo/web.env")) <= set(example("apps/web/.env.example"))


def test_the_demo_holds_only_values_that_open_nothing() -> None:
    fake = re.compile("demo-|simulated-|rzp_test_Simulated$|acc_demo$")
    for path in ("demo/api.env", "demo/web.env", "demo/shop.env"):
        for name, value in example(path).items():
            if re.search("TOKEN|SECRET|PASSWORD|CODE$|_KEY", name) and value:
                found = json.loads(value).values() if value.startswith("{") else [value]
                assert all(fake.match(each) for each in found), name
    api, shop, web = (example(f"demo/{name}.env") for name in ("api", "shop", "web"))
    # One value in two files must be the same value.
    shared = json.loads(api[f"{PREFIX}MERCHANT_MESSAGE_KEYS"])
    assert shared == {"acc_demo": shop["SAMPLE_SHOP_SHARED_SECRET"]}
    for name in ("ACCOUNT_ID", "KEY_ID", "KEY_SECRET"):
        assert shop[f"SAMPLE_SHOP_RAZORPAY_{name}"] == api[f"{PREFIX}RAZORPAY_{name}"]
    assert all(api[name] == value for name, value in web.items() if name in api)


def test_no_secret_gets_into_an_image() -> None:
    api = (ROOT / "apps/api/Dockerfile.dockerignore").read_text(encoding="utf-8").split()
    assert "*" in api and not any(".env" in line for line in api if line.startswith("!"))
    assert (
        ".env*" in (ROOT / "apps/web/Dockerfile.dockerignore").read_text(encoding="utf-8").split()
    )
    shop = (ROOT / "apps/sample-shop/Dockerfile").read_text(encoding="utf-8")
    assert re.findall(r"^COPY (.*)$", shop, re.MULTILINE) == ["shop.py ./"]


def test_images_use_the_versions_that_ci_tests() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    api = (ROOT / "apps/api/Dockerfile").read_text(encoding="utf-8")
    web = (ROOT / "apps/web/Dockerfile").read_text(encoding="utf-8")
    python = set(re.findall(r'python-version: "([\d.]+)"', ci))
    assert set(re.findall(r"python:([\d.]+)-slim", api)) == python
    assert set(re.findall(r'^\s+version: "([\d.]+)"', ci, re.MULTILINE)) == set(
        re.findall(r"uv==([\d.]+)", api)
    )
    node = {found.split(".")[0] for found in re.findall(r"node-version: \"?([\d.]+)", ci)}
    assert set(re.findall(r"node:(\d+)-alpine", web)) == node


def test_the_example_of_the_shop_names_every_setting_it_reads() -> None:
    names = set(example("apps/sample-shop/.env.example"))
    code = (ROOT / "apps/sample-shop/shop.py").read_text(encoding="utf-8")
    needed = {f"SAMPLE_SHOP_{name}" for name in re.findall(r'need\("(\w+)"\)', code)}
    assert names == needed | set(re.findall(r'"(SAMPLE_SHOP_\w+)"', code))


def test_ci_uses_the_same_databases_as_the_local_setup() -> None:
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    local = {name: service["image"] for name, service in compose["services"].items()}
    for job in ci["jobs"].values():
        for name, service in job.get("services", {}).items():
            assert service["image"] == local[name]
    asked = set(re.findall(r"\$\{(\w+)", (ROOT / "compose.yaml").read_text(encoding="utf-8")))
    assert asked == set(example(".env.example"))


def test_the_parts_in_ci_run_every_backend_test_once() -> None:
    """T-44. A test file that no part runs would look like a passed one."""
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    tests = jobs["backend-tests"]
    numbers = tests["strategy"]["matrix"]["part"]
    assert numbers == list(range(1, len(numbers) + 1))
    assert tests["strategy"]["fail-fast"] is False
    commands = [step.get("run", "") for step in tests["steps"]]
    assert f"uv run --frozen pytest -v --part ${{{{ matrix.part }}}}/{len(numbers)}" in commands

    files = sorted(path.name for path in Path(__file__).parent.glob("test_*.py"))
    parts = [files_of_part(files, f"{number}/{len(numbers)}") for number in numbers]
    assert sorted(name for part in parts for name in part) == files
    assert files_of_part(files, "1/1") == set(files)
    # A new file has no measured time yet and still runs once.
    with_new = [*files, "test_a_new_one.py", "test_zz_new.py"]
    parts = [files_of_part(reversed(with_new), f"{number}/{len(numbers)}") for number in numbers]
    assert sorted(name for part in parts for name in part) == sorted(with_new)
    for wrong in ("0/4", "5/4", "4", "a/b", ""):
        with pytest.raises(pytest.UsageError):
            files_of_part(files, wrong)


def test_no_part_of_the_tests_takes_much_longer_than_the_others() -> None:
    """By the measured times. In alphabetical turns one part took 12 minutes and another 5."""
    files = {path.name for path in Path(__file__).parent.glob("test_*.py")}
    assert set(SECONDS_OF_FILES) <= files, "a file that is gone keeps no time"
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    tests = jobs["backend-tests"]
    parts = len(tests["strategy"]["matrix"]["part"])
    seconds = [
        sum(SECONDS_OF_FILES.get(name, SECONDS_OF_A_NEW_FILE) for name in part)
        for part in (files_of_part(files, f"{number}/{parts}") for number in range(1, parts + 1))
    ]
    assert max(seconds) <= 1.05 * sum(seconds) / parts, seconds
    # GitHub's computers differ by a third, and what stands around the tests takes a minute.
    assert max(seconds) * 4 / 3 + 60 < tests["timeout-minutes"] * 60, seconds


def test_the_required_backend_check_fails_unless_every_other_job_passed() -> None:
    """GitHub counts a skipped required check as passed, so this job always runs and looks. It asks
    for every job of the file, also for one that is added later."""
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    assert {jobs[name]["name"] for name in ("backend", "browser", "frontend")} == {
        "Backend quality",
        "Browser tests",
        "Frontend quality",
    }
    backend = jobs["backend"]
    assert set(backend["needs"]) == set(jobs) - {"backend"}
    assert {
        "backend-code",
        "backend-tests",
        "studies",
        "browser",
        "containers",
        "demo",
        "frontend",
    } <= set(backend["needs"])
    assert backend["if"] == "always()"
    assert "continue-on-error" not in str(jobs)
    (step,) = backend["steps"]
    for name in backend["needs"]:
        assert f'test "${{{{ needs.{name}.result }}}}" = success' in step["run"]


def test_files_named_in_the_readme_exist() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for link in re.findall(r"\]\(((?:docs|apps|ops|scripts)/[^)#]+)\)", text):
        assert (ROOT / link).exists(), link
    assert "compose.yaml" in text and "docker-compose" not in text
