"""Core Pydantic models for penpath."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, SerializeAsAny, field_validator, model_validator

from penpath.core.drawing.pfm_sketch_lines import SketchLinesSettings
from penpath.core.drawing.pfm_sketch_squares import SketchSquaresSettings
from penpath.core.drawing.pfm_spiral import SpiralSettings
from penpath.core.image.background import DEFAULT_BACKGROUND_THRESHOLD
from penpath.core.styles import StyleName

if TYPE_CHECKING:
    from penpath.core.image.pipeline import FilterPipeline

_MmNonNegative = Annotated[float, Field(ge=0.0)]
_MarginValue = (
    _MmNonNegative | tuple[_MmNonNegative, _MmNonNegative, _MmNonNegative, _MmNonNegative]
)

FitMode = Literal["fit", "fill", "none"]
FrameStyle = Literal[
    "plain", "rounded", "cut", "notched", "oval", "arch", "band", "corners", "sketch"
]


class Pen(BaseModel):
    """Pen configuration for plotting.

    Attributes
    ----------
    name : str
        Unique identifier for the pen.
    width_mm : float
        Pen tip width in millimetres.
    color : str
        Pen color as hex string (e.g., "#000000") or named CSS color.
    opacity : float
        Pen opacity (0.0 - 1.0).
    pen_type : Literal["ballpoint", "fineliner", "fountain", "brush", "marker", "rollerball", "gel"]
        Physical pen type for reference. The accepted types are ballpoint, fineliner,
        fountain, brush, marker, rollerball and gel.
    """

    name: str = Field(..., min_length=1)
    width_mm: float = Field(..., gt=0.0, le=10.0)
    color: str = Field(default="#000000")
    opacity: float = Field(default=1.0, ge=0.0, le=1.0)
    pen_type: Literal[
        "ballpoint", "fineliner", "fountain", "brush", "marker", "rollerball", "gel"
    ] = Field(default="rollerball")

    @field_validator("color")
    @classmethod
    def validate_color(cls, v: str) -> str:
        """Validate color format (hex or named)."""
        v = v.strip()
        if v.startswith("#"):
            if len(v) not in (4, 7, 9):
                raise ValueError(
                    "Hex color must be 3, 6, or 8 digits (e.g., #RGB, #RRGGBB, #RRGGBBAA)"
                )
            try:
                int(v[1:], 16)
            except ValueError:
                raise ValueError("Invalid hex color format") from None
        return v

    def to_vpype_layer_name(self) -> str:
        """Generate a vpype-compatible layer name."""
        return f"pen-{self.name}"


class Palette(BaseModel):
    """An ordered list of pens; the order is the drawing order.

    Attributes
    ----------
    name : str
        Name of the palette, for example ``stabilo_88``.
    pens : list[Pen]
        Pens in drawing order. ``Pen.name`` is the label written for that pen.
    """

    name: str = Field(..., min_length=1)
    pens: list[Pen] = Field(..., min_length=1)


class Paper(BaseModel):
    """Paper configuration for plotting.

    Attributes
    ----------
    name : str
        Unique identifier for the paper.
    width_mm : float
        Paper width in millimetres.
    height_mm : float
        Paper height in millimetres.
    margin_mm : float | tuple[float, float, float, float]
        Margin around the drawable area in millimetres. One non-negative number
        is used on all four sides; four numbers set top, right, bottom, left.
        The raw value is kept; use ``margins_mm`` for the normalized tuple.
    background_color : str
        Paper background color as hex string or named CSS color.
    dpi : int
        Output DPI for coordinate system (pixels per inch).
    fit : {'fit', 'fill', 'none'}
        How the source image is placed in the drawable area: contain, cover and
        crop, or use the pixel size at the image DPI. Defaults to ``fit``.
    """

    name: str = Field(..., min_length=1)
    width_mm: float = Field(..., gt=0.0, le=2000.0)
    height_mm: float = Field(..., gt=0.0, le=2000.0)
    margin_mm: _MarginValue = 10.0
    """Single non-negative number for all four sides, or four non-negative
    numbers in ``[top, right, bottom, left]`` order. Lists are normalized to a
    tuple by pydantic, so the raw value is either a float or a four-tuple."""
    background_color: str = Field(default="#FFFFFF")
    dpi: int = Field(default=300, ge=72, le=2400)
    fit: FitMode = "fit"

    @field_validator("background_color")
    @classmethod
    def validate_background_color(cls, v: str) -> str:
        """Validate background color format."""
        v = v.strip()
        if v.startswith("#"):
            if len(v) not in (4, 7, 9):
                raise ValueError("Hex color must be 3, 6, or 8 digits")
            try:
                int(v[1:], 16)
            except ValueError:
                raise ValueError("Invalid hex color format") from None
        return v

    @property
    def margins_mm(self) -> tuple[float, float, float, float]:
        """The four margins in ``(top, right, bottom, left)`` order."""
        if isinstance(self.margin_mm, tuple):
            return self.margin_mm
        return (self.margin_mm, self.margin_mm, self.margin_mm, self.margin_mm)

    @property
    def drawable_origin_mm(self) -> tuple[float, float]:
        """The drawable area's top-left corner as (left, top) in paper millimetres."""
        top, _, _, left = self.margins_mm
        return (left, top)

    @property
    def drawable_width_mm(self) -> float:
        """Width of the drawable area in millimetres."""
        _, right, _, left = self.margins_mm
        return self.width_mm - left - right

    @property
    def drawable_height_mm(self) -> float:
        """Height of the drawable area in millimetres."""
        top, _, bottom, _ = self.margins_mm
        return self.height_mm - top - bottom

    def to_vpype_page_size(self) -> str:
        """Generate vpype page size string (e.g., '210x297mm')."""
        return f"{self.width_mm}x{self.height_mm}mm"


