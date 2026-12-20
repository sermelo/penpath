"""``scripts/visual_diff.py``: draw on base and head, report what looks different (#396)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "visual_diff.py"
_CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"


@pytest.fixture(scope="module")
def vd() -> ModuleType:
    spec = importlib.util.spec_from_file_location("visual_diff", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["visual_diff"] = module
    spec.loader.exec_module(module)
    return module


def _svg(lines: list[tuple[float, float, float, float]]) -> str:
    paths = "".join(f'<path d="M {x0} {y0} L {x1} {y1}" />' for x0, y0, x1, y1 in lines)
    return (
        '<?xml version="1.0" encoding="utf-8" ?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
        'width="60mm" height="60mm" viewBox="0 0 60 60">'
        '<g id="layer1" inkscape:groupmode="layer" inkscape:label="fine" '
        f'fill="none" stroke="#000000" stroke-width="0.3">{paths}</g></svg>'
    )


def _hatch(spacing: float, offset: float = 0.0) -> list[tuple[float, float, float, float]]:
    out = []
    y = 10.0 + offset
    while y < 50.0:
        out.append((10.0, y, 50.0, y))
        y += spacing
    return out


def _write_side(folder: Path, drawings: dict[str, str | None]) -> None:
    folder.mkdir()
    runs = {}
    for case_id, svg in drawings.items():
        if svg is None:
            runs[case_id] = {"ok": False, "seconds": 1.0, "error": "Error: boom"}
            continue
        (folder / f"{case_id}.svg").write_text(svg, encoding="utf-8")
        runs[case_id] = {"ok": True, "seconds": 1.0}
    (folder / "render.json").write_text(json.dumps(runs), encoding="utf-8")


def test_cases_cover_every_pfm_and_preset_with_a_fixed_seed(vd: ModuleType) -> None:
    from penpath.core.drawing.registry import list_pfms
    from penpath.presets.pfms import list_pfm_preset_ids

    cases = vd.make_cases()
    styles = {c.style for c in cases}
    assert set(list_pfms()) | set(list_pfm_preset_ids()) <= styles
    assert len({c.id for c in cases}) == len(cases)
    assert all(Path(c.photo).is_file() for c in cases)
    assert all(f"seed={vd.SEED}" in c.args for c in cases)
    assert any("--palette" in c.args for c in cases)


def test_render_draws_with_this_interpreter_and_records_failures(
    vd: ModuleType, tmp_path: Path
) -> None:
    good = vd.Case(
        "circle__hatch",
        str(_CIRCLE),
        "hatch",
        ["--pfm", "hatch", "--no-vpype", "--quiet", "--paper", "60x60,5", "-s", "seed=1"],
    )
    bad = vd.Case("circle__nope", str(_CIRCLE), "nope", ["--pfm", "no_such_pfm", "--quiet"])
    results = vd.render([good, bad], tmp_path / "out", jobs=2)

    assert results["circle__hatch"]["ok"]
    assert (tmp_path / "out" / "circle__hatch.svg").is_file()
    assert not results["circle__nope"]["ok"]
    assert results["circle__nope"]["error"]
    assert not (tmp_path / "out" / "circle__nope.svg").exists()
    saved = json.loads((tmp_path / "out" / "render.json").read_text(encoding="utf-8"))
    assert saved == results


def test_compare_sorts_each_drawing_and_sheets_only_the_changed(
    vd: ModuleType, tmp_path: Path
) -> None:
    same = _svg(_hatch(2.0))
    _write_side(
        tmp_path / "base",
        {
            "a__same": same,
            "a__shifted": _svg(_hatch(2.0)),
            "a__lighter": _svg(_hatch(1.0)),
            "a__broken": same,
            "a__gone": same,
        },
    )
    _write_side(
        tmp_path / "head",
        {
            "a__same": same,
            # Every line 0.1 mm lower: the bytes differ, the eye sees nothing.
            "a__shifted": _svg(_hatch(2.0, offset=0.1)),
            "a__lighter": _svg(_hatch(2.0)),
            "a__broken": None,
            "a__new": same,
        },
    )
    results, report = vd.compare(
        tmp_path / "base", tmp_path / "head", tmp_path / "report", accepted=False, run_url=None
    )
    status = {r.id: r.status for r in results}

    assert status == {
        "a__same": "identical",
        "a__shifted": "minor",
        "a__lighter": "changed",
        "a__broken": "broken",
        "a__gone": "removed",
        "a__new": "new",
    }
    lighter = next(r for r in results if r.id == "a__lighter")
    assert {"ink_m", "coverage"} <= set(lighter.moved)
    assert report.startswith(vd.COMMENT_MARKER)
    assert "`a__lighter`" in report
    assert "`a__shifted`" not in report
    assert vd.ACCEPT_LABEL in report
    assert sorted(p.name for p in (tmp_path / "report" / "sheets").iterdir()) == ["changed_1.png"]
    assert (tmp_path / "report" / "report.md").read_text(encoding="utf-8") == report
    assert len(json.loads((tmp_path / "report" / "report.json").read_text(encoding="utf-8"))) == 6


def test_nothing_changed_is_one_line_and_no_sheet(vd: ModuleType, tmp_path: Path) -> None:
    _write_side(tmp_path / "base", {"a__same": _svg(_hatch(2.0))})
    _write_side(tmp_path / "head", {"a__same": _svg(_hatch(2.0))})

    exit_code = vd.main(
        [
            "compare",
            str(tmp_path / "base"),
            str(tmp_path / "head"),
            "-o",
            str(tmp_path / "report"),
            "-j",
            "1",
        ]
    )

    report = (tmp_path / "report" / "report.md").read_text(encoding="utf-8")
    assert exit_code == 0
    assert "Nothing to review" in report
    assert not (tmp_path / "report" / "sheets").exists()


@pytest.mark.parametrize(("accept", "expected"), [(False, 1), (True, 0)])
def test_a_change_fails_unless_the_label_accepts_it(
    vd: ModuleType, tmp_path: Path, accept: bool, expected: int
) -> None:
    _write_side(tmp_path / "base", {"a__x": _svg(_hatch(1.0))})
    _write_side(tmp_path / "head", {"a__x": _svg(_hatch(3.0))})
    args = [
        "compare",
        str(tmp_path / "base"),
        str(tmp_path / "head"),
        "-o",
        str(tmp_path / "r"),
        "-j",
        "1",
    ]

    assert vd.main([*args, "--accept"] if accept else args) == expected
    report = (tmp_path / "r" / "report.md").read_text(encoding="utf-8")
    assert ("label is on" in report) is accept


def test_failing_on_both_sides_is_reported_but_never_fails(vd: ModuleType, tmp_path: Path) -> None:
    _write_side(tmp_path / "base", {"a__x": None})
    _write_side(tmp_path / "head", {"a__x": None})
    args = [
        "compare",
        str(tmp_path / "base"),
        str(tmp_path / "head"),
        "-o",
        str(tmp_path / "r"),
        "-j",
        "1",
    ]

    assert vd.main(args) == 0
    assert "Failing on main and on the PR" in (tmp_path / "r" / "report.md").read_text(
        encoding="utf-8"
    )


def test_noisy_numbers_get_a_wider_tolerance(vd: ModuleType) -> None:
    base = vd.Numbers(ink_m=10.0, lifts=100, strokes=100, coverage=0.2, minutes=10.0)
    head = vd.Numbers(ink_m=10.1, lifts=110, strokes=110, coverage=0.202, minutes=10.1)
    assert vd.moved_numbers(base, head) == []
    head = vd.Numbers(ink_m=11.0, lifts=150, strokes=100, coverage=0.2, minutes=10.0)
    assert vd.moved_numbers(base, head) == ["ink_m", "lifts"]
