"""Suggest the parts of a photo, for region layers (#469).

Two methods. ``objects`` (needs ``penpath[ml]``) asks MobileSAM
(:mod:`penpath.core.image.prompt_mask`) what lies under each point of a grid.
Its good answers, without repeats, become the parts: small ones on top of
large ones, so a window is not swallowed by its wall. No class names are
involved, so sky, a wall or a tree are found as well as a person.

``colour`` needs no model: areas of one colour (Felzenszwalb, as the
``regions`` style finds them), quick, but blind to what belongs together.

Either way the parts share out the whole photo: strips nothing covered go to
the nearest part, and a large uncovered area becomes a part of its own.
Regions the user made (``own``) go on top.

The parts are often finer than wanted (a sky in two pieces); a layer takes
several masks, so group them there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, get_args

import numpy as np
from PIL import Image, ImageDraw

from penpath.core.cancel import check_cancelled
from penpath.core.image.depth_model import model_path, onnx_session
from penpath.core.image.prompt_mask import (
    DECODER_MODEL,
    ENCODER_MODEL,
    encoder_input,
    prompt_tensors,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from numpy.typing import NDArray

Method = Literal["objects", "colour"]
METHODS: tuple[Method, ...] = get_args(Method)
"""How :func:`suggest_parts` finds the parts."""

DEFAULT_GRID = 12
"""Points along the photo's long side."""

_WORK_SIDE = 512
_MIN_QUALITY = 0.80
_MIN_STABILITY = 0.85
_MIN_SHARE, _MAX_SHARE = 0.01, 0.90
_SAME_IOU = 0.75
_MIN_FRAGMENT = 0.002
_COLOUR_SCALE = 400.0
_STRIP = 0.015
"""Uncovered areas narrower than twice this share of the long side are strips."""


def _answers(
    photo: Image.Image,
    grid: int,
    download: bool,
    on_download: Callable[[int, int], None] | None,
    on_point: Callable[[int, int], None] | None,
) -> list[tuple[float, NDArray[np.bool_]]]:
    """Every good mask found from the grid's points, with its score."""
    encoder: Any = onnx_session(
        model_path(ENCODER_MODEL, download=download, progress=on_download), "reading the photo"
    )
    decoder: Any = onnx_session(
        model_path(DECODER_MODEL, download=download, progress=on_download), "finding the parts"
    )
    embedding = encoder.run(None, {"image": encoder_input(photo)})[0]
    width, height = photo.size
    step = max(width, height) / grid
    points = [
        (float(x), float(y))
        for y in np.arange(min(step, height) / 2, height, step)
        for x in np.arange(min(step, width) / 2, width, step)
    ]
    found: list[tuple[float, NDArray[np.bool_]]] = []
    for done, point in enumerate(points, 1):
        check_cancelled()
        coords, labels = prompt_tensors(photo.size, [point])
        masks, scores, _low = decoder.run(
            None,
            {
                "image_embeddings": embedding,
                "point_coords": coords,
                "point_labels": labels,
                "mask_input": np.zeros((1, 1, 256, 256), dtype=np.float32),
                "has_mask_input": np.zeros((1,), dtype=np.float32),
                "orig_im_size": np.array([height, width], dtype=np.float32),
            },
        )
        for index in (1, 2, 3):  # SAM's whole / part / subpart answers to one point
            logits, quality = masks[0][index], float(scores[0][index])
            mask = np.asarray(logits > 0)
            # Stable: the mask hardly changes when its threshold moves.
            stability = float((logits > 1).sum() / max(1, (logits > -1).sum()))
            good = quality >= _MIN_QUALITY and stability >= _MIN_STABILITY
            if good and _MIN_SHARE <= mask.mean() <= _MAX_SHARE:
                found.append((quality * stability, mask))
        if on_point is not None:
            on_point(done, len(points))
    return found


def _without_repeats(
    answers: Sequence[tuple[float, NDArray[np.bool_]]],
) -> list[NDArray[np.bool_]]:
    """Keep the best answer of each group that covers nearly the same area."""
    kept: list[NDArray[np.bool_]] = []
    for _score, mask in sorted(answers, key=lambda answer: -answer[0]):
        if all((mask & other).sum() < _SAME_IOU * (mask | other).sum() for other in kept):
            kept.append(mask)
    return kept