class PointSettings(BaseModel):
    """Settings for small bright point detection and marks.

    Parameters
    ----------
    mark : {'none', 'ring', 'star'}
        Mark drawn at each point. ``none`` only leaves the clean paper disc.
        Default ``star``.
    size : float
        Radius of the clean paper disc and scale of the mark in millimetres.
        Default 1.5.
    max : int
        Largest number of points kept, >= 1. Points are ranked by
        contrast x estimated radius (strongest and largest first). Default 80.
    min_radius : float
        Smallest point radius kept, in millimetres. Default 0.5.
    max_radius : float
        Largest point radius kept, in millimetres. Default 2.0.
    contrast : float
        Minimum local lightness jump (0 - 1). Default 0.35; higher rejects
        faint prints and highlights on light clothing.
    catchlights : bool
        Leave points inside skin as clean paper only (no ring or star), and
        drop skin highlights larger than ``catchlight_radius``. Default True.
    catchlight_radius : float
        Largest skin highlight radius kept, in millimetres (0.2 - 5). Default 1.0.
    """

    mark: Literal["none", "ring", "star"] = "star"
    size: float = Field(default=1.5, gt=0.0, le=20.0)
    max: int = Field(default=80, ge=1, le=1000)
    min_radius: float = Field(default=0.5, ge=0.05, le=10.0)
    max_radius: float = Field(default=2.0, ge=0.1, le=20.0)
    contrast: float = Field(default=0.35, ge=0.0, le=1.0)
    catchlights: bool = True
    catchlight_radius: float = Field(default=1.0, gt=0.0, le=5.0)

    def model_post_init(self, __context: object) -> None:
        """Require a non-empty radius range."""
        if self.max_radius < self.min_radius:
            raise ValueError("max_radius must be at least min_radius")


