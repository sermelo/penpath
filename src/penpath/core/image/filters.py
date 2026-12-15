"""Image filters for penpath."""

from __future__ import annotations

import math
from collections.abc import Callable
from enum import StrEnum

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

_WIDE_RANGE_MIN_SPAN = 224


class GrayscaleMethod(StrEnum):
    """Method for converting to grayscale."""

    LUMINANCE = "luminance"
    LIGHTNESS = "lightness"
    AVERAGE = "average"
    RED = "red"
    GREEN = "green"
    BLUE = "blue"


class DitherMethod(StrEnum):
    """Dithering method for threshold/posterize."""

    NONE = "none"
    FLOYD_STEINBERG = "floyd_steinberg"
    ORDERED = "ordered"


def auto_equalize(image: Image.Image, clip_percent: float = 0.0) -> Image.Image:
    """Stretch the image's luminance range to 0-255 (robust linear auto levels).

    The range is measured with the same BT.601 luminance as :func:`grayscale`,
    as the ``clip_percent`` and ``100 - clip_percent`` percentiles. With the
    default 0 these are the single darkest and lightest pixel (the original
    behaviour); with ``clip_percent=0.5`` a few
    extreme pixels (a dark speck, a specular highlight, which nearly every
    JPEG photo has) no longer hide a flat photo's narrow range. One lookup table maps
    ``[lo, hi]`` to ``[0, 255]`` (clipping the few pixels outside) and is
    applied to every colour channel; an alpha channel is copied through
    unchanged. A copy is returned unchanged when the measured range is
    narrower than 16 levels (blank or near-uniform input) or already spans at
    least 7/8 of 0-255 (224 levels), where the largest possible stretch is
    255/224 and a calibrated plot is left undisturbed.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in ``L``, ``LA``, ``RGB`` or ``RGBA`` mode.
    clip_percent : float, optional
        Percent of pixels ignored at each end when measuring the range
        (0 - 10). Default 0.

    Returns
    -------
    PIL.Image.Image
        A new image in the same mode, with its tonal range normalized.

    Raises
    ------
    TypeError
        If the mode is not ``L``, ``LA``, ``RGB`` or ``RGBA``.
    """
    if not 0.0 <= clip_percent <= 10.0:
        raise ValueError(f"clip_percent must be in 0 - 10, got {clip_percent}")
    if image.mode not in ("L", "LA", "RGB", "RGBA"):
        raise TypeError(
            "auto_equalize supports L, LA, RGB and RGBA images, got "
            f"'{image.mode}'; convert the image to a supported mode first"
        )

    arr = np.asarray(image)
    if image.mode in ("L", "LA"):
        luminance = (arr if image.mode == "L" else arr[:, :, 0]).astype(np.float32)
    else:
        rgb = arr[:, :, :3].astype(np.float32)
        luminance = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    low_value, high_value = np.percentile(
        luminance, [clip_percent, 100.0 - clip_percent], method="nearest"
    )
    lo = int(np.floor(low_value))
    hi = int(np.ceil(high_value))

    if hi - lo < 16 or hi - lo >= _WIDE_RANGE_MIN_SPAN:
        return image.copy()

    scale = 255.0 / (hi - lo)
    table = [round((value - lo) * scale) for value in range(256)]
    table = [min(255, max(0, value)) for value in table]

    if image.mode == "L":
        return image.point(table)
    if image.mode == "LA":
        lightness, alpha = image.split()
        return Image.merge("LA", (lightness.point(table), alpha))
    if image.mode == "RGB":
        red, green, blue = image.split()
        return Image.merge("RGB", (red.point(table), green.point(table), blue.point(table)))
    red, green, blue, alpha = image.split()
    return Image.merge(
        "RGBA",
        (red.point(table), green.point(table), blue.point(table), alpha),
    )


def _grayscale_luminance(rgb: Image.Image) -> Image.Image:
    """Convert RGB to grayscale using ITU-R BT.601 luminance formula."""
    arr = np.array(rgb, dtype=np.float32)
    gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    return Image.fromarray(gray.astype(np.uint8))


def _grayscale_lightness(rgb: Image.Image) -> Image.Image:
    """Convert RGB to grayscale using lightness (max+min)/2."""
    arr = np.array(rgb, dtype=np.float32)
    gray = (np.max(arr, axis=2) + np.min(arr, axis=2)) / 2
    return Image.fromarray(gray.astype(np.uint8))


def _grayscale_average(rgb: Image.Image) -> Image.Image:
    """Convert RGB to grayscale using simple average."""
    arr = np.array(rgb, dtype=np.float32)
    gray = np.mean(arr, axis=2)
    return Image.fromarray(gray.astype(np.uint8))


def grayscale(
    image: Image.Image,
    method: GrayscaleMethod | str = GrayscaleMethod.LUMINANCE,
) -> Image.Image:
    """Convert an image to grayscale using the specified method.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image (any mode).
    method : GrayscaleMethod | str
        Conversion method: luminance, lightness, average, red, green, blue.

    Returns
    -------
    PIL.Image.Image
        Grayscale image in 'L' mode.
    """
    if isinstance(method, str):
        method = GrayscaleMethod(method)

    if image.mode == "L":
        return image.copy()

    rgb = image.convert("RGB")

    match method:
        case GrayscaleMethod.LUMINANCE:
            return _grayscale_luminance(rgb)
        case GrayscaleMethod.LIGHTNESS:
            return _grayscale_lightness(rgb)
        case GrayscaleMethod.AVERAGE:
            return _grayscale_average(rgb)
        case GrayscaleMethod.RED:
            return rgb.split()[0]
        case GrayscaleMethod.GREEN:
            return rgb.split()[1]
        case GrayscaleMethod.BLUE:
            return rgb.split()[2]

    return _grayscale_luminance(rgb)


def threshold(
    image: Image.Image,
    level: int = 128,
    dither: DitherMethod | str = DitherMethod.NONE,
) -> Image.Image:
    """Apply threshold (binarization) to an image.

    Parameters
    ----------
    image : PIL.Image.Image
        Input grayscale image ('L' mode).
    level : int
        Threshold level (0-255). Pixels >= level become 255, others become 0.
    dither : DitherMethod | str
        Dithering method: none, floyd_steinberg, ordered.

    Returns
    -------
    PIL.Image.Image
        Binary image in 'L' mode (values 0 or 255).
    """
    if isinstance(dither, str):
        dither = DitherMethod(dither)

    if image.mode != "L":
        image = grayscale(image)

    if not 0 <= level <= 255:
        raise ValueError(f"Threshold level must be 0-255, got {level}")

    match dither:
        case DitherMethod.NONE:
            return image.point(lambda x: 255 if x >= level else 0)
        case DitherMethod.FLOYD_STEINBERG:
            return _floyd_steinberg_dither(image, level)
        case DitherMethod.ORDERED:
            return _ordered_dither(image, level)

    return image.point(lambda x: 255 if x >= level else 0)


