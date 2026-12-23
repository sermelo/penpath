"""Regions PFM: each part of the picture gets its own line direction and treatment.

A hand-inked drawing changes the angle and kind of line with the element
(walls in horizontal courses, window glass diagonal, frames solid, foliage
scribbled), not only with how dark it is. This PFM imitates that (#240):

1. **Segment.** The photo is split into parts (Felzenszwalb graph segmentation
   on the colour photo), and neighbouring parts of similar colour are grouped
   into elements (a region-adjacency graph cut on mean Lab colour).
2. **Direction.** Each part takes the edge direction at the peak of its
   orientation histogram. A part with no clear peak (``direction``) takes its
   element's direction, or else the candidate angle farthest from its
   neighbours'. One exception (#276): a large, flat, low-texture part whose
   own top peak is near-horizontal keeps that peak (its stone courses)
   instead of falling back, even when the peak is below ``direction``;
   calm parts are not affected, so soft areas keep their shared angle.
   Parts with little edge energy (``smooth``) are calm: touching calm
   parts of similar tone are grouped and drawn with one shared angle and
   one hatch phase, so a blurred background or a close-up face reads as a
   single calm area instead of blotchy patches with different directions
   (#277). Neighbouring non-calm parts of different elements with nearly the
   same angle and tone are turned 45 degrees, so the border shows as a change
   of direction.
3. **Kind.** Small dark parts are filled solid (``solid``, ``solid_area``),
   very light ones stay paper (``blank``), busy texture with no direction is
   scribbled (``busy``), the rest is hatched. Calm parts (step 2, ``smooth``)
   are hatched parts whose kind stays ``hatch``; ``smooth`` is a pseudo-kind
   only for choosing a treatment (step 7).
4. **Tone stays local.** Inside a part the hatch follows each pixel's darkness:
   the part's angle at ``levels[0]``, the same angle in between at
   ``levels[1]`` (twice as dense, same look), then the cross direction at
   ``levels[2]`` and ``levels[3]``. A scribble's covered area is matched to
   what that hatch would cover: the walk is drawn, rasterised at the pen
   width, and topped up until the areas agree, because a looping walk wastes
   ink on crossings and covers less paper than its length promises (#282).
5. **Windows** (#278). Thin straight bars (mullions, glazing bars) are found
   from their whole length by :mod:`penpath.core.drawing.thin_lines`, only
   where there are bars in two directions (``thin``, ``thin_contrast``),
   inside an element or a group of elements enclosed by a wall (a window the
   colour cut split into light and dark panes). With the colour photo the
   wall's own stone is left out of a window and a window grows over glass of
   its colour that went to the wall. Light bars are left as paper and dark
   ones drawn as a line, with a narrow band round each kept free of hatch.
   The parts are cut along each window's outline, the window's hatched and
   busy parts are hatched across the bars at one angle, so the panes read
   apart from them, and the outline is drawn as a solid frame band
   (``frames``). Bars on dark glass are measured against a contrast
   discounted for the candidate's brightness, so a dark window's faint
   bars count the same as a light one's (#302).
6. **Feature lines** (eyes, mouths, folds) are drawn on top with the same XDoG
   lines as ``contour`` (``lines``).
7. **Treatments.** ``treatments`` maps a kind (``hatch``, ``solid``, ``blank``,
   ``busy``/``scribble``, and the calm pseudo-kind ``smooth``, which wins over
   ``hatch`` for calm parts) to another PFM (``PFM[:PRESET]``, with optional
   ``@key=value`` settings overrides separated by ``@``, e.g.
   ``busy=flow_hatch, smooth=stipple@dot_density=2@seed=3``). The style draws
   the whole working image with its own tone; its strokes are scaled to the
   regions grid and clipped at the border of the parts it treats
   (``split_by_mask``), so a flow line can bend across a border and stops at
   it. Stipple dots are kept whole, in the part their centre falls in. The
   other parts keep steps 3 - 4. Mapping a kind to ``regions`` itself is
   refused. With a palette each pen's turn is passed on to the style
   (``hatch``, ``patch_hatch``, ``flow_hatch``) and its seed changes per pen,
   so colour layers do not draw the same tracks there either (#290).
   Typical uses: ``busy=flow_hatch`` (fur and foliage follow the form
   instead of a scribble) and ``smooth=stipple`` (sky and soft backgrounds
   dotted).

Segmentation runs on the colour photo given by ``colour`` (``auto`` in
``penpath convert``); without one it runs on the grey image. With a depth map
(``depth``, #281) the depth joins the segmentation as an extra channel, and
neighbouring parts (and calm areas) at clearly different depths are never
grouped into one element, so a near subject and a far background of the same
colour are drawn as different elements; touching calm areas at different
depths are turned apart. Everything works
on an internal grid of 5 px/mm, so results do not depend on the working
resolution.
"""

from __future__ import annotations

import inspect as _inspect
import math
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field, field_validator
from scipy import ndimage, sparse  # type: ignore[import-untyped]
from scipy.sparse import csgraph  # type: ignore[import-untyped]
from shapely import LineString, MultiPolygon, Polygon
from skimage import color, filters, measure, segmentation

from penpath.core.cancel import check_cancelled
from penpath.core.drawing.common import check_scale, darkness_map
from penpath.core.drawing.feature_lines import (
    join_lines,
    path_length,
    skeleton_paths,
    smooth_path,
    xdog_mask,
)
from penpath.core.drawing.regions import split_by_mask
from penpath.core.drawing.texture import (
    classify_textures,
    style_for_texture,
    texture_csv_rows,
    texture_map_rgb,
)
from penpath.core.drawing.thin_lines import ThinLine, Window, carve_mask, find_thin_lines

if TYPE_CHECKING:
    from PIL import Image

_GRID = 5.0
"""Pixels per millimetre of the internal grid."""
_SMOOTH_MM = 0.25
"""Blur of the photo before it is segmented, in millimetres."""
_TONE_BLUR_MM = 0.3
"""Blur of the darkness the hatch and scribble follow, in millimetres."""
_ORIENT_BLUR_MM = 0.3
"""Blur before the gradients that vote for a part's direction, in millimetres."""
_TEXTURE_BLUR_MM = (0.15, 0.5)
"""Gradient scale and window of the fine texture that marks a part as busy."""
_BINS = 36
"""Orientation histogram bins over 180 degrees."""
_CANDIDATES = (45.0, 135.0, 0.0, 90.0, 22.5, 67.5, 112.5, 157.5)
"""Angles tried, in order, for a part with no direction of its own."""
_TURN_DEG = 45.0
"""Turn given to a part whose neighbour has the same angle and tone."""
_SAME_ANGLE_DEG = 20.0
_SAME_TONE = 0.15
_SMOOTH_TONE_GAP = 0.15
"""Largest mean-tone difference for two calm parts to share a direction."""
_SMOOTH_EDGE_REF = 0.012
"""Mean gradient magnitude (per grid pixel) that ``smooth=1`` calls calm."""
_SMOOTH_DEFAULT_ANGLE = 45.0
"""Angle of a calm area with no clear direction anywhere around it."""
_COURSES_MIN_AREA_MM2 = 500.0
"""Smallest part that keeps a near-horizontal top peak as its courses (#276)."""
_COURSES_MIN_STRENGTH = 1.5
"""Weakest histogram peak a large flat part keeps as courses (#276)."""
_COURSES_MAX_ANGLE_DEG = 20.0
"""Largest angle from horizontal that still counts as courses (#276)."""
_SAMPLE_PX = 0.5
"""Sampling step along a hatch line, in grid pixels."""
_MIN_RUN_MM = 0.6
_MIN_GAP_MM = 0.3
_SOLID_MIN_RUN_MM = 0.2
_SCRIBBLE_STEP_MM = 0.35
_SCRIBBLE_LOOK_MM = 1.2
_SCRIBBLE_STROKE_MM = (20.0, 50.0)
_SCRIBBLE_TURNS = (-0.6, -0.25, 0.0, 0.25, 0.6)
_SCRIBBLE_AVOID = 0.6
"""Darkness penalty for already inked pixels when topping a scribble up."""
_SCRIBBLE_ROUNDS = 4
"""Top-up rounds after the first walk when matching a scribble's covered area."""
_LINE_SCALE_MM = 0.3
_LINE_WEAK = 0.45
_LINE_JOIN_MM = 1.0
_SIMPLIFY_MM = 0.05
_BAR_GAP_MM = 0.7
"""Width of the paper gap left along a thin bar (at least two pen widths)."""
_FRAME_SMOOTH_MM = 0.4
"""Smoothing of a window's outline (its frame line) along its length."""
_FRAME_MIN_MM = 10.0
"""Shortest window outline drawn as a frame."""

PALETTE_ANGLE_STEP_DEG = 30.0
"""Degrees to rotate each part's hatch angle for each successive palette pen.

``penpath convert`` adds ``index * PALETTE_ANGLE_STEP_DEG`` via
:func:`with_angle_offset` so colour layers do not sit exactly on top of each
other. The same-named hatch constant carries the same meaning.
"""