class ImageRef(BaseModel):
    """Reference to an input image with processing settings.

    Attributes
    ----------
    path : Path
        Path to the image file.
    filters : FilterPipeline
        Filter pipeline to apply to the image.
    dpi : int
        Target DPI for the image when converting to plot coordinates.
    auto_orient : bool
        Apply the image's EXIF orientation when loading. True by default;
        false keeps the stored pixel orientation, so old project files load
        with rotation applied.
    remove_background : {"people", "any"} | None
        Remove the photo's background with a local model before drawing
        (:mod:`penpath.core.image.cutout`, optional ``ml`` extra): ``people``
        keeps the people, ``any`` the main subject. The background becomes
        blank paper. None (the default) keeps the photo as it is.
    upscale : {"auto", "always"} | None
        Enlarge the photo 4x with a local model before anything else
        (:func:`penpath.core.image.upscale.upscale`, ``ml`` extra): ``auto``
        only when the photo is smaller than the working resolution,
        ``always`` every time (photos up to 2 MP). ``None`` (default) is off.
    auto_equalize : bool
        Stretch the working image's luminance range to 0-255 once, before
        palette separation. True by default; old project files load as true.
    equalize_levels : bool
        Equalise each pen's image onto the drawing algorithm's own tone steps
        just before drawing, so every step gets about the same share of the
        inked pixels (see ``penpath.core.drawing.tone_targets``). False by
        default.
    auto_levels_clip : float
        Percent of pixels ignored at each end when auto equalize measures the
        tonal range (0 - 10, default 0 = darkest and lightest pixel). 0.5
        makes it robust to a few extreme pixels.
    tone_feedback : int
        Correction passes (0 - 3, default 0 = off): after drawing, the real ink
        (pen-wide strokes, blurred) is compared with the image's tone and the
        image is darkened or lightened where they differ before drawing again
        (see ``penpath.core.coverage.tone_feedback``).
    max_coverage : float
        Largest share of the paper ink may cover where the source is black,
        measured with the pen width (0 - 1, default 0.8). Lighter tones scale
        down in proportion; 1.0 turns the cap off. See
        :mod:`penpath.core.coverage`.
    background : bool | None
        Mask paper-level pixels before palette separation. ``None`` follows
        the mode: on for a palette, off for a single pen, so old project files
        keep today's single-pen output.
    background_threshold : float
        Maximum CIE Lab distance from the detected paper colour treated as no
        ink. Documented default 10.0; old project files load with it.
    background_method : {'global', 'local'}
        How paper is found: ``local`` follows a smooth per-pixel paper field so
        lighting gradients and shadows stay no-ink; ``global`` uses one detected
        colour, reproducing the original mask. Defaults to ``local``, so older
        project files without the key load with the new behaviour.
    saturation : float
        CIE Lab chroma multiplier applied to the working image before palette
        separation. 1.0 (the default) is off; old project files load as 1.0.
    palette_adapt : bool
        Choose the multiplier automatically from the image and the palette.
        False by default; an explicit ``saturation`` takes precedence.
    key_layer : bool | None
        Trace a final black layer of edge/contour strokes on top of the colour
        layers. ``None`` follows the mode: on with more than one pen, off for a
        single pen. Old project files load as ``None``, so they keep one layer.
    palette_split : {"mix", "nearest"}
        How a colour photo is split across a palette's pens
        (:func:`penpath.core.image.separate.separate_palette`): ``mix`` (default)
        blends up to two colour pens plus black per colour; ``nearest`` gives
        every pixel to one pen (the behaviour before 0.3.0).
    background_density : float
        Line density of the background relative to the subject, (0.2, 1]. 1
        (default) is off. Below 1 the background is drawn as if with a pen
        ``1 / density`` times wider, so its lines are further apart while the
        tone stays; only for styles whose spacing follows the pen width
        (``hatch``, ``patch_hatch``, ``flow_hatch``).
    background_subject : str
        Where the subject is for ``background_density``: ``any`` (default) or
        ``people`` to find it with the cut-out model (``ml`` extra, cached),
        or a mask file (transparency, or white = subject). Also used by
        ``background_pfm`` and ``background_gap``.
    background_pfm : str | None
        Style for the background, a PFM id or ``PFM:PRESET`` (e.g.
        ``hatch`` or ``flow_hatch:single``), with its default settings; the
        subject keeps the main style. ``None`` (default) draws both with the
        main style. Combines with ``background_density``, which then applies to
        this style.
    background_gap : float
        Blank band in mm left between the subject and the background
        (default 0). Works on its own or with ``background_density`` /
        ``background_pfm``.
    subject_outline : bool
        Draw the subject's smoothed silhouette (from ``background_subject``)
        with the main pen, as one more region step (default False). Outlines
        shorter than 10 mm are left out.
    points : PointSettings | None
        Small bright points (fairy lights, bokeh, catchlights) drawn as clean
        paper discs with deliberate marks, off by default. CLI:
        ``--points mark=star,size=1.5,max=80``.
    skin : str
        Skin mask path, or ``auto`` to find skin by colour in ``penpath
        convert`` (cached); empty (default) leaves skin like the rest. With
        the skin mask only the darkest ``skin_share`` of each patch is hatched
        in every tone style. CLI: ``--skin auto`` or a mask file.
    skin_share : float
        Share of each skin patch's darkest pixels that stays visible to the
        drawing style (0 - 1). Default 0.15.
    skin_island : float
        Smallest skin patch treated, in square millimetres (>= 0). Default 25.
    skin_ramp : float
        Width of the tone ramp that fades the skin lift out across the mask
        edge, in millimetres (>= 0). Default 1.5; 0 gives a hard cut-out.
    skin_lines : bool
        Draw eyes, mouths and folds as fine feature lines on top for styles
        that have no feature-line pass of their own. Default True.
    outline_method : {"canny", "fdog"}
        Edge detector for the key layer and the ``outline`` style
        (:class:`penpath.core.drawing.outline.OutlineSettings.edge_method`).
        Default ``canny``.
    """

    path: Path
    filters: FilterPipeline
    dpi: int = Field(default=300, ge=72, le=2400)
    auto_orient: bool = True
    remove_background: Literal["people", "any"] | None = None
    upscale: Literal["auto", "always"] | None = None
    auto_equalize: bool = True
    equalize_levels: bool = False
    auto_levels_clip: float = Field(default=0.0, ge=0.0, le=10.0, allow_inf_nan=False)
    tone_feedback: int = Field(default=0, ge=0, le=3)
    max_coverage: float = Field(default=0.8, gt=0.0, le=1.0, allow_inf_nan=False)
    background: bool | None = None
    background_threshold: float = Field(
        default=DEFAULT_BACKGROUND_THRESHOLD, ge=0.0, allow_inf_nan=False
    )
    background_method: Literal["global", "local"] = "local"
    saturation: float = Field(default=1.0, ge=0.0, le=3.0, allow_inf_nan=False)
    palette_adapt: bool = False
    key_layer: bool | None = None
    palette_split: Literal["mix", "nearest"] = "mix"
    outline_method: Literal["canny", "fdog"] = "canny"
    background_density: float = Field(default=1.0, ge=0.2, le=1.0, allow_inf_nan=False)
    background_subject: str = "any"
    background_pfm: str | None = None
    background_gap: float = Field(default=0.0, ge=0.0, le=20.0, allow_inf_nan=False)
    subject_outline: bool = False
    points: PointSettings | None = None
    skin: str = ""
    skin_share: float = Field(default=0.15, ge=0.0, le=1.0)
    skin_island: float = Field(default=25.0, ge=0.0)
    skin_ramp: float = Field(default=1.5, ge=0.0)
    skin_lines: bool = True

    @field_validator("path")
    @classmethod
    def validate_path(cls, v: Path) -> Path:
        """Validate that the path exists and is a file."""
        if not v.exists():
            raise ValueError(f"Image file not found: {v}")
        if not v.is_file():
            raise ValueError(f"Path is not a file: {v}")
        return v


