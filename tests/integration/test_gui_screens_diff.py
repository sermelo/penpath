"""``scripts/gui_screens_diff.py``: which GUI screens look different on a PR (#398)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest
from PIL import Image, ImageDraw

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "gui_screens_diff.py"


@pytest.fixture(scope="module")
def sd() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gui_screens_diff", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["gui_screens_diff"] = module
    spec.loader.exec_module(module)
    return module


def _screen(path: Path, *, label: str = "Export", size: tuple[int, int] = (400, 300)) -> None:
    image = Image.new("RGB", size, "#f4f4f4")
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 20, 380, 60), outline="#333333")
    draw.text((30, 30), label, fill="#000000")
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)


def _run(folder: Path, shots: dict[str, dict[str, object]], failed: list[str] = ()) -> Path:
    for name, kwargs in shots.items():
        _screen(folder / "shots" / f"{name}.png", **kwargs)  # type: ignore[arg-type]
    steps = [{"name": "start", "ok": True}] + [{"name": n, "ok": False} for n in failed]
    (folder / "report.json").write_text(json.dumps({"steps": steps, "popups": []}))
    return folder


def test_screen_names_drop_the_step_number(sd: ModuleType) -> None:
    assert sd.screen_name("05_drawing_fit.png") == "drawing_fit"
    assert sd.screen_name("popup_1.png") == "popup_1"


def test_a_few_noisy_pixels_are_not_a_change(sd: ModuleType) -> None:
    assert not sd.is_changed(16, 792_000)
    assert sd.is_changed(400, 792_000)
    assert not sd.is_changed(40, 10_000)  # under the 50 px floor
    assert sd.is_changed(0, 10, "size 10x1 -> 12x1")


def test_changed_new_and_missing_screens_and_one_sheet(sd: ModuleType, tmp_path: Path) -> None:
    base = _run(
        tmp_path / "base",
        {"01_window": {}, "02_dialog": {}, "03_gone": {}, "04_resized": {}},
    )
    head = _run(
        tmp_path / "head",
        {
            "01_window": {},
            # A step added before it renumbers the shot: still the same screen.
            "03_dialog": {"label": "Export everything now, please"},
            "04_resized": {"size": (420, 300)},
            "05_added": {},
        },
    )

    report, failed = sd.compare(base, head, tmp_path / "out")

    assert not failed
    assert report.startswith(sd.COMMENT_MARKER)
    assert "5 screens: 2 changed, 1 new, 1 missing, 1 same" in report
    assert "| `dialog` | changed |" in report
    assert "| `resized` | changed | size 400x300 -> 420x300 |" in report
    assert "| `gone` | missing |" in report
    assert "`window`" not in report
    sheets = sorted(p.name for p in (tmp_path / "out" / "sheets").iterdir())
    assert sheets == ["screens_1.png"]  # dialog, resized, added: one page of four


def test_nothing_changed_is_one_line(sd: ModuleType, tmp_path: Path) -> None:
    base = _run(tmp_path / "base", {"01_window": {}})
    head = _run(tmp_path / "head", {"01_window": {}})

    assert sd.main([str(base), str(head), "-o", str(tmp_path / "out")]) == 0
    report = (tmp_path / "out" / "report.md").read_text(encoding="utf-8")
    assert "No screen looks different." in report
    assert not (tmp_path / "out" / "sheets").exists()


def test_a_failed_walkthrough_on_the_pr_fails_but_not_on_main(
    sd: ModuleType, tmp_path: Path
) -> None:
    base = _run(tmp_path / "base", {"01_window": {}}, failed=["export"])
    head = _run(tmp_path / "head", {"01_window": {}})
    assert sd.main([str(base), str(head), "-o", str(tmp_path / "a")]) == 0
    assert "Failing on main too: export." in (tmp_path / "a" / "report.md").read_text()

    broken = _run(tmp_path / "broken", {"01_window": {}}, failed=["export"])
    assert sd.main([str(base), str(broken), "-o", str(tmp_path / "b")]) == 1
    assert "steps failing on the PR:** export" in (tmp_path / "b" / "report.md").read_text()

    crashed = tmp_path / "crashed"
    crashed.mkdir()
    assert sd.main([str(base), str(crashed), "-o", str(tmp_path / "c")]) == 1
    assert "left no report" in (tmp_path / "c" / "report.md").read_text()
