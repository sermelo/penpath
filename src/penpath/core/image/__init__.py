"""Image loading and filtering for penpath."""

from penpath.core.image.background import (
    DEFAULT_BACKGROUND_THRESHOLD,
    BackgroundResult,
    background_mask,
    detect_paper_color,
    mask_background,
    remove_background,
)
from penpath.core.image.denoise import denoise, estimate_noise
from penpath.core.image.depth import DepthMapError, load_depth, subject_mask
from penpath.core.image.filters import (
    DitherMethod,
    GrayscaleMethod,
    auto_equalize,
    bilateral,
    box_blur,
    brightness,
    clahe,
    contrast,
    depth_fade,
    equalize,
    gamma,
    gaussian_blur,
    grayscale,
    indication,
    invert,
    kuwahara,
    posterize,
    soft_background,
    threshold,
    tone_range,
)
from penpath.core.image.kernel import kernel
from penpath.core.image.load import ImageLoadError, UnsupportedFormatError, load_image
from penpath.core.image.palette_order import is_near_black_pen, order_pens_for_drawing
from penpath.core.image.pipeline import (
    FilterPipeline,
    FilterStep,
    get_filter,
    list_filters,
)
from penpath.core.image.resolution import (
    MAX_WORKING_LONGEST_PX,
    MIN_WORKING_LONGEST_PX,
    WorkingResolution,
    apply_working_resolution,
    plan_working_resolution,
)
from penpath.core.image.saturation import adapt_saturation, boost_saturation
from penpath.core.image.separate import (
    PaletteMatch,
    PalettePenShare,
    palette_match,
    separate_palette,
)
from penpath.core.image.smooth import guided
from penpath.core.image.tone import channel_mix, curve, levels, shadows_highlights

__all__ = [
    "DEFAULT_BACKGROUND_THRESHOLD",
    "MAX_WORKING_LONGEST_PX",
    "MIN_WORKING_LONGEST_PX",
    "BackgroundResult",
    "DepthMapError",
    "DitherMethod",
    "FilterPipeline",
    "FilterStep",
    "GrayscaleMethod",
    "ImageLoadError",
    "PaletteMatch",
    "PalettePenShare",
    "UnsupportedFormatError",
    "WorkingResolution",
    "adapt_saturation",
    "apply_working_resolution",
    "auto_equalize",
    "background_mask",
    "bilateral",
    "boost_saturation",
    "box_blur",
    "brightness",
    "channel_mix",
    "clahe",
    "contrast",
    "curve",
    "denoise",
    "depth_fade",
    "detect_paper_color",
    "equalize",
    "estimate_noise",
    "gamma",
    "gaussian_blur",
    "get_filter",
    "grayscale",
    "guided",
    "indication",
    "invert",
    "is_near_black_pen",
    "kernel",
    "kuwahara",
    "levels",
    "list_filters",
    "load_depth",
    "load_image",
    "mask_background",
    "order_pens_for_drawing",
    "palette_match",
    "plan_working_resolution",
    "posterize",
    "remove_background",
    "separate_palette",
    "shadows_highlights",
    "soft_background",
    "subject_mask",
    "threshold",
    "tone_range",
]
