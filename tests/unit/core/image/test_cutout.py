"""Tests for background removal (no network, no onnxruntime needed)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, ClassVar

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image
from pydantic import ValidationError

from penpath.cli.main import main
from penpath.core.image import cutout
from penpath.core.image.cutout import (
    MODELS,
    apply_mask,
    clean_mask,
    refine_edges,
    subject_mask,
)
from penpath.core.image.depth_model import ModelError
from penpath.core.image.load import flatten_alpha
from penpath.core.image.pipeline import FilterPipeline
from penpath.core.models import ImageRef
from penpath.core.svg_parse import parse_svg_strokes


class _FakeSession:
    """Answers like a segmentation model: a disc in the middle is the subject."""

    seen: ClassVar[list[tuple[int, ...]]] = []

    class _Input:
        name = "input.1"

    def get_inputs(self) -> list[Any]:
        return [self._Input()]

    def run(self, _outputs: object, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        batch = feeds["input.1"]
        _FakeSession.seen.append(batch.shape)
        _, _, height, width = batch.shape
        rows, cols = np.mgrid[0:height, 0:width]
        radius = np.hypot(rows / height - 0.5, cols / width - 0.5)
        logits = np.where(radius < 0.3, 4.0, -4.0)  # raw scores, min-max scaled by penpath
        return [logits[None, None].astype(np.float32)]


@pytest.fixture
def fake_model(monkeypatch: pytest.MonkeyPatch) -> None:
    _FakeSession.seen = []
    monkeypatch.setattr(cutout, "model_path", lambda *_a, **_k: Path("model.onnx"))
    monkeypatch.setattr(cutout, "onnx_session", lambda *_a: _FakeSession())


@pytest.mark.usefixtures("fake_model")
@pytest.mark.parametrize("subject", ["people", "any"])
def test_subject_mask_keeps_the_subject(subject: str) -> None:
    mask = subject_mask(Image.new("RGB", (90, 60), "grey"), subject)  # type: ignore[arg-type]
    assert mask.shape == (60, 90)
    assert mask.min() >= 0.0
    assert mask.max() <= 1.0
    assert mask[30, 45] > 0.9
    assert mask[2, 2] < 0.1
    size = MODELS[subject].input_size  # type: ignore[index]
    assert _FakeSession.seen == [(1, 3, size, size)]


def test_subject_mask_rejects_an_unknown_subject() -> None:
    with pytest.raises(ValueError, match="subject must be one of"):
        subject_mask(Image.new("RGB", (8, 8)), "cats")  # type: ignore[arg-type]


def test_clean_mask_drops_specks_and_fills_holes() -> None:
    mask = np.zeros((60, 60))
    mask[10:50, 10:50] = 1.0
    mask[25:30, 25:30] = 0.0  # a hole inside the subject
    mask[2:4, 55:57] = 1.0  # a speck far away
    cleaned = clean_mask(mask)
    assert cleaned[27, 27] == 1.0
    assert cleaned[3, 56] == 0.0
    assert cleaned[20, 20] == 1.0


def test_clean_mask_of_an_empty_mask_is_empty() -> None:
    assert not clean_mask(np.zeros((5, 5))).any()


def test_apply_mask_gives_alpha_or_a_filled_background() -> None:
    photo = Image.new("RGB", (4, 2), (10, 20, 30))
    mask = np.array([[1.0, 1.0, 0.0, 0.0], [1.0, 0.5, 0.0, 0.0]])
    cut = apply_mask(photo, mask)
    assert cut.mode == "RGBA"
    assert cut.getpixel((0, 0)) == (10, 20, 30, 255)
    assert cut.getpixel((3, 0))[3] == 0
    filled = apply_mask(photo, mask, background="white")
    assert filled.mode == "RGB"
    assert filled.getpixel((3, 1)) == (255, 255, 255)
    assert filled.getpixel((0, 1)) == (10, 20, 30)


def test_apply_mask_rejects_a_mask_of_another_size() -> None:
    with pytest.raises(ValueError, match="does not match"):
        apply_mask(Image.new("RGB", (4, 2)), np.ones((3, 3)))


@pytest.mark.parametrize(
    ("image", "mode", "pixel"),
    [
        (Image.new("RGBA", (2, 2), (0, 0, 0, 0)), "RGB", (255, 255, 255)),
        (Image.new("RGBA", (2, 2), (0, 0, 0, 255)), "RGB", (0, 0, 0)),
        (Image.new("LA", (2, 2), (0, 0)), "L", 255),
    ],
)
def test_flatten_alpha_turns_transparency_into_paper(
    image: Image.Image, mode: str, pixel: object
) -> None:
    flat = flatten_alpha(image)
    assert flat.mode == mode
    assert flat.getpixel((0, 0)) == pixel


def test_flatten_alpha_leaves_opaque_images_alone() -> None:
    image = Image.new("RGB", (2, 2), "red")
    assert flatten_alpha(image) is image


def test_flatten_alpha_handles_palette_transparency() -> None:
    image = Image.new("P", (2, 2), 0)
    image.info["transparency"] = 0
    assert flatten_alpha(image).getpixel((0, 0)) == (255, 255, 255)


@pytest.mark.usefixtures("fake_model")
def test_cutout_command_writes_a_transparent_png(tmp_path: Path) -> None:
    photo = tmp_path / "photo.png"
    Image.new("RGB", (80, 60), "grey").save(photo)
    result = CliRunner().invoke(main, ["cutout", str(photo)])
    assert result.exit_code == 0, result.output
    written = Image.open(tmp_path / "photo_cutout.png")
    assert written.mode == "RGBA"
    assert written.size == (80, 60)
    assert written.getpixel((0, 0))[3] == 0


@pytest.mark.usefixtures("fake_model")
def test_cutout_command_can_fill_the_background(tmp_path: Path) -> None:
    photo = tmp_path / "photo.png"
    Image.new("RGB", (80, 60), "grey").save(photo)
    out = tmp_path / "white.png"
    result = CliRunner().invoke(
        main, ["cutout", str(photo), "-o", str(out), "--subject", "any", "--background", "white"]
    )
    assert result.exit_code == 0, result.output
    assert Image.open(out).getpixel((0, 0)) == (255, 255, 255)


def test_cutout_command_reports_a_missing_extra(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def missing(*_a: object, **_k: object) -> np.ndarray:
        raise ModelError("removing the background needs the optional 'ml' extra")

    monkeypatch.setattr("penpath.cli.commands.cutout.subject_mask", missing)
    photo = tmp_path / "photo.png"
    Image.new("RGB", (8, 6), "grey").save(photo)
    result = CliRunner().invoke(main, ["cutout", str(photo)])
    assert result.exit_code == 1
    assert "ml' extra" in result.output


def test_convert_draws_nothing_on_transparent_pixels(tmp_path: Path) -> None:
    photo = tmp_path / "cut.png"
    image = Image.new("RGBA", (80, 60), (0, 0, 0, 0))  # black, but transparent
    image.paste((0, 0, 0, 255), (60, 20, 80, 40))  # one opaque black square on the right
    image.save(photo)
    output = tmp_path / "out.svg"
    result = CliRunner().invoke(
        main,
        ["convert", str(photo), "-o", str(output), "--no-vpype", "--paper", "a5", "--pfm", "hatch"],
    )
    assert result.exit_code == 0, result.output
    svg = output.read_text()
    place = re.search(r'image-placement x="([\d.]+)" y="[\d.]+" width="([\d.]+)"', svg)
    assert place is not None
    left, width = float(place.group(1)), float(place.group(2))
    xs = [float(x) for x in re.findall(r"[ML] ([\d.]+) [\d.]+", svg)]
    assert xs
    assert min(xs) > left + width * 0.70  # nothing drawn on the transparent part


def test_refine_edges_snaps_a_blurry_mask_to_the_photo_edge() -> None:
    """A model mask blurred and shifted 6 px is moved back onto the colour edge."""
    photo = np.full((80, 160, 3), (40, 90, 200), dtype=np.uint8)  # blue background
    photo[:, 80:] = (200, 60, 50)  # red subject from x = 80
    columns = np.arange(160, dtype=np.float64)
    blurry = np.tile(np.clip((columns - 74 + 10) / 20, 0.0, 1.0), (80, 1))  # 0.5 at x = 74
    refined = refine_edges(blurry, Image.fromarray(photo), model_size=40)
    row = refined[40]
    crossing = int(np.argmax(row >= 0.5))
    assert abs(crossing - 80) <= 2
    width = int(np.sum((row > 0.1) & (row < 0.9)))
    assert width < 8  # the 16 px blurry transition is now steep
    assert refined.min() >= 0.0
    assert refined.max() <= 1.0


@pytest.mark.usefixtures("fake_model")
def test_convert_remove_background_draws_only_the_subject(tmp_path: Path) -> None:
    """A dark photo with --remove-background: only the model's disc is drawn."""
    photo = tmp_path / "dark.png"
    Image.new("RGB", (120, 120), (40, 40, 40)).save(photo)
    output = tmp_path / "out.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert",
            str(photo),
            "-o",
            str(output),
            "--no-vpype",
            "--paper",
            "a5",
            "--pfm",
            "hatch",
            "--remove-background",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Removing the background with u2net_human_seg.onnx" in result.output
    strokes = parse_svg_strokes(output)
    assert strokes
    xs = np.concatenate([np.asarray(stroke.polyline)[:, 0] for stroke in strokes])
    ys = np.concatenate([np.asarray(stroke.polyline)[:, 1] for stroke in strokes])
    width = xs.max() - xs.min()
    height = ys.max() - ys.min()
    # The disc covers 60 % of the photo's width; the full dark photo would fill it.
    page = 148.0 - 2 * 10.0  # A5 width minus default margins, mm
    assert width < 0.7 * page
    assert height < 0.7 * page


def test_project_remove_background_rejects_unknown_subjects(tmp_path: Path) -> None:
    photo = tmp_path / "x.png"
    Image.new("RGB", (4, 4)).save(photo)
    with pytest.raises(ValidationError):
        ImageRef(path=photo, filters=FilterPipeline(), remove_background="cats")  # type: ignore[arg-type]
    image = ImageRef(path=photo, filters=FilterPipeline(), remove_background="any")
    assert image.remove_background == "any"
    assert ImageRef(path=photo, filters=FilterPipeline()).remove_background is None