class RegionsSettings(BaseModel):
    """Settings for the Regions PFM.

    Lengths are in millimetres on paper; the image scale is passed to
    :func:`regions_strokes`.

    Parameters
    ----------
    colour : str
        Colour photo to segment (same picture as the drawn image, any size),
        ``auto`` to use the source photo in ``penpath convert``, or empty to
        segment the grey image. Default ``auto``.
    depth : str
        Depth map (near = white), or ``auto`` for ``penpath convert`` to make
        one (``ml`` extra). Surfaces at clearly different depths become
        different elements, so a subject and a background of the same colour
        get their own directions. Empty (default) uses colour only.
    depth_weight : float
        How strongly a depth step splits parts, against a colour step of the
        same size (0 - 10; 0 uses depth only for grouping). Default 1.
    depth_merge : float
        Largest difference of mean depth (0 - 1, the near subject's depth
        range stretched to 0 - 1) between neighbouring parts of one element or
        one calm area. Default 0.15.
    part_size : float
        Smallest part, in square millimetres (> 0). Default 6.
    segment_scale : float
        Felzenszwalb scale (> 0): larger gives fewer, bigger parts. Default 300.
    merge : float
        Mean Lab colour distance below which neighbouring parts form one
        element (>= 0). Parts of one element share a direction when they have
        none of their own. Default 12.
    direction : float
        How clearly a part's edges must agree to give it its own direction:
        orientation-histogram peak over its mean (>= 1). Larger lets fewer parts
        choose; the rest take an angle unlike their neighbours'. Default 2.
    smooth : float
        How little edge energy a hatched part needs to count as a calm area
        (0 - 4): mean gradient magnitude below ``smooth`` x 0.012 per grid
        pixel. Touching calm parts of similar tone share one angle and one
        hatch phase, so blurred backgrounds and close-up faces stay calm
        instead of breaking into patches (#277). 0 turns this off. Default 1.
    spacing : float
        Distance between hatch lines of one direction, in millimetres (> 0,
        never below twice the pen width). Default 1.2.
    levels : tuple[float, ...]
        Darkness (0 - 1) for the four hatch layers: the part's angle, the same
        angle in between (twice as dense), the cross direction, and the cross
        direction in between. Four strictly increasing values. Default
        ``(0.15, 0.4, 0.6, 0.8)``.
    solid : float
        Mean darkness from which a small part is filled solid (0 - 1). Default 0.72.
    solid_area : float
        Largest part filled solid, in square millimetres (>= 0). Default 60.
    blank : float
        Mean darkness below which a part stays paper (0 - 1). Default 0.12.
    busy : float
        Fine-texture strength, relative to the picture's median, from which a
        part with no direction is scribbled (> 0). Default 1.8.
    scribble : bool
        Scribble busy parts (feathers, fur, foliage); off hatches them. Default True.
    lines : bool
        Draw feature lines (eyes, mouths, folds) on top. Default True.
    line_threshold : float
        XDoG response a feature line needs (> 0); smaller finds fainter lines.
        Default 0.01.
    line_min : float
        Shortest feature line kept, in millimetres (>= 0). Default 3.
    thin : float
        Widest thin straight bar looked for inside each element, in
        millimetres (0 - 5): window frames, mullions and glazing bars that
        segmentation merges into the panes (#278). Dark bars are drawn as a
        line, light ones are left as paper, and the parts around them are
        hatched up to a small gap, so the panes read apart from the bars.
        Windows with only one or two bars are found by their calm panes
        instead (#317). 0 turns all of this off (and the frames). Default 1.2.
    thin_contrast : float
        How much lighter or darker than its surroundings a bar is on average
        along its length (0 - 1, grey top-hat); smaller finds fainter bars and
        more false ones. Default 0.04.
    frames : bool
        Draw the outline of each window found with ``thin`` as a line, its
        frame (#278). Default True.
    frame_width : float
        Width of the frame's solid band in millimetres (0 - 5), drawn in
        pen-width passes (#302); 0 draws the single outline line. Default 1.2.
    skin : str
        Skin mask of the same image (white = skin), empty to treat skin like
        the rest. Parts mostly inside the mask become a calm ``skin`` kind and
        can be handed to a style with ``treatments=skin=...``. ``penpath
        convert`` resolves ``skin=auto``.
    auto_style : bool
        Identify each part's texture and choose its style automatically (#296):
        flowing oriented texture uses ``flow_hatch``, isotropic fine grain
        uses ``stipple``, straight regular structure stays in ``hatch`` and
        calm/smooth or small dark parts keep their normal drawing. Explicit
        ``treatments`` still win. Default False (output unchanged).
    debug_map : str
        Path to write a PNG map of the detected texture class per part (flow
        red, grain yellow, regular blue, smooth green, detail dark). Empty
        (the default) writes nothing.
    debug_csv : str
        Path to write per-part debug features and chosen texture class as CSV
        (part, area_mm2, tone, kind, texture, angle_deg, coherence,
        broad_coherence, dispersion, fine, coarse, edge, peak). When empty and
        ``debug_map`` is set, a CSV sidecar next to the map is written.
    treatments : dict[str, str]
        Hand parts of one kind to another PFM (#279): each key is a kind
        (``hatch``, ``solid``, ``blank``, ``busy`` or its other name
        ``scribble``, or ``smooth`` for calm parts, which wins over ``hatch``)
        and each value a ``PFM[:PRESET][@key=value...]`` style, overrides
        separated by ``@``, e.g. ``busy=flow_hatch, smooth=stipple@dot_density=2``.
        The style draws the whole image at the working resolution and its
        strokes are clipped at each part's border. ``blank`` parts are
        normally left paper, so mapping them is unusual. Empty (the default)
        keeps every part's own treatment. Mapping a kind to ``regions`` itself is refused.
    seed : int | None
        Random seed for the scribbles and the treatment styles. None is
        non-deterministic. Default None.
    angle_offset : float
        Degrees added to every part's hatch angle, wrapped modulo 180
        (zero keeps the edge-aligned directions). Set by ``penpath convert``
        per palette pen. Default 0.
    phase : float
        Extra hatch-line phase as a fraction of the spacing (0 to 1), so
        pens that share an angle interleave instead of overlapping. Set
        by ``penpath convert`` per palette pen. Default 0.
    """

    colour: str = "auto"
    depth: str = ""
    depth_weight: float = Field(default=1.0, ge=0.0, le=10.0)
    depth_merge: float = Field(default=0.15, gt=0.0, le=1.0)
    part_size: float = Field(default=6.0, gt=0.0, le=10000.0)
    segment_scale: float = Field(default=300.0, gt=0.0, le=100000.0)
    merge: float = Field(default=12.0, ge=0.0, le=200.0)
    direction: float = Field(default=2.0, ge=1.0, le=36.0)
    smooth: float = Field(default=1.0, ge=0.0, le=4.0)
    spacing: float = Field(default=1.2, gt=0.0, le=20.0)
    levels: tuple[float, ...] = (0.15, 0.4, 0.6, 0.8)
    solid: float = Field(default=0.72, ge=0.0, le=1.0)
    solid_area: float = Field(default=60.0, ge=0.0)
    blank: float = Field(default=0.12, ge=0.0, le=1.0)
    busy: float = Field(default=1.8, gt=0.0)
    scribble: bool = True
    lines: bool = True
    line_threshold: float = Field(default=0.01, gt=0.0, le=1.0)
    line_min: float = Field(default=3.0, ge=0.0, le=100.0)
    thin: float = Field(default=1.2, ge=0.0, le=5.0)
    thin_contrast: float = Field(default=0.04, gt=0.0, le=1.0)
    frames: bool = True
    frame_width: float = Field(default=1.2, ge=0.0, le=5.0)
    skin: str = ""
    auto_style: bool = False
    debug_map: str = ""
    debug_csv: str = ""
    treatments: dict[str, str] = Field(default_factory=dict)
    seed: int | None = None
    angle_offset: float = 0.0
    phase: float = Field(default=0.0, ge=0.0, le=1.0)

    @field_validator("levels")
    @classmethod
    def _check_levels(cls, value: tuple[float, ...]) -> tuple[float, ...]:
        if len(value) != 4:
            raise ValueError(f"levels needs four values; got {len(value)}")
        if any(not 0.0 <= level <= 1.0 for level in value):
            raise ValueError(f"each level must be in [0, 1]; got {value}")
        if any(later <= earlier for earlier, later in pairwise(value)):
            raise ValueError(f"levels must be strictly increasing; got {value}")
        return value

    @field_validator("treatments")
    @classmethod
    def _check_treatments(cls, value: dict[str, str]) -> dict[str, str]:
        kinds = {"hatch", "solid", "blank", "scribble", "busy", "smooth", "skin"}
        for kind, spec in value.items():
            if kind not in kinds:
                raise ValueError(
                    f"treatments kind '{kind}' is unknown; use one of {sorted(kinds)} "
                    "('busy' and 'scribble' are the same kind). To give a style more "
                    "than one setting, separate them with '@', e.g. "
                    "smooth=stipple@dot_density=2@seed=3"
                )
            if kind == "busy" and "scribble" in value:
                raise ValueError("treatments 'busy' and 'scribble' are the same kind; give one")
            if not spec.strip():
                raise ValueError(f"treatments '{kind}' needs a PFM name")
            if spec.strip().split("@", 1)[0].split(":", 1)[0].strip() == "regions":
                raise ValueError(
                    f"treatments '{kind}' cannot map to regions itself; name another PFM"
                )
        return value


