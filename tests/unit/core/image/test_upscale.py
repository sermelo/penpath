"""Tests for 4x upscaling (no network, no onnxruntime needed)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image
from pydantic import ValidationError

from penpath.cli.main import main
from penpath.core.image import upscale as upscale_module
from penpath.core.image.depth_model import ModelError
from penpath.core.image.pipeline import FilterPipeline
from penpath.core.image.upscale import MAX_INPUT_PIXELS, SCALE, UPSCALE_MODEL, upscale
from penpath.core.models import ImageRef
from penpath.core.svg_parse import parse_svg_strokes


class _FakeSession:
    """Answers like a 4x model: each pixel becomes a 4x4 block (nearest neighbour)."""

    tiles: ClassVar[list[tuple[int, ...]]] = []

    class _Input:
        name = "input"

    def get_inputs(self) -> list[Any]:
        return [self._Input()]

    def run(self, _outputs: object, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        batch = feeds["input"]
        _FakeSession.tiles.append(batch.shape)
        return [batch.repeat(SCALE, axis=2).repeat(SCALE, axis=3)]


@pytest.fixture
def fake_model(monkeypatch: pytest.MonkeyPatch) -> None:
    _FakeSession.tiles = []
    monkeypatch.setattr(upscale_module, "model_path", lambda *_a, **_k: Path("model.onnx"))
    monkeypatch.setattr(upscale_module, "onnx_session", lambda *_a: _FakeSession())


def _noise(width: int, height: int, mode: str = "RGB") -> Image.Image:
    channels = {"RGB": 3, "RGBA": 4}.get(mode)
    shape = (height, width) if channels is None else (height, width, channels)
    pixels = np.random.default_rng(0).integers(0, 256, shape, dtype=np.uint8)
    return Image.fromarray(pixels)


@pytest.mark.usefixtures("fake_model")
def test_tiles_are_put_back_together_without_seams() -> None:
    """Several overlapping tiles (odd sizes) give exactly the whole-image answer."""
    photo = _noise(530, 301)
    result = upscale(photo)
    assert result.size == (530 * SCALE, 301 * SCALE)
    expected = np.asarray(photo).repeat(SCALE, axis=0).repeat(SCALE, axis=1)
    assert np.array_equal(np.asarray(result), expected)
    assert len(_FakeSession.tiles) > 4
    assert all(shape[2] <= 256 and shape[3] <= 256 for shape in _FakeSession.tiles)


@pytest.mark.usefixtures("fake_model")
def test_transparency_and_greyscale_are_kept() -> None:
    rgba = _noise(40, 30, "RGBA")
    big = upscale(rgba)
    assert big.mode == "RGBA"
    alpha = np.asarray(big.getchannel("A"), dtype=np.float64)
    expected = np.asarray(rgba.getchannel("A").resize(big.size, Image.Resampling.BICUBIC))
    assert np.array_equal(alpha, expected)
    grey = upscale(_noise(40, 30, "L"))
    assert grey.mode == "L"
    assert grey.size == (160, 120)


@pytest.mark.usefixtures("fake_model")
def test_large_photos_are_refused() -> None:
    side = int(MAX_INPUT_PIXELS**0.5) + 10
    with pytest.raises(ValueError, match="small photos"):
        upscale(Image.new("RGB", (side, side)))
    assert _FakeSession.tiles == []


def test_model_is_pinned_on_penpaths_release() -> None:
    assert UPSCALE_MODEL.url.startswith("https://github.com/sermelo/penpath/releases/download/")
    assert len(UPSCALE_MODEL.sha256) == 64
    assert UPSCALE_MODEL.licence == "BSD-3-Clause"


@pytest.mark.usefixtures("fake_model")
def test_upscale_command_writes_a_png_four_times_larger(tmp_path: Path) -> None:
    photo = tmp_path / "small.jpg"
    _noise(50, 40).save(photo)
    result = CliRunner().invoke(main, ["upscale", str(photo)])
    assert result.exit_code == 0, result.output
    assert Image.open(tmp_path / "small_x4.png").size == (200, 160)


def test_upscale_command_reports_a_missing_extra(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def missing(*_a: object, **_k: object) -> Image.Image:
        raise ModelError("upscaling needs the optional 'ml' extra: pip install 'penpath[ml]'")

    monkeypatch.setattr("penpath.cli.commands.upscale.upscale", missing)
    photo = tmp_path / "small.png"
    _noise(20, 20).save(photo)
    result = CliRunner().invoke(main, ["upscale", str(photo)])
    assert result.exit_code == 1
    assert "penpath[ml]" in result.output


def _convert(tmp_path: Path, photo: Path, *extra: str) -> tuple[str, Path]:
    output = tmp_path / f"{photo.stem}.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert", str(photo), "-o", str(output), "--no-vpype", "--paper", "a5",
            "--pfm", "hatch", "-s", "seed=1", *extra,
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    return result.output, output


def _extent(svg: Path) -> tuple[float, float, float, float]:
    points = np.concatenate(
        [np.asarray(s.polyline) for s in parse_svg_strokes(svg) if len(s.polyline) > 1]
    )
    (x0, y0), (x1, y1) = points.min(axis=0), points.max(axis=0)
    return float(x0), float(y0), float(x1), float(y1)


@pytest.mark.usefixtures("fake_model")
def test_convert_upscales_only_small_photos_with_auto(tmp_path: Path) -> None:
    small = tmp_path / "small.png"
    Image.new("RGB", (60, 40), (90, 90, 90)).save(small)
    output, _ = _convert(tmp_path, small, "--upscale")
    assert "Upscaling 60x40 px 4x" in output
    assert "source 240x160 px" in output
    large = tmp_path / "large.png"
    Image.new("RGB", (1200, 800), (90, 90, 90)).save(large)
    output, _ = _convert(tmp_path, large, "--upscale")
    assert "Not upscaling" in output


@pytest.mark.usefixtures("fake_model")
@pytest.mark.parametrize("fit", ["fit", "none"])
def test_convert_upscaling_keeps_the_drawing_size(tmp_path: Path, fit: str) -> None:
    photo = tmp_path / "grey.png"
    Image.new("RGB", (240, 160), (90, 90, 90)).save(photo)  # 0.5 mm per pixel on A5
    _, plain = _convert(tmp_path / "a", photo, "--fit", fit)
    _, bigger = _convert(tmp_path / "b", photo, "--fit", fit, "--upscale=always")
    assert _extent(bigger) == pytest.approx(_extent(plain), abs=1.0)


def test_project_upscale_values(tmp_path: Path) -> None:
    photo = tmp_path / "x.png"
    Image.new("RGB", (4, 4)).save(photo)
    with pytest.raises(ValidationError):
        ImageRef(path=photo, filters=FilterPipeline(), upscale="sometimes")  # type: ignore[arg-type]
    assert ImageRef(path=photo, filters=FilterPipeline(), upscale="auto").upscale == "auto"
    assert ImageRef(path=photo, filters=FilterPipeline()).upscale is None
