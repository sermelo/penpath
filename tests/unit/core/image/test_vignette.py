"""Tests for the vignette filter: leave detail out on purpose (#280)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from penpath.core.image.filters import VignetteMode, vignette
from penpath.core.image.pipeline import get_filter
from penpath.core.resolve import build_filter_pipeline


def _grey(size: int = 60, level: int = 100, mode: str = "L") -> Image.Image:
    image = Image.new("L", (size, size), level)
    return image.convert(mode) if mode != "L" else image


def _darkness(image: Image.Image) -> np.ndarray:
    return 1.0 - np.asarray(image.convert("L"), dtype=float) / 255.0


def _square_mask(path: Path, size: int = 60) -> Path:
    """A subject mask: white square in the middle, black background."""
    values = np.zeros((size, size), np.uint8)
    values[20:40, 20:40] = 255
    Image.fromarray(values).save(path)
    return path


def test_edges_keeps_the_centre_and_fades_the_corners() -> None:
    before = 1.0 - 100 / 255
    after = _darkness(vignette(_grey(), mode="edges", strength=1.0, inner=0.3, outer=0.9))
    assert after[30, 30] == pytest.approx(before, abs=0.02)  # centre kept
    assert after[0, 0] < 0.02  # corner fully faded to paper
    assert after[0, 30] < 0.02  # edge midpoint likewise
    assert after[30, 59] < 0.02


def test_edges_fade_is_gradual_not_a_cut() -> None:
    after = _darkness(vignette(_grey(), mode="edges", strength=0.8, inner=0.3, outer=0.95))
    # Down the middle row the darkness falls gradually from centre to edge.
    row = after[30, 30:]
    assert row[0] > row[10] > row[20] > row[-1]
    assert row.min() < row.max()


def test_bottom_keeps_the_top_and_fades_the_bottom() -> None:
    before = 1.0 - 100 / 255
    after = _darkness(vignette(_grey(), mode="bottom", strength=1.0, inner=0.3, outer=0.9))
    assert after[2, 30] == pytest.approx(before, abs=0.02)  # top kept
    assert after[59, 30] < 0.02  # bottom fully faded
    assert after[30, 30] < before  # the middle is already fading


def test_strength_zero_changes_nothing() -> None:
    image = _grey()
    assert np.array_equal(np.asarray(vignette(image, strength=0.0)), np.asarray(image))
    assert np.array_equal(
        np.asarray(vignette(image, mode="bottom", strength=0.0)), np.asarray(image)
    )


def test_floor_keeps_a_light_texture_without_a_halo() -> None:
    white = _grey(level=255)
    after = _darkness(
        vignette(white, mode="bottom", strength=1.0, inner=0.3, outer=0.9, floor=0.15)
    )
    assert after[2, 30] == pytest.approx(0.0, abs=0.01)  # kept zone stays paper, no halo
    assert after[59, 30] == pytest.approx(0.15, abs=0.02)  # faded zone lifted to the floor


def test_power_changes_the_ramp_shape() -> None:
    gentle = _darkness(
        vignette(_grey(), mode="bottom", strength=1.0, inner=0.0, outer=1.0, power=1.0)
    )
    steep = _darkness(
        vignette(_grey(), mode="bottom", strength=1.0, inner=0.0, outer=1.0, power=3.0)
    )
    # Halfway down, a cubic ramp has faded less than a linear one.
    assert steep[30, 30] > gentle[30, 30]


def test_subject_mode_keeps_the_subject_and_fades_far_from_it(tmp_path: Path) -> None:
    mask = str(_square_mask(tmp_path / "m.png"))
    before = 1.0 - 100 / 255
    after = _darkness(
        vignette(_grey(), mode="subject", mask=mask, strength=1.0, inner=0.05, outer=0.30)
    )
    assert after[30, 30] == pytest.approx(before, abs=0.02)  # inside the subject: kept
    assert after[22, 22] == pytest.approx(before, abs=0.02)  # just inside: kept
    assert after[0, 0] < 0.02  # far corner: fully faded
    # Outside the subject the tone fades gradually: row 10 is partly faded,
    # row 0 (above) is fully faded, row 18 is still inside the ramp's start.
    assert after[18, 30] == pytest.approx(before, abs=0.02)
    assert 0.05 < after[10, 30] < before - 0.02


def test_subject_mode_accepts_a_depth_map(tmp_path: Path) -> None:
    depth = str(_square_mask(tmp_path / "depth.png"))  # near (white) square
    after = _darkness(
        vignette(_grey(), mode="subject", depth=depth, strength=1.0, inner=0.05, outer=0.30)
    )
    assert after[30, 30] > 0.5
    assert after[0, 0] < 0.02


def test_subject_mode_needs_exactly_one_source(tmp_path: Path) -> None:
    mask = str(_square_mask(tmp_path / "m.png"))
    with pytest.raises(ValueError, match="exactly one"):
        vignette(_grey(), mode="subject")
    with pytest.raises(ValueError, match="exactly one"):
        vignette(_grey(), mode=VignetteMode.SUBJECT, mask=mask, depth=mask)


def test_unknown_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="mode must be one of"):
        vignette(_grey(), mode="diagonal")


@pytest.mark.parametrize(
    ("kwargs"),
    [
        {"strength": -0.1},
        {"strength": 1.1},
        {"inner": -0.1},
        {"inner": 1.0},
        {"inner": 0.5, "outer": 0.5},
        {"inner": 0.6, "outer": 0.5},
        {"outer": 0.0},
        {"outer": 1.1},
        {"power": 0.0},
        {"power": 5.1},
        {"floor": -0.1},
        {"floor": 0.6},
    ],
)
def test_rejects_bad_settings(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        vignette(_grey(), **kwargs)  # type: ignore[arg-type]


def test_keeps_mode_and_alpha() -> None:
    result = vignette(_grey(mode="RGBA"), mode="edges")
    assert result.mode == "RGBA"
    assert result.getchannel("A").getextrema() == (255, 255)


def test_edges_and_bottom_ignore_a_stray_mask() -> None:
    # mask/depth are only read for mode=subject; elsewhere they are inert, so a
    # project can carry them without breaking the other modes.
    image = _grey()
    faded = vignette(image, mode="bottom", mask="does-not-matter.png", strength=1.0)
    plain = vignette(image, mode="bottom", strength=1.0)
    np.testing.assert_array_equal(np.asarray(faded), np.asarray(plain))


def test_is_a_registered_filter_with_typed_params() -> None:
    assert get_filter("vignette") is vignette
    pipeline = build_filter_pipeline(["vignette:mode=bottom,strength=0.7,inner=0.4"])
    assert pipeline.steps[0].kwargs == {"mode": "bottom", "strength": 0.7, "inner": 0.4}
    assert pipeline.apply(_grey()).size == (60, 60)


@pytest.fixture
def fake_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, int]:
    """Fake segmentation session: a disc in the middle is the subject."""
    from penpath.core.image import cutout

    calls = {"count": 0}

    class _Input:
        name = "input.1"

    class _FakeSession:
        def get_inputs(self) -> list[_Input]:
            return [_Input()]

        def run(self, _outputs: object, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
            calls["count"] += 1
            _, _, height, width = feeds["input.1"].shape
            rows, cols = np.mgrid[0:height, 0:width]
            radius = np.hypot(rows / height - 0.5, cols / width - 0.5)
            return [np.where(radius < 0.3, 4.0, -4.0)[None, None].astype(np.float32)]

    monkeypatch.setenv("PENPATH_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(cutout, "model_path", lambda *_a, **_k: Path("model.onnx"))
    monkeypatch.setattr(cutout, "onnx_session", lambda *_a: _FakeSession())
    return calls


@pytest.mark.usefixtures("fake_model")
def test_subject_mask_autoresolution_is_shared_with_convert(
    tmp_path: Path, fake_model: dict[str, int]
) -> None:
    """``mask=people`` is resolved by convert for every filter, vignette included."""
    from click.testing import CliRunner

    from penpath.cli.main import main

    photo = tmp_path / "photo.png"
    Image.new("RGB", (80, 60), (90, 90, 90)).save(photo)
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
            "-f",
            "vignette:mode=subject,mask=people,strength=0.8",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Subject mask:" in result.output
    assert output.exists()
    assert fake_model["count"] == 1
