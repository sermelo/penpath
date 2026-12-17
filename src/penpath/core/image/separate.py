"""Split a colour image into one greyscale image per palette pen.

Call this on the loaded colour image, before the filter pipeline: the caller
splits first and filters second. Applying the default ``grayscale`` filter
before the split destroys the colour information needed to choose a pen.

Two methods (``separate_palette(..., method=...)``):

``mix`` (default since 0.3.0, #231): every colour is made by mixing inks, like
printing. For each colour the best combination of at most two colour pens plus
the neutral (black) pens is found: coverages from non-negative least squares on
per-channel absorbance (``1 - sRGB``, a pen's hatch covers that share of the
paper), and the combination whose predicted mix is perceptually closest wins
(CIE Lab distance with hue weighted :data:`HUE_WEIGHT` times, plus a small ink
cost so equal fits use less ink, black costing more than colour). Each pen's
image is then that pen's coverage as darkness, so pens overlap and blend
optically instead of splitting the picture into flat areas. Colours are
quantised to :data:`MIX_LEVELS` steps per channel and solved once each.

``nearest`` (the 0.2 behaviour): each pixel goes to the pen whose colour is
nearest in CIE Lab space, with one change: a chromatic pixel is matched by
circular hue angle first, using chroma and lightness only as tie-breakers, so a
muted green field picks a green pen instead of collapsing to a pale blue or a
neutral grey. Near-neutral pixels keep the plain Lab assignment, so paper, pale
greys and dark neutral pencil strokes behave exactly as before. Neutral pens
are not candidates for chromatic pixels, so black cannot steal a saturated
colour just because its chroma is zero. A pen's image is full size, white
everywhere except that pen's pixels, which keep their luminance, so the drawing
algorithm sees the same geometry as before. A pen's assignment must form a
connected region of at least eight pixels; smaller specks are left white so a
pen does not chase single pixels a stroke cannot follow. Every pixel reaches
the only pen when the palette has one entry.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageColor
from scipy.optimize import nnls  # type: ignore[import-untyped]
from skimage.color import rgb2lab
from skimage.measure import label

from penpath.core.image.filters import grayscale
from penpath.core.models import Pen

_MIN_REGION_PIXELS = 8
_NEUTRAL_CHROMA = 8.0
_HUE_WEIGHT = 1.0
_CHROMA_WEIGHT = 0.15
_LIGHTNESS_WEIGHT = 0.02

SplitMethod = Literal["mix", "nearest"]
"""How a colour image is split across pens, see the module docstring."""
MIX_LEVELS = 24
"""Quantisation steps per RGB channel for ``mix`` (24**3 colours at most)."""
HUE_WEIGHT = 2.0
"""Weight of hue against lightness and chroma when ranking mixes."""
_COLOUR_INK_COST = 0.02
_BLACK_INK_COST = 0.05
_THIN_COVERAGE = 0.3
"""Colour-pen coverage below which a pen's lines are too sparse to read in a plot."""
_THIN_PENALTY = 0.5
"""Cost per unit of coverage a used colour pen falls short of :data:`_THIN_COVERAGE`."""
_PAPER_ABSORBANCE = 0.03
"""Colours lighter than this in every channel stay paper."""
_HUE_MISMATCH_FREE_DEG = 35.0
"""Hue difference from the target where mixing a colour pen starts to cost ink."""
_HUE_MISMATCH_PENALTY = 5.0
"""Cost per unit of coverage from a pen whose hue is far from the target hue."""


