"""Stage cache: keys change only with their stage's inputs; LRU store with protection (#340)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from penpath.core.convert import draw_project, prepare_images
from penpath.core.models import Pen, Project
from penpath.core.resolve import build_project
from penpath.core.session import (
    CacheError,
    Session,
    StageCache,
    Vary,
    apply_variants,
    protected_nodes,
    recolour,
    stage_keys,
    with_values,
)
from penpath.core.session.cache import (
    DRAWING_ONLY_IMAGE_FIELDS,
    format_size,
    parse_size,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "images" / "reference"
CIRCLE = FIXTURES / "circle.png"
GRADIENT = FIXTURES / "gradient.png"


def _project(**kwargs: object) -> Project:
    return build_project(CIRCLE, pfm="stipple", settings={"seed": 7}, **kwargs)  # type: ignore[arg-type]


def _changed(base: Project, values: dict[str, object]) -> tuple[str, ...]:
    """Return the stages whose key changes when ``values`` are set on ``base``."""
    before = stage_keys(base)
    after = stage_keys(with_values(base, values))
    return tuple(s for s in ("prepared", "drawing", "svg") if before.get(s) != after.get(s))


# -- keys --------------------------------------------------------------------------------


def test_keys_are_stable() -> None:
    """The same project gives the same keys; the stages differ from each other."""
    keys = stage_keys(_project())
    assert keys == stage_keys(_project())
    assert len({keys.prepared, keys.drawing, keys.svg}) == 3
    assert keys.gcode is None


@pytest.mark.parametrize(
    ("values", "stages"),
    [
        # Style and PFM settings keep the prepared image.
        ({"pfm.settings.seed": 8}, ("drawing", "svg")),
        ({"pfm": "hatch"}, ("drawing", "svg")),
        ({"image.skin_share": 0.5}, ("drawing", "svg")),
        ({"image.tone_feedback": 2}, ("drawing", "svg")),
        # Image options and the paper change everything.
        ({"image.auto_equalize": False}, ("prepared", "drawing", "svg")),
        ({"image.saturation": 1.5}, ("prepared", "drawing", "svg")),
        ({"paper.margin_mm": 20.0}, ("prepared", "drawing", "svg")),
        # Pen width sizes the working image and the strokes.
        ({"pen.width_mm": 0.8}, ("prepared", "drawing", "svg")),
        # One pen's colour or name only changes the SVG.
        ({"pen.color": "#ff0000"}, ("svg",)),
        ({"pen.name": "red"}, ("svg",)),
        # Where the SVG would be written is not a result.
        ({"output_path": "/tmp/elsewhere.svg"}, ()),
    ],
)
def test_a_key_changes_only_with_its_stage_inputs(
    values: dict[str, object], stages: tuple[str, ...]
) -> None:
    """Each change invalidates its stage and the ones after it, nothing before."""
    assert _changed(_project(), values) == stages


def test_palette_colours_change_the_prepared_image() -> None:
    """A palette splits the photo by pen colour, so colours are an image-stage input."""
    base = _project(palette="stabilo_88")
    pens = [pen.model_dump() for pen in base.pens]
    pens[0]["color"] = "#123456"
    assert _changed(base, {"pens": pens}) == ("prepared", "drawing", "svg")


def test_region_pens_keep_their_colour_in_the_drawing_key() -> None:
    """With a background pen, pens are ordered by colour: colours change the drawing."""
    base = _project()
    base.background_pen = Pen(name="grey", width_mm=0.3, color="#888888")
    assert _changed(base, {"pen.color": "#ff0000"}) == ("drawing", "svg")


def test_photo_content_is_part_of_the_key(tmp_path: Path) -> None:
    """A photo replaced under the same name gives new keys."""
    photo = tmp_path / "photo.png"
    shutil.copy(CIRCLE, photo)
    project = build_project(photo, pfm="stipple")
    before = stage_keys(project)
    shutil.copy(GRADIENT, photo)
    assert stage_keys(project).prepared != before.prepared


def test_a_moved_photo_keeps_its_keys(tmp_path: Path) -> None:
    """Keys follow the photo's content, not its path: Save as copies it into the session."""
    moved = tmp_path / "session ñ.penpath" / "source" / "circle.png"
    moved.parent.mkdir(parents=True)
    shutil.copy(CIRCLE, moved)
    there = build_project(moved, pfm="stipple", settings={"seed": 7})
    assert stage_keys(there) == stage_keys(_project())


