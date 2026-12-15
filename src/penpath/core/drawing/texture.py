"""Texture features and automatic style choice for ``regions`` (#296).

Each part of the regions grid is measured with a small set of classical
texture features:

* structure-tensor coherence (how strongly lines have a local direction);
* orientation dispersion (how much that direction changes across the part:
  curved fur/water vs straight brick courses or planks);
* fine and coarse gradient energy (rough grain vs smoother tone);
* orientation-histogram peak strength (regular straight structure).

A small documented rule table maps those features to a texture class and then
to a treatment style. Explicit ``treatments`` always win over ``auto_style``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage  # type: ignore[import-untyped]

_GRID = 5.0
_ORIENT_BLUR_MM = 0.3
_TEXTURE_BLUR_MM = (0.15, 0.5)
_BINS = 36

TEXTURE_CLASSES = ("flow", "grain", "regular", "smooth", "detail")
"""Classes chosen by :func:`classify_textures`."""

TEXTURE_STYLES: dict[str, str] = {
    "flow": "flow_hatch",
    "grain": "stipple",
    "smooth": "stipple",
}
"""Default style for a detected texture; regular and detail keep their own
regions drawing (which already aligns hatch to straight courses)."""

TEXTURE_COLORS: dict[str, tuple[int, int, int]] = {
    "flow": (230, 80, 50),
    "grain": (240, 190, 40),
    "regular": (60, 130, 220),
    "smooth": (120, 190, 120),
    "detail": (60, 60, 60),
}


@dataclass(frozen=True)
class TextureFeatures:
    """Measurements of one part's texture."""

    coherence: float
    broad: float
    dispersion: float
    fine: float
    coarse: float
    edge: float
    peak: float


@dataclass(frozen=True)
class _Fields:
    blurred: NDArray[np.float64]
    coherence: NDArray[np.float64]
    broad: NDArray[np.float64]
    angle: NDArray[np.float64]
    weight: NDArray[np.float64]
    fine: NDArray[np.float64]
    coarse: NDArray[np.float64]
    bins: NDArray[np.intp]


def _fields(grey: NDArray[np.float64]) -> _Fields:
    blurred = ndimage.gaussian_filter(grey, _ORIENT_BLUR_MM * _GRID)
    gy, gx = np.gradient(blurred)
    weight = np.hypot(gx, gy)
    jxx = ndimage.gaussian_filter(gx * gx, 0.6 * _GRID)
    jyy = ndimage.gaussian_filter(gy * gy, 0.6 * _GRID)
    jxy = ndimage.gaussian_filter(gx * gy, 0.6 * _GRID)
    trace = jxx + jyy
    diff = np.hypot(jxx - jyy, 2.0 * jxy)
    coherence = np.where(trace > 1e-12, diff / np.maximum(trace, 1e-12), 0.0)
    bxx = ndimage.gaussian_filter(gx * gx, 1.5 * _GRID)
    byy = ndimage.gaussian_filter(gy * gy, 1.5 * _GRID)
    bxy = ndimage.gaussian_filter(gx * gy, 1.5 * _GRID)
    btrace = bxx + byy
    broad = np.where(
        btrace > 1e-12,
        np.hypot(bxx - byy, 2.0 * bxy) / np.maximum(btrace, 1e-12),
        0.0,
    )
    angle = np.arctan2(gy, gx)
    bins = ((np.degrees(angle) % 180.0) * _BINS / 180.0).astype(np.intp) % _BINS
    fy, fx = np.gradient(ndimage.gaussian_filter(grey, _TEXTURE_BLUR_MM[0] * _GRID))
    fine = ndimage.gaussian_filter(np.hypot(fx, fy), _TEXTURE_BLUR_MM[1] * _GRID)
    fine = fine / (float(np.median(fine)) + 1e-9)
    cy, cx = np.gradient(ndimage.gaussian_filter(grey, 0.8 * _GRID))
    coarse = np.hypot(cx, cy)
    return _Fields(blurred, coherence, broad, angle, weight, fine, coarse, bins)


def part_features(
    fields: _Fields,
    mask: NDArray[np.bool_],
    box: tuple[slice, slice],
) -> TextureFeatures:
    """Measure texture features of one part (mask and box on the grid)."""
    if not mask.any():
        return TextureFeatures(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0)
    coh = float(fields.coherence[box][mask].mean())
    broad = float(fields.broad[box][mask].mean())
    edge = float(fields.weight[box][mask].mean())
    fine = float(fields.fine[box][mask].mean())
    coarse = float(fields.coarse[box][mask].mean())
    angles = fields.angle[box][mask]
    weights = fields.weight[box][mask]
    total = float(weights.sum())
    dispersion = float(abs(np.sum(weights * np.exp(2j * angles))) / total) if total > 1e-12 else 0.0
    hist = np.bincount(fields.bins[box][mask], weights=weights, minlength=_BINS)
    hist = ndimage.gaussian_filter1d(hist, 1.0, mode="wrap")
    peak = float(hist.max() / hist.mean()) if hist.mean() > 1e-12 else 1.0
    return TextureFeatures(coh, broad, dispersion, fine, coarse, edge, peak)


