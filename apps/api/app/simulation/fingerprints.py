"""Which code and which libraries a saved run belongs to.

The first locks hash only a part of the product (``tuning.product_hash``). They stay as they
are. New runs also store this wider fingerprint, which covers everything the product runs on.
"""

import sys
from hashlib import sha256
from pathlib import Path
from typing import Final

from app.simulation.runner import digest

API_FOLDER: Final = Path(__file__).resolve().parents[2]
# The simulation has its own hash. Reports about AI models never run inside it.
NOT_THE_PRODUCT: Final = ("app/simulation/", "app/evaluation/")
LIBRARIES: Final = "uv.lock"


def product_files(folder: Path = API_FOLDER) -> dict[str, str]:
    files = [*(folder / "app").rglob("*.py"), *(folder / "migrations").rglob("*.py")]
    names = {path.relative_to(folder).as_posix(): path for path in files}
    return {
        name: sha256(names[name].read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for name in sorted(names)
        if not name.startswith(NOT_THE_PRODUCT)
    }


def fingerprint(folder: Path = API_FOLDER) -> dict[str, str]:
    libraries = (folder / LIBRARIES).read_bytes().replace(b"\r\n", b"\n")
    return {
        "whole_product_sha256": digest(product_files(folder)),
        "libraries_sha256": sha256(libraries).hexdigest(),
        "python": ".".join(str(part) for part in sys.version_info[:3]),
    }