class PFMSettings(BaseModel):
    """Base settings for a Pen Follower Module (PFM)."""

    pfm_type: str = Field(..., min_length=1)

    def get_settings_model(self) -> type[BaseModel]:
        """Get the Pydantic model class for this PFM's settings."""
        from penpath.core.drawing.registry import get_pfm

        _, settings_model = get_pfm(self.pfm_type)
        return settings_model

    def to_typed_settings(self) -> BaseModel:
        """Convert to the specific PFM settings model.

        PFMs such as ``SketchLinesPFM`` keep their algorithm settings in a
        nested ``settings`` field. Use that payload when present so the
        settings the user gave reach the algorithm; flat PFM layouts pass
        their dumped fields straight through.
        """
        model_class = self.get_settings_model()
        nested = getattr(self, "settings", None)
        if isinstance(nested, model_class):
            return nested
        data = self.model_dump(exclude={"pfm_type"})
        nested = data.get("settings")
        if isinstance(nested, dict):
            return model_class(**nested)
        return model_class(**data)


class SketchLinesPFM(PFMSettings):
    """Sketch Lines PFM settings."""

    pfm_type: Literal["sketch_lines"] = "sketch_lines"
    settings: SketchLinesSettings = Field(default_factory=SketchLinesSettings)


class SketchSquaresPFM(PFMSettings):
    """Sketch Squares PFM settings."""

    pfm_type: Literal["sketch_squares"] = "sketch_squares"
    settings: SketchSquaresSettings = Field(default_factory=SketchSquaresSettings)