def _floyd_steinberg_dither(image: Image.Image, level: int) -> Image.Image:
    """Apply Floyd-Steinberg dithering with threshold."""
    arr = np.array(image, dtype=np.float32)
    h, w = arr.shape

    for y in range(h):
        for x in range(w):
            old = arr[y, x]
            new = 255.0 if old >= level else 0.0
            arr[y, x] = new
            error = old - new

            if x + 1 < w:
                arr[y, x + 1] += error * 7 / 16
            if y + 1 < h:
                if x > 0:
                    arr[y + 1, x - 1] += error * 3 / 16
                arr[y + 1, x] += error * 5 / 16
                if x + 1 < w:
                    arr[y + 1, x + 1] += error * 1 / 16

    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


_BAYER_8x8 = np.array(
    [
        [0, 48, 12, 60, 3, 51, 15, 63],
        [32, 16, 44, 28, 35, 19, 47, 31],
        [8, 56, 4, 52, 11, 59, 7, 55],
        [40, 24, 36, 20, 43, 27, 39, 23],
        [2, 50, 14, 62, 1, 49, 13, 61],
        [34, 18, 46, 30, 33, 17, 45, 29],
        [10, 58, 6, 54, 9, 57, 5, 53],
        [42, 26, 38, 22, 41, 25, 37, 21],
    ],
    dtype=np.uint8,
) * (255 // 64)


def _ordered_dither(image: Image.Image, level: int) -> Image.Image:
    """Apply ordered (Bayer) dithering with threshold."""
    arr = np.array(image, dtype=np.uint16)
    h, w = arr.shape

    threshold_map = np.tile(_BAYER_8x8, ((h + 7) // 8, (w + 7) // 8))[:h, :w]
    threshold_vals = level + (threshold_map.astype(np.int16) - 128)

    result = np.where(arr >= threshold_vals, 255, 0).astype(np.uint8)
    return Image.fromarray(result)


def posterize(
    image: Image.Image,
    levels: int = 4,
    dither: DitherMethod | str = DitherMethod.NONE,
) -> Image.Image:
    """Reduce an image to a specified number of tonal levels (posterization).

    Parameters
    ----------
    image : PIL.Image.Image
        Input grayscale image ('L' mode).
    levels : int
        Number of output levels (2-256).
    dither : DitherMethod | str
        Dithering method: none, floyd_steinberg, ordered.

    Returns
    -------
    PIL.Image.Image
        Posterized image in 'L' mode.
    """
    if isinstance(dither, str):
        dither = DitherMethod(dither)

    if image.mode != "L":
        image = grayscale(image)

    if not 2 <= levels <= 256:
        raise ValueError(f"Posterize levels must be 2-256, got {levels}")

    if levels == 256:
        return image.copy()

    if dither == DitherMethod.NONE:
        step_int = 256 // levels
        return image.point(lambda x: min((x // step_int) * step_int + step_int // 2, 255))

    arr = np.array(image, dtype=np.float32)
    h, w = arr.shape
    step = 256.0 / levels

    if dither == DitherMethod.FLOYD_STEINBERG:
        for y in range(h):
            for x in range(w):
                old = arr[y, x]
                quantized = round(old / step) * step
                quantized = min(max(quantized, 0), 255)
                arr[y, x] = quantized
                error = old - quantized

                if x + 1 < w:
                    arr[y, x + 1] += error * 7 / 16
                if y + 1 < h:
                    if x > 0:
                        arr[y + 1, x - 1] += error * 3 / 16
                    arr[y + 1, x] += error * 5 / 16
                    if x + 1 < w:
                        arr[y + 1, x + 1] += error * 1 / 16

        return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))

    if dither == DitherMethod.ORDERED:
        threshold_map = np.tile(_BAYER_8x8, ((h + 7) // 8, (w + 7) // 8))[:h, :w]
        dither_vals = (threshold_map.astype(np.float32) - 128) * (step / 256)
        quantized = np.round((arr + dither_vals) / step) * step
        quantized = np.clip(quantized, 0, 255).astype(np.uint8)
        return Image.fromarray(quantized)

    return image.point(lambda x: min((x // step) * step + step // 2, 255))


def gaussian_blur(image: Image.Image, radius: float = 2.0) -> Image.Image:
    """Apply Gaussian blur to an image.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image.
    radius : float
        Blur radius (sigma), must be >= 0.

    Returns
    -------
    PIL.Image.Image
        Blurred image.
    """
    if radius < 0:
        raise ValueError(f"Blur radius must be >= 0, got {radius}")

    if radius == 0:
        return image.copy()

    return image.filter(ImageFilter.GaussianBlur(radius=radius))


def box_blur(image: Image.Image, radius: int = 2) -> Image.Image:
    """Apply box blur to an image.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image.
    radius : int
        Blur radius in pixels, must be >= 0.

    Returns
    -------
    PIL.Image.Image
        Blurred image.
    """
    if radius < 0:
        raise ValueError(f"Blur radius must be >= 0, got {radius}")

    if radius == 0:
        return image.copy()

    return image.filter(ImageFilter.BoxBlur(radius=radius))


def contrast(image: Image.Image, factor: float = 1.0) -> Image.Image:
    """Adjust image contrast.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image.
    factor : float
        Contrast factor. 1.0 = no change, <1.0 = lower contrast, >1.0 = higher contrast.
        Must be >= 0.

    Returns
    -------
    PIL.Image.Image
        Contrast-adjusted image.
    """
    if factor < 0:
        raise ValueError(f"Contrast factor must be >= 0, got {factor}")

    if abs(factor - 1.0) < 1e-9:
        return image.copy()

    enhancer = ImageEnhance.Contrast(image)
    return enhancer.enhance(factor)


def brightness(image: Image.Image, factor: float = 1.0) -> Image.Image:
    """Adjust image brightness.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image.
    factor : float
        Brightness factor. 1.0 = no change, <1.0 = darker, >1.0 = brighter.
        Must be >= 0.

    Returns
    -------
    PIL.Image.Image
        Brightness-adjusted image.
    """
    if factor < 0:
        raise ValueError(f"Brightness factor must be >= 0, got {factor}")

    if abs(factor - 1.0) < 1e-9:
        return image.copy()

    enhancer = ImageEnhance.Brightness(image)
    return enhancer.enhance(factor)


def gamma(image: Image.Image, gamma: float = 1.0) -> Image.Image:
    """Apply gamma correction to an image.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image.
    gamma : float
        Gamma value. 1.0 = no change, <1.0 = brighter midtones, >1.0 = darker midtones.
        Must be > 0.

    Returns
    -------
    PIL.Image.Image
        Gamma-corrected image.
    """
    if gamma <= 0:
        raise ValueError(f"Gamma must be > 0, got {gamma}")

    if abs(gamma - 1.0) < 1e-9:
        return image.copy()

    table = [int((i / 255.0) ** gamma * 255) for i in range(256)]

    if image.mode == "L":
        return image.point(table)
    if image.mode in ("RGB", "RGBA"):
        return image.point(table * (3 if image.mode == "RGB" else 4))
    return image.convert("RGB").point(table * 3).convert(image.mode)


def _on_luminance(
    image: Image.Image, transform: Callable[[Image.Image], Image.Image]
) -> Image.Image:
    """Apply a greyscale ``transform`` to the image's luminance, keeping colour."""
    if image.mode == "L":
        return transform(image)
    if image.mode == "LA":
        lightness, la_alpha = image.split()
        return Image.merge("LA", (transform(lightness), la_alpha))
    rgba_alpha = image.getchannel("A") if image.mode == "RGBA" else None
    y, cb, cr = image.convert("RGB").convert("YCbCr").split()
    result = Image.merge("YCbCr", (transform(y), cb, cr)).convert("RGB")
    if rgba_alpha is not None:
        result.putalpha(rgba_alpha)
    return result


def equalize(image: Image.Image) -> Image.Image:
    """Global histogram equalisation of the luminance.

    Spreads the image's grey levels so every level is about equally used,
    which brings out mid-tone detail in flat or low-contrast photos. Colour
    images are equalised on their luminance (YCbCr), so hues do not shift.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in ``L``, ``LA``, ``RGB`` or ``RGBA`` mode.

    Returns
    -------
    PIL.Image.Image
        The equalised image, same mode.
    """
    from PIL import ImageOps

    return _on_luminance(image, ImageOps.equalize)


def clahe(image: Image.Image, clip_limit: float = 0.01, tiles: int = 8) -> Image.Image:
    """Local contrast equalisation (CLAHE) of the luminance.

    Contrast Limited Adaptive Histogram Equalization evens out contrast
    region by region, so detail in both shadows and highlights shows, while
    ``clip_limit`` stops it from amplifying noise in flat areas.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in ``L``, ``LA``, ``RGB`` or ``RGBA`` mode.
    clip_limit : float
        Contrast limit, 0 - 1 (default 0.01). Higher means stronger local
        contrast and more noise.
    tiles : int
        Number of regions across the longest side (2 - 64, default 8).

    Returns
    -------
    PIL.Image.Image
        The equalised image, same mode.

    Raises
    ------
    ValueError
        If ``clip_limit`` or ``tiles`` is out of range.
    """
    if not 0.0 < clip_limit <= 1.0:
        raise ValueError(f"clip_limit must be in (0, 1], got {clip_limit}")
    if not 2 <= int(tiles) <= 64:
        raise ValueError(f"tiles must be in 2 - 64, got {tiles}")
    from skimage.exposure import equalize_adapthist

    def transform(gray: Image.Image) -> Image.Image:
        values = np.asarray(gray, dtype=np.float64) / 255.0
        kernel = max(8, round(max(values.shape) / int(tiles)))
        out = equalize_adapthist(values, kernel_size=kernel, clip_limit=clip_limit)
        return Image.fromarray(np.clip(np.rint(np.asarray(out) * 255.0), 0, 255).astype(np.uint8))

    return _on_luminance(image, transform)


def bilateral(
    image: Image.Image, sigma_color: float = 0.08, sigma_space: float = 2.0
) -> Image.Image:
    """Edge-preserving smoothing of the luminance (bilateral filter).

    Averages each pixel with neighbours of similar grey only, so flat areas
    (skin, sky, water) lose their noise and texture while edges stay sharp.
    Hatching then draws calm tone in flat areas instead of scattered marks.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in ``L``, ``LA``, ``RGB`` or ``RGBA`` mode.
    sigma_color : float
        Grey difference (0 - 1 of the full range) still averaged together,
        in (0, 1] (default 0.08). Larger values smooth across weaker edges.
    sigma_space : float
        Neighbourhood size in working-image pixels, in (0, 20] (default 2.0).

    Returns
    -------
    PIL.Image.Image
        The smoothed image, same mode.

    Raises
    ------
    ValueError
        If a parameter is out of range.
    """
    if not 0.0 < sigma_color <= 1.0:
        raise ValueError(f"sigma_color must be in (0, 1], got {sigma_color}")
    if not 0.0 < sigma_space <= 20.0:
        raise ValueError(f"sigma_space must be in (0, 20], got {sigma_space}")
    from skimage.restoration import denoise_bilateral

    def transform(gray: Image.Image) -> Image.Image:
        values = np.asarray(gray, dtype=np.float64) / 255.0
        out = denoise_bilateral(values, sigma_color=sigma_color, sigma_spatial=sigma_space)
        return Image.fromarray(np.clip(np.rint(np.asarray(out) * 255.0), 0, 255).astype(np.uint8))

    return _on_luminance(image, transform)


def tone_range(image: Image.Image, white_cut: float = 0.0, black_lift: float = 0.0) -> Image.Image:
    """Keep highlights as paper and lift the deepest shadows.

    Works on darkness ``d = 1 - L/255``: darkness below ``white_cut`` becomes
    paper, and the rest is stretched linearly so black ends at
    ``1 - black_lift``. Keeping a little paper in the shadows stops dense
    hatching from merging into a flat black patch that hides edges, and
    cutting near-whites leaves glare and lit surfaces open.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in ``L``, ``LA``, ``RGB`` or ``RGBA`` mode.
    white_cut : float
        Darkness (0 - 0.5) at or below which the result is paper (default 0).
    black_lift : float
        How much lighter black becomes, 0 - 0.5 (default 0).

    Returns
    -------
    PIL.Image.Image
        The remapped image, same mode.

    Raises
    ------
    ValueError
        If a parameter is out of range.
    """
    if not 0.0 <= white_cut <= 0.5:
        raise ValueError(f"white_cut must be in [0, 0.5], got {white_cut}")
    if not 0.0 <= black_lift <= 0.5:
        raise ValueError(f"black_lift must be in [0, 0.5], got {black_lift}")

    def transform(gray: Image.Image) -> Image.Image:
        darkness = 1.0 - np.asarray(gray, dtype=np.float64) / 255.0
        stretched = np.clip((darkness - white_cut) / (1.0 - white_cut), 0.0, 1.0)
        mapped = stretched * (1.0 - black_lift)
        return Image.fromarray(np.clip(np.rint((1.0 - mapped) * 255.0), 0, 255).astype(np.uint8))

    return _on_luminance(image, transform)


def indication(
    image: Image.Image, strength: float = 0.7, reach: float = 25.0, light: float = 0.5
) -> Image.Image:
    """Fade light tones away from edges, as pen-and-ink illustrators do.

    "Indication" (Winkenbach and Salesin): an illustrator hatches near
    contours, shadows and focal edges, and lets strokes fade out across lit
    surfaces, so empty paper reads as light. Darkness ``d`` below ``light``
    is reduced the farther the pixel is from an edge (Canny on the
    luminance): ``d * (1 - strength * far * lightness)``, where ``far`` grows
    from 0 at an edge to 1 at ``reach`` pixels and ``lightness`` is 1 for
    white and 0 at ``light``. Dark tones are never touched.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in ``L``, ``LA``, ``RGB`` or ``RGBA`` mode.
    strength : float
        How much light tones fade far from edges, 0 - 1 (default 0.7).
    reach : float
        Distance in working-image pixels over which the fade builds up,
        in (0, 500] (default 25).
    light : float
        Darkness (0 - 1) below which tones may fade (default 0.5).

    Returns
    -------
    PIL.Image.Image
        The faded image, same mode.

    Raises
    ------
    ValueError
        If a parameter is out of range.
    """
    if not 0.0 <= strength <= 1.0:
        raise ValueError(f"strength must be in [0, 1], got {strength}")
    if not 0.0 < reach <= 500.0:
        raise ValueError(f"reach must be in (0, 500], got {reach}")
    if not 0.0 < light <= 1.0:
        raise ValueError(f"light must be in (0, 1], got {light}")
    from scipy import ndimage  # type: ignore[import-untyped]
    from skimage.feature import canny

    def transform(gray: Image.Image) -> Image.Image:
        values = np.asarray(gray, dtype=np.float64) / 255.0
        edges = canny(values, sigma=2.0)  # type: ignore[no-untyped-call]
        if edges.any():
            distance = ndimage.distance_transform_edt(~edges)
        else:
            distance = np.full(values.shape, reach)
        far = np.clip(np.asarray(distance, dtype=np.float64) / reach, 0.0, 1.0)
        darkness = 1.0 - values
        lightness = np.clip((light - darkness) / light, 0.0, 1.0)
        faded = darkness * (1.0 - strength * far * lightness)
        return Image.fromarray(np.clip(np.rint((1.0 - faded) * 255.0), 0, 255).astype(np.uint8))

    return _on_luminance(image, transform)


def depth_fade(
    image: Image.Image, depth: str = "", strength: float = 0.6, softness: float = 0.03
) -> Image.Image:
    """Lighten what is far, so the near subject stands out (needs a depth map).

    The depth map (``depth``: a greyscale image of the same photo, near =
    white, see :mod:`penpath.core.image.depth`) is split into near subject and
    far background (:func:`~penpath.core.image.depth.subject_mask`), and the
    background's darkness is multiplied by ``1 - strength``. Near dark
    objects keep all their tone; a busy background stops competing with the
    subject and costs less ink. Works with every PFM, since it only changes
    the image they get.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in ``L``, ``LA``, ``RGB`` or ``RGBA`` mode.
    depth : str
        Path of the depth map. Required.
    strength : float
        How much the background lightens, 0 - 1 (default 0.6; 1 = paper).
    softness : float
        Width of the near/far transition in depth units (0 - 1 of the map's
        range), in (0, 0.5] (default 0.03).

    Returns
    -------
    PIL.Image.Image
        The faded image, same mode.

    Raises
    ------
    ValueError
        If ``depth`` is missing or a parameter is out of range.
    penpath.core.image.depth.DepthMapError
        If the depth map cannot be read or does not match the image's shape.
    """
    if not depth:
        raise ValueError("depth_fade needs a depth map: depth_fade:depth=PATH")
    if not 0.0 <= strength <= 1.0:
        raise ValueError(f"strength must be in [0, 1], got {strength}")
    if not 0.0 < softness <= 0.5:
        raise ValueError(f"softness must be in (0, 0.5], got {softness}")
    from penpath.core.image.depth import load_depth, subject_mask

    near = subject_mask(load_depth(depth, image.size), softness)
    keep = 1.0 - strength * (1.0 - near)

    def transform(gray: Image.Image) -> Image.Image:
        darkness = 1.0 - np.asarray(gray, dtype=np.float64) / 255.0
        faded = darkness * keep
        return Image.fromarray(np.clip(np.rint((1.0 - faded) * 255.0), 0, 255).astype(np.uint8))

    return _on_luminance(image, transform)


def shade_relief(
    depth: NDArray[np.float64],
    *,
    azimuth: float = 315.0,
    elevation: float = 45.0,
    height: float = 0.4,
    smooth: float = 1.5,
) -> NDArray[np.float64]:
    """Shading of the depth surface lit by a distant light, relative to a flat surface.

    The depth map is treated as a surface whose nearest point stands
    ``height`` times the image's long side above its farthest, lit by a
    distant light (Lambert). The result is how much darker each pixel is than
    a flat surface facing the viewer: 0 on flat parts, up to 1 where the
    surface turns fully away from the light, and negative (down to -1) where
    it turns towards the light. So flat parts add no tone at all, whatever
    the light.

    Parameters
    ----------
    depth : numpy.ndarray
        Depth in ``[0, 1]``, near = 1.
    azimuth : float
        Direction the light comes from, compass degrees on the page
        (0 = top, 90 = right, 315 = top left).
    elevation : float
        Light height above the page in degrees, (0, 90).
    height : float
        Relief of the surface as a share of the image's long side, > 0.
    smooth : float
        Gaussian sigma of the depth before shading, in pixels, >= 0.

    Returns
    -------
    numpy.ndarray
        Signed shading, same shape, in ``[-1, 1]``.
    """
    from scipy import ndimage

    surface = ndimage.gaussian_filter(depth, smooth) if smooth > 0.0 else depth
    surface = surface * height * max(depth.shape)
    slope_y, slope_x = np.gradient(surface)
    # Image rows grow downwards, so "up the page" is -y.
    turn, lift = math.radians(azimuth), math.radians(elevation)
    light_x = math.sin(turn) * math.cos(lift)
    light_y = -math.cos(turn) * math.cos(lift)
    # Normal of z = f(x, y) is (-f_x, -f_y, 1), normalised.
    lit = (-slope_x * light_x - slope_y * light_y + math.sin(lift)) / np.sqrt(
        slope_x**2 + slope_y**2 + 1.0
    )
    flat = math.sin(lift)
    shading = (flat - np.clip(lit, 0.0, 1.0)) / flat
    return np.asarray(np.clip(shading, -1.0, 1.0), dtype=np.float64)


_SHADE_THIN = 1.0 / 150.0
"""Near structures narrower than this share of the long side (whiskers, twigs) are not shaded."""

_SHADE_EDGE = 0.025
"""Share of the long side inside the outline over which the shading fades in."""


def _shade_field(
    depth: NDArray[np.float64], form: float, background: bool
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Depth surface to shade and the weight of its shading, for :func:`shade`.

    Thin near structures are opened away (they would shade as black spikes);
    the slope over more than ``form`` of the long side is taken out (inside
    the subject only, unless ``background``), and without ``background`` the
    weight fades in from the outline so the depth step there leaves no rim.
    """
    from scipy import ndimage

    from penpath.core.image.depth import subject_mask

    long_side = max(depth.shape)
    thin = max(3, round(long_side * _SHADE_THIN))
    field = np.asarray(ndimage.grey_opening(depth, size=(thin, thin)), dtype=np.float64)
    if background:
        inside = np.ones(field.shape, dtype=bool)
        weight = np.ones(field.shape)
    else:
        soft = subject_mask(field)
        inside = soft > 0.5
        ramp = ndimage.distance_transform_edt(inside) / (_SHADE_EDGE * long_side)
        weight = soft * np.clip(ramp, 0.0, 1.0)
    if form > 0.0:
        sigma = form * long_side
        count = ndimage.gaussian_filter(inside.astype(np.float64), sigma)
        total = ndimage.gaussian_filter(np.where(inside, field, 0.0), sigma)
        field = np.where(inside, field - total / np.maximum(count, 1e-6), 0.0)
    return field, np.asarray(weight, dtype=np.float64)


def shade(
    image: Image.Image,
    depth: str = "",
    strength: float = 1.0,
    azimuth: float = 315.0,
    elevation: float = 45.0,
    height: float = 0.4,
    smooth: float = 1.5,
    form: float = 0.15,
    background: bool = False,
) -> Image.Image:
    """Shade the subject by its 3D form, lit from one side (needs a depth map).

    The depth map (near = white) is lit like a plaster cast by a distant
    light (:func:`shade_relief`) and the shading is added to the photo's
    darkness: the side of each form turned away from the light gets darker
    (denser lines), the side turned towards it lighter, and flat parts keep
    the photo's tone. So every PFM draws the form as well as the tones, even
    in a flatly lit photo. The far background is left alone unless
    ``background`` is on.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in ``L``, ``LA``, ``RGB`` or ``RGBA`` mode.
    depth : str
        Path of the depth map. Required; ``penpath convert`` also takes
        ``auto``.
    strength : float
        How much shading is added, 0 - 2 (default 1; 0 = no change).
    azimuth : float
        Direction the light comes from in compass degrees on the page,
        0 - 360 (default 315 = top left; 0 = top, 90 = right).
    elevation : float
        Light height above the page in degrees, in [5, 85] (default 45).
        Lower light gives stronger shading.
    height : float
        Relief of the depth surface as a share of the image's long side, in
        (0, 5] (default 0.4). Higher exaggerates the forms.
    smooth : float
        Blur of the depth before shading in pixels, 0 - 20 (default 1.5),
        against stair steps from the depth map's coarse values.
    form : float
        Size of the largest forms shaded, as a share of the image's long
        side, 0 - 1 (default 0.15). The depth's slope over larger distances
        (a face turned away, a body leaning back) is taken out first, so it
        does not shade a whole side of the subject; 0 keeps it.
    background : bool
        Shade the far background too (default False: only the near subject,
        found as in :func:`depth_fade`).

    Returns
    -------
    PIL.Image.Image
        The shaded image, same mode; colour images keep their colours.

    Raises
    ------
    ValueError
        If ``depth`` is missing or a parameter is out of range.
    penpath.core.image.depth.DepthMapError
        If the depth map cannot be read or does not match the image's shape.
    """
    if not depth:
        raise ValueError("shade needs a depth map: shade:depth=PATH (or auto)")
    if not 0.0 <= strength <= 2.0:
        raise ValueError(f"strength must be in [0, 2], got {strength}")
    if not 0.0 <= azimuth <= 360.0:
        raise ValueError(f"azimuth must be in [0, 360], got {azimuth}")
    if not 5.0 <= elevation <= 85.0:
        raise ValueError(f"elevation must be in [5, 85], got {elevation}")
    if not 0.0 < height <= 5.0:
        raise ValueError(f"height must be in (0, 5], got {height}")
    if not 0.0 <= smooth <= 20.0:
        raise ValueError(f"smooth must be in [0, 20], got {smooth}")
    if not 0.0 <= form <= 1.0:
        raise ValueError(f"form must be in [0, 1], got {form}")
    from penpath.core.image.depth import load_depth

    field, weight = _shade_field(load_depth(depth, image.size), form, background)
    shading = (
        strength
        * weight
        * shade_relief(field, azimuth=azimuth, elevation=elevation, height=height, smooth=smooth)
    )

    def transform(gray: Image.Image) -> Image.Image:
        darkness = 1.0 - np.asarray(gray, dtype=np.float64) / 255.0
        mixed = darkness + shading
        return Image.fromarray(np.clip(np.rint((1.0 - mixed) * 255.0), 0, 255).astype(np.uint8))

    return _on_luminance(image, transform)


class VignetteMode(StrEnum):
    """Where the vignette fade builds up."""

    EDGES = "edges"
    BOTTOM = "bottom"
    SUBJECT = "subject"


def _vignette_falloff(
    shape: tuple[int, int],
    mode: VignetteMode,
    inner: float,
    outer: float,
    power: float,
    subject: NDArray[np.float64] | None,
) -> NDArray[np.float64]:
    """Fade amount 0 (kept) to 1 (fully faded) per pixel, inside ``[inner, outer]``."""
    height, width = shape
    if mode is VignetteMode.BOTTOM:
        distance = np.linspace(0.0, 1.0, height)[:, None] * np.ones((1, width))
    elif mode is VignetteMode.EDGES:
        rows, cols = np.mgrid[0:height, 0:width]
        distance = np.maximum(
            np.abs(cols / max(width - 1, 1) - 0.5) * 2.0,
            np.abs(rows / max(height - 1, 1) - 0.5) * 2.0,
        )
    else:
        if subject is None:
            raise ValueError("vignette mode=subject needs a mask or a depth map")
        # Distance from the subject, normalised by the image diagonal so that
        # inner/outer mean the same thing on every picture size. Inside the
        # subject the distance is 0; just outside it grows from 0, so the ramp
        # (not a hard mask cut) decides where the fade starts. A soft mask
        # edge is kept soft by blending in (1 - subject) over a short reach.
        from scipy import ndimage

        inside = subject >= 0.5
        if inside.all():
            distance = np.zeros(shape)
        elif not inside.any():
            distance = np.ones(shape)
        else:
            away = ndimage.distance_transform_edt(~inside) / max(
                float(np.hypot(height, width)), 1.0
            )
            distance = np.maximum(away, (1.0 - subject) * 0.05)
            distance = np.where(inside, 0.0, distance)
    ramp = np.clip((distance - inner) / (outer - inner), 0.0, 1.0)
    return ramp**power


def vignette(
    image: Image.Image,
    mode: VignetteMode | str = VignetteMode.EDGES,
    strength: float = 0.8,
    inner: float = 0.35,
    outer: float = 0.85,
    power: float = 1.0,
    mask: str = "",
    depth: str = "",
    floor: float = 0.0,
) -> Image.Image:
    """Leave detail out on purpose: fade tone to the edges, bottom, or away from the subject.

    Hand drawings leave things out: a reference facade may leave its lower floor
    as a few lines while the upper floor is fully hatched. This filter lightens
    darkness gradually so the drawing style draws fewer, sparser marks there
    (with an absolute-tone style such as ``hatch`` the marks also get shorter),
    while the kept area is untouched. Unlike :func:`soft_background` (a mask
    split, abrupt at the subject edge unless blurred) and :func:`depth_fade`
    (far vs near by depth), the fade is a *distance* ramp: ``inner`` is where it
    starts, ``outer`` where it reaches full ``strength``.

    Darkness ``d`` is blended by ``falloff`` (0 inside ``inner``, 1 beyond
    ``outer``) towards ``floor + (1 - floor) * (1 - strength) * d``, so the kept
    zone is untouched, the fully faded zone at ``strength=1, floor=0`` is blank
    paper, and a small ``floor`` (about 0.1 - 0.2) instead keeps a light sparse
    texture there.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in ``L``, ``LA``, ``RGB`` or ``RGBA`` mode.
    mode : VignetteMode | str
        ``edges`` (default): distance from the centre, 0 at the centre and 1 at
        the nearest edge, so the fade forms a rectangular vignette.
        ``bottom``: ``0`` at the top to ``1`` at the bottom (unfinished lower
        floor). ``subject``: distance from the subject, from ``mask`` or
        ``depth`` (exactly one, like :func:`soft_background`); the distance is
        normalised by the image diagonal, so ``inner``/``outer`` are fractions
        of the diagonal here, not of the picture width/height.
    strength : float
        How much the fully faded zone lightens, 0 - 1 (default 0.8; 1 with
        ``floor=0`` is blank paper).
    inner : float
        Distance where the fade starts, in [0, 1) (default 0.35). For
        ``edges``/``bottom`` it is a fraction of the picture; for ``subject``
        a fraction of the diagonal.
    outer : float
        Distance where the fade reaches ``strength``, in (0, 1] and greater
        than ``inner`` (default 0.85).
    power : float
        Ramp shape, in (0, 5] (default 1 = linear; below 1 fades faster at
        first, above 1 stays fuller longer then drops).
    mask : str
        Subject mask file for ``mode=subject`` (white = subject), or ``people``
        / ``any`` in ``penpath convert``. Ignored for other modes.
    depth : str
        Depth map file for ``mode=subject`` (near = white, split like
        :func:`depth_fade`), or ``auto`` in ``penpath convert``. Ignored for
        other modes.
    floor : float
        Lowest darkness kept in the faded zone, 0 - 0.5 (default 0).

    Returns
    -------
    PIL.Image.Image
        The faded image, same mode.

    Raises
    ------
    ValueError
        If a parameter is out of range, the mode is unknown, or
        ``mode=subject`` has neither or both of ``mask`` and ``depth``.
    """
    if isinstance(mode, str):
        try:
            mode = VignetteMode(mode)
        except ValueError as error:
            raise ValueError(
                f"vignette mode must be one of {[m.value for m in VignetteMode]}, got {mode!r}"
            ) from error
    if not 0.0 <= strength <= 1.0:
        raise ValueError(f"strength must be in [0, 1], got {strength}")
    if not 0.0 <= inner < 1.0:
        raise ValueError(f"inner must be in [0, 1), got {inner}")
    if not 0.0 < outer <= 1.0 or outer <= inner:
        raise ValueError(f"outer must be in (inner, 1], got {outer} with inner {inner}")
    if not 0.0 < power <= 5.0:
        raise ValueError(f"power must be in (0, 5], got {power}")
    if not 0.0 <= floor <= 0.5:
        raise ValueError(f"floor must be in [0, 0.5], got {floor}")
    subject: NDArray[np.float64] | None = None
    if mode is VignetteMode.SUBJECT:
        if bool(mask) == bool(depth):
            raise ValueError(
                "vignette mode=subject needs exactly one subject source: "
                "vignette:mode=subject,mask=PATH (or people/any) or "
                "vignette:mode=subject,depth=PATH (or auto)"
            )
        if mask:
            from penpath.core.image.cutout import load_mask

            subject = load_mask(mask, image.size)
        else:
            from penpath.core.image.depth import load_depth, subject_mask

            subject = subject_mask(load_depth(depth, image.size))
    falloff = _vignette_falloff((image.height, image.width), mode, inner, outer, power, subject)

    def transform(gray: Image.Image) -> Image.Image:
        darkness = 1.0 - np.asarray(gray, dtype=np.float64) / 255.0
        # Blend by the falloff itself (not a hard switch), so the floor lift
        # grows in gradually and the kept zone stays exactly untouched.
        fully_faded = floor + (1.0 - floor) * (1.0 - strength) * darkness
        faded = (1.0 - falloff) * darkness + falloff * fully_faded
        return Image.fromarray(np.clip(np.rint((1.0 - faded) * 255.0), 0, 255).astype(np.uint8))

    return _on_luminance(image, transform)


def _soft_background_lab(
    image: Image.Image,
    subject: NDArray[np.float64],
    background: NDArray[np.float64],
    strength: float,
    blur: float,
    contrast: float,
    floor: float,
) -> Image.Image:
    """Palette-safe soft background: blur/flatten/lighten in Lab, keeping hue."""
    from scipy import ndimage
    from skimage import color as skcolour

    rgba_alpha = image.getchannel("A") if image.mode == "RGBA" else None
    rgb = np.asarray(image.convert("RGB"), dtype=np.float64) / 255.0
    lab = skcolour.rgb2lab(rgb)
    lightness = np.asarray(lab[..., 0], dtype=np.float64)
    if blur > 0.0:
        weight = ndimage.gaussian_filter(background, blur)
        spread = ndimage.gaussian_filter(lightness * background, blur)
        lightness = np.where(weight > 1e-3, spread / np.maximum(weight, 1e-3), lightness)
    if contrast < 1.0:
        total = float(background.sum())
        mean = float((lightness * background).sum()) / total if total > 0.0 else 0.0
        lightness = mean + contrast * (lightness - mean)
    # Keep local hue: blur a/b less and do not flatten their contrast toward
    # the background mean (that turned green foliage into grey/brown). A small
    # chroma boost compensates the perceived desaturation when lightening.
    chroma_blur = 0.5 * blur
    chroma_weight = (
        ndimage.gaussian_filter(background, chroma_blur) if chroma_blur > 0.0 else background
    )
    a_channel = np.asarray(lab[..., 1], dtype=np.float64)
    b_channel = np.asarray(lab[..., 2], dtype=np.float64)
    if chroma_blur > 0.0:
        a_channel = np.where(
            chroma_weight > 1e-3,
            ndimage.gaussian_filter(a_channel * background, chroma_blur)
            / np.maximum(chroma_weight, 1e-3),
            a_channel,
        )
        b_channel = np.where(
            chroma_weight > 1e-3,
            ndimage.gaussian_filter(b_channel * background, chroma_blur)
            / np.maximum(chroma_weight, 1e-3),
            b_channel,
        )
    a_channel *= 1.2
    b_channel *= 1.2
    darkness = 1.0 - lightness / 100.0
    faded = floor + (1.0 - floor) * (1.0 - strength) * darkness
    faded_lightness = 100.0 * (1.0 - faded)
    bg_lab = np.stack([faded_lightness, a_channel, b_channel], axis=-1)
    out_lab = lab * subject[..., None] + bg_lab * background[..., None]
    out_rgb = skcolour.lab2rgb(out_lab)
    result = Image.fromarray(np.clip(np.rint(out_rgb * 255.0), 0, 255).astype(np.uint8))
    if rgba_alpha is not None:
        result.putalpha(rgba_alpha)
    return result


def soft_background(
    image: Image.Image,
    mask: str = "",
    depth: str = "",
    strength: float = 0.5,
    blur: float = 3.0,
    contrast: float = 1.0,
    floor: float = 0.0,
    palette_mode: bool = False,
) -> Image.Image:
    """Blur, flatten and lighten the background, keeping the subject sharp (shallow depth of field).

    A middle way between keeping the whole scene and removing the background
    (``--remove-background``): the scene stays, but with less detail (so
    fewer short marks) and lighter tones (so it recedes and costs less ink).
    The subject comes from a cut-out mask (``mask``) or from a depth map
    (``depth``, split like :func:`depth_fade`); give exactly one.

    The background is blurred with a Gaussian that only averages background
    pixels (normalised by the blurred mask), so the subject's dark edges do
    not bleed into it as a halo; then its tones are pulled towards their
    average (``contrast``), its darkness is multiplied by ``1 - strength``
    and lifted into ``[floor, 1]``. The mask's own soft edge blends the two.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in ``L``, ``LA``, ``RGB`` or ``RGBA`` mode.
    mask : str
        Subject mask file: a cut-out with transparency (opaque = subject) or a
        greyscale image (white = subject), see
        :func:`penpath.core.image.cutout.load_mask`. ``penpath convert`` also
        takes ``people`` or ``any``: it makes the mask with the cut-out model
        (``penpath[ml]``) and caches it.
    depth : str
        Depth map file (near = white), instead of ``mask``; ``penpath convert``
        also takes ``auto``.
    strength : float
        How much the background lightens, 0 - 1 (default 0.5; 1 = paper).
    blur : float
        Gaussian sigma of the background blur in working-image pixels, in
        [0, 50] (default 3; 0 = no blur).
    contrast : float
        Background contrast kept, 0 - 1 (default 1 = unchanged; 0 = one flat
        tone, the background's average). Lower values give an even
        background with no dark or blank patches.
    floor : float
        Lowest background darkness, 0 - 0.5 (default 0). Above 0 the
        background never fades to blank paper, however high ``strength``
        is: its darkness becomes ``floor + (1 - floor) * d``. A value just
        above the drawing style's blank cut-off (about 0.1 - 0.2) keeps a
        light, sparse texture everywhere behind the subject.
    palette_mode : bool
        Lighten and blur in CIE Lab, keeping the hue (a, b) of the background
        so a coloured background does not drift to a muddy pen when separated
        across a palette. Default False keeps the normal luminance path.

    Returns
    -------
    PIL.Image.Image
        The softened image, same mode.

    Raises
    ------
    ValueError
        If neither or both of ``mask`` and ``depth`` are given, a parameter is
        out of range, or the mask cannot be read.
    penpath.core.image.depth.DepthMapError
        If the depth map cannot be read or does not match the image's shape.
    """
    if bool(mask) == bool(depth):
        raise ValueError(
            "soft_background needs exactly one subject source: "
            "soft_background:mask=PATH (or people/any) or soft_background:depth=PATH (or auto)"
        )
    if not 0.0 <= strength <= 1.0:
        raise ValueError(f"strength must be in [0, 1], got {strength}")
    if not 0.0 <= blur <= 50.0:
        raise ValueError(f"blur must be in [0, 50], got {blur}")
    if not 0.0 <= contrast <= 1.0:
        raise ValueError(f"contrast must be in [0, 1], got {contrast}")
    if not 0.0 <= floor <= 0.5:
        raise ValueError(f"floor must be in [0, 0.5], got {floor}")
    if mask:
        from penpath.core.image.cutout import load_mask

        subject = load_mask(mask, image.size)
    else:
        from penpath.core.image.depth import load_depth, subject_mask

        subject = subject_mask(load_depth(depth, image.size))
    background = 1.0 - subject

    if palette_mode:
        return _soft_background_lab(image, subject, background, strength, blur, contrast, floor)

    def transform(gray: Image.Image) -> Image.Image:
        darkness = 1.0 - np.asarray(gray, dtype=np.float64) / 255.0
        if blur > 0.0:
            from scipy import ndimage

            weight = ndimage.gaussian_filter(background, blur)
            spread = ndimage.gaussian_filter(darkness * background, blur)
            blurred = np.where(weight > 1e-3, spread / np.maximum(weight, 1e-3), darkness)
        else:
            blurred = darkness
        if contrast < 1.0:
            total = float(background.sum())
            mean = float((blurred * background).sum()) / total if total > 0.0 else 0.0
            blurred = mean + contrast * (blurred - mean)
        faded = floor + (1.0 - floor) * (1.0 - strength) * blurred
        softened = subject * darkness + background * faded
        return Image.fromarray(np.clip(np.rint((1.0 - softened) * 255.0), 0, 255).astype(np.uint8))

    return _on_luminance(image, transform)


_KUWAHARA_SECTORS = 8
# Smooth sector weight cos^8(d/2) around each sector's centre angle, written as
# a cosine series so the kernel loop accumulates 9 angular moments instead of
# 8 sectors (about 2x faster); the 8 sector weights sum to a constant.
_KUWAHARA_HARMONICS = (0.2734375, 0.4375, 0.21875, 0.0625, 0.0078125)


def kuwahara(image: Image.Image, radius: float = 4.0, sharpness: float = 8.0) -> Image.Image:
    """Anisotropic Kuwahara filter: smooths flat areas, keeps edges and their direction.

    After Kyprianidis, Kang and Doellner (2009). The local structure tensor
    gives each pixel an orientation and how strongly it is oriented; the
    filter window becomes an ellipse stretched along the edge (up to twice
    ``radius`` long, half as wide) and is split into 8 overlapping sectors.
    Each sector's mean is weighted by how uniform the sector is, so a pixel
    takes the value of the side of an edge it belongs to: noise and texture
    in skin, sky or water flatten into calm tone while boundaries stay sharp
    and directional strokes (hair, grain) stay directional. Compared with
    ``bilateral`` it removes more texture and gives a painterly, flat look.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in ``L``, ``LA``, ``RGB`` or ``RGBA`` mode.
    radius : float
        Window radius in working-image pixels, in [1, 12] (default 4). Time
        grows with its square: about 2 - 6 s per working image at 4.
    sharpness : float
        How strongly uniform sectors win, in [1, 20] (default 8); higher keeps
        edges crisper, lower blends more.

    Returns
    -------
    PIL.Image.Image
        The filtered image, same mode.

    Raises
    ------
    ValueError
        If a parameter is out of range.
    """
    if not 1.0 <= radius <= 12.0:
        raise ValueError(f"radius must be in [1, 12], got {radius}")
    if not 1.0 <= sharpness <= 20.0:
        raise ValueError(f"sharpness must be in [1, 20], got {sharpness}")

    def transform(gray: Image.Image) -> Image.Image:
        values = np.asarray(gray, dtype=np.float32) / 255.0
        result = _anisotropic_kuwahara(values, radius, sharpness)
        return Image.fromarray(np.clip(np.rint(result * 255.0), 0, 255).astype(np.uint8))

    return _on_luminance(image, transform)


def _anisotropic_kuwahara(
    values: NDArray[np.float32], radius: float, sharpness: float
) -> NDArray[np.float32]:
    """Filter a 0-1 greyscale array (see :func:`kuwahara`)."""
    import math

    from penpath.core.drawing.flow_field import structure_tensor

    height, width = values.shape
    jxx, jyy, jxy = structure_tensor(values.astype(np.float64), 2.0)
    trace = jxx + jyy
    spread = np.sqrt((jxx - jyy) ** 2 + 4.0 * jxy * jxy)
    anisotropy = np.where(trace > 1e-12, spread / np.maximum(trace, 1e-12), 0.0)
    gradient_angle = 0.5 * np.arctan2(2.0 * jxy, jxx - jyy)
    cos_a = np.cos(gradient_angle).astype(np.float32)
    sin_a = np.sin(gradient_angle).astype(np.float32)
    # Ellipse semi-axes: across the edge r / (1 + A), along it r * (1 + A).
    inv_across = ((1.0 + anisotropy) / radius).astype(np.float32)
    inv_along = (1.0 / (radius * (1.0 + anisotropy))).astype(np.float32)
    reach = math.ceil(2.0 * radius)
    padded = np.pad(values, reach, mode="reflect")
    # moments[f, j]: f = weight, weight * I, weight * I^2; j = 1, cos t, sin t,
    # cos 2t, sin 2t, ..., sin 4t of the offset's angle t in the ellipse frame.
    moments = np.zeros((3, 9, height, width), dtype=np.float32)
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            if dx * dx + dy * dy > reach * reach:
                continue
            across = (cos_a * dx + sin_a * dy) * inv_across
            along = (cos_a * dy - sin_a * dx) * inv_along
            rho2 = across * across + along * along
            weight = np.where(rho2 <= 1.0, np.exp(-2.0 * rho2), 0.0).astype(np.float32)
            if not weight.any():
                continue
            pixel = padded[reach + dy : reach + dy + height, reach + dx : reach + dx + width]
            weighted = (weight, weight * pixel, weight * pixel * pixel)
            if dx == 0 and dy == 0:
                for index, term in enumerate(weighted):
                    moments[index, 0] += term
                continue
            inverse = 1.0 / np.sqrt(np.maximum(rho2, 1e-12))
            c1, s1 = across * inverse, along * inverse
            c2, s2 = c1 * c1 - s1 * s1, 2.0 * c1 * s1
            c3, s3 = c2 * c1 - s2 * s1, s2 * c1 + c2 * s1
            c4, s4 = c2 * c2 - s2 * s2, 2.0 * c2 * s2
            harmonics = (c1, s1, c2, s2, c3, s3, c4, s4)
            for index, term in enumerate(weighted):
                moments[index, 0] += term
                for order, harmonic in enumerate(harmonics, start=1):
                    moments[index, order] += term * harmonic
    numerator = np.zeros((height, width), dtype=np.float32)
    denominator = np.zeros((height, width), dtype=np.float32)
    for sector in range(_KUWAHARA_SECTORS):
        centre = 2.0 * math.pi * sector / _KUWAHARA_SECTORS
        coefficients = [_KUWAHARA_HARMONICS[0]]
        for order in range(1, 5):
            coefficients += [
                _KUWAHARA_HARMONICS[order] * math.cos(order * centre),
                _KUWAHARA_HARMONICS[order] * math.sin(order * centre),
            ]
        total, first, second = (
            sum(coefficient * moments[index, j] for j, coefficient in enumerate(coefficients))
            for index in range(3)
        )
        total = np.maximum(total, 1e-12)
        mean = first / total
        deviation = np.sqrt(np.maximum(second / total - mean * mean, 0.0))
        uniform = 1.0 / (1.0 + (255.0 * deviation) ** sharpness)
        numerator += uniform * mean
        denominator += uniform
    return np.asarray(numerator / np.maximum(denominator, 1e-30), dtype=np.float32)


def invert(image: Image.Image) -> Image.Image:
    """Invert an image (negative).

    Parameters
    ----------
    image : PIL.Image.Image
        Input image.

    Returns
    -------
    PIL.Image.Image
        Inverted image.
    """
    if image.mode == "RGBA":
        r, g, b, a = image.split()
        r = ImageOps.invert(r)
        g = ImageOps.invert(g)
        b = ImageOps.invert(b)
        return Image.merge("RGBA", (r, g, b, a))
    if image.mode == "LA":
        lightness, a = image.split()
        lightness = ImageOps.invert(lightness)
        return Image.merge("LA", (lightness, a))
    if image.mode == "RGB" or image.mode == "L":
        return ImageOps.invert(image)
    rgb = image.convert("RGB")
    inverted = ImageOps.invert(rgb)
    return inverted.convert(image.mode)