def _assign_pens(
    image_lab: NDArray[np.float32],
    palette_lab: NDArray[np.float32],
) -> NDArray[np.intp]:
    """Return the winning pen index for each pixel of a CIE Lab image.

    Chromatic pixels are ranked by circular hue difference from ``atan2(b, a)``;
    chroma and lightness break ties, with lightness carrying far less weight
    than either. Near-neutral pixels keep the old nearest-in-Lab rule and may
    still choose a neutral pen.
    """
    pixel_l, pixel_a, pixel_b = (
        image_lab[..., 0],
        image_lab[..., 1],
        image_lab[..., 2],
    )
    pixel_chroma = np.hypot(pixel_a, pixel_b)
    pixel_hue = np.degrees(np.arctan2(pixel_b, pixel_a))
    near_neutral = pixel_chroma < _NEUTRAL_CHROMA

    pen_l = palette_lab[:, 0]
    pen_a = palette_lab[:, 1]
    pen_b = palette_lab[:, 2]
    pen_chroma = np.hypot(pen_a, pen_b)
    pen_hue = np.degrees(np.arctan2(pen_b, pen_a))

    shape = pixel_l.shape
    best_lab = np.full(shape, np.inf, dtype=np.float32)
    best_lab_index = np.zeros(shape, dtype=np.intp)
    best_hue = np.full(shape, np.inf, dtype=np.float32)
    best_hue_index = np.zeros(shape, dtype=np.intp)
    chromatic_pens = 0

    for index in range(len(palette_lab)):
        lightness_gap = pixel_l - pen_l[index]
        lab_distance = (
            lightness_gap**2 + (pixel_a - pen_a[index]) ** 2 + (pixel_b - pen_b[index]) ** 2
        )
        lab_wins = lab_distance < best_lab
        best_lab = np.where(lab_wins, lab_distance, best_lab)
        best_lab_index = np.where(lab_wins, index, best_lab_index)

        if pen_chroma[index] < _NEUTRAL_CHROMA:
            continue
        chromatic_pens += 1
        raw_hue_gap = np.abs(pixel_hue - pen_hue[index])
        hue_gap = np.minimum(raw_hue_gap, 360.0 - raw_hue_gap)
        hue_distance = (
            (_HUE_WEIGHT * hue_gap) ** 2
            + (_CHROMA_WEIGHT * (pixel_chroma - pen_chroma[index])) ** 2
            + (_LIGHTNESS_WEIGHT * lightness_gap) ** 2
        )
        hue_wins = hue_distance < best_hue
        best_hue = np.where(hue_wins, hue_distance, best_hue)
        best_hue_index = np.where(hue_wins, index, best_hue_index)

    if chromatic_pens == 0:
        return best_lab_index
    return np.where(near_neutral, best_lab_index, best_hue_index)


@dataclass(frozen=True)
class PalettePenShare:
    """The share of an image inked by one palette pen."""

    order: int
    name: str
    color: str
    pixels: int
    percent: float


@dataclass(frozen=True)
class PaletteMatch:
    """Raw palette separation measurements for one image, before drawing."""

    width: int
    height: int
    rows: list[PalettePenShare]
    unassigned_pixels: int
    unassigned_percent: float


def _pen_rgb(pen: Pen) -> NDArray[np.float32]:
    """Return a pen's colour as float RGB in [0, 1]."""
    try:
        color = ImageColor.getrgb(pen.color)
    except ValueError as exc:
        raise ValueError(f"Pen {pen.name!r} has invalid colour {pen.color!r}") from exc
    return (np.asarray(color[:3], dtype=np.float32) / 255.0).astype(np.float32)