@dataclass
class _Part:
    """One part: where it is, what it looks like and how it is drawn."""

    box: tuple[slice, slice]
    area: float
    tone: float
    element: int
    angle: float | None
    kind: str
    edge: float = 0.0
    """Mean edge strength (gradient magnitude) inside the part."""

    element_angle: float | None = None
    """Orientation-histogram peak over the part's whole element, if clear."""

    smooth_group: int = -1
    """Calm group shared with touching calm parts, or -1 when not calm."""

    depth: float = 0.0
    """Mean depth (0 far - 1 near), 0 without a depth map."""

    skin: bool = False
    """Whether this part lies mostly inside the skin mask."""
    texture: str = ""
    """Detected texture class (when auto_style or debug_map is on)."""

    style: str | None = None
    """Automatic treatment style chosen for the part's texture, if any."""


def load_colour(path: str, size: tuple[int, int]) -> NDArray[np.float64]:
    """Read the colour photo to segment, as RGB 0 - 1 of ``size`` ``(width, height)``.

    Transparent pixels become white paper.

    Raises
    ------
    ValueError
        If ``path`` is ``auto`` (only ``penpath convert`` resolves it) or the
        file cannot be read.
    """
    from PIL import Image as PILImage

    if path == "auto":
        raise ValueError(
            "colour=auto is resolved by `penpath convert` (or `penpath.api.convert`); "
            "elsewhere pass the colour photo's path, or colour= to segment the grey image"
        )
    try:
        with PILImage.open(path) as photo:
            rgba = photo.convert("RGBA").resize(size, PILImage.Resampling.LANCZOS)
    except OSError as error:
        raise ValueError(f"cannot read colour image {path}: {error}") from error
    paper = PILImage.new("RGBA", size, (255, 255, 255, 255))
    rgb = PILImage.alpha_composite(paper, rgba).convert("RGB")
    return np.asarray(rgb, dtype=np.float64) / 255.0


def load_region_depth(path: str, size: tuple[int, int]) -> NDArray[np.float64]:
    """Read a depth map for ``size`` ``(width, height)``, the near subject stretched to 0 - 1.

    Thin near structures are removed and the subject's depth range (Otsu
    split, 2 - 98 %) is stretched to 0 - 1 with the background clipped to 0,
    as in ``relief``, so ``depth_merge`` means the same for every photo.
    """
    from PIL import Image as PILImage

    from penpath.core.drawing.pfm_relief import ReliefSettings, height_field

    prepared = ReliefSettings(depth=path, detail=0.0, edge=0.0, smooth=_SMOOTH_MM)
    return height_field(PILImage.new("L", size), prepared, _GRID)


def segment(
    rgb: NDArray[np.float64],
    settings: RegionsSettings,
    depth: NDArray[np.float64] | None = None,
) -> tuple[NDArray[np.intp], NDArray[np.intp]]:
    """Return (elements, parts) label maps on the internal grid; parts nest in elements.

    Elements are the connected groups of neighbouring parts whose mean Lab
    colours are closer than ``merge`` (a region-adjacency-graph cut) and,
    with ``depth``, whose mean depths are closer than ``depth_merge``. The
    depth (times ``depth_weight``) is also a fourth channel for the
    segmentation itself, so a part does not straddle a depth step.
    """
    smooth = filters.gaussian(  # type: ignore[no-untyped-call]
        rgb, sigma=_SMOOTH_MM * _GRID, channel_axis=-1
    )
    min_size = max(1, round(settings.part_size * _GRID * _GRID))
    channels = smooth
    if depth is not None and settings.depth_weight > 0.0:
        channels = np.dstack([smooth, settings.depth_weight * depth])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # "third dimension of 4": intended
        found = segmentation.felzenszwalb(
            channels, scale=settings.segment_scale, sigma=0.5, min_size=min_size, channel_axis=-1
        )
    _, parts = np.unique(found, return_inverse=True)
    parts = parts.reshape(found.shape).astype(np.intp)
    count = int(parts.max()) + 1
    lab = color.rgb2lab(smooth).reshape(-1, 3)
    sizes = np.bincount(parts.ravel(), minlength=count).astype(np.float64)
    means = (
        np.stack(
            [np.bincount(parts.ravel(), weights=lab[:, k], minlength=count) for k in range(3)],
            axis=1,
        )
        / sizes[:, None]
    )
    pairs = _neighbour_pairs(parts)
    close = np.linalg.norm(means[pairs[:, 0]] - means[pairs[:, 1]], axis=1) < settings.merge
    if depth is not None:
        depths = np.bincount(parts.ravel(), weights=depth.ravel(), minlength=count) / sizes
        close &= np.abs(depths[pairs[:, 0]] - depths[pairs[:, 1]]) < settings.depth_merge
    links = sparse.coo_matrix(
        (np.ones(int(close.sum())), (pairs[close, 0], pairs[close, 1])), shape=(count, count)
    )
    _, element_of = csgraph.connected_components(links, directed=False)
    return np.asarray(element_of[parts], dtype=np.intp), parts


def _neighbour_pairs(parts: NDArray[np.intp]) -> NDArray[np.intp]:
    """Return the unique (first, second) label pairs of touching parts, first < second."""
    found = []
    for here, there in ((parts[:, 1:], parts[:, :-1]), (parts[1:, :], parts[:-1, :])):
        differs = here != there
        first, second = here[differs], there[differs]
        found.append(np.stack([np.minimum(first, second), np.maximum(first, second)], axis=1))
    joined = np.concatenate(found) if found else np.empty((0, 2), dtype=np.intp)
    return np.unique(joined, axis=0).astype(np.intp)


def peak_direction(
    bins: NDArray[np.intp], weight: NDArray[np.float64], mask: NDArray[np.bool_]
) -> tuple[float, float]:
    """Edge direction in degrees (0 = along x, y down) and its peak-over-mean strength."""
    hist = np.bincount(bins[mask], weights=weight[mask], minlength=_BINS)
    if hist.sum() <= 1e-12:
        return 0.0, 1.0
    hist = ndimage.gaussian_filter1d(hist, 1.0, mode="wrap")
    peak = int(hist.argmax())
    gradient = (peak + 0.5) * 180.0 / _BINS
    return (gradient + 90.0) % 180.0, float(hist[peak] / hist.mean())


def _angle_gap(first: float, second: float) -> float:
    gap = abs(first - second) % 180.0
    return min(gap, 180.0 - gap)


def _course_angle(
    angle: float,
    strength: float,
    area: float,
    edge: float,
    texture: float,
    kind: str,
    settings: RegionsSettings,
) -> float | None:
    """Near-horizontal top peak a large flat part keeps as its courses (#276).

    A wall's own strongest edges often run a little way off horizontal (the
    courses as the facade recedes) and just under ``direction``, because its
    pilasters and drainpipes vote the other way; dropping the peak then
    leaves the angle to the farthest-from-neighbours fallback. A part keeps
    its peak here only when it is hatched, large (``_COURSES_MIN_AREA_MM2``),
    not busy texture, not calm (its edge energy is at or above the calm
    threshold, so soft areas keep their shared #277 angle), and its peak is
    both clear enough (``_COURSES_MIN_STRENGTH``) and near-horizontal
    (``_COURSES_MAX_ANGLE_DEG``). Anything else returns ``None``.
    """
    if (
        kind != "hatch"
        or area < _COURSES_MIN_AREA_MM2
        or strength < _COURSES_MIN_STRENGTH
        or texture > settings.busy
        or edge < settings.smooth * _SMOOTH_EDGE_REF
        or _angle_gap(angle, 0.0) > _COURSES_MAX_ANGLE_DEG
    ):
        return None
    return angle


def _adjacency(parts: NDArray[np.intp], count: int) -> list[set[int]]:
    neighbours: list[set[int]] = [set() for _ in range(count)]
    for first, second in _neighbour_pairs(parts).tolist():
        neighbours[first].add(second)
        neighbours[second].add(first)
    return neighbours


