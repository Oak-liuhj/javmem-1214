"""Reject new type, complexity and documentation violations in javmem.

Run from the checkout root after installing requirements/quality.txt.
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tools" / "quality-baseline.json"
SOURCE = ROOT / "src" / "javmem"
type Counts = dict[str, dict[str, int]]


def diagnostics(tool: str, *args: str) -> str:
    """Collect diagnostics without confusing a failed tool with a clean scan."""
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", tool, *args],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        encoding="utf-8",
        check=False,
    )
    if result.returncode not in (0, 1) or (result.returncode and not result.stdout.strip()):
        raise SystemExit(result.stdout or f"{tool} failed ({result.returncode})")
    return result.stdout


def violations() -> Iterator[tuple[str, str, str]]:
    """Return the path, rule and actionable diagnostic for each finding."""
    lint = diagnostics("ruff", "check", "src", "--select", "C901,D101,D102,D103,D107", "--output-format", "json")
    for item in json.loads(lint):
        path = Path(item["filename"]).relative_to(ROOT).as_posix()
        yield path, item["code"], f"{path}:{item['location']['row']} {item['code']} {item['message']}"
    types = diagnostics("mypy", "-O", "json", "--no-error-summary", "src")
    for line in types.splitlines():
        item = json.loads(line)
        if item["severity"] == "error":
            path = Path(item["file"]).as_posix()
            yield path, item["code"], f"{path}:{item['line']} {item['code']} {item['message']}"


def private_imports() -> Iterator[str]:
    """Keep internal callers on explicit contracts, including function-local imports."""
    for path in SOURCE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_bytes())):
            if not isinstance(node, ast.ImportFrom) or not (node.module or "").startswith("javmem."):
                continue
            for alias in node.names:
                if alias.name.startswith("_"):
                    yield f"{path.relative_to(ROOT)}:{node.lineno} private import {node.module}.{alias.name}"


def main() -> int:
    """Check regression budgets, allowing updates only when debt decreases."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--shrink", action="store_true", help="Record reductions after fixing existing violations")
    args = parser.parse_args()
    allowed: Counts = json.loads(BASELINE.read_text(encoding="utf-8"))
    counts: defaultdict[str, Counter[str]] = defaultdict(Counter)
    errors = list(private_imports())
    for path, rule, message in violations():
        counts[path][rule] += 1
        if counts[path][rule] > allowed.get(path, {}).get(rule, 0):
            errors.append(message)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    if args.shrink:
        BASELINE.write_text(json.dumps(counts, sort_keys=True, indent=2) + "\n", encoding="utf-8", newline="\n")
    elif counts != allowed:
        print("Fewer violations found. Run python tools/check_quality.py --shrink to retain the improvement.")
        return 1
    totals = sum((counter for counter in counts.values()), Counter())
    print(f"No regressions. Remaining violations by rule: {dict(sorted(totals.items()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
