"""Image-to-plot-geometry conversion in core, independent of the CLI.

``draw_project`` runs the same pipeline as ``penpath convert`` and returns a
``Drawing`` that holds the pens, the optimised strokes and everything needed
to place them on the paper. ``Drawing.to_svg`` writes penpath's SVG, through
vpype when available or directly otherwise, so both export paths produce the
same bytes as before this module was extracted.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from pydantic import BaseModel
from shapely import LineString, Polygon

from penpath.core.cancel import Cancelled, cancel_scope, check_cancelled, is_cancelled
from penpath.core.coverage import (
    calibrate_darkness_scale,
    calibration_pixels_per_mm,
    cap_coverage,
    scale_darkness,
    tone_feedback,
)
from penpath.core.drawing.key_layer import key_layer_strokes
from penpath.core.drawing.pfm_contour import ContourSettings
from penpath.core.drawing.pfm_edge_sketch import EdgeSketchSettings
from penpath.core.drawing.pfm_flow_hatch import FlowHatchSettings
from penpath.core.drawing.pfm_flow_hatch import with_angle_offset as flow_with_angle_offset
from penpath.core.drawing.pfm_hatch import (
    PALETTE_ANGLE_STEP_DEG,
    HatchSettings,
    with_angle_offset,
)
from penpath.core.drawing.pfm_patch_hatch import PatchHatchSettings, with_layer_angle_offset
from penpath.core.drawing.pfm_pen_and_ink import PenAndInkSettings
from penpath.core.drawing.pfm_regions import RegionsSettings
from penpath.core.drawing.pfm_regions import with_angle_offset as regions_with_angle_offset
from penpath.core.drawing.pfm_relief import ReliefSettings
from penpath.core.drawing.pfm_sketch_lines import SketchLinesSettings
from penpath.core.drawing.pfm_spiral import SpiralSettings
from penpath.core.drawing.pfm_squiggle import SquiggleSettings
from penpath.core.drawing.pfm_triangles import TrianglesSettings
from penpath.core.drawing.pfm_tsp import TSPSettings
from penpath.core.drawing.pfm_wavefront import WavefrontSettings, with_start_offset
from penpath.core.drawing.registry import get_pfm
from penpath.core.drawing.tone_targets import pfm_tone_targets
from penpath.core.geometry.pipeline import optimize
from penpath.core.image.background import mask_background
from penpath.core.image.filters import auto_equalize
from penpath.core.image.load import flatten_alpha, load_image
from penpath.core.image.palette_order import is_near_black_pen, order_pens_for_drawing
from penpath.core.image.prepare import apply_filters
from penpath.core.image.resolution import (
    WorkingResolution,
    apply_working_resolution,
    plan_working_resolution,
)
from penpath.core.image.saturation import NO_BOOST_FACTOR, adapt_saturation, boost_saturation
from penpath.core.image.tone_levels import apply_tone_levels
from penpath.core.models import FitMode, Paper, Pen, Project
from penpath.core.output.svg import (
    ImagePlacement,
    export_pen_layers,
    fit_image_placement,
    write_penpath_svg,
)
from penpath.core.output.vpype import optimize_with_vpype
from penpath.core.styles import draw_styled_lines

if TYPE_CHECKING:
    from penpath.core.text import PlacedText


class Reporter(Protocol):
    """Progress reporting methods used by the conversion pipeline.

    The CLI's ``StageReporter`` satisfies this protocol structurally, so core
    never imports from ``penpath.cli``. A caller that wants no progress at all
    can pass ``None`` to :func:`draw_project` or :meth:`Drawing.to_svg`.
    """

    def start(self, name: str) -> None:
        """Begin a named stage."""
        ...

    def finish(self) -> None:
        """Report the current stage as finished."""
        ...

    def message(self, text: str, *, markup: bool = True, style: str | None = None) -> None:
        """Write one non-error message."""
        ...

    def set_total_stages(self, total: int) -> None:
        """Update the number of stages once optional stages are known."""
        ...

    def cancelled(self) -> bool:
        """Return True to stop the conversion (polled often: keep it cheap).

        The pipeline then raises :class:`~penpath.core.cancel.Cancelled` at
        the next stage boundary or loop check and writes no output. A
        reporter without this method never cancels.
        """
        ...


class _NullReporter:
    """Reporter that discards every message."""

    def start(self, name: str) -> None:
        """Begin a named stage without reporting it."""

    def finish(self) -> None:
        """Finish the current stage without reporting it."""

    def message(self, text: str, *, markup: bool = True, style: str | None = None) -> None:
        """Discard a message."""

    def set_total_stages(self, total: int) -> None:
        """Discard a stage count."""

    def cancelled(self) -> bool:
        """Never cancel."""
        return False


class _CheckedReporter:
    """Reporter wrapper that stops the run at stage boundaries when cancelled.

    ``start`` checks before a stage begins and ``finish`` after it ends, so a
    stop requested during a stage takes effect as soon as that stage's loops
    poll it or, at the latest, when the stage finishes.
    """

    def __init__(self, inner: Reporter) -> None:
        self._inner = inner

    def start(self, name: str) -> None:
        """Check for a stop, then begin a stage."""
        check_cancelled()
        self._inner.start(name)

    def finish(self) -> None:
        """Finish a stage, then check for a stop."""
        self._inner.finish()
        check_cancelled()

    def message(self, text: str, *, markup: bool = True, style: str | None = None) -> None:
        """Pass a message on."""
        self._inner.message(text, markup=markup, style=style)

    def set_total_stages(self, total: int) -> None:
        """Pass the stage count on."""
        self._inner.set_total_stages(total)

    def cancelled(self) -> bool:
        """Ask the wrapped reporter."""
        return is_cancelled()


_NULL_REPORTER = _NullReporter()


@dataclass
class Drawing:
    """Everything needed to reproduce a project's SVG.

    Attributes
    ----------
    paper : Paper
        Paper the drawing is placed on.
    pens : list[Pen]
        Pens in drawing order, including any appended key pen.
    strokes_by_pen : list[list[LineString]]
        Optimised strokes per pen, in drawing order, in working-image pixels.
    image_placement : ImagePlacement
        Rectangle occupied by the source image on the page, in millimetres.
    resolution : WorkingResolution
        Working resolution used by the drawing algorithms.
    fit_mode : FitMode
        Placement mode used for the image: ``fit``, ``fill`` or ``none``.
    clip_rect : ImagePlacement | None
        Rectangle the ink is clipped to for ``fill`` mode, else ``None``.
    source_size_px : tuple[int, int]
        Source image size in pixels.
    working_size_px : tuple[int, int]
        Working image size in pixels, matching ``strokes_by_pen`` coordinates.
    """

    paper: Paper
    pens: list[Pen]
    strokes_by_pen: list[list[LineString]]
    image_placement: ImagePlacement
    resolution: WorkingResolution
    fit_mode: FitMode
    clip_rect: ImagePlacement | None
    source_size_px: tuple[int, int]
    working_size_px: tuple[int, int]
    text_strokes_by_pen: list[list[LineString]] = field(default_factory=list)

    def to_svg(
        self,
        path: str | Path,
        *,
        use_vpype: bool = True,
        vpype_path: str = "vpype",
        reporter: Reporter | None = None,
    ) -> Path:
        """Write this drawing to an SVG and return the path written.

        vpype optimises geometry one pen at a time when available; penpath
        writes the final SVG on both paths, so the millimetre layout and the
        metadata are identical. A drawing with no strokes writes a blank page
        of the paper's size, so the file named in the CLI's message exists.

        Parameters
        ----------
        path : str | Path
            Output SVG file path.
        use_vpype : bool, optional
            Ask vpype to optimise each pen's geometry. Defaults to True.
        vpype_path : str, optional
            Path to the vpype executable. Defaults to ``"vpype"``.
        reporter : Reporter | None, optional
            Progress reporter. ``None`` discards progress messages.

        Returns
        -------
        Path
            The output path written.

        Raises
        ------
        Cancelled
            If the reporter's ``cancelled()`` returned True. The SVG is then
            not written (an existing file at ``path`` is left as it was).
        """
        with cancel_scope(reporter):
            return self._to_svg(Path(path), use_vpype, vpype_path, reporter)

    def _to_svg(
        self, output_path: Path, use_vpype: bool, vpype_path: str, reporter: Reporter | None
    ) -> Path:
        """Write the SVG; :meth:`to_svg` sets up cancellation around it."""
        check_cancelled()
        text_by_pen = self._aligned_text()
        if not any(self.strokes_by_pen) and not any(text_by_pen):
            write_penpath_svg(
                [[] for _ in self.pens],
                self.paper,
                self.pens,
                output_path,
                self.image_placement,
                self.resolution,
                self.fit_mode,
            )
            return output_path

        report = _CheckedReporter(reporter if reporter is not None else _NULL_REPORTER)
        report.start("Exporting SVG")
        if use_vpype and any(self.strokes_by_pen):
            try:
                strokes_mm_by_pen = optimize_with_vpype(
                    self.strokes_by_pen,
                    self.paper,
                    self.pens,
                    vpype_path,
                    self.image_placement,
                    self.working_size_px,
                    self.clip_rect,
                )
                check_cancelled()
                write_penpath_svg(
                    [
                        [LineString(stroke.polyline) for stroke in strokes] + list(extra)
                        for strokes, extra in zip(strokes_mm_by_pen, text_by_pen, strict=True)
                    ],
                    self.paper,
                    self.pens,
                    output_path,
                    self.image_placement,
                    self.resolution,
                    self.fit_mode,
                    self.clip_rect,
                )
            except FileNotFoundError:
                report.message(
                    "vpype not found, falling back to direct SVG export "
                    "(install it with: pip install vpype)",
                    style="yellow",
                    markup=False,
                )
                export_pen_layers(
                    self.strokes_by_pen,
                    self.paper,
                    self.pens,
                    output_path,
                    self.image_placement,
                    self.working_size_px,
                    self.resolution,
                    self.fit_mode,
                    self.clip_rect,
                    extra_mm_by_pen=text_by_pen,
                )
        else:
            export_pen_layers(
                self.strokes_by_pen,
                self.paper,
                self.pens,
                output_path,
                self.image_placement,
                self.working_size_px,
                self.resolution,
                self.fit_mode,
                self.clip_rect,
                extra_mm_by_pen=text_by_pen,
            )
        report.finish()
        return output_path

    def ink_box_mm(self) -> tuple[float, float, float, float] | None:
        """Box round the picture's strokes (not the texts) in paper millimetres."""
        return _drawing_bounds_mm(self.strokes_by_pen, self)

    def _aligned_text(self) -> list[list[LineString]]:
        """Text strokes in paper millimetres, one list per pen."""
        if not self.text_strokes_by_pen:
            return [[] for _ in self.pens]
        if len(self.text_strokes_by_pen) != len(self.pens):
            raise ValueError("text_strokes_by_pen must have one entry per pen")
        return self.text_strokes_by_pen