def test_a_moved_mask_keeps_its_keys_and_a_new_mask_changes_them(tmp_path: Path) -> None:
    """Mask and depth files in the settings are keyed by content too."""
    first, second, other = tmp_path / "a.png", tmp_path / "b ñ.png", tmp_path / "c.png"
    shutil.copy(CIRCLE, first)
    shutil.copy(CIRCLE, second)
    shutil.copy(GRADIENT, other)
    base = _project()
    keys = {
        name: stage_keys(with_values(base, {"image.background_subject": str(path)}))
        for name, path in (("first", first), ("second", second), ("other", other))
    }
    assert keys["first"] == keys["second"]
    assert keys["first"].drawing != keys["other"].drawing


def test_run_options_draft_version_and_profile() -> None:
    """Drafts, resolution, vpype, version and profile each key their own results."""
    project = _project()
    full = stage_keys(project)
    assert stage_keys(project, draft=True).prepared != full.prepared
    assert stage_keys(project, max_resolution_px=300).prepared != full.prepared
    assert stage_keys(project, version="9.9.9").prepared != full.prepared
    no_vpype = stage_keys(project, use_vpype=False)
    assert (no_vpype.drawing, no_vpype.svg != full.svg) == (full.drawing, True)
    machine = stage_keys(project, profile={"name": "aquila", "pen_down": 9.0})
    other = stage_keys(project, profile={"name": "aquila", "pen_down": 8.5})
    assert machine.svg == full.svg
    assert machine.gcode is not None
    assert machine.gcode != other.gcode


def test_missing_photo_is_refused(tmp_path: Path) -> None:
    """Without the photo there is nothing to key."""
    photo = tmp_path / "gone.png"
    shutil.copy(CIRCLE, photo)
    project = build_project(photo, pfm="stipple")
    photo.unlink()
    with pytest.raises(CacheError, match="not found"):
        stage_keys(project)


def test_drawing_only_fields_do_not_change_the_prepared_images() -> None:
    """Guard for the key split: the image stage really ignores these options."""
    # A mask file as the subject, so no cut-out model runs (CI has no onnxruntime).
    base = with_values(_project(), {"image.background_subject": str(CIRCLE)})
    reference = prepare_images(base, max_resolution_px=120)
    changes: dict[str, object] = {
        "background_density": 0.5,
        "background_gap": 2.0,
        "background_pfm": "stipple",
        "equalize_levels": True,
        "max_coverage": 0.5,
        "skin_island": 50.0,
        "skin_lines": False,
        "skin_ramp": 0.3,
        "skin_share": 0.5,
        "subject_outline": True,
        "tone_feedback": 2,
    }
    assert set(changes) == DRAWING_ONLY_IMAGE_FIELDS
    other = prepare_images(
        with_values(base, {f"image.{k}": v for k, v in changes.items()}), max_resolution_px=120
    )
    assert [im.tobytes() for im in other.filtered] == [im.tobytes() for im in reference.filtered]
    assert other.image.tobytes() == reference.image.tobytes()


def test_recolour_reuses_a_single_pen_drawing(tmp_path: Path) -> None:
    """Same drawing key, new colour: the cached strokes take the new pen."""
    base = _project()
    red = with_values(base, {"pen.color": "#ff0000", "pen.name": "red"})
    assert stage_keys(base).drawing == stage_keys(red).drawing
    drawing = draw_project(base, max_resolution_px=120)

    redone = recolour(drawing, red)

    assert redone.pens[0] == red.palette[0]
    assert redone.strokes_by_pen is drawing.strokes_by_pen
    cached = redone.to_svg(tmp_path / "cached.svg", use_vpype=False).read_bytes()
    direct = draw_project(red, max_resolution_px=120).to_svg(tmp_path / "d.svg", use_vpype=False)
    assert cached == direct.read_bytes()


def test_recolour_refuses_several_pens() -> None:
    """With more than one drawing pen colours are a drawing input."""
    base = _project()
    drawing = draw_project(base, max_resolution_px=120)
    base.background_pen = Pen(name="grey", width_mm=0.3, color="#888888")
    with pytest.raises(CacheError, match="single-pen"):
        recolour(drawing, base)


# -- store -------------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 1.0
        return self.now


def _cache(tmp_path: Path, limit: int = 1000) -> StageCache:
    return StageCache(tmp_path / "cache", limit_bytes=limit, clock=_Clock())


def test_put_get_and_reload(tmp_path: Path) -> None:
    """A stored result is found again, also by a new cache object on the folder."""
    cache = _cache(tmp_path)
    path = cache.put("svg", "k1", b"<svg/>", suffix=".svg", node="n2")

    assert path.read_bytes() == b"<svg/>"
    assert cache.get("k1") == path
    assert "k1" in cache
    assert "nope" not in cache
    again = _cache(tmp_path)
    assert again.get("k1", node="n3") == path
    entry = again.entry("k1")
    assert entry is not None
    assert entry.nodes == ["n2", "n3"]
    assert entry.size == 6


