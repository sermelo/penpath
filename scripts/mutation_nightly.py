"""Nightly mutation testing of the source modules that changed recently (#399).

Agents write most of penpath's tests, so some may pass whatever the code does.
Mutation testing changes the code (``<`` to ``<=``, ``+`` to ``-``, a constant
to another) and runs the tests that reach it: a mutant the tests still pass on
("survived") marks code no test really checks.

The run is limited to the ``src/penpath`` modules a commit touched since
``--since`` (the GUI is left out: the job has no Qt) and to ``--budget``
minutes; mutmut keeps each result as it goes, so a run cut off by the budget
still reports what it finished. The static settings live in ``[tool.mutmut]``
in ``pyproject.toml``; this script adds ``only_mutate`` for the run and puts
the file back afterwards.

Writes ``REPORT.md`` (counts per module and the surviving mutants' diffs) and
``results.json`` to ``--out``. Exits 0 whatever survives: the report is for a
person to read. It fails only when mutmut itself cannot run (for example the
unchanged code already fails a test).

    uv run python scripts/mutation_nightly.py --since "24 hours ago" --budget 120
    uv run python scripts/mutation_nightly.py --files src/penpath/core/cancel.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = "src/penpath/"
EXCLUDED = ("src/penpath/gui/",)
# Mutants listed with their diff in REPORT.md; the rest are named only.
MAX_DIFFS = 200
_SECTION = "[tool.mutmut]\n"


def changed_modules(since: str) -> list[str]:
    """Return the ``src/penpath`` Python files committed since ``since`` that still exist."""
    out = subprocess.run(
        ["git", "log", f"--since={since}", "--name-only", "--pretty=format:", "--", SRC],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return mutable_files(out.split())


def mutable_files(paths: list[str]) -> list[str]:
    """Keep existing, non-GUI ``src/penpath`` Python files, sorted and unique."""
    keep = set()
    for raw in paths:
        path = raw.replace("\\", "/")
        path = path.removeprefix("./")
        if not (path.startswith(SRC) and path.endswith(".py")):
            continue
        if path.startswith(EXCLUDED) or not (REPO / path).is_file():
            continue
        keep.add(path)
    return sorted(keep)


def with_only_mutate(pyproject: str, files: list[str]) -> str:
    """Return ``pyproject`` with ``only_mutate`` set to ``files`` in ``[tool.mutmut]``."""
    if _SECTION not in pyproject:
        raise ValueError("pyproject.toml has no [tool.mutmut] section")
    if re.search(r"^only_mutate\s*=", pyproject, flags=re.MULTILINE):
        raise ValueError("[tool.mutmut] already sets only_mutate; this script sets it per run")
    line = "only_mutate = " + json.dumps(files) + "\n"
    return pyproject.replace(_SECTION, _SECTION + line, 1)


def module_of(mutant: str, modules: list[str]) -> str:
    """Return the dotted module a mutant name belongs to (longest matching prefix)."""
    best = ""
    for module in modules:
        if mutant.startswith(module + ".") and len(module) > len(best):
            best = module
    return best or mutant.rsplit(".", 1)[0]


def dotted(path: str) -> str:
    """``src/penpath/core/cancel.py`` -> ``penpath.core.cancel``."""
    name = path.removeprefix("src/").removesuffix(".py").replace("/", ".")
    return name.removesuffix(".__init__")


def parse_results(text: str) -> dict[str, str]:
    """Parse ``mutmut results --all true`` lines (``    name: status``)."""
    results = {}
    for line in text.splitlines():
        name, sep, status = line.strip().rpartition(": ")
        if sep and name:
            results[name] = status
    return results


def run_mutmut(budget_s: float) -> tuple[int | None, float]:
    """Run ``mutmut run``, stopped with Ctrl-C at the budget: (exit code or None, seconds)."""
    start = time.monotonic()
    proc = subprocess.Popen(
        [sys.executable, "-m", "mutmut", "run"],
        cwd=REPO,
        start_new_session=True,
    )
    try:
        code = proc.wait(timeout=budget_s)
        return code, time.monotonic() - start
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGINT)
        try:
            proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        return None, time.monotonic() - start


def mutmut_output(*args: str) -> str:
    """Run a ``mutmut`` command and return its output."""
    return subprocess.run(
        [sys.executable, "-m", "mutmut", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def write_report(
    out: Path,
    *,
    files: list[str],
    since: str | None,
    results: dict[str, str],
    diffs: dict[str, str],
    stopped: bool,
    seconds: float,
) -> str:
    """Write REPORT.md and results.json; return the markdown."""
    modules = [dotted(f) for f in files]
    per_module: dict[str, Counter[str]] = {m: Counter() for m in modules}
    for name, status in results.items():
        per_module.setdefault(module_of(name, modules), Counter())[status] += 1
    survivors = sorted(n for n, s in results.items() if s == "survived")

    lines = ["# Mutation testing", ""]
    scope = f"changed since {since}" if since else "chosen by hand"
    lines.append(f"{len(files)} module(s) {scope}; {len(results)} mutants; {seconds / 60:.1f} min.")
    if stopped:
        lines += ["", "**Stopped at the time budget**: mutants marked `not checked` did not run."]
    lines += ["", "| Module | Killed | Survived | No tests | Timeout | Other | Not checked |"]
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    named = ("killed", "survived", "no tests", "timeout", "not checked")
    for module in sorted(per_module):
        c = per_module[module]
        other = sum(v for k, v in c.items() if k not in named)
        lines.append(
            f"| `{module}` | {c['killed']} | {c['survived']} | {c['no tests']} | "
            f"{c['timeout']} | {other} | {c['not checked']} |"
        )
    lines += ["", f"## Surviving mutants ({len(survivors)})", ""]
    if not survivors:
        lines.append("None.")
    for name in survivors[:MAX_DIFFS]:
        lines += [f"### `{name}`", "", "```diff", diffs.get(name, "").strip(), "```", ""]
    if len(survivors) > MAX_DIFFS:
        lines.append(f"{len(survivors) - MAX_DIFFS} more, named only (`mutmut show NAME`):")
        lines += [f"- `{name}`" for name in survivors[MAX_DIFFS:]]
    lines += [
        "",
        (
            "A surviving mutant is a change to the code that no test noticed: add or tighten a "
            "test so it fails, or mark the line `# pragma: no mutate` if the change cannot matter."
        ),
    ]
    markdown = "\n".join(lines) + "\n"
    out.mkdir(parents=True, exist_ok=True)
    (out / "REPORT.md").write_text(markdown, encoding="utf-8")
    summary = {
        "files": files,
        "since": since,
        "stopped_at_budget": stopped,
        "seconds": round(seconds, 1),
        "counts": dict(Counter(results.values())),
        "results": results,
    }
    (out / "results.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return markdown


def main(argv: list[str] | None = None) -> int:
    """Run mutation testing on the changed (or given) modules and write the report."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--since", default="24 hours ago", help="git date: mutate modules committed since then"
    )
    group.add_argument("--files", nargs="+", help="mutate these files instead")
    parser.add_argument(
        "--budget", type=float, default=120, help="minutes for mutmut run (default 120)"
    )
    parser.add_argument("--out", type=Path, default=Path("mutation-report"), help="report folder")
    args = parser.parse_args(argv)

    since = None if args.files else args.since
    files = mutable_files(args.files) if args.files else changed_modules(args.since)
    out = args.out if args.out.is_absolute() else REPO / args.out
    if not files:
        out.mkdir(parents=True, exist_ok=True)
        text = f"# Mutation testing\n\nNo `src/penpath` module (GUI aside) changed since {since}.\n"
        (out / "REPORT.md").write_text(text, encoding="utf-8")
        print(text)
        return 0

    print("Mutating:", *files, sep="\n  ")
    pyproject = REPO / "pyproject.toml"
    original = pyproject.read_bytes()
    try:
        pyproject.write_text(with_only_mutate(original.decode("utf-8"), files), encoding="utf-8")
        code, seconds = run_mutmut(args.budget * 60)
        stopped = code is None
        if code not in (None, 0):
            print(f"mutmut run failed (exit code {code})", file=sys.stderr)
            return code
        results = parse_results(mutmut_output("results", "--all", "true"))
        diffs = {}
        for name in sorted(n for n, s in results.items() if s == "survived")[:MAX_DIFFS]:
            diffs[name] = mutmut_output("show", name).split("\n", 1)[-1]
    finally:
        pyproject.write_bytes(original)
    print(
        write_report(
            out,
            files=files,
            since=since,
            results=results,
            diffs=diffs,
            stopped=stopped,
            seconds=seconds,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