def _describe_parts(
    grey: NDArray[np.float64],
    darkness: NDArray[np.float64],
    labels: tuple[NDArray[np.intp], NDArray[np.intp]],
    settings: RegionsSettings,
    depth: NDArray[np.float64] | None = None,
    skin: NDArray[np.bool_] | None = None,
) -> list[_Part]:
    """Measure each part and choose its kind and (when clear) its own direction."""
    elements, parts = labels
    blurred = ndimage.gaussian_filter(grey, _ORIENT_BLUR_MM * _GRID)
    gy, gx = np.gradient(blurred)
    bins = ((np.degrees(np.arctan2(gy, gx)) % 180.0) * _BINS / 180.0).astype(np.intp) % _BINS
    weight = np.hypot(gx, gy)
    fy, fx = np.gradient(ndimage.gaussian_filter(grey, _TEXTURE_BLUR_MM[0] * _GRID))
    texture = ndimage.gaussian_filter(np.hypot(fx, fy), _TEXTURE_BLUR_MM[1] * _GRID)
    texture /= float(np.median(texture)) + 1e-9

    element_dirs = {
        int(element): peak_direction(bins, weight, elements == element)
        for element in np.unique(elements)
    }
    described: list[_Part] = []
    for index, box in enumerate(ndimage.find_objects(parts + 1)):
        mask = parts[box] == index
        area = float(mask.sum()) / (_GRID * _GRID)
        tone = float(darkness[box][mask].mean())
        is_skin = bool(skin[box][mask].mean() > 0.5) if skin is not None else False
        element = int(np.bincount(elements[box][mask]).argmax())
        edge = float(weight[box][mask].mean()) if mask.any() else 0.0
        angle, strength = peak_direction(bins[box], weight[box], mask)
        texture_mean = float(texture[box][mask].mean()) if mask.any() else 0.0
        if tone >= settings.solid and area <= settings.solid_area:
            kind = "solid"
        elif tone < settings.blank:
            kind = "blank"
        elif settings.scribble and strength < settings.direction and texture_mean > settings.busy:
            kind = "scribble"
        else:
            kind = "hatch"
        if is_skin:
            kind = "hatch"
        own: float | None = angle
        peak_angle, peak_strength = element_dirs[element]
        if strength < settings.direction:
            own = peak_angle if peak_strength >= settings.direction else None
        if own is None:
            own = _course_angle(angle, strength, area, edge, texture_mean, kind, settings)
        described.append(
            _Part(
                box,
                area,
                tone,
                element,
                own,
                kind,
                edge,
                peak_angle if peak_strength >= 1.0 else None,
                depth=float(depth[box][mask].mean()) if depth is not None else 0.0,
                skin=is_skin,
            )
        )
    _group_smooth(described, _adjacency(parts, len(described)), settings)
    return described


def _is_calm(part: _Part, settings: RegionsSettings) -> bool:
    """Whether a hatched part has little enough edge energy to count as calm."""
    return part.skin or (
        settings.smooth > 0.0
        and part.kind == "hatch"
        and part.edge < settings.smooth * _SMOOTH_EDGE_REF
    )


def _group_smooth(
    described: list[_Part], neighbours: list[set[int]], settings: RegionsSettings
) -> None:
    """Group touching calm parts of similar tone into one shared area (#277).

    Sets ``smooth_group`` on every calm part; -1 stays for the rest. The
    grouping is by touching, so the disconnected pieces one Felzenszwalb
    label can have never join up across the picture.
    """
    count = len(described)
    if count == 0 or settings.smooth <= 0.0:
        return
    rows = []
    cols = []
    for index, part in enumerate(described):
        if not _is_calm(part, settings):
            continue
        for other in neighbours[index]:
            if (
                other > index
                and _is_calm(described[other], settings)
                and abs(described[other].tone - part.tone) < _SMOOTH_TONE_GAP
                and abs(described[other].depth - part.depth) < settings.depth_merge
            ):
                rows.append(index)
                cols.append(other)
    if not rows:
        for index, part in enumerate(described):
            if _is_calm(part, settings):
                part.smooth_group = index
        return
    links = sparse.coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(count, count))
    _, groups = csgraph.connected_components(links, directed=False)
    _label_smooth(described, settings, groups.tolist())


def _label_smooth(described: list[_Part], settings: RegionsSettings, groups: list[int]) -> None:
    """Assign calm group numbers 0 upward from a component label per part."""
    seen: dict[int, int] = {}
    for index, part in enumerate(described):
        if not _is_calm(part, settings):
            continue
        if groups[index] not in seen:
            seen[groups[index]] = len(seen)
        part.smooth_group = seen[groups[index]]


def _smooth_angle(described: list[_Part], members: list[int], neighbours: list[set[int]]) -> float:
    """One angle for a calm group: its clearest member's, else a calm neighbour's."""
    clear = [
        (described[i].area, angle) for i in members if (angle := described[i].angle) is not None
    ]
    if clear:
        return max(clear)[1]
    peaks = [
        (described[i].area, angle)
        for i in members
        if (angle := described[i].element_angle) is not None
    ]
    if peaks:
        return max(peaks)[1]
    member_set = set(members)
    outside = [
        (described[other].area, angle)
        for index in members
        for other in neighbours[index]
        if other not in member_set
        and described[other].kind == "hatch"
        and described[other].smooth_group < 0
        and (angle := described[other].angle) is not None
    ]
    if outside:
        return max(outside)[1]
    return _SMOOTH_DEFAULT_ANGLE


def assign_angles(
    described: list[_Part], neighbours: list[set[int]], depth_merge: float = 1.0
) -> None:
    """Give every part an angle; separate look-alike neighbours by direction.

    Calm parts (``smooth_group`` set, see :func:`_group_smooth`) are first
    given one angle per calm group, so a smooth area never breaks into
    patches with different directions (#277). The turn-apart pass below
    then leaves every calm part alone: a calm border is shown by tone steps
    (feature lines and band changes), not by a sudden change of direction.
    The exception is a depth step (#281): calm groups that touch (or are one
    part apart) and whose depths differ by ``depth_merge`` or more are turned
    apart, smaller group first,
    so a calm face does not run on into a calm background in one direction.
    """
    groups: dict[int, list[int]] = {}
    for index, part in enumerate(described):
        if part.smooth_group >= 0:
            groups.setdefault(part.smooth_group, []).append(index)
    for members in groups.values():
        angle = _smooth_angle(described, members, neighbours)
        for index in members:
            described[index].angle = angle
    _turn_calm_groups_apart(described, neighbours, groups, depth_merge)
    order = sorted(range(len(described)), key=lambda index: -described[index].area)
    for index in order:
        if described[index].angle is not None:
            continue
        calm_neighbours = {
            neighbour_angle
            for other in neighbours[index]
            if described[other].smooth_group >= 0
            and (neighbour_angle := described[other].angle) is not None
            and abs(described[other].tone - described[index].tone) < _SMOOTH_TONE_GAP
            and abs(described[other].depth - described[index].depth) < depth_merge
        }
        if described[index].kind == "hatch" and calm_neighbours:
            described[index].angle = min(calm_neighbours)
            continue
        taken = [
            taken_angle
            for other in neighbours[index]
            if described[other].kind == "hatch"
            and (taken_angle := described[other].angle) is not None
        ]
        described[index].angle = max(
            _CANDIDATES,
            key=lambda c: min([_angle_gap(c, t) for t in taken] or [90.0]),
        )
    for index in order:
        part = described[index]
        if part.kind != "hatch" or part.angle is None or part.smooth_group >= 0:
            continue
        for other in neighbours[index]:
            near = described[other]
            if (
                near.kind == "hatch"
                and near.smooth_group < 0
                and near.angle is not None
                and near.element != part.element
                and near.area < part.area
                and _angle_gap(part.angle, near.angle) < _SAME_ANGLE_DEG
                and abs(part.tone - near.tone) < _SAME_TONE
            ):
                near.angle = (near.angle + _TURN_DEG) % 180.0


def _turn_calm_groups_apart(
    described: list[_Part],
    neighbours: list[set[int]],
    groups: dict[int, list[int]],
    depth_merge: float,
) -> None:
    """Turn touching calm groups at different depths apart (see :func:`assign_angles`)."""
    area = {group: sum(described[i].area for i in members) for group, members in groups.items()}
    depth = {
        group: sum(described[i].depth * described[i].area for i in members) / max(area[group], 1e-9)
        for group, members in groups.items()
    }
    angle = {group: described[members[0]].angle for group, members in groups.items()}
    for group in sorted(groups, key=lambda g: -area[g]):
        # Touching, or one part apart: a soft depth ramp is often a thin part of its own.
        close = {n for i in groups[group] for n in neighbours[i]}
        close |= {far for n in close for far in neighbours[n]}
        nearby = {described[n].smooth_group for n in close} - {-1, group}
        for other in sorted(nearby):
            mine, theirs = angle[group], angle[other]
            if (
                area[other] < area[group]
                and abs(depth[other] - depth[group]) >= depth_merge
                and mine is not None
                and theirs is not None
                and _angle_gap(mine, theirs) < _SAME_ANGLE_DEG
            ):
                angle[other] = (theirs + _TURN_DEG) % 180.0
                for index in groups[other]:
                    described[index].angle = angle[other]