def _mix_cost(
    predicted_lab: NDArray[np.float64], target_lab: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Hue-weighted CIE Lab distance (/100) between predicted mixes and targets."""
    lightness = predicted_lab[:, 0] - target_lab[:, 0]
    da = predicted_lab[:, 1] - target_lab[:, 1]
    db = predicted_lab[:, 2] - target_lab[:, 2]
    chroma = np.hypot(predicted_lab[:, 1], predicted_lab[:, 2]) - np.hypot(
        target_lab[:, 1], target_lab[:, 2]
    )
    hue_squared = np.maximum(da**2 + db**2 - chroma**2, 0.0)
    return np.asarray(
        np.sqrt(lightness**2 + chroma**2 + HUE_WEIGHT**2 * hue_squared) / 100.0,
        dtype=np.float64,
    )


def mix_coverage(image: Image.Image, pens: list[Pen]) -> NDArray[np.float64]:
    """Ink coverage (0 - 1) of every pen at every pixel, mixing at most two colours plus black.

    Parameters
    ----------
    image : PIL.Image.Image
        Colour image (any mode).
    pens : list[Pen]
        Palette, in drawing order.

    Returns
    -------
    numpy.ndarray
        ``(height, width, len(pens))`` coverages; each pixel's sum is at most 1.
    """
    rgb = np.asarray(image.convert("RGB"), dtype=np.float64) / 255.0
    height, width, _ = rgb.shape
    pen_absorbance = 1.0 - np.stack([_pen_rgb(pen) for pen in pens]).astype(np.float64)
    spread = pen_absorbance.max(axis=1) - pen_absorbance.min(axis=1)
    neutral = [i for i in range(len(pens)) if spread[i] < 0.08]
    colour = [i for i in range(len(pens)) if i not in neutral]
    combos: list[tuple[int, ...]] = [()]
    combos += [(i,) for i in colour] + list(combinations(colour, 2))

    steps = MIX_LEVELS - 1
    quantised = np.clip(np.rint((1.0 - rgb) * steps), 0, steps).astype(np.intp)
    keys = (quantised[..., 0] * MIX_LEVELS + quantised[..., 1]) * MIX_LEVELS + quantised[..., 2]
    unique, inverse = np.unique(keys.ravel(), return_inverse=True)
    targets = (
        np.stack(
            [unique // MIX_LEVELS**2, (unique // MIX_LEVELS) % MIX_LEVELS, unique % MIX_LEVELS],
            axis=1,
        )
        / steps
    )
    target_lab = rgb2lab((1.0 - targets)[None])[0]
    pen_lab = np.stack([rgb2lab(_pen_rgb(pen).reshape(1, 1, 3))[0, 0] for pen in pens])
    pen_hues = np.degrees(np.arctan2(pen_lab[:, 2], pen_lab[:, 1]))
    target_chroma = np.hypot(target_lab[:, 1], target_lab[:, 2])
    target_hues = np.degrees(np.arctan2(target_lab[:, 2], target_lab[:, 1]))
    chromatic_weight = np.clip((target_chroma - 6.0) / 20.0, 0.0, 1.0)
    hue_mismatch: dict[int, NDArray[np.float64]] = {}
    for index in colour:
        raw = np.abs((target_hues - pen_hues[index] + 180.0) % 360.0 - 180.0)
        hue_mismatch[index] = np.maximum(raw - _HUE_MISMATCH_FREE_DEG, 0.0) / 180.0

    best = np.full(len(unique), np.inf)
    coverage = np.zeros((len(unique), len(pens)))
    for combo in combos:
        columns = list(combo) + neutral
        if not columns:
            continue
        matrix = pen_absorbance[columns].T
        amounts = np.array([nnls(matrix, target)[0] for target in targets])
        total = amounts.sum(axis=1, keepdims=True)
        amounts = np.where(total > 1.0, amounts / np.maximum(total, 1e-9), amounts)
        predicted = np.clip(1.0 - amounts @ pen_absorbance[columns], 0.0, 1.0)
        ink = np.array([_COLOUR_INK_COST] * len(combo) + [_BLACK_INK_COST] * len(neutral))
        cost = _mix_cost(rgb2lab(predicted[None])[0], target_lab) + amounts @ ink
        if combo:
            # Several mixes often match a muted colour equally well; a colour
            # pen with only a thin share is lost among the black lines (or
            # under the lightest hatch level), so prefer the mix whose colour
            # pens each get enough coverage to read in the plot.
            used = amounts[:, : len(combo)]
            short = np.where(used > 1e-3, np.maximum(_THIN_COVERAGE - used, 0.0), 0.0)
            cost = cost + short.sum(axis=1) * chromatic_weight * _THIN_PENALTY
            mismatch = np.stack([hue_mismatch[index] for index in combo], axis=1)
            cost = cost + (
                (amounts[:, : len(combo)] * mismatch).sum(axis=1)
                * chromatic_weight
                * _HUE_MISMATCH_PENALTY
            )
        better = cost < best
        best = np.where(better, cost, best)
        coverage[better] = 0.0
        coverage[np.ix_(better, columns)] = amounts[better]
    coverage[targets.max(axis=1) < _PAPER_ABSORBANCE] = 0.0
    return coverage[inverse].reshape(height, width, len(pens))


_SKIN_SHARE = 0.15
"""Share of a skin patch that may receive light warm ink in a palette split."""
_SKIN_MIN_SHARE = 0.004
"""Smallest image share of skin needed before the palette skin rule applies."""


def _warm_pen_index(pens: list[Pen]) -> int | None:
    """Index of the lightest warm skin-suitable pen, or None when there is none."""
    best: tuple[float, int] | None = None
    for index, pen in enumerate(pens):
        try:
            rgb = np.asarray(ImageColor.getrgb(pen.color)[:3], dtype=np.float64) / 255.0
        except ValueError:
            continue
        lab = rgb2lab(rgb.reshape(1, 1, 3))[0, 0]
        lightness, a, b = (float(lab[0]), float(lab[1]), float(lab[2]))
        hue = np.degrees(np.arctan2(b, a)) % 360.0
        warm = (hue <= 95.0 or hue >= 345.0) and 65.0 <= lightness <= 85.0 and a > 5.0
        if warm and (best is None or lightness > best[0]):
            best = (lightness, index)
    return best[1] if best is not None else None


def _apply_skin_policy(
    image: Image.Image,
    coverage: NDArray[np.float64],
    pens: list[Pen],
    skin: NDArray[np.bool_] | None = None,
) -> NDArray[np.float64]:
    """Keep light skin mostly paper and use only the lightest warm pen in shadow."""
    from scipy import ndimage  # type: ignore[import-untyped]

    from penpath.core.image.skin import skin_mask

    if len(pens) < 2 or image.width == 0 or image.height == 0:
        return coverage
    if skin is None:
        skin = skin_mask(image)
    if not skin.any() or skin.mean() < _SKIN_MIN_SHARE:
        return coverage
    warm = _warm_pen_index(pens)
    rgb = np.asarray(image.convert("RGB"), dtype=np.float64) / 255.0
    luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    darkness = 1.0 - luma
    labels, count = ndimage.label(skin)
    out = coverage.copy()
    for label_index in range(1, count + 1):
        patch = labels == label_index
        size = int(patch.sum())
        if size < 16:
            continue
        rows, cols = np.nonzero(patch)
        box = (int(rows.max()) - int(rows.min()) + 1) * (int(cols.max()) - int(cols.min()) + 1)
        values = darkness[patch]
        # A perfectly rectangular, flat swatch (a colour chart patch) is not
        # a face; leave it to the normal palette split.
        if box > 0 and size / box > 0.92 and float(values.std()) < 0.01:
            continue
        order = np.argsort(values, kind="stable")
        ranks = np.empty(size, dtype=np.float64)
        ranks[order] = (np.arange(size, dtype=np.float64) + 0.5) / size
        cut = 1.0 - _SKIN_SHARE
        shadow = ranks >= cut
        out[patch] = 0.0
        if shadow.any() and warm is not None:
            shadow_rows = rows[shadow]
            shadow_cols = cols[shadow]
            strength = (ranks[shadow] - cut) / _SKIN_SHARE
            level = 0.22 + 0.30 * np.clip(strength, 0.0, 1.0)
            out[shadow_rows, shadow_cols, warm] = level
    return out


def separate_palette(
    image: Image.Image,
    pens: list[Pen],
    method: SplitMethod = "mix",
    skin: NDArray[np.bool_] | None = None,
) -> list[tuple[Pen, Image.Image]]:
    """Split a colour image into one full-size greyscale image per pen.

    Parameters
    ----------
    image : PIL.Image.Image
        Loaded colour image, before any filter has converted it to greyscale.
    pens : list[Pen]
        Pens in drawing order; the returned images follow the same order.
    method : {"mix", "nearest"}
        ``mix`` (default): each pen's image is its ink coverage, from mixing at
        most two colour pens plus black per colour. ``nearest``: one pen per
        pixel, see the module docstring.
    skin : numpy.ndarray | None
        Optional skin mask (same size) to keep light skin mostly paper. When
        omitted, it is detected from ``image``.

    Returns
    -------
    list[tuple[Pen, Image.Image]]
        One ``L``-mode image per pen, in the given pen order. With ``mix``,
        darkness is the pen's coverage. With ``nearest``, each image holds the
        luminance of the pixels assigned to that pen and white elsewhere; a
        pixel in a connected region smaller than eight pixels is left white.

    Raises
    ------
    ValueError
        If the image has no pixels, the palette is empty, a pen colour cannot
        be parsed, or ``method`` is unknown.
    """
    if method not in ("mix", "nearest"):
        raise ValueError(f"method must be 'mix' or 'nearest', got {method!r}")
    if not pens:
        raise ValueError("separate_palette needs at least one pen")
    if image.width == 0 or image.height == 0:
        raise ValueError("separate_palette needs an image with at least one pixel")

    luminance = np.asarray(grayscale(image), dtype=np.uint8)
    if len(pens) == 1:
        _pen_rgb(pens[0])
        return [(pens[0], Image.fromarray(luminance))]

    if method == "mix":
        coverage = _apply_skin_policy(image, mix_coverage(image, pens), pens, skin)
        return [
            (pen, Image.fromarray(np.rint(255.0 * (1.0 - coverage[..., i])).astype(np.uint8)))
            for i, pen in enumerate(pens)
        ]

    rgb = np.asarray(image.convert("RGB"), dtype=np.uint8)
    image_lab = rgb2lab(rgb.astype(np.float32) / 255.0)
    palette_lab = rgb2lab(np.stack([_pen_rgb(pen) for pen in pens]))
    nearest = _assign_pens(image_lab, palette_lab)
    keep = np.zeros(nearest.shape, dtype=bool)
    for index in range(len(pens)):
        components = label(nearest == index)  # type: ignore[no-untyped-call]
        sizes = np.bincount(components.ravel())
        sizes[0] = 0
        keep |= sizes[components] >= _MIN_REGION_PIXELS
    nearest = np.where(keep, nearest, -1)

    nearest_channels = np.full((image.height, image.width, len(pens)), 255, dtype=np.uint8)
    for index in range(len(pens)):
        nearest_channels[nearest == index, index] = luminance[nearest == index]
    coverage = 1.0 - nearest_channels.astype(np.float64) / 255.0
    coverage = _apply_skin_policy(image, coverage, pens, skin)
    separated: list[tuple[Pen, Image.Image]] = []
    for index, pen in enumerate(pens):
        array = np.rint(255.0 * (1.0 - coverage[..., index])).astype(np.uint8)
        separated.append((pen, Image.fromarray(array)))
    return separated


def palette_match(image: Image.Image, pens: list[Pen], method: SplitMethod = "mix") -> PaletteMatch:
    """Measure how many pixels raw palette separation gives to each pen.

    The measurement uses ``separate_palette`` on the loaded image as it is: no
    filters, background masking or saturation boost is applied, and nothing is
    drawn. A pen inks the pixels below 255 in its separated layer. Pixels no
    layer inks are paper pixels (white in every layer) plus, with ``nearest``,
    pixels in connected regions smaller than eight pixels, dropped as specks.
    With ``mix`` a pixel can be inked by up to three pens, so the rows can add
    up to more than 100 %.

    Parameters
    ----------
    image : PIL.Image.Image
        Loaded colour image, before any conversion to greyscale.
    pens : list[Pen]
        Pens in drawing order; the returned rows follow the same order,
        including pens that inked no pixels.
    method : {"mix", "nearest"}
        Split method, as in :func:`separate_palette`.

    Returns
    -------
    PaletteMatch
        Image size, one row per pen with a pixel count and its percentage of
        all image pixels, and the unassigned count and percentage. Percentages
        are full precision; with ``nearest`` rows plus the unassigned share
        add to 100.

    Raises
    ------
    ValueError
        If the image has no pixels, the palette is empty, or a pen colour
        cannot be parsed.
    """
    total_pixels = image.width * image.height
    rows: list[PalettePenShare] = []
    inked = np.zeros((image.height, image.width), dtype=bool)
    for order, (pen, layer) in enumerate(separate_palette(image, pens, method), start=1):
        ink = np.asarray(layer) < 255
        inked |= ink
        pixels = int(np.count_nonzero(ink))
        rows.append(
            PalettePenShare(
                order=order,
                name=pen.name,
                color=pen.color,
                pixels=pixels,
                percent=100.0 * pixels / total_pixels,
            )
        )
    unassigned_pixels = total_pixels - int(np.count_nonzero(inked))
    return PaletteMatch(
        width=image.width,
        height=image.height,
        rows=rows,
        unassigned_pixels=unassigned_pixels,
        unassigned_percent=100.0 * unassigned_pixels / total_pixels,
    )


__all__ = [
    "HUE_WEIGHT",
    "MIX_LEVELS",
    "PaletteMatch",
    "PalettePenShare",
    "SplitMethod",
    "mix_coverage",
    "palette_match",
    "separate_palette",
]
