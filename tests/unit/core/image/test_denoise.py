"""Tests for the ``denoise`` filter and the noise estimate (#270)."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from penpath.core.image import denoise, estimate_noise
from penpath.core.image.pipeline import get_filter

SIZE = 96


def _scene() -> np.ndarray:
    """Grey 0-255 scene: a smooth gradient with a dark square (two sharp edges)."""
    x = np.mgrid[0:SIZE, 0:SIZE][1].astype(np.float64)
    scene: np.ndarray = 80.0 + 100.0 * x / SIZE
    scene[30:66, 30:66] = 30.0
    return scene


def _noisy(sigma: float, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return np.clip(_scene() + rng.normal(0.0, sigma, (SIZE, SIZE)), 0, 255)


def _grey(values: np.ndarray) -> Image.Image:
    return Image.fromarray(np.rint(values).astype(np.uint8))


def _rms(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.sqrt(np.mean((a - b) ** 2)))


class TestEstimateNoise:
    @pytest.mark.parametrize("sigma", [5.0, 12.0, 20.0])
    def test_finds_added_noise(self, sigma: float) -> None:
        assert estimate_noise(_noisy(sigma)) == pytest.approx(sigma, rel=0.2)

    def test_clean_scene_is_quiet(self) -> None:
        assert estimate_noise(_scene()) < 1.0

    def test_tiny_image(self) -> None:
        assert estimate_noise(np.zeros((2, 5))) == 0.0


class TestDenoise:
    def test_registered(self) -> None:
        assert get_filter("denoise") is denoise

    def test_noise_goes_down(self) -> None:
        noisy = _noisy(15.0)
        out = np.asarray(denoise(_grey(noisy)), dtype=np.float64)
        assert _rms(out, _scene()) < 0.5 * _rms(noisy, _scene())
        assert estimate_noise(out) < 0.4 * estimate_noise(noisy)

    def test_edges_stay(self) -> None:
        out = np.asarray(denoise(_grey(_noisy(15.0))), dtype=np.float64)
        # Step across the square's left edge (x 29 -> 30): about 120 grey levels.
        step = out[36:60, 25:29].mean() - out[36:60, 31:35].mean()
        assert step > 0.85 * (_scene()[40, 27] - _scene()[40, 32])

    def test_clean_image_nearly_unchanged(self) -> None:
        clean = _grey(_scene())
        out = np.asarray(denoise(clean), dtype=np.float64)
        assert np.abs(out - _scene()).max() <= 2.0

    def test_strength_zero_is_identity(self) -> None:
        image = _grey(_noisy(15.0))
        assert np.array_equal(np.asarray(denoise(image, strength=0.0)), np.asarray(image))

    def test_stronger_removes_more(self) -> None:
        image = _grey(_noisy(15.0))
        light = estimate_noise(np.asarray(denoise(image, strength=0.5), dtype=np.float64))
        strong = estimate_noise(np.asarray(denoise(image, strength=2.0), dtype=np.float64))
        assert strong < light

    def test_colour_noise_goes_down_and_alpha_kept(self) -> None:
        rng = np.random.default_rng(1)
        base = np.stack([_scene(), _scene() * 0.6, 200.0 - _scene() * 0.5], axis=2)
        noisy = np.clip(base + rng.normal(0.0, 12.0, base.shape), 0, 255)
        alpha = np.full((SIZE, SIZE, 1), 255.0)
        alpha[:10] = 0.0
        image = Image.fromarray(np.rint(np.concatenate([noisy, alpha], axis=2)).astype(np.uint8))
        out = denoise(image)
        assert out.mode == "RGBA"
        data = np.asarray(out, dtype=np.float64)
        assert np.array_equal(data[..., 3], alpha[..., 0])
        assert _rms(data[..., :3], base) < 0.6 * _rms(noisy, base)

    @pytest.mark.parametrize("mode", ["L", "LA", "RGB", "RGBA", "P"])
    def test_keeps_mode_and_size(self, mode: str) -> None:
        image = _grey(_noisy(10.0)).convert(mode)
        out = denoise(image)
        assert out.mode == mode
        assert out.size == image.size

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"strength": -0.1}, "strength"),
            ({"strength": 3.5}, "strength"),
            ({"chroma": 0.5}, "chroma"),
            ({"chroma": 6.0}, "chroma"),
        ],
    )
    def test_rejects_bad_settings(self, kwargs: dict[str, float], message: str) -> None:
        with pytest.raises(ValueError, match=message):
            denoise(_grey(_scene()), **kwargs)
