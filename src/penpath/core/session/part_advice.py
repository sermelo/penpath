"""Suggest which parts of a photo belong together and how to draw each (#469).

Parts are compared by colour and texture only, not by what they show, so a
stone wall may join the trunk in front of it: both functions return groups for
a person to look over. The limits were set by eye on six photos
(``docs/DECISIONS.md``, 2026-12-26).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from operator import itemgetter

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage  # type: ignore[import-untyped]

from penpath.core.drawing.texture import classify_textures
from penpath.core.session.parts import PartGroup, merge_groups

_SIDE = 900  # long side everything is measured at: about 5 px per mm on A4, as the texture classes
_QUANTILES = np.linspace(0.05, 0.95, 10)
_WEIGHTS = np.array([0.5, 1.0, 1.0, 3.0])  # lightness, two colour axes, edge strength
_INSET = 3  # px left out along a part's border, which belongs to both sides
_FEW_PIXELS = 50

_ALIKE_TOUCHING = 18.0
_ALIKE_APART = 12.0

_SMALL = 0.03  # a smaller share of the photo keeps the main style: odd patches distract
_CALM_EDGE = 0.006
_BACKDROP_BORDER = 0.08  # share of the photo's border a backdrop has at least
_TEXTURE_STYLES = {"flow": "flow_hatch", "grain": "patch_hatch", "regular": "hatch"}


def _reduced(
    image: Image.Image, parts: NDArray[np.int32], groups: Sequence[PartGroup]
) -> tuple[Image.Image, NDArray[np.intp]]:
    """Return the photo and each pixel's group position, both at the measuring size."""
    scale = min(1.0, _SIDE / max(image.size))
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    position = np.zeros(int(parts.max()) + 1, dtype=np.intp)
    for index, group in enumerate(groups):
        position[list(group.numbers)] = index
    small = np.asarray(Image.fromarray(parts).resize(size, Image.Resampling.NEAREST))
    return image.convert("RGB").resize(size, Image.Resampling.LANCZOS), position[small]


def _looks(photo: Image.Image, owner: NDArray[np.intp], count: int) -> list[NDArray[np.float64]]:
    """Return each group's spread of lightness, colour and edge strength (4 x 10 quantiles)."""
    from skimage.color import rgb2lab

    lab = rgb2lab(np.asarray(photo) / 255.0)
    light = ndimage.gaussian_filter(lab[..., 0], 1.0)
    edges = np.hypot(ndimage.sobel(light, 0), ndimage.sobel(light, 1)) / 8.0
    channels = (lab[..., 0], lab[..., 1], lab[..., 2], edges)
    looks = []
    for index in range(count):
        mask = owner == index
        inner = ndimage.binary_erosion(mask, iterations=_INSET)
        mask = inner if inner.sum() > _FEW_PIXELS else mask
        looks.append(
            np.stack([np.quantile(channel[mask], _QUANTILES) for channel in channels])
            if mask.any()
            else np.full((4, len(_QUANTILES)), np.inf)  # too small to see: like nothing else
        )
    return looks


def _touching(owner: NDArray[np.intp], count: int) -> NDArray[np.bool_]:
    """Return which groups share a border."""
    table = np.zeros((count, count), dtype=bool)
    for one, other in ((owner[:, 1:], owner[:, :-1]), (owner[1:], owner[:-1])):
        table[one, other] = True
    return table | table.T


def suggest_groups(
    image: Image.Image, parts: NDArray[np.int32], groups: Sequence[PartGroup]
) -> list[PartGroup]:
    """Join the groups that look alike, more readily when they touch.

    Groups made by hand, or that already have a style, a pen or blank paper,
    are left as they are.

    Parameters
    ----------
    image : PIL.Image.Image
        The photo.
    parts : numpy.ndarray
        Part numbers (:func:`~penpath.core.image.parts.suggest_parts`).
    groups : Sequence[PartGroup]
        The groups to start from.

    Returns
    -------
    list[PartGroup]
        The joined groups; each keeps the name of its first part.
    """
    photo, owner = _reduced(image, parts, groups)
    looks = _looks(photo, owner, len(groups))
    share = np.bincount(owner.ravel(), minlength=len(groups)).astype(float)
    touching = _touching(owner, len(groups))
    free = [i for i, group in enumerate(groups) if group.plain and not group.own and share[i] > 0]
    joined = {index: [index] for index in free}

    def apart(one: int, other: int) -> float:
        """How different two groups look; 1 is the most that still counts as alike."""
        gap = float((_WEIGHTS * np.abs(looks[one] - looks[other]).mean(axis=1)).sum())
        return gap / (_ALIKE_TOUCHING if touching[one, other] else _ALIKE_APART)

    gaps = {(i, j): apart(i, j) for i in free for j in free if i < j}
    while gaps:
        (one, other), gap = min(gaps.items(), key=itemgetter(1))
        if gap > 1.0:
            break
        joined[one] += joined.pop(other)
        total = share[one] + share[other]
        looks[one] = (looks[one] * share[one] + looks[other] * share[other]) / total
        share[one] = total
        touching[one] |= touching[other]
        touching[:, one] |= touching[:, other]
        gaps = {pair: value for pair, value in gaps.items() if other not in pair}
        for index in joined:
            if index != one:
                pair = (min(one, index), max(one, index))
                gaps[pair] = apart(*pair)

    result = list(groups)
    for members in sorted(joined.values(), key=min, reverse=True):
        result = merge_groups(result, [result.index(groups[index]) for index in members])
    return result


def suggest_styles(
    image: Image.Image,
    parts: NDArray[np.int32],
    groups: Sequence[PartGroup],
    main_style: str = "",
) -> list[PartGroup]:
    """Choose how to draw the groups that have no style of their own yet.

    Calm areas at the photo's edge (sky, a blurred background) stay paper.
    Flowing texture (fur, feathers, petals) gets ``flow_hatch``, grain (leaves,
    grass) ``patch_hatch`` and straight structure (walls, planks) ``hatch``.
    Everything else, and small parts, keep the main style, and so does the
    whole photo if nothing but paper would be left.

    Parameters
    ----------
    image : PIL.Image.Image
        The photo.
    parts : numpy.ndarray
        Part numbers.
    groups : Sequence[PartGroup]
        The groups. Those with a style, a pen, fewer lines or blank paper are kept.
    main_style : str, optional
        The drawing's own style, which is not given to a group again.
    """
    photo, owner = _reduced(image, parts, groups)
    grey = np.asarray(photo.convert("L")) / 255.0
    textures, measured = classify_textures(grey, owner, ["hatch"] * len(groups))
    border = np.concatenate([owner[0], owner[-1], owner[:, 0], owner[:, -1]])
    result = []
    for index, group in enumerate(groups):
        # First, as a part too small to see at this size may have no texture at all.
        if not group.plain or (owner == index).mean() < _SMALL:
            result.append(group)
            continue
        style = _TEXTURE_STYLES.get(textures[index])
        if (
            textures[index] == "smooth"
            and measured[index].edge < _CALM_EDGE
            and (border == index).mean() >= _BACKDROP_BORDER
        ):
            result.append(replace(group, blank=True))
        else:
            result.append(replace(group, style=None if style == main_style else style))
    return list(groups) if all(group.blank for group in result) else result


__all__ = ["suggest_groups", "suggest_styles"]