def hatch_in_mask(
    mask: NDArray[np.bool_],
    darkness: NDArray[np.float64],
    threshold: float,
    angle: float,
    spacing_px: float,
    phase: float = 0.0,
    min_run_mm: float = _MIN_RUN_MM,
) -> list[NDArray[np.float64]]:
    """Parallel lines at ``angle`` inside ``mask`` where darkness reaches ``threshold``.

    Returns (x, y) segments in the mask's pixel coordinates, alternate lines
    reversed.
    """
    rows, cols = np.nonzero(mask)
    if rows.size == 0:
        return []
    theta = math.radians(angle)
    dx, dy = math.cos(theta), math.sin(theta)
    nx, ny = -dy, dx
    corner_x = np.array([cols.min(), cols.max() + 1, cols.min(), cols.max() + 1], dtype=float)
    corner_y = np.array([rows.min(), rows.min(), rows.max() + 1, rows.max() + 1], dtype=float)
    across = corner_x * nx + corner_y * ny
    along = corner_x * dx + corner_y * dy
    first = math.floor((across.min() - phase) / spacing_px) * spacing_px + phase
    offsets = np.arange(first, across.max(), spacing_px)
    steps = np.arange(along.min(), along.max(), _SAMPLE_PX)
    if offsets.size == 0 or steps.size == 0:
        return []
    xs = steps[None, :] * dx + offsets[:, None] * nx
    ys = steps[None, :] * dy + offsets[:, None] * ny
    height, width = mask.shape
    xi = np.clip(np.rint(xs).astype(np.intp), 0, width - 1)
    yi = np.clip(np.rint(ys).astype(np.intp), 0, height - 1)
    inside = (xs >= 0) & (xs < width) & (ys >= 0) & (ys < height)
    on = inside & mask[yi, xi] & (darkness[yi, xi] >= threshold)
    gap = _MIN_GAP_MM * _GRID / _SAMPLE_PX
    shortest = min_run_mm * _GRID / _SAMPLE_PX
    segments: list[NDArray[np.float64]] = []
    for line in range(offsets.size):
        row = on[line]
        if not row.any():
            continue
        edges = np.diff(np.concatenate([[0], row.astype(np.int8), [0]]))
        runs: list[list[int]] = []
        for start, end in zip(
            np.flatnonzero(edges == 1).tolist(),
            (np.flatnonzero(edges == -1) - 1).tolist(),
            strict=True,
        ):
            if runs and start - runs[-1][1] < gap:
                runs[-1][1] = end
            else:
                runs.append([start, end])
        for start, end in runs:
            if end - start >= shortest:
                segment_xy = np.array(
                    [[xs[line, start], ys[line, start]], [xs[line, end], ys[line, end]]]
                )
                segments.append(segment_xy if line % 2 == 0 else segment_xy[::-1])
    return segments


def _covered(
    mask_shape: tuple[int, int], paths: list[NDArray[np.float64]], pen_px: float
) -> NDArray[np.bool_]:
    """Pen-wide raster of ``paths``: which pixels the pen would ink."""
    from PIL import Image, ImageDraw

    height, width = mask_shape
    canvas = Image.new("1", (width, height), 0)
    draw = ImageDraw.Draw(canvas)
    stroke_px = max(1, round(pen_px))
    for path in paths:
        if len(path) >= 2:
            draw.line(
                [(float(x), float(y)) for x, y in path],
                fill=1,
                width=stroke_px,
                joint="curve",
            )
    return np.asarray(canvas, dtype=bool)


def scribble_in_mask(
    mask: NDArray[np.bool_],
    darkness: NDArray[np.float64],
    ink_px: float,
    rng: np.random.Generator,
    inked: NDArray[np.float64] | None = None,
) -> list[NDArray[np.float64]]:
    """Loose looping strokes of about ``ink_px`` total length, kept inside ``mask``.

    Each stroke starts at a pixel picked by darkness squared and walks with a
    slowly drifting turn, choosing at every step the darkest of a few
    directions ahead (with a little noise); it turns back at the mask's edge.
    All strokes of the part walk at once. When ``inked`` is given (a 0 - 1
    weight per pixel that has already been drawn over), places it covers steer
    weaker, so a top-up walk goes where the paper is still bare.
    """
    if ink_px < 3.0 * _GRID:
        return []
    rows, cols = np.nonzero(mask)
    avoid = inked if inked is not None else np.zeros(mask.shape, dtype=np.float64)
    weights = darkness[rows, cols] ** 2 * (1.0 - 0.9 * avoid[rows, cols]) + 1e-6
    weights /= weights.sum()
    height, width = mask.shape
    step = _SCRIBBLE_STEP_MM * _GRID
    look = _SCRIBBLE_LOOK_MM * _GRID
    turns = np.asarray(_SCRIBBLE_TURNS)

    targets: list[float] = []
    while sum(targets) < ink_px:
        targets.append(min(ink_px - sum(targets), rng.uniform(*_SCRIBBLE_STROKE_MM) * _GRID))
    count = len(targets)
    remaining = np.asarray(targets)
    starts = rng.choice(rows.size, size=count, p=weights)
    x = cols[starts].astype(np.float64)
    y = rows[starts].astype(np.float64)
    heading = rng.uniform(0.0, 2.0 * math.pi, count)
    drift = np.zeros(count)
    stuck = np.zeros(count, dtype=np.intp)
    paths: list[list[tuple[float, float]]] = [[(x[k], y[k])] for k in range(count)]
    active = np.ones(count, dtype=bool)
    while active.any():
        live = np.flatnonzero(active)
        drift[live] = 0.85 * drift[live] + rng.normal(0.0, 0.12, live.size)
        candidates = (heading[live] + drift[live])[:, None] + turns[None, :]
        xi = np.rint(x[live, None] + look * np.cos(candidates)).astype(np.intp)
        yi = np.rint(y[live, None] + look * np.sin(candidates)).astype(np.intp)
        inside = (xi >= 0) & (xi < width) & (yi >= 0) & (yi < height)
        xc, yc = np.clip(xi, 0, width - 1), np.clip(yi, 0, height - 1)
        inside &= mask[yc, xc]
        values = np.where(
            inside, darkness[yc, xc] - _SCRIBBLE_AVOID * avoid[yc, xc], -1.0
        ) + rng.uniform(0.0, 0.25, inside.shape)
        moving = inside.any(axis=1)
        blocked = live[~moving]
        heading[blocked] += math.pi * rng.uniform(0.6, 1.4, blocked.size)
        drift[blocked] = 0.0
        stuck[blocked] += 1
        go = live[moving]
        heading[go] = candidates[moving, values[moving].argmax(axis=1)]
        x[go] += step * np.cos(heading[go])
        y[go] += step * np.sin(heading[go])
        remaining[go] -= step
        for k in go.tolist():
            paths[k].append((x[k], y[k]))
        active &= (remaining > 0.0) & (stuck < 20)
    return [np.asarray(path) for path in paths if len(path) > 2]


def with_angle_offset(
    settings: RegionsSettings, degrees: float, phase: float = 0.0
) -> RegionsSettings:
    """Return a copy with each part's hatch turned by ``degrees`` and lines shifted.

    Palette conversion passes ``index * PALETTE_ANGLE_STEP_DEG`` for the angle
    and a matching ``phase`` fraction of the spacing, so successive pens lay
    their hatch in different directions and, where the angle wraps back onto
    an earlier pen's, interleave between its lines instead of on top of them.
    Segmentation and the per-part directions are shared; only the drawing
    turns. ``degrees`` wraps modulo 180, so 180 restores the original angles.
    The input model is not mutated.

    Parameters
    ----------
    settings : RegionsSettings
        Original regions settings, typically from a preset.
    degrees : float
        Rotation in degrees to add to every part's hatch angle.
    phase : float
        Extra hatch-line phase as a fraction of the spacing, in [0, 1].

    Returns
    -------
    RegionsSettings
        A new settings model with rotated angles and all other fields unchanged.
    """
    updates: dict[str, object] = {"angle_offset": (settings.angle_offset + degrees) % 180.0}
    if phase:
        updates["phase"] = (settings.phase + phase) % 1.0
    return settings.model_copy(update=updates)


def _target_area(
    mask: NDArray[np.bool_],
    dark: NDArray[np.float64],
    angle: float,
    settings: RegionsSettings,
    spacing_px: float,
    pen_px: float,
) -> float:
    """Pixels of the part that the hatch the scribble replaces would cover."""
    phase = settings.phase * spacing_px
    target_paths: list[NDArray[np.float64]] = []
    layers = zip((0.0, 0.0, 90.0, 90.0), (0.0, 0.5, 0.0, 0.5), settings.levels, strict=True)
    for turn, shift, level in layers:
        target_paths += hatch_in_mask(
            mask, dark, level, (angle + turn) % 180.0, spacing_px, phase + shift * spacing_px
        )
    return float(_covered(mask.shape, target_paths, pen_px)[mask].sum())


