"""Compare helpers: plot numbers and likeness cached with the drawing, batch export (#349)."""

from __future__ import annotations

import importlib
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from penpath.core.contact_sheet import render_picture_sheet
from penpath.core.resolve import build_project
from penpath.core.session import ExportError, Session, StageCache, Vary, apply_variants
from penpath.core.session.compare import (
    Selected,
    cached_likeness,
    cached_numbers,
    export_name,
    export_names,
    export_selected,
    likeness_of,
    numbers_of,
)

CIRCLE = Path(__file__).resolve().parents[3] / "fixtures" / "images" / "reference" / "circle.png"
SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">
<g id="layer1" inkscape:label="black" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape">
<path d="M 10 10 L 90 10" stroke="black" fill="none"/>
<path d="M 10 20 L 90 20" stroke="black" fill="none"/>
</g></svg>
"""


@pytest.fixture
def cache(tmp_path: Path) -> StageCache:
    return StageCache(tmp_path / "cache")


@pytest.fixture
def svg(tmp_path: Path) -> Path:
    path = tmp_path / "d.svg"
    path.write_text(SVG, encoding="utf-8")
    return path


def test_numbers_are_worked_out_once(
    cache: StageCache, svg: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert cached_numbers(cache, "k", None) is None
    numbers = numbers_of(cache, "k", svg, node="n2")
    assert numbers.strokes == 2 and numbers.ink_mm == pytest.approx(160, rel=0.01)
    assert cached_numbers(cache, "k", None) == numbers
    assert cached_numbers(StageCache(cache.folder), "k", None) == numbers  # in the index
    assert cached_numbers(cache, "k", "aquila") is None  # per profile
    import penpath.core.session.compare as module

    monkeypatch.setattr(module, "plot_numbers", lambda *a, **k: pytest.fail("not cached"))
    assert numbers_of(cache, "k", svg) == numbers


def test_likeness_is_scored_once(
    cache: StageCache, svg: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evaluate_module = importlib.import_module("penpath.core.evaluate")  # the name is shadowed
    calls: list[tuple[object, object]] = []

    def fake(photo: object, drawing: object, **kwargs: object) -> SimpleNamespace:
        calls.append((photo, drawing))
        return SimpleNamespace(likeness=0.42)

    monkeypatch.setattr(evaluate_module, "evaluate", fake)
    assert cached_likeness(cache, "k") is None
    assert likeness_of(cache, "k", svg, CIRCLE) == 0.42
    assert likeness_of(cache, "k", svg, CIRCLE) == 0.42
    assert calls == [(CIRCLE, svg)]
    assert cached_likeness(StageCache(cache.folder), "k") == 0.42


def test_name_patterns() -> None:
    fields = {"n": 3, "label": "seed=2: a/b", "id": "n5", "group": "g", "pfm": "stipple"}
    assert export_name("{n:02d}_{label}", fields) == "03_seed=2_ a_b"
    assert export_name("{group}-{pfm}-{id}", fields) == "g-stipple-n5"
    with pytest.raises(ExportError, match="unknown name field 'colour'"):
        export_name("{colour}", fields)
    with pytest.raises(ExportError, match="bad name pattern"):
        export_name("{n:zz}", fields)


def _group_session() -> tuple[Session, list[str]]:
    session = Session(build_project(CIRCLE, pfm="stipple", settings={"seed": 7}))
    _group, nodes = apply_variants(session, "draw", [Vary("pfm.settings.seed", [1, 2])], name="g")
    return session, [n.id for n in nodes]


def test_export_names_are_unique() -> None:
    session, ids = _group_session()
    assert export_names(session, ids, "{group}") == ["g", "g-2"]
    assert export_names(session, ids) == ["01_seed=1", "02_seed=2"]


def test_export_selected_checks_every_name_first(svg: Path, tmp_path: Path) -> None:
    session, ids = _group_session()
    out = tmp_path / "out"
    out.mkdir()
    (out / "02_seed=2.svg").write_text("taken", encoding="utf-8")
    selected = [Selected(i, svg) for i in ids]
    with pytest.raises(ExportError, match="exists"):
        export_selected(session, selected, out)
    assert not (out / "01_seed=1.svg").exists()  # nothing written
    results = export_selected(session, selected, out, overwrite=True, formats=("svg", "project"))
    assert [f.name for r in results for f in r.files] == [
        "01_seed=1.svg",
        "01_seed=1.yaml",
        "02_seed=2.svg",
        "02_seed=2.yaml",
    ]


def test_picture_sheet_lays_out_tiles() -> None:
    pictures = [
        (Image.new("RGB", (200, 100), "red"), ["first", "ink 1 m"]),
        (Image.new("RGB", (100, 200), "blue"), ["second"]),
        (Image.new("RGB", (50, 50), "green"), ["third"]),
    ]
    sheet = render_picture_sheet(pictures, columns=2, tile_px=120)
    one = render_picture_sheet(pictures[:1], columns=4, tile_px=120)
    assert sheet.width > one.width  # two columns
    assert sheet.height > one.height  # two rows
    with pytest.raises(ValueError, match="empty"):
        render_picture_sheet([])


def test_the_cache_takes_writes_from_several_threads(cache: StageCache, tmp_path: Path) -> None:
    def write(index: int) -> None:
        for step in range(20):
            source = tmp_path / f"t{index}-{step}.txt"
            source.write_text("x", encoding="utf-8")
            cache.put("svg", f"k{index}-{step}", source, suffix=".txt", node=f"n{index}")

    threads = [threading.Thread(target=write, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(cache) == 80
    assert len(StageCache(cache.folder)) == 80