_CALIBRATED_SETTINGS = (
    HatchSettings,
    PatchHatchSettings,
    FlowHatchSettings,
    SquiggleSettings,
    SpiralSettings,
    WavefrontSettings,
)
"""Algorithms whose regular structure is thinned by calibration, not by stroke removal."""

_CALIBRATIONS: dict[tuple[str, ...], float] = {}
"""Darkness scales already found by :func:`_draw_capped`, by calibration key."""
_MAX_CALIBRATIONS = 512


def _calibration_key(
    draw: Callable[..., list[LineString]],
    settings: BaseModel,
    style: object,
    outline_method: str,
) -> tuple[str, ...]:
    """Name what a calibration patch depends on besides scale, pen width and cap.

    A hatch direction and its opposite are the same direction, so Flow Hatch
    angles count modulo 180 degrees: twelve palette pens 30 degrees apart need
    six calibrations.
    """
    if isinstance(settings, FlowHatchSettings):
        settings = settings.model_copy(update={"default_angle": settings.default_angle % 180.0})
    return (
        f"{draw.__module__}.{draw.__qualname__}",
        type(settings).__name__,
        repr(settings),
        repr(style),
        outline_method,
    )


def _draw_with(
    image: Image.Image,
    *,
    pfm_fn: Callable[..., list[LineString]],
    settings: object,
    style: object,
    kwargs: dict[str, object],
    outline_method: Literal["canny", "fdog"] = "canny",
) -> list[LineString]:
    """Run one PFM (with its style) on ``image``; used as a bound draw function."""
    # Coverage calibration and tone feedback call this several times per pen,
    # so checking here also stops between those passes.
    check_cancelled()
    return draw_styled_lines(image, pfm_fn, settings, style, kwargs, outline_method)  # type: ignore[arg-type]


def _draw_capped(
    image: Image.Image,
    draw: Callable[[Image.Image], list[LineString]],
    max_coverage: float,
    pixels_per_mm: float,
    pen_width_mm: float,
    calibrate: bool,
    feedback_passes: int = 0,
    draw_at: Callable[[float], Callable[[Image.Image], list[LineString]]] | None = None,
    calibration_key: tuple[str, ...] | None = None,
) -> list[LineString]:
    """Draw ``image`` so black covers at most ``max_coverage`` of the paper.

    ``draw_at(pixels_per_mm)`` gives ``draw`` bound to another scale; with it
    a tiny picture on large paper is calibrated at a raised scale
    (:func:`penpath.core.coverage.calibration_pixels_per_mm`, #401).

    ``calibration_key`` names everything ``draw`` is bound to. The calibration
    draws a plain patch, never the image, so equal keys share one result.

    With ``feedback_passes`` the image is first corrected so the real ink
    follows its tone (:func:`penpath.core.coverage.tone_feedback`), after the
    calibration and before the final draw. The correction starts from the
    calibrated image but aims at the uncalibrated tone.

    With ``calibrate`` (algorithms with a regular line structure), a darkness
    scale is first found on a black test patch and the image is scaled by
    it, so the structure thins evenly. Then the latest strokes are removed
    wherever the real coverage still exceeds the cap; for calibrated
    algorithms only beyond a 10-point margin, so their regular lines do not
    break into dashes (see :mod:`penpath.core.coverage`).
    """
    if max_coverage >= 1.0:
        if feedback_passes > 0:
            image = tone_feedback(image, draw, pixels_per_mm, pen_width_mm, feedback_passes)
        return draw(image)
    original = image
    # A blank picture (a palette pen with nothing to draw) stays blank at any
    # scale, so there is nothing to calibrate.
    if calibrate and np.asarray(image.convert("L")).min() < 255:
        scale_ppm = calibration_pixels_per_mm(pixels_per_mm) if draw_at else pixels_per_mm
        patch_draw = draw_at(scale_ppm) if draw_at and scale_ppm != pixels_per_mm else draw
        key = calibration_key and (
            *calibration_key,
            repr((max_coverage, scale_ppm, pen_width_mm)),
        )
        known = _CALIBRATIONS.get(key) if key else None
        if known is None:
            scale = calibrate_darkness_scale(patch_draw, max_coverage, scale_ppm, pen_width_mm)
            if key:
                if len(_CALIBRATIONS) >= _MAX_CALIBRATIONS:
                    _CALIBRATIONS.clear()
                _CALIBRATIONS[key] = scale
        else:
            scale = known
        if scale < 1.0:
            image = scale_darkness(image, scale)
    if feedback_passes > 0:
        # Start from the calibrated image but aim at the real tone: the
        # calibration lightens mid tones as much as black.
        image = tone_feedback(
            image, draw, pixels_per_mm, pen_width_mm, feedback_passes, target=original
        )
    lines = draw(image)
    # Calibrated algorithms already thin their structure evenly; removing
    # pieces of their regular lines leaves visible dashes, so the safety pass
    # only steps in when they are clearly (10 points) over the cap.
    limit = min(1.0, max_coverage + 0.1) if calibrate else max_coverage
    return cap_coverage(lines, (image.height, image.width), pixels_per_mm, pen_width_mm, limit)


@dataclass(frozen=True)
class _PipelineFlags:
    """Mode switches derived from the project before the optional stages run."""

    use_palette: bool
    use_background: bool
    saturation_active: bool
    use_key_layer: bool


@dataclass(frozen=True)
class _ImageSetup:
    """Working image and placement derived from the loaded source image."""

    working_image: Image.Image
    source_size_px: tuple[int, int]
    working_size_px: tuple[int, int]
    image_placement: ImagePlacement
    clip_rect: ImagePlacement | None
    resolution: WorkingResolution
    fit_mode: FitMode


@dataclass(frozen=True)
class _PFMPlan:
    """Drawing function and settings shared by every pen in a project."""

    draw: Callable[..., list[LineString]]
    settings: BaseModel


def _pipeline_flags(project: Project) -> _PipelineFlags:
    """Resolve the mode switches that decide which optional stages run."""
    use_palette = len(project.palette) > 1
    background = project.image.background
    key_layer = project.image.key_layer
    return _PipelineFlags(
        use_palette=use_palette,
        use_background=background if background is not None else use_palette,
        saturation_active=use_palette
        and (project.image.saturation != NO_BOOST_FACTOR or project.image.palette_adapt),
        use_key_layer=key_layer if key_layer is not None else use_palette,
    )


def _remove_background(
    image: Image.Image, subject: Literal["people", "any"], report: Reporter
) -> Image.Image:
    """Cut the subject out with the local model; the background becomes transparent."""
    from penpath.core.image.cutout import MODELS, apply_mask, subject_mask

    report.message(f"Removing the background with {MODELS[subject].file.name}")
    return apply_mask(image, subject_mask(image, subject))