def _scribble_to_area(
    mask: NDArray[np.bool_],
    dark: NDArray[np.float64],
    target_px: float,
    pen_px: float,
    rng: np.random.Generator,
) -> list[NDArray[np.float64]]:
    """Scribble strokes whose pen-wide covered area reaches ``target_px``.

    The first walk gets the length the area would need without crossings
    (``target / pen``); a looping walk covers less than that, so the drawing
    is rasterised and topped up until the covered area matches, steering the
    extra walks away from already inked pixels. A part too small or bright to
    top up keeps what it has.
    """
    if target_px <= 0.0:
        return []
    strokes = scribble_in_mask(mask, dark, target_px / pen_px, rng)
    inked = _covered(mask.shape, strokes, pen_px)
    covered = int((inked & mask).sum())
    for _ in range(_SCRIBBLE_ROUNDS):
        check_cancelled()
        if covered >= target_px:
            break
        missing = target_px - covered
        fresh = float((~inked & mask).sum())
        if fresh <= 1.0:
            break
        # Ink needed for the missing area: a fresh walk newly covers much
        # less than pen_px per pixel of length where it loops over itself,
        # so ask for twice the naive length and let the raster judge.
        extra = min(2.0 * missing / pen_px, fresh / pen_px * 2.0)
        if extra < 3.0 * _GRID:
            break
        top_up = scribble_in_mask(mask, dark, extra, rng, inked=inked.astype(np.float64))
        if not top_up:
            break
        strokes += top_up
        inked = _covered(mask.shape, strokes, pen_px)
        covered = int((inked & mask).sum())
    return strokes


def _hatch_phase(
    part: _Part, index: int, angle: float, spacing_px: float, picture_phase: float
) -> float:
    """Phase for :func:`hatch_in_mask` on the part's box, in grid pixels.

    An ordinary part gets its own phase from its index. A calm part (#277)
    gets ``picture_phase`` measured from the picture's origin, not its box's:
    ``hatch_in_mask`` lays lines out in the box's own coordinates, so the box
    corner's distance across the lines is taken off, and touching calm parts
    then draw on the same picture-wide tracks.
    """
    if part.smooth_group < 0:
        return (index * 0.37 % 1.0) * spacing_px + picture_phase
    theta = math.radians(angle)
    origin_x, origin_y = float(part.box[1].start or 0), float(part.box[0].start or 0)
    origin_across = -origin_x * math.sin(theta) + origin_y * math.cos(theta)
    return (picture_phase - origin_across) % spacing_px


def _hatch_paths(
    index: int,
    part: _Part,
    mask: NDArray[np.bool_],
    dark: NDArray[np.float64],
    angle: float,
    settings: RegionsSettings,
    spacing_px: float,
) -> list[NDArray[np.float64]]:
    """Draw the four hatch layers of a part: its angle, then the cross angle."""
    layers = zip((0.0, 0.0, 90.0, 90.0), (0.0, 0.5, 0.0, 0.5), settings.levels, strict=True)
    paths: list[NDArray[np.float64]] = []
    for turn, shift, level in layers:
        layer_angle = (angle + turn) % 180.0
        picture_phase = (settings.phase + shift) * spacing_px
        phase = _hatch_phase(part, index, layer_angle, spacing_px, picture_phase)
        paths += hatch_in_mask(mask, dark, level, layer_angle, spacing_px, phase)
    return paths


def _part_strokes(
    index: int,
    part: _Part,
    parts: NDArray[np.intp],
    darkness: NDArray[np.float64],
    settings: RegionsSettings,
    spacing_px: float,
    pen_px: float,
    rng: np.random.Generator,
    carved: NDArray[np.bool_] | None = None,
) -> list[NDArray[np.float64]]:
    """Strokes of one part, in grid (x, y) coordinates; ``carved`` pixels stay free."""
    box = part.box
    mask = parts[box] == index
    if carved is not None:
        mask &= ~carved[box]
    dark = darkness[box]
    angle = ((part.angle or 0.0) + settings.angle_offset) % 180.0
    local: list[NDArray[np.float64]] = []
    if part.kind == "solid":
        solid_phase = settings.phase * 0.9 * pen_px
        local = hatch_in_mask(mask, dark, 0.0, angle, 0.9 * pen_px, solid_phase, _SOLID_MIN_RUN_MM)
    elif part.kind == "hatch":
        local = _hatch_paths(index, part, mask, dark, angle, settings, spacing_px)
    elif part.kind == "scribble":
        target = _target_area(mask, dark, angle, settings, spacing_px, pen_px)
        local = _scribble_to_area(mask, dark, target, pen_px, rng)
    offset = np.array([box[1].start, box[0].start], dtype=np.float64)
    return [stroke + offset for stroke in local]


def _treatment_kind(part: _Part) -> str:
    """Kind a treatment is chosen by: a skin part is ``skin``, a calm part ``smooth``."""
    if part.skin:
        return "skin"
    if part.smooth_group >= 0:
        return "smooth"
    return "busy" if part.kind == "scribble" else part.kind


def _treatment_spec(settings: RegionsSettings, kind: str) -> str | None:
    """Treatment spec for ``kind``; ``busy`` and ``scribble`` name the same kind."""
    if kind in settings.treatments:
        return settings.treatments[kind]
    alias = {"busy": "scribble", "scribble": "busy"}.get(kind)
    return settings.treatments.get(alias) if alias else None


def _part_treatment_spec(settings: RegionsSettings, part: _Part) -> str | None:
    """Treatment spec for one part: explicit kind wins, then automatic texture style."""
    kind = _treatment_kind(part)
    spec = _treatment_spec(settings, kind)
    if kind == "skin":
        # Skin parts keep their calm own drawing unless skin=... is explicit;
        # auto_style must not turn them into stipple (#296/#304).
        return spec
    if spec is None and kind == "smooth":
        spec = _treatment_spec(settings, "hatch")
    if spec is None and settings.auto_style:
        spec = part.style
    return spec


def _parse_treatment_spec(spec: str) -> tuple[str, dict[str, object]]:
    """Split ``PFM[:PRESET][@key=value...]`` into the style id and its settings.

    Overrides are separated by ``@`` (``stipple@dot_density=2@seed=3``); commas
    also work in a project file or the library, but on the command line a
    comma starts the next treatment.
    """
    style, _, extra = spec.partition("@")
    overrides: dict[str, object] = {}
    if extra.strip():
        for entry in extra.replace(",", "@").split("@"):
            if not entry.strip():
                continue
            if "=" not in entry:
                raise ValueError(f"treatment overrides need key=value; got '{entry}' in '{spec}'")
            key, value = entry.split("=", 1)
            overrides[key.strip()] = value.strip()
    return style.strip(), overrides


def _resolve_treatment(spec: str) -> tuple[str, BaseModel]:
    """Resolve ``PFM[:PRESET]`` from a treatment spec to its type and settings."""
    from penpath.core.drawing.registry import get_pfm, list_pfms
    from penpath.presets.pfms import get_pfm_preset_by_id

    style, _ = _parse_treatment_spec(spec)
    if ":" in style:
        try:
            return get_pfm_preset_by_id(style)
        except ValueError as e:
            raise ValueError(f"treatment '{spec}': {e}") from e
    if style in list_pfms():
        _, model = get_pfm(style)
        return style, model()
    available = ", ".join(list_pfms())
    raise ValueError(
        f"treatment '{spec}': unknown PFM '{style}'. "
        f"Use a registered PFM or PFM:PRESET id: {available}"
    )


def _turn_for_pen(settings: BaseModel, degrees: float, phase: float) -> BaseModel:
    """Give a treatment style the palette pen's own turn and seed (#290).

    ``penpath convert`` turns each palette pen's regions hatch by ``degrees``
    and shifts it by ``phase`` (:func:`with_angle_offset`), so colour layers
    interleave. A treatment style is drawn by its own settings, so without
    this every pen would draw the same tracks there. ``hatch``,
    ``patch_hatch`` and ``flow_hatch`` are turned the same way convert turns
    them as top-level PFMs; any style with a ``seed`` gets a different seed
    per pen, so dots and random strokes land elsewhere for each colour. A
    single pen (no turn, no phase) is left unchanged.
    """
    if not degrees and not phase:
        return settings
    from penpath.core.drawing.pfm_flow_hatch import FlowHatchSettings
    from penpath.core.drawing.pfm_flow_hatch import with_angle_offset as flow_turn
    from penpath.core.drawing.pfm_hatch import HatchSettings
    from penpath.core.drawing.pfm_hatch import with_angle_offset as hatch_turn
    from penpath.core.drawing.pfm_patch_hatch import (
        PatchHatchSettings,
        with_layer_angle_offset,
    )

    if isinstance(settings, HatchSettings):
        settings = hatch_turn(settings, degrees)
    elif isinstance(settings, PatchHatchSettings):
        settings = with_layer_angle_offset(settings, degrees)
    elif isinstance(settings, FlowHatchSettings):
        settings = flow_turn(settings, degrees)
    seed = getattr(settings, "seed", None)
    if isinstance(seed, int):
        salt = round(degrees * 1000.0) + round(phase * 1_000_000.0)
        settings = settings.model_copy(update={"seed": seed + salt})
    return settings


