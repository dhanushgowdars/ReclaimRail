"""Counts behind part 3 of the report. Reads only. Run: python count_statuses.py"""

import collections
import pathlib
import re

from rows import MAIN

MATRIX = pathlib.Path(__file__).resolve().parents[3] / "ACCEPTANCE-MATRIX.md"
WORDS = ("NOT IMPLEMENTED", "NEEDS INSPECTION", "VERIFIED", "PARTIAL", "BROKEN", "OBSOLETE")
ROW = re.compile(r"\| ((?:BASE|G1|G1A|G2|P17B|DEMO|REG|EFF|AR|F)-\d+) \|")

first: dict[str, str] = {}
for line in MATRIX.read_text(encoding="utf-8").splitlines():
    found = ROW.match(line)
    if found and found[1] not in first:
        cells = [cell.strip() for cell in line.split("|")[2:]]
        word = next((cell for cell in cells if cell in WORDS), None)
        if word:
            first[found[1]] = word

families: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
for name, word in first.items():
    families[name.rsplit("-", 1)[0]][word] += 1
print("Acceptance matrix, rows:", len(first), dict(collections.Counter(first.values())))
for family, count in families.items():
    print(" ", family, sum(count.values()), dict(count))
print("Report, rows:", len(MAIN))
print("  status:", dict(collections.Counter(row[2] for row in MAIN)))
print("  feasibility:", dict(collections.Counter(row[8] for row in MAIN)))