def _upscale(
    image: Image.Image, project: Project, max_resolution_px: int | None, report: Reporter
) -> Image.Image:
    """Enlarge the photo 4x with the local model (``auto``: only when it is too small)."""
    from penpath.core.image.upscale import SCALE, UPSCALE_MODEL, upscale

    width, height = image.size
    if project.image.upscale == "auto":
        plan = plan_working_resolution(
            image.size,
            project.paper,
            project.palette[0].width_mm,
            max_longest_px=max_resolution_px,
        )
        if max(width, height) >= plan.working_px:
            report.message(
                f"Not upscaling: the photo ({width}x{height} px) is already at least "
                f"the working resolution ({plan.working_px} px)"
            )
            return image
    report.message(f"Upscaling {width}x{height} px {SCALE}x with {UPSCALE_MODEL.name}")
    return upscale(image)


def _prepare_image(
    project: Project,
    flags: _PipelineFlags,
    report: Reporter,
    max_resolution_px: int | None,
    no_downscale: bool,
) -> _ImageSetup:
    """Load the image, plan its resolution and downscale when needed."""
    # Placement is derived from the source size so the drawing rectangle does
    # not move when the working image is downscaled.
    report.start("Loading image")
    image = load_image(project.image.path, auto_orient=project.image.auto_orient)
    # Placement follows the photo as loaded, so upscaling never changes the
    # drawing's size on paper (with fit=none it is the photo's size at its DPI).
    placement_size_px = image.size
    if project.image.upscale is not None:
        image = _upscale(image, project, max_resolution_px, report)
    if project.image.remove_background is not None:
        image = _remove_background(image, project.image.remove_background, report)
    image = flatten_alpha(image)
    source_size_px = image.size
    origin_x_mm, origin_y_mm = project.paper.drawable_origin_mm
    fit_mode = project.paper.fit
    image_placement = fit_image_placement(
        image_size_px=placement_size_px,
        area_width_mm=project.paper.drawable_width_mm,
        area_height_mm=project.paper.drawable_height_mm,
        image_dpi=project.image.dpi,
        offset_x_mm=origin_x_mm,
        offset_y_mm=origin_y_mm,
        mode=fit_mode,
    )
    clip_rect = (
        ImagePlacement(
            origin_x_mm,
            origin_y_mm,
            project.paper.drawable_width_mm,
            project.paper.drawable_height_mm,
        )
        if fit_mode == "fill"
        else None
    )
    resolution = plan_working_resolution(
        source_size_px,
        project.paper,
        project.palette[0].width_mm,
        max_longest_px=max_resolution_px,
    )
    if no_downscale:
        resolution = replace(resolution, target_size_px=source_size_px, scale=1.0)
    downscaling = resolution.target_size_px != source_size_px
    report.set_total_stages(
        5
        + int(downscaling)
        + int(flags.use_background)
        + int(flags.saturation_active)
        + int(flags.use_key_layer)
    )
    report.finish()

    working_width, working_height = resolution.target_size_px
    report.message(
        f"Working resolution: {working_width}x{working_height} px "
        f"(source {source_size_px[0]}x{source_size_px[1]} px, scale {resolution.scale:.3f})"
    )

    if downscaling:
        report.start("Downscaling image")
    working_image = apply_working_resolution(image, resolution)
    if downscaling:
        report.finish()
    return _ImageSetup(
        working_image=working_image,
        source_size_px=source_size_px,
        working_size_px=working_image.size,
        image_placement=image_placement,
        clip_rect=clip_rect,
        resolution=resolution,
        fit_mode=fit_mode,
    )


def _is_green_pen(pen: Pen) -> bool:
    """Whether a pen's colour is clearly green (for foliage protection)."""
    from PIL import ImageColor

    try:
        red, green, blue = ImageColor.getrgb(pen.color)[:3]
    except ValueError:
        return False
    return green > red * 1.15 and green > blue * 1.05


def _portrait_skin_mask(image: Image.Image) -> NDArray[np.bool_] | None:
    """Skin mask of the working image when it has enough skin for portrait key edges."""
    from penpath.core.image.skin import skin_mask

    mask = skin_mask(image)
    return mask if mask.any() and mask.mean() >= 0.004 else None


def _apply_passes(
    image: Image.Image,
    project: Project,
    pens: list[Pen],
    flags: _PipelineFlags,
    report: Reporter,
    pixels_per_mm: float | None = None,
) -> tuple[Image.Image, list[LineString], NDArray[np.bool_] | None]:
    """Equalize, mask, boost saturation and trace key edges before separation."""
    working_image = image
    # Auto levels run once on the whole working image, before separation, so
    # every palette channel shares one luminance range and explicit -f filters
    # keep their current meaning.
    if project.image.auto_equalize:
        working_image = auto_equalize(working_image, project.image.auto_levels_clip)

    portrait_skin = _portrait_skin_mask(working_image) if flags.use_palette else None
    protect: NDArray[np.bool_] | None = None
    if flags.use_palette:
        # In palette mode keep skin and green foliage out of the paper mask so
        # masking cannot punch white holes in faces or a lit tree.
        from skimage.color import rgb2lab

        rgb = np.asarray(working_image.convert("RGB"), dtype=np.float64) / 255.0
        lab = rgb2lab(rgb)
        chroma = np.hypot(lab[..., 1], lab[..., 2])
        greenish = (chroma >= 12.0) & (lab[..., 1] < -4.0) & (lab[..., 2] > 0.0)
        protected = np.zeros(lab.shape[:2], dtype=bool)
        if portrait_skin is not None:
            protected |= portrait_skin
        if any(_is_green_pen(pen) for pen in pens):
            protected |= greenish
        if protected.any():
            protect = protected

    if flags.use_background:
        report.start("Masking paper background")
        masked = mask_background(
            working_image,
            threshold=project.image.background_threshold,
            method=project.image.background_method,
            protect=protect,
        )
        working_image = masked.image
        report.finish()
        report.message(
            f"Paper colour: {masked.paper_color} ({project.image.background_method} method); "
            f"masked {masked.masked_percent:.1f}% of pixels as no ink"
        )

    # Chroma boost runs on the masked working image. A single pen has no colour
    # decision to make, so both paths are silent no-ops there.
    if flags.saturation_active:
        if project.image.saturation != NO_BOOST_FACTOR:
            factor = project.image.saturation
            report.start("Boosting saturation")
            working_image = boost_saturation(working_image, factor)
            report.finish()
            mode = "manual"
        else:
            report.start("Adapting saturation to palette")
            factor = adapt_saturation(working_image, pens)
            report.finish()
            if factor != NO_BOOST_FACTOR:
                working_image = boost_saturation(working_image, factor)
            mode = "palette-adapted"
        report.message(f"Saturation factor: {factor:.2f} ({mode})")

    # The key pass traces the working colour image once, before separation, so
    # it sees the same masking and chroma boost as the palette channels.
    key_lines: list[LineString] = []
    if flags.use_key_layer:
        report.start("Tracing key edges")
        skin = portrait_skin
        if skin is not None:
            key_lines = key_layer_strokes(
                working_image,
                project.image.outline_method,
                smooth=True,
                pixels_per_mm=pixels_per_mm,
                skin=skin,
            )
            report.message(
                f"Key layer: portrait skin features + outside outline ({len(key_lines)} strokes)"
            )
        else:
            key_lines = key_layer_strokes(working_image, project.image.outline_method)
            report.message(f"Key layer: outline pass ({len(key_lines)} strokes)")
        report.finish()
    return working_image, key_lines, portrait_skin


def _separate_and_filter(
    working_image: Image.Image,
    pens: list[Pen],
    project: Project,
    report: Reporter,
    skin: NDArray[np.bool_] | None = None,
    pixels_per_mm: float | None = None,
) -> list[Image.Image]:
    """Split by pen and run the ``-f`` filters (see :func:`apply_filters`)."""
    report.start("Applying filters")
    filtered = apply_filters(
        working_image,
        project.image.filters,
        pens=pens,
        palette_split=project.image.palette_split,
        skin=skin,
        pixels_per_mm=pixels_per_mm,
        message=report.message,
    )
    report.finish()
    return filtered


AUTO_DEPTH = "auto"
"""``depth=auto`` in a filter or PFM setting: make the depth map with the model.

``skin=auto`` in a PFM setting uses the same word: find skin by colour, and
``colour=auto`` (``regions``) the source photo in colour."""


