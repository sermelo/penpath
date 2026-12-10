"""Tests for the ``kernel`` convolution filter (#238)."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from penpath.core.image import get_filter, kernel
from penpath.core.image.kernel import NAMED_KERNELS, parse_matrix
from penpath.core.resolve import build_filter_pipeline


def _step(size: int = 32) -> Image.Image:
    """Left half dark grey, right half light grey: one vertical edge."""
    data = np.full((size, size), 200, dtype=np.uint8)
    data[:, : size // 2] = 60
    return Image.fromarray(data)


def _flat(value: int = 150, size: int = 16) -> Image.Image:
    return Image.new("L", (size, size), value)


def _array(image: Image.Image) -> np.ndarray:
    return np.asarray(image, dtype=np.int16)


def test_parse_matrix_reads_rows_and_spaces() -> None:
    matrix = parse_matrix(" 0 -1 0 ; -1 5 -1; 0 -1 0 ")
    assert matrix.shape == (3, 3)
    assert matrix[1, 1] == 5


@pytest.mark.parametrize(
    "text",
    [
        "",
        "1 2; 3 4",
        "1 2 3; 4 5 6",
        "1 x 1; 1 1 1; 1 1 1",
        "1,2,3;4,5,6;7,8,9",
        "; ".join(["1 " * 11] * 11),
    ],
)
def test_parse_matrix_rejects_bad_matrices(text: str) -> None:
    with pytest.raises(ValueError, match="kernel matrix"):
        parse_matrix(text)


@pytest.mark.parametrize("name", sorted(NAMED_KERNELS))
def test_every_named_kernel_keeps_a_flat_image_flat(name: str) -> None:
    out = _array(kernel(_flat(), name=name))
    assert out.shape == (16, 16)
    if name == "emboss":
        assert np.all(out == out[0, 0])  # relief of a flat image is flat
    else:
        assert np.abs(out - 150).max() <= 1


def test_sharpen_increases_the_step_contrast() -> None:
    before = _array(_step())
    after = _array(kernel(_step(), name="sharpen"))
    assert after[:, 15].mean() < before[:, 15].mean()
    assert after[:, 16].mean() > before[:, 16].mean()


def test_mix_zero_returns_the_input() -> None:
    assert np.array_equal(_array(kernel(_step(), name="unsharp", mix=0.0)), _array(_step()))


def test_edge_kernel_darkens_only_along_the_edge() -> None:
    out = _array(kernel(_step(), name="sobel", gain=4.0))
    assert out[:, 15:17].mean() < 60  # edge darkened
    assert np.array_equal(out[:, :10], _array(_step())[:, :10])
    assert np.array_equal(out[:, 22:], _array(_step())[:, 22:])


def test_edge_map_alone_is_dark_lines_on_white() -> None:
    out = _array(kernel(_step(), name="dog", gain=4.0, keep_image=False))
    assert out[:, :8].min() == 255
    assert out[:, 26:].min() == 255
    assert out[:, 12:20].min() < 200


def test_custom_zero_sum_matrix_is_an_edge_kernel() -> None:
    out = _array(kernel(_flat(), matrix="0 1 0; 1 -4 1; 0 1 0", keep_image=False))
    assert out.min() == 255


def test_custom_tone_matrix_is_normalised() -> None:
    out = _array(kernel(_flat(), matrix="1 1 1; 1 1 1; 1 1 1"))
    assert np.abs(out - 150).max() <= 1
    raw = _array(kernel(_flat(20), matrix="1 1 1; 1 1 1; 1 1 1", normalize=False))
    assert raw.min() == 180


def test_motion_blur_follows_the_angle() -> None:
    data = np.full((41, 41), 255, dtype=np.uint8)
    data[20, 20] = 0
    dot = Image.fromarray(data)
    horizontal = _array(kernel(dot, name="motion_blur", size=11, angle=0))
    vertical = _array(kernel(dot, name="motion_blur", size=11, angle=90))
    assert horizontal[20, 15] < 255 and horizontal[15, 20] == 255
    assert vertical[15, 20] < 255 and vertical[20, 15] == 255


def test_colour_channels_are_filtered_and_alpha_kept() -> None:
    rgba = Image.new("RGBA", (16, 16), (200, 100, 50, 128))
    out = kernel(rgba, name="sharpen")
    assert out.mode == "RGBA"
    assert out.getpixel((8, 8)) == (200, 100, 50, 128)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({}, "exactly one"),
        ({"name": "sharpen", "matrix": "1"}, "exactly one"),
        ({"name": "blur"}, "unknown kernel"),
        ({"name": "sharpen", "mix": 4.0}, "mix"),
        ({"name": "log", "sigma": 0.1}, "sigma"),
        ({"name": "motion_blur", "size": 1}, "size"),
        ({"name": "sobel", "gain": 0.0}, "gain"),
    ],
)
def test_bad_settings_are_clear_errors(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        kernel(_flat(), **kwargs)  # type: ignore[arg-type]


def test_kernel_is_a_registered_filter_with_typed_settings() -> None:
    assert get_filter("kernel") is kernel
    pipeline = build_filter_pipeline(
        ["kernel:matrix=0 -1 0;-1 5 -1;0 -1 0,mix=0.5,keep_image=false"]
    )
    step = pipeline.steps[0]
    assert step.name == "kernel"
    assert step.kwargs == {"matrix": "0 -1 0;-1 5 -1;0 -1 0", "mix": 0.5, "keep_image": False}
    out = pipeline.apply(_step())
    assert out.size == (32, 32)