class SpiralPFM(PFMSettings):
    """Spiral Sawtooth PFM settings."""

    pfm_type: Literal["spiral_sawtooth"] = "spiral_sawtooth"
    settings: SpiralSettings = Field(default_factory=SpiralSettings)


class _EmptyPFMSettings(BaseModel):
    pass


class RegisteredPFM(PFMSettings):
    """PFM wrapper whose settings validate against the registered PFM model."""

    pfm_type: str = Field(..., min_length=1)
    settings: SerializeAsAny[BaseModel] = Field(default_factory=_EmptyPFMSettings)

    @model_validator(mode="before")
    @classmethod
    def validate_registered_settings(cls, data: object) -> object:
        """Validate the nested settings with this PFM's registered model."""
        if not isinstance(data, dict):
            return data
        pfm_type = data.get("pfm_type")
        if not isinstance(pfm_type, str):
            return data

        from penpath.core.drawing.registry import get_pfm

        try:
            _, settings_model = get_pfm(pfm_type)
        except KeyError as e:
            raise ValueError(f"Unknown PFM: {pfm_type}") from e
        raw_settings = data.get("settings", {})
        if isinstance(raw_settings, BaseModel):
            raw_settings = raw_settings.model_dump()
        validated = dict(data)
        validated["settings"] = settings_model.model_validate(raw_settings)
        return validated


_PFM_WRAPPERS: dict[str, type[PFMSettings]] = {
    "sketch_lines": SketchLinesPFM,
    "sketch_squares": SketchSquaresPFM,
    "spiral_sawtooth": SpiralPFM,
}


def make_pfm_settings(pfm_type: str, settings: BaseModel) -> PFMSettingsUnion:
    """Build the typed project PFM wrapper for a registered PFM and its settings."""
    from penpath.core.drawing.registry import get_pfm

    _, settings_model = get_pfm(pfm_type)
    validated = (
        settings
        if isinstance(settings, settings_model)
        else settings_model.model_validate(settings.model_dump())
    )
    wrapper_cls = _PFM_WRAPPERS.get(pfm_type, RegisteredPFM)
    wrapper = wrapper_cls.model_validate({"pfm_type": pfm_type, "settings": validated})
    return cast("PFMSettingsUnion", wrapper)


PFMSettingsUnion = SketchLinesPFM | SketchSquaresPFM | SpiralPFM | RegisteredPFM


class ColourPen(BaseModel):
    """A pen for the part of the photo near its own colour (``colour_pens``).

    The picture is drawn as usual; the strokes inside the colour region are
    moved to this pen's layer, so e.g. the red hats in a portrait are drawn
    with a red pen and the rest stays in the main pen.

    Attributes
    ----------
    pen : Pen
        The pen for the region.
    hue : float | None
        CIE Lab hue in degrees to match; ``None`` uses the pen's own colour.
    width : float
        Half-width of the hue window in degrees, in ``(0, 180]``. Default 25.
    min_chroma : float
        Lab chroma a pixel needs to count (default 25: coloured objects, not
        dark hair or walls).
    min_saturation : float
        Lab saturation ``C / sqrt(C^2 + L^2)`` a pixel needs (default 0.75:
        deep colours, dark or bright).
    min_area : float
        Patches smaller than this many square millimetres are dropped
        (default 20).
    protect_skin : bool
        Keep skin out of the region (default True).
    mask : str | None
        A mask file (white = region) used instead of the colour match.
    """

    pen: Pen
    hue: float | None = Field(default=None, ge=0.0, lt=360.0)
    width: float = Field(default=25.0, gt=0.0, le=180.0)
    min_chroma: float = Field(default=25.0, ge=0.0)
    min_saturation: float = Field(default=0.75, ge=0.0, le=1.0)
    min_area: float = Field(default=20.0, ge=0.0)
    protect_skin: bool = True
    mask: str | None = None