def classify_part(
    features: TextureFeatures,
    kind: str,
    *,
    angle: float | None = None,
    area: float = 0.0,
    edge_ref: float = 0.012,
) -> str:
    """Rule table from measured features (and the existing kind) to a texture class."""
    if kind in {"solid", "blank"}:
        return "detail" if kind == "solid" else "smooth"
    if kind == "scribble":
        return "flow" if features.coherence >= 0.42 and features.broad >= 0.38 else "grain"
    if kind == "smooth" or features.edge < edge_ref or features.fine < 0.45:
        return "smooth"
    # A large flat part whose strongest direction is near horizontal keeps its
    # building courses (#276) as regular structure.
    if angle is not None and area >= 500.0:
        wrapped = abs(angle) % 180.0
        if min(wrapped, 180.0 - wrapped) <= 20.0:
            return "regular"
    if (
        features.peak >= 3.0
        or (features.dispersion >= 0.72 and features.peak >= 2.2)
        or (features.coherence >= 0.5 and features.peak >= 2.0 and features.fine < 1.5)
    ):
        return "regular"
    # Strong local direction that stays coherent at a broader scale and bends
    # across the part: fur, feathers, water. Short random needles and fine
    # grain lose coherence at the broader scale and fall through to grain.
    if features.coherence >= 0.42 and features.broad >= 0.38:
        return "flow"
    if features.fine >= 0.9 or features.broad < 0.38:
        return "grain"
    return "smooth"


def classify_textures(
    grey: NDArray[np.float64],
    parts: NDArray[np.intp],
    kinds: list[str],
    *,
    angles: list[float | None] | None = None,
    areas: list[float] | None = None,
    edge_ref: float = 0.012,
) -> tuple[list[str], list[TextureFeatures]]:
    """Classify every part in ``parts`` and return (classes, features)."""
    fields = _fields(grey)
    count = len(kinds)
    classes: list[str] = []
    features: list[TextureFeatures] = []
    for index, box in enumerate(ndimage.find_objects(parts + 1)):
        if index >= count or box is None:
            classes.append("smooth")
            features.append(TextureFeatures(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0))
            continue
        mask = parts[box] == index
        measured = part_features(fields, mask, box)
        features.append(measured)
        classes.append(
            classify_part(
                measured,
                kinds[index],
                angle=angles[index] if angles is not None and index < len(angles) else None,
                area=areas[index] if areas is not None and index < len(areas) else 0.0,
                edge_ref=edge_ref,
            )
        )
    return classes, features


def style_for_texture(texture: str) -> str | None:
    """Treatment style for a texture class, or None to keep the part's own drawing."""
    return TEXTURE_STYLES.get(texture)


def texture_map_rgb(parts: NDArray[np.intp], classes: list[str]) -> NDArray[np.uint8]:
    """Colour map of the grid parts by texture class (for debug output)."""
    out = np.full((*parts.shape, 3), 255, dtype=np.uint8)
    for index, texture in enumerate(classes):
        colour = TEXTURE_COLORS.get(texture, (200, 200, 200))
        out[parts == index] = colour
    return out


__all__ = [
    "TEXTURE_CLASSES",
    "TEXTURE_COLORS",
    "TEXTURE_STYLES",
    "TextureFeatures",
    "classify_part",
    "classify_textures",
    "part_features",
    "style_for_texture",
    "texture_csv_rows",
    "texture_map_rgb",
]


def texture_csv_rows(
    classes: list[str],
    features: list[TextureFeatures],
    described: list[object],
) -> list[dict[str, object]]:
    """Rows of per-part debug measurements (one dict per part)."""
    rows: list[dict[str, object]] = []
    for index, (texture, measured) in enumerate(zip(classes, features, strict=True)):
        part = described[index] if index < len(described) else None
        rows.append(
            {
                "part": index,
                "area_mm2": round(float(getattr(part, "area", 0.0)), 2),
                "tone": round(float(getattr(part, "tone", 0.0)), 4),
                "kind": str(getattr(part, "kind", "")),
                "texture": texture,
                "angle_deg": (
                    round(float(angle), 1)
                    if (angle := getattr(part, "angle", None)) is not None
                    else ""
                ),
                "coherence": round(measured.coherence, 4),
                "broad_coherence": round(measured.broad, 4),
                "dispersion": round(measured.dispersion, 4),
                "fine": round(measured.fine, 4),
                "coarse": round(measured.coarse, 4),
                "edge": round(measured.edge, 4),
                "peak": round(measured.peak, 4),
            }
        )
    return rows