def test_put_moves_a_file_in(tmp_path: Path) -> None:
    """A result written elsewhere (by a worker) is moved into the cache."""
    cache = _cache(tmp_path)
    made = tmp_path / "out.svg"
    made.write_bytes(b"abc")

    path = cache.put("svg", "k1", made, suffix=".svg")

    assert path.read_bytes() == b"abc"
    assert not made.exists()
    with pytest.raises(CacheError, match="no file"):
        cache.put("svg", "k2", tmp_path / "missing.svg")
    with pytest.raises(CacheError, match="unknown stage"):
        cache.put("thumbnail", "k3", b"x")  # type: ignore[arg-type]


def test_a_file_deleted_from_outside_is_a_miss(tmp_path: Path) -> None:
    """The index follows the folder: a missing file is dropped, not served."""
    cache = _cache(tmp_path)
    path = cache.put("svg", "k1", b"x")
    path.unlink()
    assert cache.get("k1") is None
    assert len(cache) == 0


def test_a_broken_index_starts_empty(tmp_path: Path) -> None:
    """The cache is safe to lose: a bad index means rebuild, not an error."""
    folder = tmp_path / "cache"
    folder.mkdir()
    (folder / "index.json").write_text("{not json", encoding="utf-8")
    assert len(StageCache(folder)) == 0


def test_clean_removes_least_recently_used_first(tmp_path: Path) -> None:
    """Oldest use goes first, until the folder fits the limit."""
    cache = _cache(tmp_path, limit=250)
    for key in ("a", "b", "c"):
        cache.put("drawing", key, b"x" * 100)
    cache.get("a")  # now the most recent

    removed = cache.clean()

    assert removed == ["b"]
    assert cache.total_bytes == 200
    assert "b" not in cache
    assert not (tmp_path / "cache" / "drawing" / "b").exists()


def test_clean_skips_protected_nodes(tmp_path: Path) -> None:
    """Entries of protected nodes stay, even if that leaves the cache over the limit."""
    cache = _cache(tmp_path, limit=0)
    cache.put("drawing", "a", b"x" * 100, node="n1")
    cache.put("drawing", "b", b"x" * 100, node="n2")
    cache.put("prepared", "c", b"x" * 100, node="n3")
    cache.get("c", node="n1")  # shared with the protected node

    assert cache.rebuildable_bytes({"n1"}) == 100
    assert cache.clear({"n1"}) == ["b"]
    assert cache.total_bytes == 200


def test_forget_nodes_frees_unused_entries(tmp_path: Path) -> None:
    """Deleting a branch frees the results only it used."""
    cache = _cache(tmp_path)
    cache.put("drawing", "a", b"x" * 10, node="n1")
    cache.put("prepared", "b", b"x" * 20, node="n1")
    cache.get("b", node="n2")

    assert cache.forget_nodes(["n1"]) == 10
    assert "a" not in cache
    entry = cache.entry("b")
    assert entry is not None
    assert entry.nodes == ["n2"]


def test_protected_nodes() -> None:
    """Active node, pinned nodes and members of unresolved groups are protected."""
    session = Session(_project())
    group, variants = apply_variants(session, "draw", [Vary("pfm.settings.seed", [1, 2])])
    session.checkout(variants[0].id)
    pinned = session.apply("draw", with_values(session.active.draft(), {"pfm.settings.seed": 9}))
    session.pin(pinned.id)
    plain = session.apply("draw", session.active.draft())

    assert protected_nodes(session) == {plain.id, pinned.id, variants[0].id, variants[1].id}
    session.resolve_group(group.id)
    assert protected_nodes(session) == {plain.id, pinned.id}


@pytest.mark.parametrize(
    ("text", "size"),
    [
        ("0", 0),
        ("1500", 1500),
        ("2G", 2 * 1024**3),
        ("500M", 500 * 1024**2),
        ("1.5GiB", int(1.5 * 1024**3)),
        ("10kb", 10240),
        (" 3 MB ", 3 * 1024**2),
    ],
)
def test_parse_size(text: str, size: int) -> None:
    assert parse_size(text) == size


@pytest.mark.parametrize("text", ["", "lots", "-1G", "G", "nan"])
def test_parse_size_refuses_non_sizes(text: str) -> None:
    with pytest.raises(CacheError):
        parse_size(text)


def test_format_size() -> None:
    assert format_size(12) == "12 bytes"
    assert format_size(12_300) == "12 kB"
    assert format_size(1_800_000_000) == "1.8 GB"