class TextItem(BaseModel):
    """One line of single-stroke text placed on the paper.

    Attributes
    ----------
    text : str
        Text to draw.
    font : str
        Hershey font name (``futural``, ``scripts``, ``gothic``, ...).
    size_mm : float
        Font height in millimetres (> 0).
    at : str
        Anchor ``horizontal,vertical``: horizontal is ``left``/``center`` /
        ``right``, vertical is ``top``/``middle``/``bottom``.
    position : tuple[float, float] | None
        Explicit anchor point ``(x_mm, y_mm)`` on the page; when omitted the
        anchor is taken from the page margins or the drawing's ink bounds,
        inset by ``inset_mm`` so text does not touch the plot edge.
    relative_to : {'page', 'drawing'}
        What ``at`` refers to when ``position`` is omitted: the drawable page
        area or the drawing's ink bounding box.
    scale : float
        Extra scale factor (> 0). 1.0 keeps ``size_mm``.
    rotation_deg : float
        Rotation in degrees clockwise on the page.
    pen : str
        Existing pen name to draw the text in, or a pen preset/inline spec.
        Empty (the default) puts the text on its own ``text`` layer using the
        main pen's width and colour.
    knockout_mm : float
        Clear the drawing's strokes within this distance of the text strokes
        (>= 0; 0 = off). Useful for a caption over full-bleed hatching.
    line_index : int
        Index of this line in a stacked block (0-based). Usually set by the
        repeated CLI ``--text`` option.
    line_count : int
        Number of lines in the stacked block. 1 (default) is a single line.
    line_spacing : float
        Line step as a multiple of ``size_mm`` (default 1.2).
    """

    text: str = Field(..., min_length=1)
    font: str = "futural"
    size_mm: float = Field(default=12.0, gt=0.0)
    at: str = "right,bottom"
    position: tuple[float, float] | None = None
    relative_to: Literal["page", "drawing"] = "page"
    scale: float = Field(default=1.0, gt=0.0)
    rotation_deg: float = 0.0
    pen: str = ""
    inset_mm: float = Field(default=2.0, ge=0.0)
    knockout_mm: float = Field(default=0.0, ge=0.0)
    line_index: int = Field(default=0, ge=0)
    line_count: int = Field(default=1, ge=1)
    line_spacing: float = Field(default=1.2, gt=0.0)

    @field_validator("font")
    @classmethod
    def validate_font(cls, value: str) -> str:
        """Check the font name against the bundled Hershey fonts."""
        from penpath.core.text import font_names

        if value not in font_names():
            raise ValueError(f"unknown text font '{value}'; use one of: {', '.join(font_names())}")
        return value

    @field_validator("at")
    @classmethod
    def validate_at(cls, value: str) -> str:
        """Check the anchor format."""
        from penpath.core.text import parse_anchor

        parse_anchor(value)
        return value


class Frame(BaseModel):
    """A decorative frame round the picture (#319).

    Attributes
    ----------
    style : FrameStyle
        ``plain``, ``rounded``, ``cut`` and ``notched`` (corner shapes),
        ``oval`` and ``arch`` (the drawing is clipped inside), ``band`` (a
        hatched band), ``corners`` (lines crossing into corner squares) or
        ``sketch`` (hand-drawn lines that overshoot the corners).
    lines : int
        Lines one inside the other (1 - 6). For ``sketch``, passes over the
        same line. Default 1.
    gap_mm : float
        Distance between the lines, and between the hatches of ``band``, in
        millimetres (> 0). Default 1.5.
    size_mm : float | None
        Corner size, band width, corner square or overshoot, by style, in
        millimetres (> 0). ``None`` uses the style's own default.
    margin_mm : float
        Extra blank paper outside the frame, added to the paper margin, in
        millimetres (>= 0). Default 0.
    padding_mm : float
        Blank paper between the frame and the drawing in millimetres (>= 0).
        Default 2.
    around : {'picture', 'page'}
        Fit the frame to the picture, or to the whole drawable area.
    pen : str
        Existing pen name, pen preset or inline spec. Empty (the default) uses
        the main pen's layer.
    seed : int
        Seed of the ``sketch`` style's wobble (>= 0). Default 0.
    """

    model_config = ConfigDict(extra="forbid")

    style: FrameStyle = "plain"
    lines: int = Field(default=1, ge=1, le=6)
    gap_mm: float = Field(default=1.5, gt=0.0, le=50.0)
    size_mm: float | None = Field(default=None, gt=0.0, le=200.0)
    margin_mm: float = Field(default=0.0, ge=0.0)
    padding_mm: float = Field(default=2.0, ge=0.0)
    around: Literal["picture", "page"] = "picture"
    pen: str = ""
    seed: int = Field(default=0, ge=0)


