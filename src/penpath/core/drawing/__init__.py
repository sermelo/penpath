"""Drawing module for penpath - PFM implementations."""

from penpath.core.drawing.key_layer import key_layer_strokes
from penpath.core.drawing.outline import OutlineSettings, outline_strokes
from penpath.core.drawing.pfm_contour import ContourSettings, contour_strokes
from penpath.core.drawing.pfm_edge_sketch import EdgeSketchSettings, edge_sketch_strokes
from penpath.core.drawing.pfm_flow_hatch import FlowHatchSettings, flow_hatch_strokes
from penpath.core.drawing.pfm_hatch import (
    PALETTE_ANGLE_STEP_DEG,
    HatchSettings,
    hatch_strokes,
    with_angle_offset,
)
from penpath.core.drawing.pfm_patch_hatch import (
    PatchHatchSettings,
    patch_hatch_strokes,
    with_layer_angle_offset,
)
from penpath.core.drawing.pfm_pen_and_ink import PenAndInkSettings, pen_and_ink_strokes
from penpath.core.drawing.pfm_regions import RegionsSettings, regions_strokes
from penpath.core.drawing.pfm_regions import with_angle_offset as regions_with_angle_offset
from penpath.core.drawing.pfm_relief import ReliefSettings, relief_strokes
from penpath.core.drawing.pfm_sketch_lines import SketchLinesSettings, sketch_lines
from penpath.core.drawing.pfm_spiral import SpiralSettings, spiral_strokes
from penpath.core.drawing.pfm_squiggle import SquiggleSettings, squiggle_strokes
from penpath.core.drawing.pfm_stipple import StippleSettings, stipple
from penpath.core.drawing.pfm_triangles import TrianglesSettings, triangles_strokes
from penpath.core.drawing.pfm_tsp import TSPSettings, tsp_strokes
from penpath.core.drawing.pfm_wavefront import WavefrontSettings, wavefront_strokes
from penpath.core.drawing.registry import (
    PFMRegistry,
    get_pfm,
    get_pfm_description,
    get_registry,
    list_pfms,
    register_pfm,
)
from penpath.core.drawing.settings import PIXEL_SETTING_FIELDS, scale_pixel_settings
from penpath.core.drawing.settings_help import field_help

__all__ = [
    "PALETTE_ANGLE_STEP_DEG",
    "PIXEL_SETTING_FIELDS",
    "ContourSettings",
    "EdgeSketchSettings",
    "FlowHatchSettings",
    "HatchSettings",
    "OutlineSettings",
    "PFMRegistry",
    "PatchHatchSettings",
    "PenAndInkSettings",
    "RegionsSettings",
    "ReliefSettings",
    "SketchLinesSettings",
    "SpiralSettings",
    "SquiggleSettings",
    "StippleSettings",
    "TSPSettings",
    "TrianglesSettings",
    "WavefrontSettings",
    "contour_strokes",
    "edge_sketch_strokes",
    "field_help",
    "flow_hatch_strokes",
    "get_pfm",
    "get_pfm_description",
    "get_registry",
    "hatch_strokes",
    "key_layer_strokes",
    "list_pfms",
    "outline_strokes",
    "patch_hatch_strokes",
    "pen_and_ink_strokes",
    "regions_strokes",
    "regions_with_angle_offset",
    "register_pfm",
    "relief_strokes",
    "scale_pixel_settings",
    "sketch_lines",
    "spiral_strokes",
    "squiggle_strokes",
    "stipple",
    "triangles_strokes",
    "tsp_strokes",
    "wavefront_strokes",
    "with_angle_offset",
    "with_layer_angle_offset",
]
