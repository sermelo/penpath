#!/usr/bin/env python3
"""Draw fixed photos with every style on main and on a PR, and show what changed (#396).

Byte-exact golden files say *that* a drawing changed, not whether it matters.
This script draws a fixed set of free-licence photos with every PFM and preset
on two penpath installs (the PR's base and its head), then compares each pair
the way a person would look at them:

- the tone difference of the two renders blurred to 3 mm (what the eye sees
  from a step back, so moved hatch lines or dots do not count but a lighter
  face does), and
- the plot numbers: ink length, pen lifts, strokes, inked share of the page
  and plot time on the ``aquila`` profile.

Nothing changed means nothing to review. Something changed means one sheet of
before/after renders (only the changed ones) and a table in the PR comment.

Three steps, so each side is drawn by its own install:

``cases``
    Run with the head's environment: writes the list of drawings (photo, PFM
    or preset, flags) as JSON.

``render``
    Needs only the standard library, so the head's copy of this script can
    drive the base's install: ``base/.venv/bin/python scripts/visual_diff.py
    render cases.json base_out``. Draws every case with ``python -m penpath
    convert`` from the interpreter running the script, in parallel.

``compare``
    Run with the head's environment: reads both folders, writes
    ``report.md`` (the PR comment), ``report.json`` and
    ``sheets/changed_N.png``. Exits 1 when a drawing changed, broke or went
    missing, unless ``--accept`` (the PR's ``visual-change`` label) is given.

Locally, from the repository root, with a checkout of main in ``../main``::

    uv run python scripts/visual_diff.py cases -o /tmp/vd/cases.json
    ../main/.venv/bin/python scripts/visual_diff.py render /tmp/vd/cases.json /tmp/vd/base
    uv run python scripts/visual_diff.py render /tmp/vd/cases.json /tmp/vd/head
    uv run python scripts/visual_diff.py compare /tmp/vd/base /tmp/vd/head -o /tmp/vd/report
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from itertools import starmap
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

# Free-licence photos (sources and licences in each folder's README.md).
PHOTOS = (
    REPO_ROOT / "tests" / "fixtures" / "images" / "reference" / "face.jpg",
    REPO_ROOT / "tests" / "fixtures" / "images" / "reference" / "photo.jpg",
    REPO_ROOT / "docs" / "images" / "sources" / "cathedral.jpg",
)
# Multi-pen drawings: the colour split runs before the PFM, so a few PFMs
# cover it.
PALETTE_PHOTO = REPO_ROOT / "docs" / "images" / "sources" / "sunflower.jpg"
PALETTE = "stabilo_88"
PALETTE_PFMS = ("hatch", "flow_hatch", "sketch_lines")

PAPER = "105x148,5"  # A6 with 5 mm margins: small enough to draw 80 cases in minutes
SEED = 1
PROFILE = "aquila"
PX_PER_MM = 4.0
BLUR_MM = 3.0

# A drawing counts as changed when the blurred renders differ by more than
# TONE_TOLERANCE (mean, in % of black), or a plot number moved more than its
# tolerance (relative). Below both it is "minor": the bytes differ, nothing to
# look at. Calibrated on a seed change (other random lines, same look; tone
# difference at most 1.6 %) against a real tone change (--max-coverage 0.8 ->
# 0.7): see docs/TESTING.md, "Visual diff on pull requests".
TONE_TOLERANCE = 2.0
NUMBER_TOLERANCES = {
    "ink_m": 0.04,
    "coverage": 0.04,
    "minutes": 0.04,
    # Lifts and strokes move by up to 12 % when only the seed changes.
    "lifts": 0.2,
    "strokes": 0.2,
}
SLOWER_FACTOR = 1.5
SLOWER_MIN_SECONDS = 3.0

COMMENT_MARKER = "<!-- penpath-visual-diff -->"
ACCEPT_LABEL = "visual-change"


@dataclass(frozen=True)
class Case:
    """One drawing: a photo drawn with one style."""

    id: str
    photo: str
    style: str
    args: list[str]


# --------------------------------------------------------------------------- cases


def _case_id(photo: Path, style: str, palette: bool = False) -> str:
    name = style.replace(":", "-")
    return f"{photo.stem}{'_palette' if palette else ''}__{name}"


def make_cases() -> list[Case]:
    """Every registered PFM and PFM preset on each photo, plus a few palette drawings."""
    from penpath.core.drawing.registry import list_pfms
    from penpath.presets.pfms import list_pfm_preset_ids

    styles = [*sorted(list_pfms()), *sorted(list_pfm_preset_ids())]
    common = ["--paper", PAPER, "--no-vpype", "--quiet", "-s", f"seed={SEED}"]
    cases = [
        Case(_case_id(photo, style), str(photo), style, ["--pfm", style, *common])
        for photo in PHOTOS
        for style in styles
    ]
    cases += [
        Case(
            _case_id(PALETTE_PHOTO, style, palette=True),
            str(PALETTE_PHOTO),
            style,
            ["--pfm", style, "--palette", PALETTE, *common],
        )
        for style in PALETTE_PFMS
    ]
    return cases


def load_cases(path: Path) -> list[Case]:
    """Read the cases ``cases`` wrote."""
    return [Case(**c) for c in json.loads(path.read_text(encoding="utf-8"))]


# -------------------------------------------------------------------------- render


def _render_one(case: Case, out: Path, env: dict[str, str]) -> dict[str, Any]:
    svg = out / f"{case.id}.svg"
    command = [sys.executable, "-m", "penpath", "convert", case.photo, "-o", str(svg), *case.args]
    start = time.perf_counter()
    done = subprocess.run(command, capture_output=True, text=True, env=env, check=False)
    seconds = time.perf_counter() - start
    if done.returncode == 0 and svg.is_file():
        return {"ok": True, "seconds": round(seconds, 2)}
    message = (done.stderr or done.stdout).strip().splitlines()
    svg.unlink(missing_ok=True)
    return {"ok": False, "seconds": round(seconds, 2), "error": message[-1] if message else ""}


def render(cases: Sequence[Case], out: Path, jobs: int) -> dict[str, dict[str, Any]]:
    """Draw every case into ``out`` with this interpreter's penpath; write ``render.json``."""
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as config:
        env = dict(os.environ)
        # No user config, palettes or profiles: both sides use the defaults.
        env.update(XDG_CONFIG_HOME=config, APPDATA=config, PYTHONIOENCODING="utf-8")
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            results = dict(
                zip(
                    (c.id for c in cases),
                    pool.map(lambda c: _render_one(c, out, env), cases),
                    strict=True,
                )
            )
    (out / "render.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    return results


# ------------------------------------------------------------------------- compare


@dataclass
class Numbers:
    """What a plot costs, and how much of the page it inks."""

    ink_m: float
    lifts: int
    strokes: int
    coverage: float
    minutes: float


@dataclass
class Result:
    """One case compared between base and head."""

    id: str
    status: str  # identical | minor | changed | broken | new | removed | failed
    tone_diff: float | None = None
    base: Numbers | None = None
    head: Numbers | None = None
    base_seconds: float | None = None
    head_seconds: float | None = None
    error: str = ""
    moved: list[str] = field(default_factory=list)


def _numbers(svg: Path, image: Any) -> Numbers:
    import numpy as np

    from penpath.core.session.export import plot_numbers

    n = plot_numbers(svg, profile=PROFILE)
    coverage = float(1.0 - np.asarray(image, dtype=np.float32).mean() / 255.0)
    return Numbers(
        ink_m=round(n.ink_mm / 1000.0, 3),
        lifts=n.lifts,
        strokes=n.strokes,
        coverage=round(coverage, 4),
        minutes=round((n.seconds or 0.0) / 60.0, 2),
    )


def _png(work: Path, side: str, case_id: str) -> Path:
    return work / f"{side}_{case_id}.png"


def _load(png: Path) -> Any:
    from PIL import Image

    with Image.open(png) as image:
        return image.convert("RGB")


def _raster(svg: Path, png: Path) -> Any:
    from penpath.core.preview import preview

    preview(svg, png, px_per_mm=PX_PER_MM, force=True)
    return _load(png)


def tone_difference(a: Any, b: Any) -> float:
    """Mean difference of the two renders blurred to ``BLUR_MM``, in % (0 = same tones).

    Colour renders are compared per channel, so a pen swapped for another of
    the same darkness still counts. Different page sizes count as 100 %.
    """
    import numpy as np
    from PIL import ImageFilter

    if a.size != b.size:
        return 100.0
    blur = ImageFilter.GaussianBlur(BLUR_MM * PX_PER_MM)
    x = np.asarray(a.filter(blur), dtype=np.float32)
    y = np.asarray(b.filter(blur), dtype=np.float32)
    return float(np.abs(x - y).mean() / 255.0 * 100.0)


def moved_numbers(base: Numbers, head: Numbers) -> list[str]:
    """Names of the plot numbers that moved more than their tolerance (relative)."""
    out = []
    for name in ("ink_m", "lifts", "strokes", "coverage", "minutes"):
        old, new = float(getattr(base, name)), float(getattr(head, name))
        limit = NUMBER_TOLERANCES[name] * max(abs(old), 1e-9)
        if abs(new - old) > limit and abs(new - old) > 1e-6:
            out.append(name)
    return out


def compare_case(
    case_id: str,
    base_dir: Path,
    head_dir: Path,
    base_run: dict[str, Any] | None,
    head_run: dict[str, Any] | None,
    work: Path,
) -> Result:
    """Compare one case; its renders are left in ``work`` (see :func:`_png`)."""
    base_ok = bool(base_run and base_run["ok"])
    head_ok = bool(head_run and head_run["ok"])
    result = Result(
        case_id,
        "identical",
        base_seconds=base_run["seconds"] if base_run else None,
        head_seconds=head_run["seconds"] if head_run else None,
    )
    if not head_ok:
        if head_run is None:
            result.status = "removed"
        else:
            result.status = "broken" if base_ok else "failed"
        result.error = head_run.get("error", "") if head_run else ""
        return result
    head_svg = head_dir / f"{case_id}.svg"
    head_image = _raster(head_svg, _png(work, "head", case_id))
    result.head = _numbers(head_svg, head_image)
    if not base_ok:
        result.status = "new"
        return result
    base_svg = base_dir / f"{case_id}.svg"
    base_image = _raster(base_svg, _png(work, "base", case_id))
    result.base = _numbers(base_svg, base_image)
    if base_svg.read_bytes() == head_svg.read_bytes():
        result.tone_diff = 0.0
        return result
    result.tone_diff = round(tone_difference(base_image, head_image), 2)
    result.moved = moved_numbers(result.base, result.head)
    changed = result.tone_diff > TONE_TOLERANCE or result.moved
    result.status = "changed" if changed else "minor"
    return result


def _difference(a: Any, b: Any) -> Any:
    """Where the blurred renders differ: darker red is a bigger difference."""
    import numpy as np
    from PIL import Image, ImageFilter

    blur = ImageFilter.GaussianBlur(BLUR_MM * PX_PER_MM)
    x = np.asarray(a.convert("L").filter(blur), dtype=np.float32)
    y = np.asarray(b.convert("L").filter(blur), dtype=np.float32)
    d = np.clip(np.abs(x - y) * 4.0, 0, 255) / 255.0
    rgb = np.stack([255 - 30 * d, 255 - 230 * d, 255 - 230 * d], axis=2)
    return Image.fromarray(rgb.astype(np.uint8))


def write_sheets(
    rows: Sequence[tuple[Result, Any, Any]], out: Path, per_sheet: int = 8
) -> list[Path]:
    """Before | after | difference for each changed case, ``per_sheet`` rows a page."""
    from PIL import Image, ImageDraw

    tile_h, caption = 300, 22
    paths = []
    for start in range(0, len(rows), per_sheet):
        chunk = rows[start : start + per_sheet]
        tiles = []
        for result, base, head in chunk:
            images = [img for img in (base, head) if img is not None]
            scale = tile_h / max(img.height for img in images)
            fit = [
                img.resize((round(img.width * scale), tile_h), Image.Resampling.LANCZOS)
                if img is not None
                else None
                for img in (base, head)
            ]
            if base is not None and head is not None and base.size == head.size:
                diff = _difference(base, head)
                fit.append(diff.resize(fit[1].size, Image.Resampling.LANCZOS))
            tiles.append((result, fit))
        tile_w = max(img.width for _, fit in tiles for img in fit if img is not None)
        sheet = Image.new(
            "RGB", (3 * tile_w + 4 * 8, len(tiles) * (tile_h + caption + 8) + 8), "#E8E8E8"
        )
        draw = ImageDraw.Draw(sheet)
        for row, (result, fit) in enumerate(tiles):
            y = 8 + row * (tile_h + caption + 8)
            score = (
                "" if result.tone_diff is None else f"  tone difference {result.tone_diff:.1f} %"
            )
            draw.text((8, y + 4), f"{result.id}  [{result.status}]{score}", fill="#333333")
            for col, (img, label) in enumerate(
                zip(fit, ("main", "PR", "difference"), strict=False)
            ):
                x = 8 + col * (tile_w + 8)
                if img is None:
                    draw.text((x + 8, y + caption + 8), f"{label}: none", fill="#993333")
                    continue
                sheet.paste(img, (x, y + caption))
                draw.text((x + 4, y + caption + 4), label, fill="#666666")
        path = out / f"changed_{start // per_sheet + 1}.png"
        sheet.save(path, optimize=True)
        paths.append(path)
    return paths


def _delta(old: float | None, new: float | None, fmt: str) -> str:
    if old is None or new is None:
        return "-" if new is None else format(new, fmt)
    if old == new:
        return format(new, fmt)
    pct = "new" if old == 0 else f"{(new - old) / abs(old) * 100:+.0f} %"
    return f"{format(old, fmt)} → {format(new, fmt)} ({pct})"


def _slower(r: Result) -> bool:
    if r.base_seconds is None or r.head_seconds is None:
        return False
    return (
        r.head_seconds > SLOWER_FACTOR * r.base_seconds
        and r.head_seconds - r.base_seconds > SLOWER_MIN_SECONDS
    )


FAILING = ("changed", "broken", "removed")


def report_markdown(
    results: Sequence[Result],
    *,
    accepted: bool,
    sheets: Sequence[Path],
    run_url: str | None,
) -> str:
    """Write the PR comment: one line when nothing changed, else a table and the sheet."""
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    order = ("changed", "broken", "removed", "new", "failed", "minor", "identical")
    summary = ", ".join(f"{counts[s]} {s}" for s in order if counts.get(s))
    lines = [COMMENT_MARKER, "### Drawing changes against main", ""]
    lines.append(f"{len(results)} drawings: {summary}.")
    flagged = [r for r in results if r.status in ("changed", "broken", "removed", "new")]
    if not flagged:
        lines += ["", "Nothing to review: no drawing looks different."]
    else:
        lines += [
            "",
            "| Drawing | Status | Tone diff | Ink (m) | Lifts | Strokes | Inked | Plot (min) |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for r in flagged:
            b, h = r.base, r.head
            sim = "" if r.tone_diff is None else f"{r.tone_diff:.1f} %"
            if r.status in ("broken", "removed"):
                lines.append(f"| `{r.id}` | **{r.status}** | | | | | | {r.error} |")
                continue
            cells = [
                _delta(b and b.ink_m, h and h.ink_m, ".2f"),
                _delta(b and b.lifts, h and h.lifts, "d"),
                _delta(b and b.strokes, h and h.strokes, "d"),
                _delta(b and b.coverage * 100, h and h.coverage * 100, ".1f"),
                _delta(b and b.minutes, h and h.minutes, ".1f"),
            ]
            lines.append(f"| `{r.id}` | {r.status} | {sim} | " + " | ".join(cells) + " |")
        where = f"[this run's artifacts]({run_url})" if run_url else "the run's artifacts"
        if sheets:
            lines += [
                "",
                f"Before/after sheet{'s' if len(sheets) > 1 else ''}: `visual-diff` in {where}.",
            ]
    failed = [r for r in results if r.status == "failed"]
    if failed:
        lines += [
            "",
            "Failing on main and on the PR (not this PR's doing): "
            + ", ".join(f"`{r.id}`" for r in failed)
            + ".",
        ]
    slower = [r for r in results if _slower(r)]
    if slower:
        lines += [
            "",
            "Slower to draw: "
            + ", ".join(f"`{r.id}` {r.base_seconds:.0f} → {r.head_seconds:.0f} s" for r in slower)
            + ".",
        ]
    if any(r.status in FAILING for r in results):
        if accepted:
            lines += [
                "",
                f"The `{ACCEPT_LABEL}` label is on: the changes are intended, the check passes.",
            ]
        else:
            lines += [
                "",
                f"If these changes are intended, add the `{ACCEPT_LABEL}` label: the check passes.",
            ]
    lines += [
        "",
        (
            f"<sub>Blurred to {BLUR_MM:g} mm; changed = tone difference over "
            f"{TONE_TOLERANCE:g} % or a plot number off by more than its tolerance "
            f"({', '.join(f'{k} {v:.0%}' for k, v in NUMBER_TOLERANCES.items())}). "
            f"A6, seed {SEED}, `{PROFILE}` plot time. `scripts/visual_diff.py`.</sub>"
        ),
    ]
    return "\n".join(lines) + "\n"


def compare(
    base_dir: Path,
    head_dir: Path,
    out: Path,
    *,
    accepted: bool,
    run_url: str | None,
    jobs: int = 1,
) -> tuple[list[Result], str]:
    """Compare every case in both folders; write the report, JSON and sheets into ``out``."""
    base_runs = json.loads((base_dir / "render.json").read_text(encoding="utf-8"))
    head_runs = json.loads((head_dir / "render.json").read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    ids = sorted(set(base_runs) | set(head_runs))
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        args = [(i, base_dir, head_dir, base_runs.get(i), head_runs.get(i), work) for i in ids]
        if jobs > 1:
            with ProcessPoolExecutor(max_workers=jobs) as pool:
                results = list(pool.map(compare_case, *zip(*args, strict=True)))
        else:
            results = list(starmap(compare_case, args))
        shown = [
            (
                r,
                *(
                    _load(p) if p.is_file() else None
                    for p in (_png(work, "base", r.id), _png(work, "head", r.id))
                ),
            )
            for r in results
            if r.status in ("changed", "new")
        ]
        sheets = write_sheets(shown, out / "sheets") if shown and _mkdir(out / "sheets") else []
    report = report_markdown(results, accepted=accepted, sheets=sheets, run_url=run_url)
    (out / "report.md").write_text(report, encoding="utf-8")
    (out / "report.json").write_text(
        json.dumps([asdict(r) for r in results], indent=1), encoding="utf-8"
    )
    return results, report


def _mkdir(path: Path) -> bool:
    path.mkdir(parents=True, exist_ok=True)
    return True


# ---------------------------------------------------------------------------- main


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``cases``, ``render`` or ``compare`` step; 1 means unreviewed changes."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_cases = sub.add_parser("cases", help="write the list of drawings as JSON")
    p_cases.add_argument("-o", "--output", type=Path, required=True)
    p_render = sub.add_parser("render", help="draw every case with this interpreter's penpath")
    p_render.add_argument("cases", type=Path)
    p_render.add_argument("out", type=Path)
    p_render.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 2)
    p_compare = sub.add_parser("compare", help="compare two render folders")
    p_compare.add_argument("base", type=Path)
    p_compare.add_argument("head", type=Path)
    p_compare.add_argument("-o", "--output", type=Path, required=True)
    p_compare.add_argument(
        "--accept", action="store_true", help=f"changes are intended ({ACCEPT_LABEL} label)"
    )
    p_compare.add_argument("--run-url", help="link to the CI run, for the report")
    p_compare.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 2)
    args = parser.parse_args(argv)

    if args.command == "cases":
        cases = make_cases()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps([asdict(c) for c in cases], indent=1), encoding="utf-8")
        print(f"{len(cases)} cases -> {args.output}")
        return 0
    if args.command == "render":
        start = time.perf_counter()
        results = render(load_cases(args.cases), args.out, args.jobs)
        bad = [k for k, v in results.items() if not v["ok"]]
        print(
            f"{len(results) - len(bad)}/{len(results)} drawn in "
            f"{time.perf_counter() - start:.0f} s -> {args.out}"
        )
        for k in bad:
            print(f"  failed: {k}: {results[k].get('error', '')}")
        return 0
    results, report = compare(
        args.base,
        args.head,
        args.output,
        accepted=args.accept,
        run_url=args.run_url,
        jobs=args.jobs,
    )
    print(report)
    return 1 if any(r.status in FAILING for r in results) and not args.accept else 0


if __name__ == "__main__":
    sys.exit(main())