def share_out(masks: Sequence[NDArray[np.bool_]], shape: tuple[int, int]) -> NDArray[np.int32]:
    """Turn overlapping masks into parts that share out the whole picture.

    Small masks lie on top of large ones. Uncovered strips, crumbs and parts
    left under 1 % of the picture go to the nearest part; wide uncovered areas
    become parts.

    Returns
    -------
    numpy.ndarray
        ``(height, width)`` part numbers, 1 for the largest part, 2 for the next.
    """
    from scipy import ndimage  # type: ignore[import-untyped]

    labels = np.zeros(shape, dtype=np.int32)
    for number, mask in enumerate(sorted(masks, key=lambda mask: -int(mask.sum())), 1):
        labels[mask] = number
    area = labels.size
    # Wide uncovered areas: what is left after shaving off a strip's half width.
    empty = np.pad(labels == 0, 1)
    inside = ndimage.distance_transform_edt(empty)[1:-1, 1:-1] > _STRIP * max(shape)
    if inside.any():
        reach = ndimage.distance_transform_edt(~inside) <= _STRIP * max(shape)
        pieces, _count = ndimage.label(reach & (labels == 0))
        labels = np.where(pieces > 0, pieces + labels.max(), labels).astype(np.int32)
    keep = np.zeros(shape, dtype=bool)
    for number in np.unique(labels[labels > 0]):
        part = labels == number
        pieces, count = ndimage.label(part)
        sizes = np.bincount(pieces.ravel(), minlength=count + 1)
        if sizes[1:].sum() < _MIN_SHARE * area:
            continue
        large = sizes >= _MIN_FRAGMENT * area
        large[0] = False
        keep |= large[pieces]
    if not keep.any():
        return np.ones(shape, dtype=np.int32)
    nearest = ndimage.distance_transform_edt(~keep, return_distances=False, return_indices=True)
    labels = labels[tuple(nearest)]
    numbers, sizes = np.unique(labels, return_counts=True)
    rank = np.zeros(int(numbers.max()) + 1, dtype=np.int32)
    rank[numbers[np.argsort(-sizes, kind="stable")]] = np.arange(1, len(numbers) + 1)
    return np.asarray(rank[labels], dtype=np.int32)


def _colour_masks(photo: Image.Image) -> list[NDArray[np.bool_]]:
    """Areas of one colour, without the strips: mostly the blurred border of two areas."""
    from scipy import ndimage

    from penpath.core.drawing.pfm_regions import RegionsSettings, segment

    rgb = np.asarray(photo, dtype=np.float64) / 255.0
    found, _parts = segment(rgb, RegionsSettings(segment_scale=_COLOUR_SCALE))
    masks = [np.asarray(found == number) for number in np.unique(found)]
    half_strip = _STRIP * max(photo.size)
    return [
        mask for mask in masks if ndimage.distance_transform_edt(np.pad(mask, 1)).max() > half_strip
    ]


def _without_slivers(
    parts: NDArray[np.int32], own: Sequence[NDArray[np.bool_]]
) -> NDArray[np.int32]:
    """Give what sticks out as a strip round an ``own`` region to the nearest other part.

    A region rarely has the very outline of the part it replaces, which would
    leave a thin ring of that part round it. The area under the regions is
    filled too, so nothing shows at their edge when the parts are enlarged.
    """
    from scipy import ndimage

    height, width = parts.shape
    covered = np.zeros(parts.shape, dtype=bool)
    for region in own:
        small = Image.fromarray(region).resize((width, height), Image.Resampling.NEAREST)
        covered |= np.asarray(small, dtype=bool)
    keep = ~covered
    for number in np.unique(parts[covered]):
        pieces, count = ndimage.label((parts == number) & ~covered)
        depth = ndimage.distance_transform_edt(np.pad(pieces > 0, 1))[1:-1, 1:-1]
        for piece in range(1, count + 1):
            if depth[pieces == piece].max() <= _STRIP * max(parts.shape):
                keep &= pieces != piece
    if not keep.any():
        return parts
    nearest = ndimage.distance_transform_edt(~keep, return_distances=False, return_indices=True)
    return np.asarray(parts[tuple(nearest)], dtype=np.int32)


def _put_on_top(parts: NDArray[np.int32], own: Sequence[NDArray[np.bool_]]) -> NDArray[np.int32]:
    """Give ``own`` the first numbers, first one on top; renumber what is left of the rest."""
    result = parts + len(own)
    for number in range(len(own), 0, -1):
        result[own[number - 1]] = number
    left = np.unique(result)
    return np.asarray(np.searchsorted(left, result) + 1, dtype=np.int32)


def _enlarge(labels: NDArray[np.int32], size: tuple[int, int]) -> NDArray[np.int32]:
    """Scale part numbers to ``size`` with smooth edges instead of steps."""
    best = np.full((size[1], size[0]), -1.0, dtype=np.float32)
    result = np.ones((size[1], size[0]), dtype=np.int32)
    for number in range(1, int(labels.max()) + 1):
        part = Image.fromarray((labels == number).astype(np.float32))
        share = np.asarray(part.resize(size, Image.Resampling.BILINEAR))
        ahead = share > best
        result[ahead] = number
        best[ahead] = share[ahead]
    return result