def _draw_treatment(
    spec: str,
    working: Image.Image,
    pixels_per_mm: float,
    pen_width_mm: float,
    regions: RegionsSettings,
) -> list[LineString]:
    """Draw the whole image with one treatment style, in working-image pixels.

    The style is resolved like ``--pfm`` (a registered PFM or a
    ``PFM:PRESET`` id, with the ``@key=value`` overrides on top); the regions
    ``seed`` replaces its own seed when the spec sets none, and the palette
    pen's turn and phase (``angle_offset``, ``phase``) are passed on, see
    :func:`_turn_for_pen` (#290). A treatment that needs a
    depth map (``relief``, ``pen_and_ink``) is refused here: it would need the
    model's map, which ``regions`` cannot supply, and drawing it from the tone
    alone would silently change its meaning. ``colour=auto`` on a nested
    ``regions`` is refused by the settings validator, and every other
    ``colour``/``depth``/``skin`` path setting is passed through untouched.
    """
    from penpath.core.drawing.registry import get_pfm

    _, overrides = _parse_treatment_spec(spec)
    pfm_type, settings = _resolve_treatment(spec)
    if pfm_type == "regions":
        raise ValueError(f"treatment '{spec}': regions cannot treat its own parts")
    model_fields = type(settings).model_fields
    for key in overrides:
        if key not in model_fields:
            raise ValueError(
                f"treatment '{spec}': unknown setting '{key}' for {pfm_type}; "
                f"use one of {sorted(model_fields)}"
            )
    if (
        "depth" in model_fields
        and str(getattr(settings, "depth", ""))
        and not overrides.get("depth")
    ):
        raise ValueError(
            f"treatment '{spec}': {pfm_type} needs a depth map; "
            "pass depth=PATH in the treatment spec"
        )
    if pfm_type in ("relief", "pen_and_ink") and not overrides.get("depth"):
        raise ValueError(
            f"treatment '{spec}': {pfm_type} needs a depth map; "
            "pass depth=PATH in the treatment spec or choose another style"
        )
    if "seed" in model_fields and "seed" not in overrides and regions.seed is not None:
        settings = settings.model_copy(update={"seed": regions.seed})
    if overrides:
        from pydantic import ValidationError as _ValidationError

        try:
            settings = type(settings).model_validate({**settings.model_dump(), **overrides})
        except _ValidationError as e:
            raise ValueError(f"treatment '{spec}': {e}") from e
    if getattr(settings, "depth", None) == "auto":
        raise ValueError(
            f"treatment '{spec}': depth=auto is resolved by `penpath convert`; "
            "pass the depth map's path in the treatment spec"
        )
    if getattr(settings, "skin", None) == "auto":
        raise ValueError(
            f"treatment '{spec}': skin=auto is resolved by `penpath convert`; "
            "pass the skin mask's path in the treatment spec"
        )
    if getattr(settings, "colour", None) == "auto":
        settings = settings.model_copy(update={"colour": regions.colour})
    settings = _turn_for_pen(settings, regions.angle_offset, regions.phase)
    fn, _ = get_pfm(pfm_type)
    parameters = _inspect.signature(fn).parameters
    kwargs: dict[str, float] = {}
    if "pixels_per_mm" in parameters:
        kwargs["pixels_per_mm"] = pixels_per_mm
    if "pen_width_mm" in parameters:
        kwargs["pen_width_mm"] = pen_width_mm
    result: list[LineString] = fn(working, settings, **kwargs)
    return result


def _feature_lines(
    darkness: NDArray[np.float64], settings: RegionsSettings
) -> list[NDArray[np.float64]]:
    """XDoG feature lines as grid (x, y) polylines."""
    ink = xdog_mask(1.0 - darkness, _LINE_SCALE_MM * _GRID, settings.line_threshold, _LINE_WEAK)
    paths = [smooth_path(path) for path in join_lines(skeleton_paths(ink), _LINE_JOIN_MM * _GRID)]
    return [
        np.asarray(path)[:, ::-1]
        for path in paths
        if path_length(path) >= settings.line_min * _GRID
    ]


def _chroma(rgb: NDArray[np.float64]) -> NDArray[np.float64]:
    """Lab (a, b) of the colour photo on the grid, smoothed like the segmentation's input."""
    smooth = filters.gaussian(  # type: ignore[no-untyped-call]
        rgb, sigma=_SMOOTH_MM * _GRID, channel_axis=-1
    )
    return np.asarray(color.rgb2lab(smooth)[..., 1:], dtype=np.float64)


def _split_by_windows(
    parts: NDArray[np.intp], windows: list[Window]
) -> tuple[NDArray[np.intp], list[int]]:
    """Cut the parts along the windows' outlines (#278).

    A light pane can share a part with the wall around it; cut there, the
    glass is a part of its own and is hatched as a pane. Returns the new part
    map and, for each new part, the index of its window (-1 outside them).
    """
    if not windows:
        return parts, [-1] * (int(parts.max()) + 1)
    window_of = np.zeros(parts.shape, dtype=np.intp)
    for index, window in enumerate(windows):
        window_of[window.mask] = index + 1
    combined = parts * (len(windows) + 1) + window_of
    unique, inverse = np.unique(combined, return_inverse=True)
    pane_of = [int(code % (len(windows) + 1)) - 1 for code in unique.tolist()]
    return inverse.reshape(parts.shape).astype(np.intp), pane_of


def _polygons(geometry: Polygon | MultiPolygon) -> list[Polygon]:
    """Return the polygons of a shapely geometry (itself, its parts, or none)."""
    if isinstance(geometry, Polygon):
        return [] if geometry.is_empty else [geometry]
    if isinstance(geometry, MultiPolygon):
        return [part for part in geometry.geoms if not part.is_empty]
    return []


def _frame(
    window: NDArray[np.bool_], pen_width_mm: float, band_mm: float
) -> list[NDArray[np.float64]]:
    """Return the window's outline as a solid frame band, closed paths in grid (x, y).

    The band (``band_mm`` wide) is drawn as the outline plus inner outlines
    one pen width apart, so it plots solid like the frames in a hand-inked
    drawing (#302) instead of a single hairline; a band of 0 is one line.
    """
    contours = measure.find_contours(  # type: ignore[no-untyped-call]
        np.pad(window, 1).astype(np.float64), 0.5
    )
    frames: list[NDArray[np.float64]] = []
    for contour in contours:
        if path_length(contour) < _FRAME_MIN_MM * _GRID:
            continue
        # The pixel staircase smoothed round the loop, which stays closed.
        loop = ndimage.gaussian_filter1d(
            contour[:-1, ::-1] - 1.0, _FRAME_SMOOTH_MM * _GRID, axis=0, mode="wrap"
        )
        frames.append(np.vstack([loop, loop[:1]]))
        polygon = Polygon(loop)
        if not polygon.is_valid:
            polygon = polygon.buffer(0)
        bases = _polygons(polygon)
        distance = pen_width_mm * _GRID
        while distance < band_mm * _GRID:
            for base in bases:
                for part in _polygons(base.buffer(-distance)):
                    ring = np.asarray(part.exterior.coords, dtype=np.float64)
                    if path_length(ring) >= _FRAME_MIN_MM * _GRID:
                        frames.append(ring)
            distance += pen_width_mm * _GRID
    return frames


def _hatch_panes(described: list[_Part], pane_angles: list[float | None]) -> None:
    """Hatch the panes of a window across its bars (#278).

    Panes hatched along a bar would hide the gap or line that shows it, and
    the bars' texture would make them scribbled; they get one diagonal angle
    instead, the same for the whole window. ``pane_angles`` has the window's
    pane angle for each part inside a window, None for the others.
    """
    for part, angle in zip(described, pane_angles, strict=True):
        if angle is None or part.kind not in ("hatch", "scribble"):
            continue
        part.kind = "hatch"
        part.angle = angle


def _assign_auto_styles(
    settings: RegionsSettings,
    described: list[_Part],
    classes: list[str],
    rgb: NDArray[np.float64],
    parts: NDArray[np.intp],
) -> None:
    """Set each part's texture and automatic style, skipping skin-coloured faces."""
    skin_parts = _skin_part_flags(rgb, parts, len(described))
    for index, (part, texture) in enumerate(zip(described, classes, strict=True)):
        part.texture = texture
        style = style_for_texture(texture) if settings.auto_style else None
        if texture == "smooth" and skin_parts[index]:
            style = None
        # Stipple is a light, calm treatment: dark smooth parts keep the
        # normal regions hatch, so a navy shirt does not turn light grey.
        if texture == "smooth" and part.tone >= 0.35:
            style = None
        if part.kind not in {"hatch", "scribble"}:
            style = None
        part.style = style


