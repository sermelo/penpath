"""apply_filters / prepare_images give the same prepared images as convert (#333)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import penpath
from penpath.core import convert as convert_module
from penpath.core import draw_project, prepare_images
from penpath.core.drawing.pfm_sketch_lines import SketchLinesSettings
from penpath.core.image import apply_filters, grayscale
from penpath.core.image.pipeline import FilterPipeline
from penpath.core.image.prepare import split_colour_steps
from penpath.core.models import ImageRef, Paper, Pen, Project, make_pfm_settings
from penpath.core.resolve import build_filter_pipeline

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "images"
FACE_DEPTH = FIXTURES / "reference" / "face_depth.png"

ONE_PEN = [Pen(name="black", width_mm=0.5)]
PALETTE = [
    Pen(name="red", width_mm=0.5, color="#d02020"),
    Pen(name="green", width_mm=0.5, color="#20a040"),
    Pen(name="black", width_mm=0.5, color="#000000"),
]

CASES = [
    ("reference/photo.jpg", ["channel_mix:filter=red", "curve", "contrast:factor=1.4"], ONE_PEN),
    ("reference/santa.jpg", ["grayscale:method=average", "clahe", "gamma:gamma=0.8"], ONE_PEN),
    ("reference/face.jpg", [f"depth_fade:depth={FACE_DEPTH}", "kuwahara"], ONE_PEN),
    ("colour/christmas_tree.jpg", ["hue:from=auto,to=pen:green", "levels"], PALETTE),
    ("colour/olive_tree.jpg", ["gaussian_blur:radius=1", "contrast:factor=1.2"], PALETTE),
]


class _StopError(Exception):
    """Raised to leave draw_project once the filtered images are known."""


def _project(image: str, filters: list[str], pens: list[Pen]) -> Project:
    """A project on a fixture photo with the given filters and pens."""
    return Project(
        image=ImageRef(path=FIXTURES / image, filters=build_filter_pipeline(filters)),
        paper=Paper(name="A5", width_mm=148, height_mm=210),
        pen=pens[0] if len(pens) == 1 else None,
        pens=pens if len(pens) > 1 else [],
        pfm=make_pfm_settings("sketch_lines", SketchLinesSettings(seed=1)),
        output_path=Path("unused.svg"),
    )


def _convert_filtered(project: Project, monkeypatch: pytest.MonkeyPatch) -> list[Image.Image]:
    """The per-pen images draw_project hands to the PFM."""
    seen: list[Image.Image] = []

    def capture(_project: Project, filtered: list[Image.Image], *_args: object) -> object:
        seen.extend(filtered)
        raise _StopError

    monkeypatch.setattr(convert_module, "_generate_lines", capture)
    with pytest.raises(_StopError):
        draw_project(project, max_resolution_px=160)
    return seen


def _same(first: list[Image.Image], second: list[Image.Image]) -> bool:
    """Whether two lists of images have identical pixels."""
    return len(first) == len(second) and all(
        a.size == b.size and np.array_equal(np.asarray(a), np.asarray(b))
        for a, b in zip(first, second, strict=True)
    )


@pytest.mark.parametrize(("image", "filters", "pens"), CASES)
def test_apply_filters_matches_convert(
    image: str, filters: list[str], pens: list[Pen], monkeypatch: pytest.MonkeyPatch
) -> None:
    """convert, prepare_images and apply_filters give identical prepared images."""
    project = _project(image, filters, pens)
    from_convert = _convert_filtered(project, monkeypatch)
    prepared = prepare_images(project, max_resolution_px=160)
    assert _same(from_convert, prepared.filtered)
    again = apply_filters(
        prepared.image,
        project.image.filters,
        pens=prepared.pens,
        palette_split=project.image.palette_split,
        skin=prepared.skin,
        pixels_per_mm=prepared.pixels_per_mm,
    )
    assert _same(from_convert, again)
    assert len(again) == len(pens)
    assert all(img.mode == "L" for img in again)


def test_step_by_step_previews_end_at_the_full_result() -> None:
    """Running the first k steps gives each step's preview; all of them the final image."""
    project = _project(
        "reference/photo.jpg", ["channel_mix:filter=red", "curve", "invert"], ONE_PEN
    )
    prepared = prepare_images(project, max_resolution_px=120)
    steps = project.image.filters.steps
    previews = [
        apply_filters(prepared.image, FilterPipeline(steps=steps[:k]))[0]
        for k in range(len(steps) + 1)
    ]
    assert _same([previews[-1]], prepared.filtered)
    # The red channel step changes the grey image, so it saw the colour photo.
    assert not _same(previews[:1], previews[1:2])


def test_apply_filters_defaults_to_one_black_pen_and_keeps_input() -> None:
    """With no pens it is a luminance split; the input image is left as it was."""
    blue = Image.new("RGB", (8, 8), (40, 80, 200))
    before = blue.copy()
    [grey] = apply_filters(blue, FilterPipeline())
    assert grey.mode == "L"
    assert np.array_equal(np.asarray(grey), np.asarray(grayscale(blue)))
    assert np.array_equal(np.asarray(blue), np.asarray(before))


def test_one_pen_colour_to_grey_steps_see_the_colour_image() -> None:
    """With one pen, leading channel_mix/grayscale steps run before the luminance split."""
    blue = Image.new("RGB", (8, 8), (40, 80, 200))

    def pixel(spec: str) -> int:
        return int(apply_filters(blue, build_filter_pipeline([spec]))[0].getpixel((4, 4)))  # type: ignore[arg-type]

    assert pixel("channel_mix:filter=red") < pixel("grayscale") < pixel("channel_mix:filter=blue")

    head, tail = split_colour_steps(
        build_filter_pipeline(["channel_mix:filter=auto", "curve", "grayscale"]).steps
    )
    assert [step.name for step in head.steps] == ["channel_mix"]
    assert [step.name for step in tail.steps] == ["curve", "grayscale"]


@pytest.mark.parametrize("spec", ["depth_fade:depth=auto", "soft_background:mask=people"])
def test_apply_filters_rejects_unresolved_auto_values(spec: str) -> None:
    """depth=auto and mask=people|any need the source file, so they are refused."""
    with pytest.raises(ValueError, match="needs the photo's file"):
        apply_filters(Image.new("RGB", (8, 8)), build_filter_pipeline([spec]))


def test_exported_from_penpath() -> None:
    """The new functions are part of the public API."""
    assert penpath.apply_filters is apply_filters
    assert penpath.prepare_images is prepare_images
    assert "PreparedImages" in penpath.__all__
