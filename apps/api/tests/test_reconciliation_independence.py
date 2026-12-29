"""The second calculation of the money shares no code with what it checks.

If it used one function of the product, a fault in that function would be right in both places. So
it may import only the standard library, SQLAlchemy and itself. Its command also opens the database.
"""

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "app/reconciliation"
FILES = sorted(PACKAGE.rglob("*.py"))
OWN = "app.reconciliation"
# Only the command line may read the settings and open the database. It calculates nothing.
ALLOWED_FOR_COMMAND = {"app.core.database"}
# Ways to load code that an import statement does not show.
HIDDEN_WAYS = {"__import__", "import_module", "exec", "eval", "compile", "run_module", "run_path"}


def problems_of(source: str, name: str = "money.py") -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source)):
        modules: list[str] = []
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                found.append("a relative import")
            modules = [node.module or ""]
            if node.module == "app":
                modules = [f"app.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.Name | ast.Attribute):
            called = node.id if isinstance(node, ast.Name) else node.attr
            found += [f"hidden loading: {called}"] if called in HIDDEN_WAYS else []
        for module in modules:
            top = module.partition(".")[0]
            if not (
                module == OWN
                or module.startswith(f"{OWN}.")
                or top == "sqlalchemy"
                or (top in sys.stdlib_module_names and top not in {"importlib", "runpy"})
                or (name == "__main__.py" and module in ALLOWED_FOR_COMMAND)
            ):
                found.append(f"import of {module}")
    return found


@pytest.mark.parametrize("file", FILES, ids=lambda file: file.name)
def test_no_file_imports_what_it_checks(file: Path) -> None:
    assert problems_of(file.read_text(encoding="utf-8"), file.name) == []


@pytest.mark.parametrize(
    "source",
    [
        "from app.domain.payments import read_refunds",
        "from app.services import purchase_service",
        "from app import services",
        "import app.services.payment_refund_service as other",
        "from app.db.models.payment import PaymentAttempt",
        "from app.integrations.razorpay.payment_events import told_total",
        "from app.core.database import get_session_factory",
        "from ..domain import payments",
        "def late():\n    from app.domain.payments import read_refunds",
        "import importlib",
        "__import__('app.services.purchase_service')",
        "import razorpay",
    ],
)
def test_this_test_notices_each_way_in(source: str) -> None:
    assert problems_of(source)


def loaded_with(module: str) -> list[str]:
    """What really stands in memory, whatever the files say."""
    script = (
        f"import sys, {module}; "
        "print(*sorted(name for name in sys.modules if name.split('.')[0] == 'app'))"
    )
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=PACKAGE.parents[1],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()


def test_loading_it_loads_nothing_of_the_product() -> None:
    loaded = loaded_with(OWN)
    assert OWN in loaded
    assert [name for name in loaded if name != "app" and not name.startswith(OWN)] == []


def test_what_reports_a_difference_cannot_reach_a_stop_and_the_other_way_round() -> None:
    """A difference of the money pauses nobody (``DEC-257``); only an impossible state does."""
    stop = "app.services.recovery_stop_service"
    reports = loaded_with("app.services.money_difference_monitor")
    assert OWN in reports
    allowed = {"app", "app.services", "app.services.money_difference_monitor"}
    assert [name for name in reports if name not in allowed and not name.startswith(OWN)] == []
    pauses = loaded_with("app.services.recovery_invariant_monitor")
    assert stop in pauses
    assert [name for name in pauses if name.startswith(OWN) or "money_difference" in name] == []


def test_every_statement_only_reads() -> None:
    """PostgreSQL refuses a change too, because the transaction is read-only."""
    source = (PACKAGE / "records.py").read_text(encoding="utf-8")
    statements = [
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "FROM " in node.value
    ]
    assert len(statements) >= 10
    writes = r"\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|ALTER|DROP|CREATE|GRANT|LOCK|CALL|NOTIFY)\b"
    assert [item for item in statements if re.search(writes, item)] == []
    for file in FILES:
        text = file.read_text(encoding="utf-8")
        assert ".commit(" not in text, file.name
