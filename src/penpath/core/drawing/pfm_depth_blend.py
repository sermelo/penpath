"""Depth Blend Hatch PFM: hatch a photo whose tone is blended with its depth.

A monocular depth map is useful not just as an on/off subject mask: after
local contrast, inversion and a global contrast stretch it becomes a soft
"ink weight" image, dark on the near subject and light on the far background.
Multiplying that weight into the photo's darkness in log space keeps the
photo's modelling where the subject is and quietly removes the background::

    merged = photo_darkness ** (1 - depth_blend) * depth_ink ** depth_blend

The merged image is then handed to an existing hatching PFM, so the same blend
works with straight cross-hatching or with the per-pixel property hatch. All
settings are serialisable; the image scale is passed in by the caller.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field, model_validator
from shapely import LineString

from penpath.core.drawing.pfm_hatch import PALETTE_ANGLE_STEP_DEG
from penpath.core.image.depth import load_depth
from penpath.core.image.filters import clahe, contrast

if TYPE_CHECKING:
    from PIL import Image


class DepthBlendSettings(BaseModel):
    """Settings for the Depth Blend Hatch PFM.

    Parameters
    ----------
    depth : str
        Depth map of the same photo (near = white); ``depth=auto`` is
        supported by ``penpath convert``. Empty means no depth: the photo is
        drawn unchanged by the blend. Default "".
    depth_clahe : float
        CLAHE clip limit applied to the depth map before inversion
        (0 - 1; 0 disables local contrast). Default 0.03.
    depth_contrast : float
        Global contrast factor on the inverted depth map (> 0). Values around
        1.5 - 2.0 give the clearest subject/background split. Default 1.5.
    depth_blend : float
        Weight of the depth ink in the geometric darkness blend (0 - 1);
        0 gives the photo alone, 1 the depth ink alone. Default 0.3.
    engine : str
        Hatching PFM that draws the merged image: ``hatch`` or
        ``property_hatch``. Default "property_hatch".
    style : str
        Qualified preset id for ``engine``, e.g. ``hatch:crosshatch`` or
        ``property_hatch:default``. Default "property_hatch:default".
    angle_offset : float
        Degrees added to the engine's hatching angles, in [-360, 360].
        ``penpath convert`` sets this for successive palette pens.
        Default 0.0.
    seed : int | None
        Passed to the engine when it has a ``seed`` field, so ``-s seed=42``
        gives repeatable plots. Default None.
    """

    depth: str = ""
    depth_clahe: float = Field(default=0.03, ge=0.0, le=1.0)
    depth_contrast: float = Field(default=1.5, gt=0.0)
    depth_blend: float = Field(default=0.3, ge=0.0, le=1.0)
    engine: Literal["hatch", "property_hatch"] = "property_hatch"
    style: str = "property_hatch:default"
    angle_offset: float = Field(default=0.0, ge=-360.0, le=360.0)
    seed: int | None = None

    @model_validator(mode="after")
    def _check_style(self) -> DepthBlendSettings:
        prefix, separator, _ = self.style.partition(":")
        if not separator or prefix != self.engine:
            raise ValueError(f"style '{self.style}' must be a qualified {self.engine}:PRESET id")
        return self


def _as_l_image(values: NDArray[np.float64], size: tuple[int, int]) -> Image.Image:
    """Build an 8-bit greyscale PIL image from floats in [0, 1]."""
    from PIL import Image

    pixels = np.clip(np.rint(values * 255.0), 0, 255).astype(np.uint8)
    return Image.fromarray(pixels.reshape(size[1], size[0]))


def _depth_ink_image(settings: DepthBlendSettings, size: tuple[int, int]) -> Image.Image:
    """Equalise, invert and contrast-stretch a depth map at its own resolution.

    Processing before resizing matters: equalising an upscaled depth map uses
    much larger tiles and changes where the subject/background split lands.
    """
    from PIL import Image as PILImage

    with PILImage.open(settings.depth) as opened:
        native_size = opened.size
    depth = load_depth(settings.depth, native_size)
    image = _as_l_image(depth, native_size)
    if settings.depth_clahe > 0.0:
        image = clahe(image, clip_limit=settings.depth_clahe, tiles=8)
    inverted = _as_l_image(1.0 - np.asarray(image, dtype=np.float64) / 255.0, native_size)
    stretched = contrast(inverted, factor=settings.depth_contrast)
    return stretched.resize(size, PILImage.Resampling.LANCZOS)


def merged_darkness(photo: Image.Image, settings: DepthBlendSettings) -> NDArray[np.float64]:
    """Return the blended darkness ``(height, width)`` for ``photo``.

    The photo is converted to luminance darkness; the depth map, if given,
    is locally equalised, inverted and contrast-stretched before the
    geometric blend. Without a depth map the photo's own darkness is kept.
    """
    photo_grey = np.asarray(photo.convert("L"), dtype=np.float64)
    photo_dark = 1.0 - photo_grey / 255.0
    if not settings.depth:
        return np.asarray(photo_dark, dtype=np.float64)

    ink = _depth_ink_image(settings, photo.size)
    ink_dark = 1.0 - np.asarray(ink, dtype=np.float64) / 255.0

    weight = settings.depth_blend
    merged = np.power(photo_dark, 1.0 - weight) * np.power(ink_dark, weight)
    return np.asarray(np.clip(merged, 0.0, 1.0), dtype=np.float64)


def _with_angle_offset(settings: BaseModel, degrees: float) -> BaseModel:
    """Rotate the engine's hatching angles by ``degrees``, wrapped to [-180, 180]."""
    if abs(degrees) < 1e-9:
        return settings
    field = "angles" if settings.__class__.__name__ == "HatchSettings" else "family_angles"
    angles = tuple(
        ((float(angle) + degrees + 180.0) % 360.0) - 180.0 for angle in getattr(settings, field)
    )
    return settings.model_copy(update={field: angles})


def depth_blend_hatch_strokes(
    image: Image.Image,
    settings: DepthBlendSettings,
    pixels_per_mm: float,
    pen_width_mm: float,
) -> list[LineString]:
    """Draw ``image`` through a depth-blended tone with the selected engine."""
    from penpath.core.drawing.registry import get_pfm
    from penpath.presets.pfms import get_pfm_preset_by_id

    merged = merged_darkness(image, settings)
    merged_image = _as_l_image(1.0 - merged, image.size)

    pfm_type, engine_settings = get_pfm_preset_by_id(settings.style)
    if pfm_type != settings.engine:
        raise ValueError(f"style '{settings.style}' selects {pfm_type}, not {settings.engine}")
    engine_settings = _with_angle_offset(engine_settings, settings.angle_offset)
    if settings.seed is not None and "seed" in type(engine_settings).model_fields:
        engine_settings = engine_settings.model_copy(update={"seed": settings.seed})
    fn, _ = get_pfm(pfm_type)
    return fn(
        merged_image,
        engine_settings,
        pixels_per_mm=pixels_per_mm,
        pen_width_mm=pen_width_mm,
    )


def depth_blend_with_angle_offset(settings: DepthBlendSettings, index: int) -> DepthBlendSettings:
    """Rotate a palette pen's depth-blend style by ``index`` steps."""
    return settings.model_copy(update={"angle_offset": index * PALETTE_ANGLE_STEP_DEG})


__all__ = [
    "DepthBlendSettings",
    "depth_blend_hatch_strokes",
    "depth_blend_with_angle_offset",
    "merged_darkness",
]
