#!/usr/bin/env python3
"""Compare two GUI walkthroughs' screenshots and show the screens that changed (#398).

``scripts/gui_native_check.py --stable-temp`` screenshots every window of a
fixed walkthrough. CI runs it offscreen on a PR's base and on the PR; this
script pairs the screenshots by name and writes:

- ``report.md``: a section for the PR comment (the screens that changed, were
  added or went missing, and any walkthrough step that failed on the PR);
- ``sheets/screens_N.png``: main | PR | difference for each changed screen.

A pixel counts as different when a channel moves more than ``PIXEL_LEVEL``;
a screen as changed when more than ``max(MIN_PIXELS, SHARE * pixels)`` of its
pixels do (two offscreen runs of the same code differ by at most about 16
pixels: a busy indicator in the style gallery). A different size is a change.

Only the standard library and Pillow/numpy are needed::

    python scripts/gui_screens_diff.py base-check head-check -o screens-report

Exit code 1 if the PR's walkthrough failed a step (a GUI regression); changed
screens alone never fail: they are for a person to look at.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PIXEL_LEVEL = 24
MIN_PIXELS = 50
SHARE = 0.0002
COMMENT_MARKER = "<!-- penpath-gui-screens -->"


@dataclass
class Screen:
    """One screenshot name compared between the two runs."""

    name: str
    status: str  # same | changed | new | missing
    changed_px: int = 0
    total_px: int = 0
    note: str = ""


def screen_name(file: str) -> str:
    """Name a screenshot without its step number: ``05_drawing_fit.png`` -> ``drawing_fit``.

    The number moves when a step is added before it; the name says what it shows.
    """
    return re.sub(r"^\d+_", "", Path(file).stem)


def _shots(folder: Path) -> dict[str, Path]:
    shots = folder / "shots"
    if not shots.is_dir():
        return {}
    return {screen_name(p.name): p for p in sorted(shots.glob("*.png"))}


def _load(path: Path) -> Any:
    import numpy as np
    from PIL import Image

    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.int16)


def compare_pair(base: Path, head: Path) -> tuple[int, int, str]:
    """Return (pixels that differ, pixels in all, note) for two screenshots."""
    import numpy as np

    a, b = _load(base), _load(head)
    if a.shape != b.shape:
        return (
            a.shape[0] * a.shape[1],
            b.shape[0] * b.shape[1],
            (f"size {a.shape[1]}x{a.shape[0]} -> {b.shape[1]}x{b.shape[0]}"),
        )
    differ = np.abs(a - b).max(axis=2) > PIXEL_LEVEL
    return int(differ.sum()), int(differ.size), ""


def is_changed(changed_px: int, total_px: int, note: str = "") -> bool:
    """Whether a pair counts as changed (see the module docstring)."""
    return bool(note) or changed_px > max(MIN_PIXELS, SHARE * total_px)


def _difference(base: Path, head: Path) -> Any:
    import numpy as np
    from PIL import Image

    a, b = _load(base), _load(head)
    differ = np.abs(a - b).max(axis=2) > PIXEL_LEVEL
    faded = (255 - (255 - b) * 0.25).astype(np.uint8)  # the PR's screen, faint
    faded[differ] = (220, 30, 30)
    return Image.fromarray(faded)


def write_sheets(
    pairs: Sequence[tuple[Screen, Path | None, Path | None]], out: Path, per_sheet: int = 4
) -> list[Path]:
    """Main | PR | difference rows, ``per_sheet`` screens a page, each at most 640 px wide."""
    from PIL import Image, ImageDraw

    width, caption, gap = 640, 22, 8
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for start in range(0, len(pairs), per_sheet):
        rows = []
        for screen, base, head in pairs[start : start + per_sheet]:
            tiles: list[Any] = []
            for path in (base, head):
                tiles.append(Image.open(path).convert("RGB") if path is not None else None)
            if base is not None and head is not None and not screen.note:
                tiles.append(_difference(base, head))
            fitted = []
            for tile in tiles:
                if tile is None:
                    fitted.append(None)
                    continue
                scale = min(1.0, width / tile.width)
                fitted.append(tile.resize((round(tile.width * scale), round(tile.height * scale))))
            height = max(t.height for t in fitted if t is not None)
            rows.append((screen, fitted, height))
        sheet = Image.new(
            "RGB",
            (3 * width + 4 * gap, sum(h + caption + gap for _, _, h in rows) + gap),
            "#E8E8E8",
        )
        draw = ImageDraw.Draw(sheet)
        y = gap
        for screen, fitted, height in rows:
            share = f"  {screen.changed_px} px differ" if screen.status == "changed" else ""
            draw.text((gap, y + 4), f"{screen.name}  [{screen.status}]{share}", fill="#333333")
            for col, (tile, label) in enumerate(
                zip(fitted, ("main", "PR", "difference"), strict=False)
            ):
                x = gap + col * (width + gap)
                if tile is None:
                    draw.text((x + 8, y + caption + 8), f"{label}: none", fill="#993333")
                    continue
                sheet.paste(tile, (x, y + caption))
            y += height + caption + gap
        path = out / f"screens_{start // per_sheet + 1}.png"
        sheet.save(path, optimize=True)
        paths.append(path)
    return paths


def _failed_steps(folder: Path) -> list[str] | None:
    """Names of the walkthrough's failed steps; ``None`` when it left no report."""
    report = folder / "report.json"
    if not report.is_file():
        return None
    data = json.loads(report.read_text(encoding="utf-8"))
    failed = [s["name"] for s in data.get("steps", []) if not s.get("ok")]
    return failed + [f"message box: {p}" for p in data.get("popups", [])]