def suggest_parts(
    image: Image.Image,
    *,
    method: Method = "objects",
    own: Sequence[NDArray[np.bool_]] = (),
    grid: int = DEFAULT_GRID,
    download: bool = True,
    on_download: Callable[[int, int], None] | None = None,
    on_point: Callable[[int, int], None] | None = None,
) -> NDArray[np.int32]:
    """Suggest the parts of a photo: sky, building, windows, a person, a scarf.

    ``objects`` takes about 10 - 30 s on a 4-core laptop, ``colour`` a few seconds.

    Parameters
    ----------
    image : PIL.Image.Image
        The photo (any mode).
    method : {"objects", "colour"}
        MobileSAM, or areas of one colour (no model).
    own : Sequence[numpy.ndarray]
        Regions already decided, ``(height, width)`` at the photo's size: kept
        as they are, on top of the suggestions, with the first numbers.
    grid : int
        ``objects``: points along the long side, 2 - 32. More find smaller parts and take
        longer (the time grows with the square).
    download : bool
        Download the MobileSAM models (45 MB) when they are not cached yet.
    on_download : Callable[[int, int], None] | None
        Download progress, see :func:`penpath.core.image.depth_model.model_path`.
    on_point : Callable[[int, int], None] | None
        Called with (points done, points in all) while looking.

    Returns
    -------
    numpy.ndarray
        ``(height, width)`` part numbers at the photo's size, from 1: ``own``
        in order, then the suggestions, largest first. Every pixel belongs to one part.

    Raises
    ------
    ModelError
        If the ``ml`` extra is missing or the models cannot be obtained.
    ValueError
        If ``grid`` is out of range, the method is unknown, or an ``own``
        region is empty or not the photo's size.
    """
    if not 2 <= grid <= 32:
        raise ValueError(f"grid must be from 2 to 32, got {grid}")
    if method not in METHODS:
        raise ValueError(f"method must be one of {list(METHODS)}, got {method!r}")
    photo = image.convert("RGB")
    for position, region in enumerate(own, 1):
        if region.shape != (photo.height, photo.width):
            raise ValueError(f"own region {position} is not the photo's size")
        if not region.any():
            raise ValueError(f"own region {position} is empty")
    work = photo.copy()
    work.thumbnail((_WORK_SIDE, _WORK_SIDE), Image.Resampling.LANCZOS)
    if method == "colour":
        masks = _colour_masks(work)
    else:
        masks = _without_repeats(_answers(work, grid, download, on_download, on_point))
    shared = share_out(masks, (work.height, work.width))
    if own:
        shared = _without_slivers(shared, own)
    parts = _enlarge(shared, photo.size)
    return _put_on_top(parts, own) if own else parts


def part_mask(parts: NDArray[np.int32], *numbers: int) -> Image.Image:
    """Mask picture (white = inside) of one part, or of several together."""
    return Image.fromarray(np.isin(parts, numbers).astype(np.uint8) * 255)


def parts_overview(image: Image.Image, parts: NDArray[np.int32]) -> Image.Image:
    """Return the photo with each part tinted and numbered, at most 1200 px a side."""
    from colorsys import hsv_to_rgb

    from scipy import ndimage

    photo = image.convert("RGB")
    photo.thumbnail((1200, 1200))
    small = np.asarray(
        Image.fromarray(parts.astype(np.int32)).resize(photo.size, Image.Resampling.NEAREST)
    )
    count = int(parts.max())
    # Golden-ratio steps round the hue circle keep neighbouring numbers apart.
    tints = np.array(
        [[255 * c for c in hsv_to_rgb(n * 0.618 % 1, 0.75, 0.95)] for n in range(count + 1)]
    )
    picture = Image.fromarray((0.5 * np.asarray(photo) + 0.5 * tints[small]).astype(np.uint8))
    draw = ImageDraw.Draw(picture)
    size = max(12, max(photo.size) // 32)
    for number in range(1, count + 1):
        depth = ndimage.distance_transform_edt(np.pad(small == number, 1))[1:-1, 1:-1]
        if depth.max() > 0:
            y, x = np.unravel_index(int(depth.argmax()), depth.shape)
            draw.text(
                (int(x), int(y)), str(number), fill="white", anchor="mm",
                font_size=size, stroke_width=max(2, size // 10), stroke_fill="black",
            )  # fmt: skip
    return picture


__all__ = [
    "DEFAULT_GRID",
    "METHODS",
    "Method",
    "part_mask",
    "parts_overview",
    "share_out",
    "suggest_parts",
]
