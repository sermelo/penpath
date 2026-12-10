"""Tests for the soft_background filter and subject masks (no network, no onnxruntime)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image

from penpath.cli.main import main
from penpath.core.image import cutout
from penpath.core.image.cutout import auto_mask_path, load_mask
from penpath.core.image.filters import soft_background
from penpath.core.image.pipeline import get_filter
from penpath.core.resolve import build_filter_pipeline


class _FakeSession:
    """Answers like a segmentation model: a disc in the middle is the subject."""

    calls: ClassVar[int] = 0

    class _Input:
        name = "input.1"

    def get_inputs(self) -> list[Any]:
        return [self._Input()]

    def run(self, _outputs: object, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        _FakeSession.calls += 1
        _, _, height, width = feeds["input.1"].shape
        rows, cols = np.mgrid[0:height, 0:width]
        radius = np.hypot(rows / height - 0.5, cols / width - 0.5)
        return [np.where(radius < 0.3, 4.0, -4.0)[None, None].astype(np.float32)]


@pytest.fixture
def fake_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _FakeSession.calls = 0
    monkeypatch.setenv("PENPATH_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(cutout, "model_path", lambda *_a, **_k: Path("model.onnx"))
    monkeypatch.setattr(cutout, "onnx_session", lambda *_a: _FakeSession())


def _square_mask(path: Path, size: int = 60) -> Path:
    """A subject mask: white square in the middle, black background."""
    values = np.zeros((size, size), np.uint8)
    values[20:40, 20:40] = 255
    Image.fromarray(values).save(path)
    return path


def _striped(size: int = 60) -> Image.Image:
    """Busy grey stripes everywhere (detail for the blur to remove)."""
    values = np.full((size, size), 200, np.uint8)
    values[:, ::2] = 40
    return Image.fromarray(values)


def _darkness(image: Image.Image) -> np.ndarray:
    return 1.0 - np.asarray(image.convert("L"), dtype=float) / 255.0


def test_background_gets_lighter_and_smoother_subject_unchanged(tmp_path: Path) -> None:
    image = _striped()
    result = soft_background(image, mask=str(_square_mask(tmp_path / "m.png")), strength=0.5)
    before, after = _darkness(image), _darkness(result)
    np.testing.assert_allclose(after[25:35, 25:35], before[25:35, 25:35], atol=0.01)
    corner_before, corner_after = before[:10, :10], after[:10, :10]
    assert corner_after.mean() == pytest.approx(0.5 * corner_before.mean(), rel=0.05)
    assert corner_after.std() < 0.1 * corner_before.std()  # stripes blurred away


def test_blur_does_not_bleed_the_subject_into_the_background(tmp_path: Path) -> None:
    """A black subject on white paper: no dark halo around it."""
    values = np.full((60, 60), 255, np.uint8)
    values[20:40, 20:40] = 0
    result = soft_background(
        Image.fromarray(values), mask=str(_square_mask(tmp_path / "m.png")), blur=6.0
    )
    darkness = _darkness(result)
    assert darkness[25:35, 25:35].min() > 0.95
    assert darkness[:, :17].max() < 0.02  # just outside the mask's soft edge


def test_zero_strength_and_blur_change_nothing(tmp_path: Path) -> None:
    image = _striped()
    result = soft_background(
        image, mask=str(_square_mask(tmp_path / "m.png")), strength=0.0, blur=0.0
    )
    np.testing.assert_array_equal(np.asarray(result), np.asarray(image))


def test_a_cut_out_with_transparency_is_read_by_its_alpha(tmp_path: Path) -> None:
    cut = Image.new("RGBA", (30, 30), (0, 0, 0, 0))
    cut.paste((255, 0, 0, 255), (10, 10, 20, 20))
    cut.save(tmp_path / "cut.png")
    mask = load_mask(tmp_path / "cut.png", (60, 60))
    assert mask.shape == (60, 60)
    assert mask[30, 30] == pytest.approx(1.0)
    assert mask[2, 2] == pytest.approx(0.0)


def test_a_depth_map_can_be_the_subject_source(tmp_path: Path) -> None:
    depth = _square_mask(tmp_path / "depth.png")  # near (white) square
    image = _striped()
    after = _darkness(soft_background(image, depth=str(depth), strength=1.0))
    assert after[:10, :10].max() < 0.02
    assert after[25:35, 25:35].max() > 0.7


def test_keeps_mode(tmp_path: Path) -> None:
    result = soft_background(_striped().convert("RGBA"), mask=str(_square_mask(tmp_path / "m.png")))
    assert result.mode == "RGBA"


def test_needs_exactly_one_subject_source(tmp_path: Path) -> None:
    mask = str(_square_mask(tmp_path / "m.png"))
    with pytest.raises(ValueError, match="exactly one"):
        soft_background(_striped())
    with pytest.raises(ValueError, match="exactly one"):
        soft_background(_striped(), mask=mask, depth=mask)


@pytest.mark.parametrize(("strength", "blur"), [(-0.1, 3.0), (1.1, 3.0), (0.5, -1.0), (0.5, 51)])
def test_rejects_bad_settings(tmp_path: Path, strength: float, blur: float) -> None:
    with pytest.raises(ValueError, match="must be in"):
        soft_background(
            _striped(), mask=str(_square_mask(tmp_path / "m.png")), strength=strength, blur=blur
        )


@pytest.mark.parametrize("subject", ["people", "any"])
def test_model_names_are_only_resolved_by_convert(subject: str) -> None:
    with pytest.raises(ValueError, match="resolved by `penpath convert`"):
        load_mask(subject, (10, 10))


def test_load_mask_reports_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="cannot read mask"):
        load_mask(tmp_path / "missing.png", (10, 10))


def test_is_a_registered_filter_with_typed_params(tmp_path: Path) -> None:
    assert get_filter("soft_background") is soft_background
    pipeline = build_filter_pipeline(
        ["soft_background:mask=m.png,strength=0.7,blur=4,contrast=0.5"]
    )
    assert pipeline.steps[0].kwargs == {
        "mask": "m.png",
        "strength": 0.7,
        "blur": 4.0,
        "contrast": 0.5,
    }


@pytest.mark.usefixtures("fake_model")
def test_auto_mask_is_made_once_and_cached(tmp_path: Path) -> None:
    photo = tmp_path / "photo.png"
    image = Image.new("RGB", (80, 60), "grey")
    image.save(photo)
    first = auto_mask_path(photo, image, "people")
    second = auto_mask_path(photo, image, "people")
    assert first == second
    assert _FakeSession.calls == 1
    assert auto_mask_path(photo, image, "any") != first


@pytest.mark.usefixtures("fake_model")
def test_convert_resolves_mask_people(tmp_path: Path) -> None:
    photo = tmp_path / "photo.png"
    Image.new("RGB", (80, 60), (90, 90, 90)).save(photo)
    output = tmp_path / "out.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert", str(photo), "-o", str(output), "--no-vpype", "--paper", "a5",
            "--pfm", "hatch", "-f", "soft_background:mask=people,strength=0.8",
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "Subject mask:" in result.output
    assert output.exists()
    assert _FakeSession.calls == 1


def test_contrast_flattens_the_background_around_its_average(tmp_path: Path) -> None:
    values = np.full((60, 60), 230, np.uint8)
    values[:, :10] = 30  # a dark band in the background
    image = Image.fromarray(values)
    mask = str(_square_mask(tmp_path / "m.png"))
    kept = _darkness(soft_background(image, mask=mask, strength=0.0, blur=0.0))
    flat = _darkness(soft_background(image, mask=mask, strength=0.0, blur=0.0, contrast=0.0))
    background = np.ones((60, 60), bool)
    background[20:40, 20:40] = False
    assert kept[background].std() > 0.3
    assert flat[background].std() < 0.01
    assert flat[background].mean() == pytest.approx(kept[background].mean(), abs=0.02)
    np.testing.assert_allclose(flat[25:35, 25:35], kept[25:35, 25:35], atol=0.01)


def test_rejects_bad_contrast(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="contrast must be in"):
        soft_background(_striped(), mask=str(_square_mask(tmp_path / "m.png")), contrast=1.5)


def test_floor_keeps_the_background_from_fading_to_paper(tmp_path: Path) -> None:
    mask = str(_square_mask(tmp_path / "m.png"))
    image = _striped()
    blank = _darkness(soft_background(image, mask=mask, strength=1.0))
    kept = _darkness(soft_background(image, mask=mask, strength=1.0, floor=0.15))
    assert blank[:10, :10].max() < 0.01
    np.testing.assert_allclose(kept[:10, :10], 0.15, atol=0.01)
    np.testing.assert_allclose(kept[25:35, 25:35], blank[25:35, 25:35], atol=0.01)


def test_rejects_bad_floor(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="floor must be in"):
        soft_background(_striped(), mask=str(_square_mask(tmp_path / "m.png")), floor=0.6)