class StyleLayer(BaseModel):
    """A part of the photo drawn its own way (``layers``, #469).

    Attributes
    ----------
    name : str
        What the part is, e.g. ``sky``; used in messages.
    masks : list[str]
        Mask files (white = in the layer, or a cut-out's opaque pixels), or
        ``people`` / ``any`` to find the subject with the cut-out model. The
        layer covers all of them together.
    blank : bool
        Leave the part as paper.
    pfm : PFMSettingsUnion | None
        Style of the part. A project file may also give a name, with a preset
        if wanted: ``pfm: flow_hatch:single``. ``None`` uses the main style.
    density : float
        Share of the usual lines, in ``[0.2, 1]``; below 1 needs a hatch style.
    pen : Pen | None
        Pen of the part, drawn as its own pen layer; parts with the same pen
        share one. A project file may also give a preset or ``WIDTH[,COLOR]``:
        ``pen: 0.5,#2E7D32``. ``None`` uses the project's pen.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1)
    masks: list[str] = Field(..., min_length=1)
    blank: bool = False
    pfm: PFMSettingsUnion | None = None
    density: float = Field(default=1.0, ge=0.2, le=1.0, allow_inf_nan=False)
    pen: Pen | None = None

    @field_validator("pen", mode="before")
    @classmethod
    def validate_pen_name(cls, value: object) -> object:
        """Accept a preset or ``WIDTH[,COLOR]`` in place of a pen's settings."""
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = str(value)  # `pen: 0.5` in YAML
        if not isinstance(value, str):
            return value
        from penpath.core.resolve import ResolutionError, resolve_pen

        try:
            return resolve_pen(value)
        except ResolutionError as e:
            raise ValueError(str(e)) from e

    @field_validator("pfm", mode="before")
    @classmethod
    def validate_pfm_name(cls, value: object) -> object:
        """Accept a style's name in place of its settings."""
        if not isinstance(value, str):
            return value
        from penpath.core.resolve import ResolutionError, resolve_pfm

        try:
            return resolve_pfm(value, {})
        except ResolutionError as e:
            raise ValueError(str(e)) from e

    @model_validator(mode="after")
    def validate_blank(self) -> StyleLayer:
        """Refuse a style, a density or a pen on a blank layer: they would do nothing."""
        if self.blank and (self.pfm is not None or self.density < 1.0 or self.pen is not None):
            raise ValueError(f"layer '{self.name}' is blank: remove its 'pfm', 'density' and 'pen'")
        return self