def compare(base: Path, head: Path, out: Path, *, run_url: str | None = None) -> tuple[str, bool]:
    """Compare two walkthrough folders; return the report and whether the PR's run failed."""
    base_shots, head_shots = _shots(base), _shots(head)
    screens: list[tuple[Screen, Path | None, Path | None]] = []
    for name in sorted(set(base_shots) | set(head_shots)):
        b, h = base_shots.get(name), head_shots.get(name)
        if b is None or h is None:
            screens.append((Screen(name, "new" if b is None else "missing"), b, h))
            continue
        changed_px, total_px, note = compare_pair(b, h)
        status = "changed" if is_changed(changed_px, total_px, note) else "same"
        screens.append((Screen(name, status, changed_px, total_px, note), b, h))

    shown = [row for row in screens if row[0].status in ("changed", "new")]
    sheets = write_sheets(shown, out / "sheets") if shown else []
    head_failed = _failed_steps(head)
    base_failed = _failed_steps(base)

    lines = [COMMENT_MARKER, "### GUI screens against main", ""]
    counts: dict[str, int] = {}
    for screen, _, _ in screens:
        counts[screen.status] = counts.get(screen.status, 0) + 1
    order = ("changed", "new", "missing", "same")
    lines.append(
        f"{len(screens)} screens: " + ", ".join(f"{counts[s]} {s}" for s in order if counts.get(s))
    )
    flagged = [s for s, _, _ in screens if s.status != "same"]
    if flagged:
        lines += ["", "| Screen | Status | Pixels changed |", "|---|---|---|"]
        for s in flagged:
            detail = s.note or (
                f"{s.changed_px} ({s.changed_px / s.total_px:.2%})" if s.total_px else ""
            )
            lines.append(f"| `{s.name}` | {s.status} | {detail} |")
        if sheets:
            where = f"[this run's artifacts]({run_url})" if run_url else "the run's artifacts"
            lines += ["", f"Main / PR / difference: `gui-screens` in {where}."]
    else:
        lines += ["", "No screen looks different."]
    if head_failed is None:
        lines += ["", "**The PR's walkthrough left no report** (it crashed before the end)."]
    elif head_failed:
        lines += ["", "**Walkthrough steps failing on the PR:** " + "; ".join(head_failed) + "."]
    if base_failed:
        lines += ["", "Failing on main too: " + "; ".join(base_failed) + "."]
    lines += [
        "",
        f"<sub>Offscreen walkthrough (`scripts/gui_native_check.py`); a screen changed when over "
        f"{MIN_PIXELS} px and {SHARE:.2%} of its pixels moved by more than {PIXEL_LEVEL}/255. "
        "`scripts/gui_screens_diff.py`.</sub>",
    ]
    report = "\n".join(lines) + "\n"
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(report, encoding="utf-8")
    return report, head_failed is None or bool(head_failed)


def main(argv: Sequence[str] | None = None) -> int:
    """Compare ``base`` and ``head`` walkthrough folders; 1 if the PR's walkthrough failed."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base", type=Path)
    parser.add_argument("head", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--run-url", help="link to the CI run, for the report")
    args = parser.parse_args(argv)
    report, failed = compare(args.base, args.head, args.output, run_url=args.run_url)
    print(report)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