def _resolve_auto_depth(project: Project, report: Reporter) -> Project:
    """Replace ``depth=auto`` in filters and PFM settings by a generated depth map.

    The map is made once from the source image (as loaded, EXIF-oriented) with
    :func:`penpath.core.image.depth_model.auto_depth_path` and cached, so every
    filter, pen and later run share it. Projects without ``auto`` are returned
    unchanged.
    """
    steps = [
        step
        for step in project.image.filters.steps
        if step.enabled and step.kwargs.get("depth") == AUTO_DEPTH
    ]
    settings = project.pfm.settings
    pfm_auto = getattr(settings, "depth", None) == AUTO_DEPTH
    if not steps and not pfm_auto:
        return project
    from penpath.core.image.depth_model import auto_depth_path

    # Messages, not a stage: the stage count is planned later from the image.
    report.message("Estimating depth (the first run downloads a 99 MB model)")
    image = load_image(project.image.path, auto_orient=project.image.auto_orient)
    path = str(auto_depth_path(project.image.path, image))
    report.message(f"Depth map: {path}")
    resolved = project.model_copy(deep=True)
    for step in resolved.image.filters.steps:
        if step.enabled and step.kwargs.get("depth") == AUTO_DEPTH:
            step.kwargs["depth"] = path
    if pfm_auto:
        resolved.pfm = resolved.pfm.model_copy(
            update={"settings": settings.model_copy(update={"depth": path})}
        )
    return resolved


def _resolve_auto_skin(project: Project, report: Reporter) -> Project:
    """Replace ``skin=auto`` (image option or PFM setting) by a cached skin mask.

    The mask is found by colour (:func:`penpath.core.image.skin.skin_mask`, no
    model) before the image is turned grey, and cached like the depth map.
    """
    settings = project.pfm.settings
    image_auto = project.image.skin == AUTO_DEPTH
    pfm_auto = getattr(settings, "skin", None) == AUTO_DEPTH
    if not image_auto and not pfm_auto:
        return project
    from penpath.core.image.skin import auto_skin_path

    image = load_image(project.image.path, auto_orient=project.image.auto_orient)
    path = str(auto_skin_path(project.image.path, image))
    report.message(f"Skin mask: {path}")
    resolved = project.model_copy(deep=True)
    if image_auto:
        resolved.image.skin = path
    if pfm_auto:
        resolved.pfm = resolved.pfm.model_copy(
            update={"settings": settings.model_copy(update={"skin": path})}
        )
    return resolved


def _resolve_auto_colour(project: Project, report: Reporter) -> Project:
    """Replace ``colour=auto`` in the PFM settings by the colour source photo.

    The PFM only gets each pen's grey image; ``regions`` segments the colour
    photo. It is saved once as loaded (EXIF-oriented) and cached, so its pixels
    line up with the working image.
    """
    settings = project.pfm.settings
    if getattr(settings, "colour", None) != AUTO_DEPTH:
        return project
    path = _colour_photo(project)
    report.message(f"Colour photo for segmentation: {path}")
    resolved = project.model_copy(deep=True)
    resolved.pfm = resolved.pfm.model_copy(
        update={"settings": settings.model_copy(update={"colour": path})}
    )
    return resolved


def _colour_photo(project: Project) -> str:
    """Save the source photo as loaded (EXIF-oriented) in the cache, once; return its path."""
    from penpath.core.image.depth_model import cache_dir, file_sha256

    image = load_image(project.image.path, auto_orient=project.image.auto_orient)
    key = f"{file_sha256(Path(project.image.path))}:{image.size}"
    target = cache_dir() / "colour" / f"{hashlib.sha256(key.encode()).hexdigest()[:32]}.png"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        image.save(target)
    return str(target)


def _uses_regions(project: Project) -> bool:
    """Whether the subject and the background are drawn as two regions (#255)."""
    image = project.image
    return (
        image.background_density < 1.0
        or image.background_pfm is not None
        or (image.background_gap > 0.0)
        or image.subject_outline
        or project.background_pen is not None
    )


def _resolve_auto_mask(project: Project, report: Reporter) -> Project:
    """Replace ``mask=people`` / ``mask=any`` in filters by a cached cut-out mask.

    The mask is made once per subject from the source image (as loaded,
    EXIF-oriented) with :func:`penpath.core.image.cutout.auto_mask_path`.
    """
    from penpath.core.image.cutout import MODELS

    subjects = {
        step.kwargs["mask"]
        for step in project.image.filters.steps
        if step.enabled and step.kwargs.get("mask") in MODELS
    }
    density_subject = project.image.background_subject
    if _uses_regions(project) and density_subject in MODELS:
        subjects.add(density_subject)
    subjects |= {mask for layer in project.layers for mask in layer.masks if mask in MODELS}
    if not subjects:
        return project
    from penpath.core.image.cutout import auto_mask_path

    image = load_image(project.image.path, auto_orient=project.image.auto_orient)
    paths: dict[str, str] = {}
    for subject in sorted(subjects):
        report.message(f"Finding the subject with {MODELS[subject].file.name}")
        paths[subject] = str(auto_mask_path(project.image.path, image, subject))
        report.message(f"Subject mask: {paths[subject]}")
    resolved = project.model_copy(deep=True)
    for step in resolved.image.filters.steps:
        if step.enabled and step.kwargs.get("mask") in paths:
            step.kwargs["mask"] = paths[step.kwargs["mask"]]
    if resolved.image.background_subject in paths and _uses_regions(project):
        resolved.image.background_subject = paths[resolved.image.background_subject]
    for layer in resolved.layers:
        layer.masks = [paths.get(mask, mask) for mask in layer.masks]
    return resolved


def _pfm_plan(project: Project, use_palette: bool) -> _PFMPlan:
    """Select the PFM and apply legacy sketch-lines defaults for a palette."""
    draw, _ = get_pfm(project.pfm.pfm_type)
    settings = project.pfm.to_typed_settings()
    if project.image.skin and isinstance(settings, PenAndInkSettings) and not settings.skin:
        settings = settings.model_copy(
            update={
                "skin": project.image.skin,
                "skin_share": project.image.skin_share,
                "skin_island": project.image.skin_island,
            }
        )
    elif project.image.skin and isinstance(settings, RegionsSettings) and not settings.skin:
        settings = settings.model_copy(update={"skin": project.image.skin})
    if use_palette and isinstance(settings, SketchLinesSettings):
        legacy = {
            "max_fill": 80.0,
            "line_density": 0.75,
            "tone_coverage": 1.0,
            "tone_exponent": 1.0,
            "texture_limit": 0.0,
        }
        updates = {
            key: value for key, value in legacy.items() if key not in settings.model_fields_set
        }
        if updates:
            settings = settings.model_copy(update=updates)
    return _PFMPlan(draw=draw, settings=settings)