class Project(BaseModel):
    """Complete project configuration for penpath.

    Attributes
    ----------
    image : ImageRef
        Input image reference with filters and DPI.
    paper : Paper
        Paper configuration.
    pen : Pen | None
        Single pen for old-style projects; mutually exclusive with ``pens``.
    pens : list[Pen]
        Pens in drawing order; mutually exclusive with ``pen``.
    background_pen : Pen | None
        Pen for the background region (#255), drawn as its own layer, e.g. a
        lighter colour so the subject stands out. Needs a single ``pen``, not
        ``pens``; the subject comes from ``image.background_subject``.
    colour_pens : list[ColourPen]
        Pens for parts of the photo by colour (e.g. red hats in a red pen),
        each its own layer, matched in order. Needs a single ``pen``.
    layers : list[StyleLayer]
        Parts of the photo drawn in their own style or left blank, by mask.
        The first layer that covers a point draws it; the rest of the photo
        uses ``pfm``. Needs a single ``pen``; a layer can have its own.
    palette_name : str | None
        Name of the built-in palette ``pens`` came from, when there is one.
        Excluded from dumps; the project file writes it as ``palette:``.
    pfm : PFMSettingsUnion
        Pen Follower Module settings (discriminated union). The saved look's
        values are resolved into these settings; explicit CLI overrides win.
    style : StyleName | None
        Saved look that selected the settings, if any. ``outline`` also runs
        the edge pass; ``None`` keeps the default path.
    text : list[TextItem]
        Single-stroke text lines placed on the page. Empty by default, so old
        projects and drawings without text are unchanged.
    frame : Frame | None
        Decorative frame round the picture; the photo is made smaller to fit
        inside it. ``None`` (the default) draws no frame.
    output_path : Path
        Output SVG file path.
    """

    image: ImageRef
    paper: Paper
    pen: Pen | None = None
    pens: list[Pen] = Field(default_factory=list)
    background_pen: Pen | None = None
    colour_pens: list[ColourPen] = Field(default_factory=list)
    layers: list[StyleLayer] = Field(default_factory=list)
    palette_name: str | None = Field(default=None, exclude=True)
    pfm: PFMSettingsUnion
    style: StyleName | None = None
    text: list[TextItem] = Field(default_factory=list)
    frame: Frame | None = None
    output_path: Path

    @field_validator("output_path")
    @classmethod
    def validate_output_path(cls, v: Path) -> Path:
        """Ensure output path has .svg extension."""
        if v.suffix.lower() != ".svg":
            raise ValueError("Output path must have .svg extension")
        return v

    @model_validator(mode="after")
    def validate_pen_selection(self) -> Project:
        """Require exactly one of a single pen or an ordered pen list."""
        if self.pen is not None and self.pens:
            raise ValueError("Project cannot set both 'pen' and 'pens': use one")
        if self.pen is None and not self.pens:
            raise ValueError("Project requires either 'pen' or 'pens'")
        if self.background_pen is not None and self.pens:
            raise ValueError("'background_pen' works with a single 'pen', not with 'pens'")
        if self.colour_pens and self.pens:
            raise ValueError("'colour_pens' work with a single 'pen', not with 'pens'")
        self.check_layers()
        return self

    def check_layers(self) -> None:
        """Raise ``ValueError`` if ``layers`` meet an option they don't work with yet."""
        if not self.layers:
            return
        image = self.image
        clashes = {
            "several pens (use a single 'pen')": bool(self.pens),
            "'background_pen'": self.background_pen is not None,
            "'background_density'": image.background_density < 1.0,
            "'background_pfm'": image.background_pfm is not None,
            "'background_gap'": image.background_gap > 0.0,
            "'subject_outline'": image.subject_outline,
            "'image.skin' (set 'skin' in a layer's own style instead)": bool(image.skin),
        }
        found = [name for name, clash in clashes.items() if clash]
        if found:
            raise ValueError(f"'layers' don't work with {', '.join(found)}")

    @property
    def palette(self) -> list[Pen]:
        """Effective pens in drawing order, falling back to the single pen."""
        if self.pens:
            return list(self.pens)
        if self.pen is None:
            raise ValueError("Project has no pens")
        return [self.pen]

    @property
    def draws_with_one_pen(self) -> bool:
        """Whether the whole photo is drawn with the one pen of the project."""
        return (
            len(self.palette) == 1
            and self.background_pen is None
            and not self.colour_pens
            and all(layer.pen is None for layer in self.layers)
        )

    def model_dump_for_vpype(self) -> dict[str, Any]:
        """Dump project as a dict suitable for vpype pipeline construction."""
        pen = self.palette[0]
        return {
            "page_size": self.paper.to_vpype_page_size(),
            "layer_name": pen.to_vpype_layer_name(),
            "pen_width_mm": pen.width_mm,
            "pen_color": pen.color,
            "pen_opacity": pen.opacity,
        }


__all__ = [
    "FitMode",
    "Frame",
    "FrameStyle",
    "ImageRef",
    "PFMSettings",
    "PFMSettingsUnion",
    "Palette",
    "Paper",
    "Pen",
    "PointSettings",
    "Project",
    "RegisteredPFM",
    "SketchLinesPFM",
    "SketchSquaresPFM",
    "SpiralPFM",
    "StyleLayer",
    "TextItem",
    "make_pfm_settings",
]