def _skin_part_flags(
    rgb: NDArray[np.float64],
    parts: NDArray[np.intp],
    count: int,
) -> list[bool]:
    """Whether each part lies mostly inside a colour-detected skin mask."""
    from PIL import Image as PILImage

    from penpath.core.image.skin import skin_mask

    photo = PILImage.fromarray(np.clip(np.rint(rgb * 255.0), 0, 255).astype(np.uint8))
    mask = skin_mask(photo)
    flags: list[bool] = []
    for index in range(count):
        part_mask = parts == index
        flags.append(bool(part_mask.any() and mask[part_mask].mean() > 0.5))
    return flags


def _write_texture_debug(
    settings: RegionsSettings,
    described: list[_Part],
    classes: list[str],
    features: Sequence[object],
    parts: NDArray[np.intp],
    image: Image.Image,
) -> None:
    """Write the debug class map PNG and/or per-part CSV."""
    import csv as _csv

    from PIL import Image as PILImage

    if settings.debug_map:
        debug_path = Path(settings.debug_map)
        debug_path.parent.mkdir(parents=True, exist_ok=True)
        debug_rgb = texture_map_rgb(parts, classes)
        debug_image = PILImage.fromarray(debug_rgb).resize(
            (image.width, image.height), PILImage.Resampling.NEAREST
        )
        debug_image.save(debug_path)
    csv_path = settings.debug_csv
    if not csv_path and settings.debug_map:
        csv_path = str(Path(settings.debug_map).with_suffix(".csv"))
    if csv_path:
        target = Path(csv_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        rows = texture_csv_rows(classes, features, described)  # type: ignore[arg-type]
        with target.open("w", newline="", encoding="utf-8") as stream:
            writer = _csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def regions_strokes(
    image: Image.Image,
    settings: RegionsSettings,
    pixels_per_mm: float,
    pen_width_mm: float,
) -> list[LineString]:
    """Draw each part of the picture with its own line direction and treatment.

    Registered as the ``regions`` PFM (``--pfm regions``).

    Parameters
    ----------
    image : PIL.Image.Image
        Input image (any mode, converted to greyscale for tone).
    settings : RegionsSettings
        Algorithm configuration, in millimetres on paper. ``colour`` must be a
        file path or empty here; ``auto`` is resolved by ``penpath convert``.
    pixels_per_mm : float
        Working-image pixels per paper millimetre. Must be positive.
    pen_width_mm : float
        Pen tip width in millimetres. Must be positive; solid parts are filled
        at this spacing and hatch spacing never goes below twice it.

    Returns
    -------
    list[LineString]
        Strokes in working-image pixel coordinates (origin top-left). A blank
        image returns an empty list.

    Raises
    ------
    ValueError
        If ``pixels_per_mm`` or ``pen_width_mm`` is not a positive number, or
        ``colour`` is ``auto`` or cannot be read.
    penpath.core.image.depth.DepthMapError
        If ``depth`` is ``auto``, cannot be read or does not match the picture.
    """
    check_scale(pixels_per_mm, pen_width_mm)
    from PIL import Image as PILImage

    if image.width < 2 or image.height < 2:
        return []
    scale = _GRID / pixels_per_mm
    size = (max(2, round(image.width * scale)), max(2, round(image.height * scale)))
    grey_image = image.convert("L").resize(size, PILImage.Resampling.LANCZOS)
    darkness = darkness_map(grey_image)
    if float(darkness.max()) <= 1.0 / 255.0:
        return []
    grey = 1.0 - darkness
    rgb = load_colour(settings.colour, size) if settings.colour else np.dstack([grey] * 3)
    tone = ndimage.gaussian_filter(darkness, _TONE_BLUR_MM * _GRID)
    depth = load_region_depth(settings.depth, size) if settings.depth else None

    elements, parts = segment(rgb, settings, depth)
    bars: list[ThinLine] = []
    windows: list[Window] = []
    carved: NDArray[np.bool_] | None = None
    if settings.thin > 0.0:
        ab = _chroma(rgb) if settings.colour else None
        bars, windows = find_thin_lines(
            grey, elements, settings.thin * _GRID, settings.thin_contrast, _GRID, ab
        )
        if bars:
            carved = carve_mask(bars, grey.shape, max(pen_width_mm, _BAR_GAP_MM / 2.0) * _GRID)
        parts, pane_of = _split_by_windows(parts, windows)
    skin = None
    if settings.skin:
        from penpath.core.image.skin import load_skin

        skin = load_skin(settings.skin, size)
    described = _describe_parts(grey, tone, (elements, parts), settings, depth, skin)
    if settings.auto_style or settings.debug_map or settings.debug_csv:
        classes, features = classify_textures(
            grey,
            parts,
            [part.kind for part in described],
            angles=[part.angle for part in described],
            areas=[part.area for part in described],
        )
        _assign_auto_styles(settings, described, classes, rgb, parts)
        _write_texture_debug(settings, described, classes, features, parts, image)
    assign_angles(described, _adjacency(parts, len(described)), settings.depth_merge)
    if windows:
        _hatch_panes(described, [windows[k].angle if k >= 0 else None for k in pane_of])

    rng = np.random.default_rng(settings.seed)
    pen_px = pen_width_mm * _GRID
    spacing_px = max(2.0 * pen_px, settings.spacing * _GRID)
    paths: list[NDArray[np.float64]] = []
    for index, part in enumerate(described):
        check_cancelled()
        if _part_treatment_spec(settings, part) is not None:
            continue
        paths += _part_strokes(index, part, parts, tone, settings, spacing_px, pen_px, rng, carved)

    treated = _apply_treatments(
        image, settings, parts, described, pixels_per_mm, pen_width_mm, scale, carved
    )
    paths += treated
    paths += [np.array([bar.start, bar.end]) for bar in bars if not bar.light]
    if settings.frames:
        paths += [
            frame
            for window in windows
            for frame in _frame(window.mask, pen_width_mm, settings.frame_width)
        ]
    if settings.lines:
        paths += _feature_lines(tone, settings)

    limit = np.array([image.width - 1.0, image.height - 1.0])
    strokes: list[LineString] = []
    for path in paths:
        points = np.clip(np.asarray(path, dtype=np.float64) / scale, 0.0, limit)
        line = LineString(points).simplify(_SIMPLIFY_MM * pixels_per_mm)
        if isinstance(line, LineString) and line.length > 0.0:
            strokes.append(line)
    return strokes


def _apply_treatments(
    image: Image.Image,
    settings: RegionsSettings,
    parts: NDArray[np.intp],
    described: list[_Part],
    pixels_per_mm: float,
    pen_width_mm: float,
    scale: float,
    carved: NDArray[np.bool_] | None = None,
) -> list[NDArray[np.float64]]:
    """Strokes of the parts handed to another PFM, clipped at each part's border.

    A style runs once per kind it serves, on the whole working image, and is
    then clipped to that kind's parts with :func:`split_by_mask`; parts it
    treats get none of their own strokes. ``smooth`` (calm parts) wins over
    ``hatch`` when both are mapped. The style's strokes come in working-image
    pixels and are scaled to the regions grid (``scale``) before clipping,
    because the part mask is on the grid. Stipple dots are kept whole, in the
    part their centre falls in.
    """
    if not settings.treatments and not settings.auto_style:
        return []
    wanted: dict[str, list[int]] = {}
    for index, part in enumerate(described):
        spec = _part_treatment_spec(settings, part)
        if spec is not None:
            wanted.setdefault(spec, []).append(index)
    if not wanted:
        return []
    results: list[NDArray[np.float64]] = []
    for spec in sorted(wanted):
        check_cancelled()
        style, _ = _parse_treatment_spec(spec)
        treated = _draw_treatment(spec, image, pixels_per_mm, pen_width_mm, settings)
        union = np.isin(parts, wanted[spec])
        if carved is not None:
            union &= ~carved
        # The style draws in working-image pixels; the part mask is on the
        # finer regions grid, so scale every stroke to the grid before clipping.
        on_grid = [np.asarray(line.coords, dtype=np.float64) * scale for line in treated]
        if style == "stipple" or style.startswith("stipple:"):
            # Dots belong to the part their centre falls in; clipping a
            # dash at the border would cut it in half.
            for coords in on_grid:
                gx, gy = coords.mean(axis=0)
                row = min(max(round(float(gy)), 0), parts.shape[0] - 1)
                col = min(max(round(float(gx)), 0), parts.shape[1] - 1)
                if union[row, col]:
                    results.append(coords)
            continue
        lines = [LineString(coords) for coords in on_grid if len(coords) >= 2]
        results.extend(
            np.asarray(piece.coords, dtype=np.float64)
            for piece in split_by_mask(lines, union, keep_subject=True)
        )
    return results


__all__ = [
    "PALETTE_ANGLE_STEP_DEG",
    "RegionsSettings",
    "assign_angles",
    "hatch_in_mask",
    "load_colour",
    "load_region_depth",
    "peak_direction",
    "regions_strokes",
    "scribble_in_mask",
    "segment",
    "with_angle_offset",
]