def _draw_pen(
    image: Image.Image,
    index: int,
    pens: list[Pen],
    plan: _PFMPlan,
    project: Project,
    use_palette: bool,
    pixels_per_mm: float,
) -> list[LineString]:
    """Draw one pen's filtered image with its own settings and coverage cap."""
    pen_settings = plan.settings
    pfm_kwargs: dict[str, object] = {}
    # Hatch, Patch Hatch, TSP, Triangles, Edge Sketch, Squiggle, Flow Hatch,
    # Pen-and-ink, Relief, Regions, Contour and Wavefront need the physical scale,
    # which the serialisable settings do not carry. A palette rotates the angle
    # set per pen so colour layers do not sit exactly on top of one another; a
    # single pen keeps the original angles.
    if isinstance(
        pen_settings,
        (
            HatchSettings,
            PatchHatchSettings,
            TSPSettings,
            TrianglesSettings,
            EdgeSketchSettings,
            SquiggleSettings,
            FlowHatchSettings,
            PenAndInkSettings,
            ReliefSettings,
            RegionsSettings,
            ContourSettings,
            WavefrontSettings,
        ),
    ):
        if use_palette and isinstance(pen_settings, HatchSettings):
            pen_settings = with_angle_offset(pen_settings, index * PALETTE_ANGLE_STEP_DEG)
        elif use_palette and isinstance(pen_settings, PatchHatchSettings):
            pen_settings = with_layer_angle_offset(pen_settings, index * PALETTE_ANGLE_STEP_DEG)
        elif use_palette and isinstance(pen_settings, FlowHatchSettings):
            pen_settings = flow_with_angle_offset(pen_settings, index * PALETTE_ANGLE_STEP_DEG)
        elif use_palette and isinstance(pen_settings, RegionsSettings):
            # Regions derives each part's angle from the image, so rotate every
            # part by the step and phase-shift the lines. Six 30-degree steps
            # cycle through 180 degrees, so the seventh pen lands back on the
            # first pen's angle; a quarter-spacing phase puts its lines midway
            # between the first pen's dense pair instead of on top of them.
            pen_settings = regions_with_angle_offset(
                pen_settings,
                index * PALETTE_ANGLE_STEP_DEG,
                0.25 * ((index // 6) % 2) + (index % 6) / 24.0,
            )
        elif use_palette and isinstance(pen_settings, WavefrontSettings):
            pen_settings = with_start_offset(pen_settings, index)
        pfm_kwargs = {
            "pixels_per_mm": pixels_per_mm,
            "pen_width_mm": pens[index].width_mm,
        }
    if project.image.equalize_levels:
        image = apply_tone_levels(image, pfm_tone_targets(pen_settings, pens[index].width_mm))

    def draw_at(scale_ppm: float) -> Callable[[Image.Image], list[LineString]]:
        return partial(
            _draw_with,
            pfm_fn=plan.draw,
            settings=pen_settings,
            style=project.style,
            kwargs={**pfm_kwargs, "pixels_per_mm": scale_ppm},
            outline_method=project.image.outline_method,
        )

    draw_pen = partial(
        _draw_with,
        pfm_fn=plan.draw,
        settings=pen_settings,
        style=project.style,
        kwargs=pfm_kwargs,
        outline_method=project.image.outline_method,
    )
    return _draw_capped(
        image,
        draw_pen,
        project.image.max_coverage,
        pixels_per_mm,
        pens[index].width_mm,
        isinstance(pen_settings, _CALIBRATED_SETTINGS),
        project.image.tone_feedback,
        draw_at if "pixels_per_mm" in pfm_kwargs else None,  # styles told the scale
        _calibration_key(plan.draw, pen_settings, project.style, project.image.outline_method)
        if isinstance(pen_settings, _CALIBRATED_SETTINGS)
        else None,
    )


def _generate_lines(
    project: Project,
    filtered_by_pen: list[Image.Image],
    pens: list[Pen],
    setup: _ImageSetup,
    flags: _PipelineFlags,
    report: Reporter,
) -> list[list[LineString]]:
    """Run the PFM once per pen at the working image's physical scale."""
    report.start("Generating lines (PFM)")
    plan = _pfm_plan(project, flags.use_palette)
    pixels_per_mm = setup.resolution.target_size_px[0] / setup.image_placement.width
    if (
        project.image.skin
        and filtered_by_pen
        and not flags.use_palette
        and not isinstance(plan.settings, PenAndInkSettings)
    ):
        from penpath.core.image.skin import load_skin
        from penpath.core.image.skin_tone import lift_skin_image

        mask = load_skin(project.image.skin, filtered_by_pen[0].size)
        island_px = project.image.skin_island * pixels_per_mm**2
        filtered_by_pen = [
            lift_skin_image(
                img,
                mask,
                project.image.skin_share,
                island_px,
                edge_ramp_px=project.image.skin_ramp * pixels_per_mm,
            )
            for img in filtered_by_pen
        ]
    if project.layers and filtered_by_pen:
        lines_by_pen = _draw_layers(filtered_by_pen[0], project, pixels_per_mm, report)
    elif not _uses_regions(project) or not filtered_by_pen:
        lines_by_pen = [
            _draw_pen(img, index, pens, plan, project, flags.use_palette, pixels_per_mm)
            for index, img in enumerate(filtered_by_pen)
        ]
    else:
        lines_by_pen = _draw_regions(
            filtered_by_pen, pens, plan, project, flags.use_palette, pixels_per_mm
        )
    report.finish()
    return lines_by_pen


_DENSITY_SETTINGS = (HatchSettings, PatchHatchSettings, FlowHatchSettings)
"""Styles whose line spacing follows the pen width, so ``background_density`` works."""


def _background_plan(plan: _PFMPlan, project: Project) -> tuple[_PFMPlan, Project]:
    """Return the plan and project the background pass draws with.

    ``background_pfm`` swaps in another style with its default (or preset)
    settings and no saved look; otherwise the background uses the main plan.
    """
    name = project.image.background_pfm
    if name is None:
        return plan, project
    from penpath.core.resolve import ResolutionError, resolve_pfm

    try:
        pfm = resolve_pfm(name, {})
    except ResolutionError as e:
        raise ValueError(f"background_pfm: {e}") from e
    draw, _ = get_pfm(pfm.pfm_type)
    background = project.model_copy(update={"pfm": pfm, "style": None})
    settings = pfm.to_typed_settings()
    if getattr(settings, "colour", None) == AUTO_DEPTH:
        settings = settings.model_copy(update={"colour": _colour_photo(project)})
    return _PFMPlan(draw=draw, settings=settings), background


def takes_density(style: str) -> bool:
    """Whether a style (``hatch``, or a preset ``hatch:fine``) can be drawn with fewer lines."""
    _draw, settings = get_pfm(style.split(":", 1)[0])
    return issubclass(settings, _DENSITY_SETTINGS)


def _check_density(density: float, plan: _PFMPlan, project: Project, option: str) -> None:
    """Refuse a density below 1 for a style whose spacing ignores the pen width."""
    if density < 1.0 and not isinstance(plan.settings, _DENSITY_SETTINGS):
        raise ValueError(
            f"{option} works with the hatch, patch_hatch and flow_hatch styles, "
            f"not {project.pfm.pfm_type}"
        )


def _draw_layers(
    image: Image.Image, project: Project, pixels_per_mm: float, report: Reporter
) -> list[list[LineString]]:
    """Draw each of ``project.layers`` in its own style, and the rest in the main one (#469).

    Every style draws the whole picture and keeps only its own area, so a
    layer looks the same whatever its neighbours are. Returns the lines of each
    pen of :func:`_layer_pens`.
    """
    from penpath.core.drawing.regions import split_by_mask
    from penpath.core.layers import layer_areas

    areas, rest = layer_areas(project.layers, image.size)
    main = project.model_copy(update={"layers": []})
    drawing_pens = _layer_pens(project)
    parts = [("the rest", main, 1.0, rest)]
    for layer, area in zip(project.layers, areas, strict=True):
        share = 100.0 * area.mean()
        how = "blank" if layer.blank else (layer.pfm or project.pfm).pfm_type
        report.message(f"Layer '{layer.name}': {share:.1f} % of the picture, {how}", markup=False)
        if layer.blank:
            continue
        own = main
        if layer.pfm is not None:
            own = main.model_copy(update={"pfm": layer.pfm, "style": None})
            own = _resolve_auto_depth(own, report)
            own = _resolve_auto_skin(own, report)
            own = _resolve_auto_colour(own, report)
        if layer.pen is not None:
            own = own.model_copy(update={"pen": layer.pen})
        parts.append((layer.name, own, layer.density, area))
    lines: list[list[LineString]] = [[] for _ in drawing_pens]
    for name, own, density, area in parts:
        plan = _pfm_plan(own, use_palette=False)
        _check_density(density, plan, own, f"layer '{name}': density")
        if not area.any():
            continue
        check_cancelled()
        pen = own.palette[0]
        pens = [pen.model_copy(update={"width_mm": pen.width_mm / density})]
        drawn = _draw_pen(image, 0, pens, plan, own, False, pixels_per_mm)
        index = next(i for i, other in enumerate(drawing_pens) if _same_pen(pen, other))
        lines[index] += split_by_mask(drawn, area, keep_subject=True)
    return lines


def _outside_blank_layers(
    lines: list[LineString], project: Project, size: tuple[int, int]
) -> list[LineString]:
    """Keep the parts of ``lines`` that no blank layer covers."""
    if not lines or not any(layer.blank for layer in project.layers):
        return lines
    from penpath.core.drawing.regions import split_by_mask
    from penpath.core.layers import layer_areas

    areas, _ = layer_areas(project.layers, size)
    blank = np.zeros((size[1], size[0]), dtype=bool)
    for layer, area in zip(project.layers, areas, strict=True):
        if layer.blank:
            blank |= area
    return split_by_mask(lines, blank, keep_subject=False)


def _draw_regions(
    filtered_by_pen: list[Image.Image],
    pens: list[Pen],
    plan: _PFMPlan,
    project: Project,
    use_palette: bool,
    pixels_per_mm: float,
) -> list[list[LineString]]:
    """Draw the subject and the background as two regions of one subject mask.

    The subject is drawn as usual. The background is drawn with
    ``background_pfm`` if set, and with each pen ``1 / background_density``
    times wider so the style spaces its lines further apart for the same tone.
    Each pass keeps only its own side of the mask; ``background_gap`` mm of
    the background next to the subject stay blank. With ``background_pen``
    the background is drawn with that pen and returned as a second list (one
    pen only); ``subject_outline`` adds the subject's silhouette to the first.
    """
    from scipy import ndimage  # type: ignore[import-untyped]

    from penpath.core.drawing.regions import split_by_mask
    from penpath.core.image.cutout import MODELS, load_mask

    back_plan, back_project = _background_plan(plan, project)
    density = project.image.background_density
    _check_density(density, back_plan, back_project, "background_density")
    source = project.image.background_subject
    if source in MODELS:  # pragma: no cover - convert resolves it first
        raise ValueError(f"background_subject={source} was not resolved to a mask")
    subject = load_mask(source, filtered_by_pen[0].size) >= 0.5
    gap_px = project.image.background_gap * pixels_per_mm
    near = subject if gap_px <= 0.0 else ndimage.distance_transform_edt(~subject) <= gap_px
    back_pens = pens if project.background_pen is None else [project.background_pen]
    wide = [pen.model_copy(update={"width_mm": pen.width_mm / density}) for pen in back_pens]
    fronts: list[list[LineString]] = []
    backs: list[list[LineString]] = []
    for index, img in enumerate(filtered_by_pen):
        front = _draw_pen(img, index, pens, plan, project, use_palette, pixels_per_mm)
        back = _draw_pen(img, index, wide, back_plan, back_project, use_palette, pixels_per_mm)
        fronts.append(split_by_mask(front, subject, keep_subject=True))
        backs.append(split_by_mask(back, near, keep_subject=False))
    if project.image.subject_outline:
        fronts[-1] += _subject_outline(subject, pixels_per_mm)
    if project.background_pen is not None:
        return [fronts[0], backs[0]]
    return [front + back for front, back in zip(fronts, backs, strict=True)]


def _subject_outline(subject: NDArray[np.bool_], pixels_per_mm: float) -> list[LineString]:
    """Trace the subject's smoothed silhouette as strokes (``subject_outline``)."""
    from penpath.core.drawing.pfm_pen_and_ink import silhouette_paths

    return [LineString(path[:, ::-1]) for path in silhouette_paths(subject, pixels_per_mm)]


def _same_pen(one: Pen, other: Pen) -> bool:
    """Whether two pens are the same but for their name, so no pen change is needed."""
    return one.model_copy(update={"name": other.name}) == other


def _named_apart(pen: Pen, others: list[Pen], role: str) -> Pen:
    """Return the pen, with a ``_role`` suffix if another one has its name."""
    names = {other.name for other in others}
    if pen.name not in names:
        return pen
    base = f"{pen.name}_{role}"
    name, number = base, 2
    while name in names:
        name, number = f"{base}{number}", number + 1
    return pen.model_copy(update={"name": name})


def _layer_pens(project: Project) -> list[Pen]:
    """Return the project's pen and the other pens of its ``layers``, each once."""
    pens = project.palette
    for layer in project.layers:
        if layer.pen is not None and not any(_same_pen(layer.pen, pen) for pen in pens):
            pens.append(_named_apart(layer.pen, pens, "layer"))
    return pens


def _region_pens(project: Project) -> list[Pen]:
    """Return the drawing's pens, plus the region pens as their own layers.

    The pens of ``layers``, ``background_pen`` and each of ``colour_pens`` follow
    the main pen; a name already used gets a ``_layer`` / ``_background`` /
    ``_colour`` suffix.
    """
    pens = _layer_pens(project)
    back = project.background_pen
    extra = ([] if back is None else [(back, "background")]) + [
        (colour.pen, "colour") for colour in project.colour_pens
    ]
    if not extra:
        return pens
    if len(project.palette) != 1:
        raise ValueError("background_pen and colour_pens work with one pen, not with a palette")
    result = list(pens)
    for pen, role in extra:
        result.append(_named_apart(pen, result, role))
    return result


def _split_colour_regions(
    lines_by_pen: list[list[LineString]],
    working_image: Image.Image,
    project: Project,
    layer_pens: list[Pen],
    pixels_per_mm: float,
    report: Reporter,
) -> list[list[LineString]]:
    """Move the strokes inside each ``colour_pens`` region to that pen's layer.

    ``lines_by_pen`` holds the main pen's layer (and the background pen's, if
    any); one new layer per colour pen is appended, in order. Each region takes
    its strokes from every existing layer; a pixel belongs to the first region
    that matches it. ``layer_pens`` are the colour pens' resolved layers, in
    the same order (after any duplicate-name suffix).
    """
    from penpath.core.drawing.regions import split_by_mask
    from penpath.core.image.colour_region import colour_region_mask, pen_hue

    size = working_image.size
    skin: NDArray[np.bool_] | None = None
    if any(colour.protect_skin and colour.mask is None for colour in project.colour_pens):
        if project.image.skin:
            from penpath.core.image.skin import load_skin

            skin = load_skin(project.image.skin, size)
        else:
            from penpath.core.image.skin import skin_mask

            skin = skin_mask(working_image.convert("RGB"))
    taken = np.zeros((size[1], size[0]), dtype=bool)
    result = [list(lines) for lines in lines_by_pen]
    for colour, layer_pen in zip(project.colour_pens, layer_pens, strict=True):
        if colour.mask is not None:
            from penpath.core.image.cutout import load_mask

            region = load_mask(colour.mask, size) >= 0.5
        else:
            hue = colour.hue if colour.hue is not None else pen_hue(colour.pen)
            region = colour_region_mask(
                working_image,
                hue,
                width=colour.width,
                min_chroma=colour.min_chroma,
                min_saturation=colour.min_saturation,
                pixels_per_mm=pixels_per_mm,
                min_area_mm2=colour.min_area,
                exclude=skin if colour.protect_skin else None,
            )
        region &= ~taken
        taken |= region
        report.message(
            f"Colour region '{layer_pen.name}': {100.0 * region.mean():.1f} % of the picture",
            markup=False,
        )
        moved: list[LineString] = []
        for index, lines in enumerate(result):
            moved += split_by_mask(lines, region, keep_subject=True)
            result[index] = split_by_mask(lines, region, keep_subject=False)
        result.append(moved)
    return result


def _order_pens_and_merge_key(
    pens: list[Pen],
    lines_by_pen: list[list[LineString]],
    key_lines: list[LineString],
    flags: _PipelineFlags,
) -> tuple[list[Pen], list[list[LineString]]]:
    """Order pens for drawing and attach the key strokes to their final layer."""
    drawing_pens = order_pens_for_drawing(pens)
    position_by_id = {id(pen): index for index, pen in enumerate(pens)}
    ordered_lines = [lines_by_pen[position_by_id[id(pen)]] for pen in drawing_pens]
    pens = drawing_pens

    # In palette mode the key strokes share the near-black pen, which drawing
    # order puts last. A single pen or a palette without black gets its own
    # appended "key" pen so the edges land in a separate final layer.
    if flags.use_key_layer:
        if flags.use_palette and pens and is_near_black_pen(pens[-1]):
            ordered_lines[-1] = [*ordered_lines[-1], *key_lines]
        else:
            key_pen = Pen(
                name="key",
                width_mm=min(pen.width_mm for pen in pens),
                color="#000000",
            )
            pens = [*pens, key_pen]
            ordered_lines = [*ordered_lines, key_lines]
    return pens, ordered_lines


_FINE_LINE_PFMS = frozenset({"wavefront"})
"""Styles simplified by 0.05 mm at the drawing's own scale.

:func:`optimize` converts its millimetres with the paper's dpi, while strokes
are in working-image pixels, so its 0.1 mm is about 0.4 mm on A4. Lines that
run side by side a pen width apart show that as facets and uneven gaps.
"""


def _optimize_lines(
    lines_by_pen: list[list[LineString]],
    paper: Paper,
    report: Reporter,
    fine_pixels_per_mm: float | None = None,
) -> list[list[LineString]]:
    """Optimize geometry per pen; never merge or sort across pens.

    ``fine_pixels_per_mm`` is the strokes' real scale, for the styles in
    ``_FINE_LINE_PFMS``; ``None`` keeps the usual tolerances.
    """
    simplify_mm, merge_mm = 0.1, 0.5
    if fine_pixels_per_mm is not None:
        to_paper_dpi = fine_pixels_per_mm * 25.4 / paper.dpi
        simplify_mm, merge_mm = 0.05 * to_paper_dpi, 0.5 * to_paper_dpi
    report.start("Optimizing geometry")
    strokes_by_pen = []
    for lines in lines_by_pen:
        check_cancelled()
        strokes_by_pen.append(
            optimize(
                lines,
                paper,
                simplify_tol_mm=simplify_mm,
                merge_angle_deg=5.0,
                merge_dist_mm=merge_mm,
            )
        )
    report.finish()
    return strokes_by_pen


def _make_drawing(
    project: Project,
    setup: _ImageSetup,
    pens: list[Pen],
    strokes_by_pen: list[list[LineString]],
) -> Drawing:
    """Collect the pipeline results in a Drawing."""
    return Drawing(
        paper=project.paper,
        pens=pens,
        strokes_by_pen=strokes_by_pen,
        image_placement=setup.image_placement,
        resolution=setup.resolution,
        fit_mode=setup.fit_mode,
        clip_rect=setup.clip_rect,
        source_size_px=setup.source_size_px,
        working_size_px=setup.working_size_px,
    )


@dataclass(frozen=True)
class PreparedImages:
    """The images ``penpath convert`` draws from, before any PFM runs.

    Attributes
    ----------
    pens : list[Pen]
        The project's pens in palette order; ``filtered`` follows it.
    photo : PIL.Image.Image
        The colour photo at the working resolution, before auto-equalize, the
        paper mask and the saturation boost (colour pens match on it).
    image : PIL.Image.Image
        The colour image the ``-f`` filters start from (after those passes).
    filtered : list[PIL.Image.Image]
        One prepared greyscale image per pen: what the PFM draws.
    skin : numpy.ndarray | None
        The portrait skin mask passed to the split and ``hue`` (palette only).
    pixels_per_mm : float
        Working-image pixels per millimetre on the paper.
    """

    pens: list[Pen]
    photo: Image.Image
    image: Image.Image
    filtered: list[Image.Image]
    skin: NDArray[np.bool_] | None
    pixels_per_mm: float


@dataclass(frozen=True)
class _Prepared:
    """Everything the drawing stage needs from the image stage."""

    project: Project
    setup: _ImageSetup
    flags: _PipelineFlags
    key_lines: list[LineString]
    images: PreparedImages


def _prepare(
    project: Project,
    report: Reporter,
    max_resolution_px: int | None,
    no_downscale: bool,
) -> _Prepared:
    """Resolve ``auto`` values, load and size the photo, run the passes and filters."""
    project = _resolve_auto_depth(project, report)
    project = _resolve_auto_skin(project, report)
    project = _resolve_auto_colour(project, report)
    project = _resolve_auto_mask(project, report)
    pens = project.palette
    if project.frame is not None:
        from penpath.core.frame import paper_inside_frame

        # The photo gets what the frame leaves; the frame goes round it later.
        inner = paper_inside_frame(project.paper, project.frame)
        project = project.model_copy(update={"paper": inner})
    flags = _pipeline_flags(project)
    setup = _prepare_image(project, flags, report, max_resolution_px, no_downscale)
    pixels_per_mm = setup.resolution.target_size_px[0] / setup.image_placement.width
    working_image, key_lines, portrait_skin = _apply_passes(
        setup.working_image, project, pens, flags, report, pixels_per_mm
    )
    filtered = _separate_and_filter(
        working_image, pens, project, report, skin=portrait_skin, pixels_per_mm=pixels_per_mm
    )
    images = PreparedImages(
        pens=list(pens),
        photo=setup.working_image,
        image=working_image,
        filtered=filtered,
        skin=portrait_skin,
        pixels_per_mm=pixels_per_mm,
    )
    return _Prepared(project, setup, flags, key_lines, images)


def prepare_images(
    project: Project,
    *,
    max_resolution_px: int | None = None,
    no_downscale: bool = False,
    reporter: Reporter | None = None,
) -> PreparedImages:
    """Run the image stage of ``penpath convert`` and return its images, without drawing.

    The same code as :func:`draw_project` up to the PFM: ``auto`` values,
    loading, upscaling, background removal, working resolution,
    auto-equalize, paper mask, saturation, key-edge tracing and the ``-f``
    filters (:func:`~penpath.core.image.prepare.apply_filters`). Use it to
    show what a drawing will be made from; to re-run only the filters on the
    same photo, call ``apply_filters(result.image, pipeline, pens=result.pens,
    skin=result.skin, pixels_per_mm=result.pixels_per_mm)``.

    Parameters
    ----------
    project : Project
        Fully resolved project, as for :func:`draw_project`.
    max_resolution_px : int | None, optional
        Longest side of the working image, overriding the derived value.
    no_downscale : bool, optional
        Keep the source pixels instead of downscaling. Defaults to False.
    reporter : Reporter | None, optional
        Progress reporter. ``None`` discards progress messages.

    Returns
    -------
    PreparedImages
        The working photo, the filters' colour input and one image per pen.

    Raises
    ------
    Cancelled
        If the reporter's ``cancelled()`` returned True; nothing is returned.
    """
    report = _CheckedReporter(reporter if reporter is not None else _NULL_REPORTER)
    with cancel_scope(reporter):
        return _prepare(project, report, max_resolution_px, no_downscale).images


def draw_project(
    project: Project,
    *,
    max_resolution_px: int | None = None,
    no_downscale: bool = False,
    reporter: Reporter | None = None,
) -> Drawing:
    """Run the image-to-geometry pipeline for a project.

    The steps are the ones ``penpath convert`` has always run: load the image
    and plan the working resolution, downscale, auto-equalize, mask the paper
    background, boost saturation, trace the key edges, split by pen, apply the
    filters, run the PFM once per pen, order pens for drawing and optimise the
    geometry per pen. No SVG is written here; call :meth:`Drawing.to_svg`.

    Parameters
    ----------
    project : Project
        Fully resolved project: image, paper, pens, PFM and output path.
    max_resolution_px : int | None, optional
        Longest side of the working image, overriding the derived value.
    no_downscale : bool, optional
        Keep the source pixels instead of downscaling. Defaults to False.
    reporter : Reporter | None, optional
        Progress reporter. ``None`` discards progress messages.

    Returns
    -------
    Drawing
        The optimised strokes, pens and placement needed to write the SVG.

    Raises
    ------
    Cancelled
        If the reporter's ``cancelled()`` returned True; nothing is returned.
    """
    report = _CheckedReporter(reporter if reporter is not None else _NULL_REPORTER)
    with cancel_scope(reporter):
        return _draw_project(project, report, max_resolution_px, no_downscale)


def _draw_project(
    project: Project, report: Reporter, max_resolution_px: int | None, no_downscale: bool
) -> Drawing:
    """Run the pipeline; :func:`draw_project` sets up cancellation around it."""
    project.check_layers()  # options set after the project was made skip its validation
    requested = project
    prepared = _prepare(project, report, max_resolution_px, no_downscale)
    project, setup, flags = prepared.project, prepared.setup, prepared.flags
    pens = project.palette
    drawing_pens = _region_pens(project)
    setup_pixels_per_mm = prepared.images.pixels_per_mm
    working_image = prepared.images.image
    key_lines = _outside_blank_layers(prepared.key_lines, project, working_image.size)
    filtered_by_pen = prepared.images.filtered
    lines_by_pen = _generate_lines(project, filtered_by_pen, pens, setup, flags, report)
    if (
        project.image.skin
        and project.image.skin_lines
        and project.pfm.pfm_type in {"hatch", "patch_hatch", "flow_hatch", "regions"}
        and lines_by_pen
        and len(pens) == 1
    ):
        from penpath.core.image.skin import load_skin
        from penpath.core.image.skin_tone import skin_feature_lines

        mask = load_skin(project.image.skin, working_image.size)
        # The faces belong to the main pen's layer (the first), also when a
        # background pen draws the rest.
        lines_by_pen[0].extend(skin_feature_lines(working_image, mask, setup_pixels_per_mm))
    if project.colour_pens:
        # Match colours on the photo as loaded, before auto-equalize and the
        # filters: they stretch contrast and can make a ruddy cheek look red.
        lines_by_pen = _split_colour_regions(
            lines_by_pen,
            setup.working_image,
            project,
            drawing_pens[len(lines_by_pen) :],
            setup_pixels_per_mm,
            report,
        )
    for pen, lines in zip(drawing_pens, lines_by_pen, strict=True):
        report.message(f"Layer '{pen.name}': {len(lines)} strokes", markup=False)
    if project.image.points is not None:
        from penpath.core.drawing.points import apply_points

        pixels_per_mm = setup.resolution.target_size_px[0] / setup.image_placement.width
        lines_by_pen, key_lines, found = apply_points(
            lines_by_pen,
            key_lines,
            working_image,
            project.image.points,
            drawing_pens,
            pixels_per_mm,
        )
        if found:
            report.message(f"Bright points: {len(found)} marked")
    pens, lines_by_pen = _order_pens_and_merge_key(drawing_pens, lines_by_pen, key_lines, flags)

    if not any(lines_by_pen):
        report.message("Warning: No lines generated", style="yellow")
        return _finish_drawing(requested, setup, pens, [[] for _ in pens], report)

    fine_scale = None
    styles = {project.pfm.pfm_type, *(layer.pfm.pfm_type for layer in project.layers if layer.pfm)}
    if styles & _FINE_LINE_PFMS:
        fine_scale = setup.resolution.target_size_px[0] / setup.image_placement.width
    strokes_by_pen = _optimize_lines(lines_by_pen, project.paper, report, fine_scale)
    return _finish_drawing(requested, setup, pens, strokes_by_pen, report)


def _finish_drawing(
    project: Project,
    setup: _ImageSetup,
    pens: list[Pen],
    strokes_by_pen: list[list[LineString]],
    report: Reporter,
) -> Drawing:
    """Add the frame and the text, in millimetres on the project's own paper."""
    frame_mm: list[LineString] = []
    if project.frame is not None:
        from penpath.core.frame import place_frame

        spot = setup.image_placement
        placed = place_frame(
            project.frame,
            project.paper,
            (spot.x, spot.y, spot.x + spot.width, spot.y + spot.height),
        )
        frame_mm = placed.strokes_mm
        strokes_by_pen = _clip_to_opening(strokes_by_pen, placed.opening_mm, setup)
    pens, strokes_by_pen, extra_by_pen, frame_mm = _attach_text(
        project, pens, strokes_by_pen, frame_mm, setup, report
    )
    if project.frame is not None and frame_mm:
        pen, index = _extra_pen(project.frame.pen, pens, "frame", f"frame '{project.frame.style}'")
        if index is None:
            pens = [*pens, pen]
            strokes_by_pen = [*strokes_by_pen, []]
            extra_by_pen = [*extra_by_pen, []]
            index = len(pens) - 1
        extra_by_pen[index].extend(frame_mm)
        report.message(f"Frame '{project.frame.style}': {len(frame_mm)} strokes", markup=False)
    drawing = _make_drawing(project, setup, pens, strokes_by_pen)
    drawing.text_strokes_by_pen = extra_by_pen
    return drawing


def _clip_to_opening(
    strokes_by_pen: list[list[LineString]], opening_mm: Polygon, setup: _ImageSetup
) -> list[list[LineString]]:
    """Cut the drawing (in image pixels) to a frame's opening (in millimetres)."""
    from shapely import prepare
    from shapely.affinity import affine_transform

    placement = setup.image_placement
    scale_x = placement.width / setup.working_size_px[0]
    scale_y = placement.height / setup.working_size_px[1]
    opening = affine_transform(
        opening_mm,
        [1 / scale_x, 0, 0, 1 / scale_y, -placement.x / scale_x, -placement.y / scale_y],
    ).buffer(1e-6)  # a stroke along the photo's very edge stays whole
    prepare(opening)
    return [
        [
            piece
            for line in lines
            for piece in (
                [line] if opening.covers(line) else _line_parts(line.intersection(opening))
            )
        ]
        for lines in strokes_by_pen
    ]


def _drawing_bounds_mm(
    strokes_by_pen: list[list[LineString]], setup: _ImageSetup | Drawing
) -> tuple[float, float, float, float] | None:
    """Ink bounding box in paper millimetres, or None when there is no ink."""
    placement = setup.image_placement
    width_px, height_px = setup.working_size_px
    if width_px <= 0 or height_px <= 0:
        return None
    scale_x = placement.width / width_px
    scale_y = placement.height / height_px
    xs: list[float] = []
    ys: list[float] = []
    for lines in strokes_by_pen:
        for line in lines:
            for x, y in line.coords:
                xs.append(placement.x + x * scale_x)
                ys.append(placement.y + y * scale_y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _to_mm_lines(strokes_by_pen: list[list[LineString]], setup: _ImageSetup) -> list[LineString]:
    """Map image-pixel strokes to paper-millimetre lines for overlap checks."""
    placement = setup.image_placement
    width_px, height_px = setup.working_size_px
    if width_px <= 0 or height_px <= 0:
        return []
    scale_x = placement.width / width_px
    scale_y = placement.height / height_px
    return [
        LineString([(placement.x + x * scale_x, placement.y + y * scale_y) for x, y in line.coords])
        for lines in strokes_by_pen
        for line in lines
        if len(line.coords) >= 2
    ]


def _extra_pen(spec: str, pens: list[Pen], layer: str, label: str) -> tuple[Pen, int | None]:
    """Return the pen for a text or frame and its existing index (None if new)."""
    names = [pen.name for pen in pens]
    if not spec:
        # Default to the main (last drawn) pen's layer: a separate layer with
        # identical width/colour would force a pointless pen change in G-code.
        return pens[-1], len(pens) - 1
    if spec in names:
        return pens[names.index(spec)], names.index(spec)
    from penpath.core.resolve import resolve_pen

    try:
        pen = resolve_pen(spec)
    except ValueError as error:
        raise ValueError(f"{label}: {error}") from error
    if pen.name in names:
        return pens[names.index(pen.name)], names.index(pen.name)
    if pen.name in ("inline", "custom") or pen.name.strip() == "":
        pen = pen.model_copy(update={"name": layer})
    # A new pen gets a unique layer name and its own layer.
    base_name = pen.name or layer
    name = base_name
    suffix = 2
    while name in names:
        name = f"{base_name}_{suffix}"
        suffix += 1
    return pen.model_copy(update={"name": name}), None


def _attach_text(
    project: Project,
    pens: list[Pen],
    strokes_by_pen: list[list[LineString]],
    frame_mm: list[LineString],
    setup: _ImageSetup,
    report: Reporter,
) -> tuple[list[Pen], list[list[LineString]], list[list[LineString]], list[LineString]]:
    """Lay out text items onto their pens and warn when they overlap the ink.

    A knockout also opens the frame's lines, so a caption can sit in the frame.
    """
    if not project.text:
        return pens, strokes_by_pen, [[] for _ in pens], frame_mm
    from penpath.core.text import layout_text_items, text_overlaps_ink

    bounds = _drawing_bounds_mm(strokes_by_pen, setup)
    ink_mm = [*_to_mm_lines(strokes_by_pen, setup), *frame_mm]
    placed = layout_text_items(project.text, project.paper, bounds)
    text_by_pen: list[list[LineString]] = [[] for _ in pens]
    for entry in placed:
        if not entry.strokes_mm:
            continue
        pen, existing = _extra_pen(entry.item.pen, pens, "text", f"text '{entry.item.text}'")
        if existing is None:
            pens = [*pens, pen]
            strokes_by_pen = [*strokes_by_pen, []]
            text_by_pen = [*text_by_pen, []]
            index = len(pens) - 1
        else:
            index = existing
        text_by_pen[index].extend(entry.strokes_mm)
        xs = [x for line in entry.strokes_mm for x, _ in line.coords]
        ys = [y for line in entry.strokes_mm for _, y in line.coords]
        report.message(
            f"Text '{entry.item.text}' box: x {min(xs):.1f}-{max(xs):.1f} mm, "
            f"y {min(ys):.1f}-{max(ys):.1f} mm",
            markup=False,
        )
        if entry.item.knockout_mm <= 0.0 and text_overlaps_ink(entry.strokes_mm, ink_mm):
            report.message(
                f"Warning: text '{entry.item.text}' overlaps the drawing's ink",
                style="yellow",
                markup=False,
            )
    knockouts = [entry for entry in placed if entry.strokes_mm and entry.item.knockout_mm > 0.0]
    if knockouts:
        strokes_by_pen = _knockout_text(strokes_by_pen, knockouts, setup)
        frame_mm = _knockout_frame(frame_mm, knockouts)
    return pens, strokes_by_pen, text_by_pen, frame_mm


def _line_parts(geometry: object) -> list[LineString]:
    """Extract non-empty LineString parts from a shapely geometry."""
    from shapely import GeometryCollection, MultiLineString

    if geometry is None or getattr(geometry, "is_empty", True):
        return []
    if isinstance(geometry, LineString):
        return [geometry] if len(geometry.coords) >= 2 else []
    if isinstance(geometry, (MultiLineString, GeometryCollection)):
        found: list[LineString] = []
        for part in geometry.geoms:
            found.extend(_line_parts(part))
        return found
    return []


def _knockout_frame(frame_mm: list[LineString], entries: Sequence[PlacedText]) -> list[LineString]:
    """Open the frame's lines where text with a knockout crosses them."""
    from shapely.ops import unary_union

    for entry in entries:
        clear = unary_union(entry.strokes_mm).buffer(entry.item.knockout_mm)
        frame_mm = [part for line in frame_mm for part in _line_parts(line.difference(clear))]
    return frame_mm


def _knockout_text(
    strokes_by_pen: list[list[LineString]],
    entries: Sequence[object],
    setup: _ImageSetup,
) -> list[list[LineString]]:
    """Clip drawing strokes away from text strokes with a knockout margin."""
    from shapely.ops import unary_union

    placement = setup.image_placement
    width_px, height_px = setup.working_size_px
    if width_px <= 0 or height_px <= 0:
        return strokes_by_pen
    scale_x = placement.width / width_px
    scale_y = placement.height / height_px
    buffers = []
    for entry in entries:
        item = entry.item  # type: ignore[attr-defined]
        radius_px = item.knockout_mm / max(scale_x, 1e-9)
        for line in entry.strokes_mm:  # type: ignore[attr-defined]
            coords = [
                ((x - placement.x) / scale_x, (y - placement.y) / scale_y) for x, y in line.coords
            ]
            if len(coords) >= 2:
                buffers.append(LineString(coords).buffer(radius_px))
    if not buffers:
        return strokes_by_pen
    blockers = unary_union(buffers)
    return [
        [
            piece
            for line in lines
            if not line.is_empty
            for piece in (
                [line] if not line.intersects(blockers) else _line_parts(line.difference(blockers))
            )
        ]
        for lines in strokes_by_pen
    ]


__all__ = [
    "Cancelled",
    "Drawing",
    "PreparedImages",
    "Reporter",
    "draw_project",
    "prepare_images",
]
