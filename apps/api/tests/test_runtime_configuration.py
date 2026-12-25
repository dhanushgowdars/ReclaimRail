"""The files that people copy and start must match the code. They have drifted apart before."""

import json
import re
from datetime import timedelta
from pathlib import Path

import pytest
import yaml

from app.core.config import Settings
from app.services.recovery_approval_service import DEFAULT_APPROVAL_WINDOW
from app.services.worker_supervision_service import WorkerName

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
        if value:
            monkeypatch.setenv(f"{PREFIX}{name.upper()}", value)
    copied = Settings(_env_file=None)

    changed = {
        name for name in Settings.model_fields if getattr(copied, name) != getattr(code, name)
    }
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
    assert settings.recovery_investigator_max_total_tokens == 12_000


def test_every_worker_is_started_and_supervised() -> None:
    workers = [item for item in manifest() if item["kind"] == "worker"]
    assert sorted(str(item["worker_name"]) for item in workers) == sorted(WorkerName)
    modules = {str(item["arguments"][-1]) for item in workers}  # type: ignore[index]
    files = {
        f"app.workers.{path.stem}" for path in (ROOT / "apps/api/app/workers").glob("*_worker.py")
    }
    assert modules == files


def test_ci_uses_the_same_databases_as_the_local_setup() -> None:
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    local = {name: service["image"] for name, service in compose["services"].items()}
    for job in ci["jobs"].values():
        for name, service in job.get("services", {}).items():
            assert service["image"] == local[name]
    asked = set(re.findall(r"\$\{(\w+)", (ROOT / "compose.yaml").read_text(encoding="utf-8")))
    assert asked == set(example(".env.example"))


def test_files_named_in_the_readme_exist() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for link in re.findall(r"\]\(((?:docs|apps|ops|scripts)/[^)#]+)\)", text):
        assert (ROOT / link).exists(), link
    assert "compose.yaml" in text and "docker-compose" not in text
