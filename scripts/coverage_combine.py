"""Combine the CI jobs' coverage data into one report (#399).

The Unit Tests, Integration Tests and GUI jobs each upload one coverage data
file (``unit.coverage``, ``integration.coverage``, ``gui.coverage``). This
script reports each suite's own total, combines them (a line any suite runs
counts as covered) and writes ``coverage.xml`` (Codecov), ``htmlcov/`` and a
markdown summary.

    uv run python scripts/coverage_combine.py coverage-data --summary summary.md

Report-only: it exits 0 whatever the numbers, and non-zero only when no data
file was found.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

SUITES = ("unit", "integration", "gui")
COMBINED = ".coverage"


def coverage(*args: str) -> str:
    """Run ``coverage`` with ``args`` in this interpreter; return its output."""
    return subprocess.run(
        [sys.executable, "-m", "coverage", *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def total(data_file: Path, *extra: str) -> float:
    """Return a data file's total percentage for the whole package."""
    return float(
        coverage("report", f"--data-file={data_file}", "--format=total", "--precision=1", *extra)
    )


def summary(found: dict[str, Path], missing: list[str], combined: Path) -> str:
    """Return the markdown summary: each suite's total, the combined total, per-file table."""
    lines = ["## Coverage (unit + integration + GUI)", ""]
    lines += ["| Suite | Whole package | Without `penpath.gui` |", "|---|---:|---:|"]
    no_gui = "--omit=*/penpath/gui/*"
    for suite, path in found.items():
        lines.append(f"| {suite} | {total(path):.1f} % | {total(path, no_gui):.1f} % |")
    for suite in missing:
        lines.append(f"| {suite} | no data (job failed or skipped) | |")
    lines.append(
        f"| **combined** | **{total(combined):.1f} %** | **{total(combined, no_gui):.1f} %** |"
    )
    lines += ["", "<details><summary>Per file (combined)</summary>", ""]
    lines.append(coverage("report", f"--data-file={combined}", "--format=markdown", "--sort=cover"))
    lines += ["</details>", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Combine the data files in the given folder and write the reports."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("data_dir", type=Path, help="folder holding <suite>.coverage files")
    parser.add_argument("--summary", type=Path, help="append the markdown summary to this file")
    args = parser.parse_args(argv)

    found = {
        s: args.data_dir / f"{s}.coverage"
        for s in SUITES
        if (args.data_dir / f"{s}.coverage").is_file()
    }
    missing = [s for s in SUITES if s not in found]
    if not found:
        print(f"No coverage data in {args.data_dir}", file=sys.stderr)
        return 1
    combined = Path(COMBINED)
    combined.unlink(missing_ok=True)
    coverage("combine", "--keep", f"--data-file={combined}", *map(str, found.values()))
    coverage("xml", f"--data-file={combined}", "-o", "coverage.xml")
    coverage("html", f"--data-file={combined}", "-d", "htmlcov")
    text = summary(found, missing, combined)
    print(text)
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as handle:
            handle.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
