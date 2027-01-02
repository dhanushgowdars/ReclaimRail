"""Check that the plan, the tracker and the mapping agree. Reads files only; needs no package.

Run from anywhere: python docs/product/execution/check_plan.py
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRODUCT = HERE.parent
ROOT = PRODUCT.parent.parent
SESSIONS = {"A", "B", "C", "D", "L", "F", "I", "V", "O"}
CLASSES = {
    "FEASIBLE NOW", "FEASIBLE AFTER DEPENDENCIES", "NEEDS BOUNDED PROTOTYPE",
    "NEEDS EXTERNAL PROVIDER CONFIRMATION", "NEEDS INDEPENDENT DATA",
    "NEEDS ARCHITECTURAL CHANGE", "CURRENTLY UNSAFE", "INSUFFICIENT EVIDENCE",
}
OLDER = {
    "P14": 7, "P15": 12, "P16": 17, "P17": 16, "P17B": 24, "P18": 12, "P19": 10, "P20": 10,
    "P21": 11, "P22": 10, "P23": 12, "REG": 12, "BASE": 14, "G1": 12, "G1A": 8, "G2": 10, "RR": 18,
}
PACKAGE = re.compile(r"\bW\d\.\d+\b")
problems: list[str] = []


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def cells(line: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def rows(text: str) -> list[list[str]]:
    return [cells(x) for x in text.splitlines() if x.startswith("| **W")]


def expand(text: str) -> set[str]:
    """'P16-01 to P16-09, P16-11' and 'R01' -> single IDs."""
    found: set[str] = set()
    for a, b, _, c in re.findall(r"\b([A-Z][A-Z0-9]*)-(\d{2})(?: to ([A-Z][A-Z0-9]*)-(\d{2}))?", text):
        found |= {f"{a}-{n:02d}" for n in range(int(b), int(c or b) + 1)}
    return found | set(re.findall(r"\bR\d\d\b", text))


def first_cells(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in text.splitlines():
        if line.startswith("| **"):
            row = cells(line)
            for one in expand(row[0]):
                out.setdefault(one, row)
    return out


def main() -> int:
    roadmap = read(PRODUCT / "MASTER-ROADMAP.md")
    plan_text = roadmap.split("## Phases 0 to 8")[1].split("\n## ")[0]
    plan = {PACKAGE.search(r[0])[0]: r for r in rows(plan_text)}  # type: ignore[index]
    decisions = set(re.findall(r"^\| \*\*(OD-\d+)\*\*", read(HERE / "OWNER-DECISIONS.md"), re.MULTILINE))

    # 1. every package is complete and its needs exist, without a circle
    needs: dict[str, set[str]] = {}
    for name, row in plan.items():
        if len(row) != 8 or not all(row):
            problems.append(f"{name}: row of the roadmap is not complete")
        needs[name] = set(PACKAGE.findall(row[4]))
        owner = row[7].split(";")[0]
        if owner not in SESSIONS:
            problems.append(f"{name}: no session owns it")
        for one in re.findall(r"OD-\d+", row[7]):
            if one not in decisions:
                problems.append(f"{name}: {one} is unknown")
        problems.extend(f"{name}: needs unknown {n}" for n in needs[name] if n not in plan)
    done: set[str] = set()
    while len(done) < len(plan):
        new = {n for n in plan if n not in done and needs[n] <= done}
        if not new:
            problems.append(f"needs go in a circle: {sorted(set(plan) - done)}")
            break
        done |= new

    # 2. tracker and feasibility hold the same packages, the same owner and the same needs
    tracker = {PACKAGE.search(r[0])[0]: r for r in rows(read(HERE / "TRACKER.md"))}  # type: ignore[index]
    fit = {PACKAGE.search(r[0])[0]: r for r in rows(read(HERE / "FEASIBILITY.md"))}  # type: ignore[index]
    if set(tracker) != set(plan):
        problems.append(f"tracker and roadmap differ: {sorted(set(tracker) ^ set(plan))}")
    for name in set(tracker) & set(plan):
        if tracker[name][1] != plan[name][7].split(";")[0]:
            problems.append(f"{name}: another owner in the tracker")
        if set(PACKAGE.findall(tracker[name][9])) != needs[name]:
            problems.append(f"{name}: other needs in the tracker")
    for name in plan:
        if not name.startswith("W0.") and not any(c in fit.get(name, [""])[0] for c in CLASSES):
            problems.append(f"{name}: no class of feasibility")

    # 3. every requirement has a place, and the roadmap names it in that package
    matrix = read(PRODUCT / "ACCEPTANCE-MATRIX.md")
    wanted = set()
    for line in matrix.splitlines():
        found = re.match(r"^\| \**((?:F|AR|DEMO|EFF|OP|P\d+B?|REG|BASE|G1A?|G2)-\d{2})\**\s*\|", line)
        if found:
            wanted.add(found[1])
    wanted |= {f"{p}-{n:02d}" for p, last in OLDER.items() for n in range(1, last + 1)}
    wanted |= {f"R{n:02d}" for n in range(1, 21)}
    trace = first_cells(read(HERE / "TRACEABILITY.md"))
    future = read(PRODUCT / "FUTURE-FEATURES.md")
    placed = deferred = 0
    for one in sorted(wanted):
        row = trace.get(one)
        if row is None:
            problems.append(f"{one}: not in TRACEABILITY.md")
            continue
        text = " | ".join(row)
        if "deferred by the owner" in text:
            deferred += 1
            if one not in future:
                problems.append(f"{one}: deferred, but not in FUTURE-FEATURES.md")
        elif not PACKAGE.search(text):
            problems.append(f"{one}: no package")
        else:
            placed += 1
    problems.extend(
        f"TRACEABILITY.md names unknown {n}"
        for n in set(PACKAGE.findall(read(HERE / "TRACEABILITY.md"))) - set(plan)
    )
    for name, row in plan.items():
        short = row[2].replace("..", " to ")
        short = re.sub(r"([A-Z0-9]+)-(\d\d) to (\d\d)", r"\1-\2 to \1-\3", short)
        for one in expand(short) - {"RR-00"}:
            if one in trace and name not in " ".join(trace[one]):
                problems.append(f"{name} names {one}, TRACEABILITY.md does not send it there")

    # 4. every open entry of the tracker of defects has a package
    register = read(PRODUCT / "PRODUCT-IMPROVEMENT-REGISTER.md")
    mapped = set(re.findall(r"\bT-\d+\b", read(HERE / "TRACEABILITY.md")))
    open_entries = 0
    for line in register.splitlines():
        found = re.match(r"^\| \**(T-\d+)\**", line)
        if found and re.match(r"^\**[a-z ]*?\b(open|failed|limit)\b", cells(line)[3]):
            open_entries += 1
            if found[1] not in mapped:
                problems.append(f"{found[1]}: open, without a package")

    # 5. each file has one owner
    block = read(HERE / "SESSIONS.md").split("```ownership\n")[1].split("```")[0]
    owners: dict[str, str] = {}
    for line in block.splitlines():
        pattern, who = line.rsplit(" ", 1)
        if pattern in owners:
            problems.append(f"two owners for {pattern}")
        if who not in SESSIONS | {"-"}:
            problems.append(f"{pattern}: unknown owner {who}")
        owners[pattern] = who
    files = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split("\n")
    used: set[str] = set()
    for name in filter(None, files):
        fits = [p for p in owners if name == p or (p[-1] in "/*" and name.startswith(p.rstrip("*")))]
        if fits:
            used.add(max(fits, key=len))
        elif "/" in name:
            problems.append(f"{name}: nobody owns it")
    for pattern in set(owners) - used:
        if "/log-" not in pattern and "shadow_report_service" not in pattern:
            problems.append(f"{pattern}: fits no file")

    # 6. links and paths
    texts = [HERE / n for n in sorted(p.name for p in HERE.glob("*.md"))]
    for path in [*texts, PRODUCT / "MASTER-ROADMAP.md", ROOT / "AGENTS.md"]:
        text = plan_text if path.name == "MASTER-ROADMAP.md" else read(path)
        for link in re.findall(r"\]\((?!https?:|#)([^)#]+)", text):
            if not (path.parent / link).exists():
                problems.append(f"{path.name}: link to {link} leads nowhere")
        for name in re.findall(r"`((?:apps|docs|ops|scripts|demo)/[^`*\s]+)`", text):
            if not (ROOT / name).exists() and "/log-" not in name:
                problems.append(f"{path.name}: {name} does not exist")
        for line in text.splitlines():
            if line.startswith("|") and len(line) > 3000:
                problems.append(f"{path.name}: a row of {len(line)} letters")
    width = 0
    for path in texts:
        for line in read(path).splitlines():
            if not line.startswith("|"):
                width = 0
            elif width and len(cells(line)) != width:
                problems.append(f"{path.name}: row with {len(cells(line))} of {width} cells: {line[:60]}")
            else:
                width = len(cells(line))

    print(f"packages {len(plan)}, requirements {len(wanted)}: placed {placed}, deferred {deferred}")
    print(f"open entries of the register {open_entries}, decisions asked {len(decisions)}, files {len(files) - 1}")
    for one in sorted(set(problems)):
        print("PROBLEM", one)
    print("PASSED" if not problems else f"{len(set(problems))} problems")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main())
