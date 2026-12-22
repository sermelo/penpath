"""Suggest ways to draw a photo: measure it, then apply written rules (#254).

``suggest`` measures a photo (:func:`measure_photo`), names what kind of picture
it is (:func:`picture_kind`) and returns up to five :class:`Suggestion` objects,
best first, each with a reason and a ready ``penpath convert`` command.

The order comes from rules, not from a likeness score: scores prefer dense
drawings over better-looking ones (``docs/DECISIONS.md``). Judge the result by
eye, on the sheet ``penpath suggest --render`` draws.

The subject is found with the cut-out models (``ml`` extra). Without them the
other measurements still work and :attr:`Advice.notes` says what is missing.
"""

from __future__ import annotations

import shlex
import tempfile
import textwrap
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage  # type: ignore[import-untyped]

from penpath.core.drawing.registry import get_pfm
from penpath.core.image.denoise import estimate_noise
from penpath.core.image.depth_model import ModelError, model_path
from penpath.core.image.load import flatten_alpha, load_image
from penpath.core.image.skin import skin_mask
from penpath.core.models import ImageRef
from penpath.core.resolve import build_filter_pipeline, build_project

if TYPE_CHECKING:
    from penpath.core.models import Project

Kind = Literal["person", "subject", "building", "graphic", "scene"]
"""What a photo mostly shows; ``subject`` is one clear thing that isn't surely a person."""

Need = Literal["grainy", "small", "flat", "dark", "colourful"]
"""What stands out about a photo and changes how it is drawn."""

SUGGESTIONS = 5
MAX_PER_STYLE = 2

_SIDE = 600  # long side the photo is measured at, so sizes in pixels mean the same
_NOISE_BLOCK = 32
_SMALL_PX = 600
_GRAINY = 6.0
_FLAT_RANGE = 0.45
_DARK_SHARE = 0.6
_BUSY = 0.03
_SUBJECT_SHARE = 0.1  # smaller masks are often stray blobs
_NEARLY_WHITE = 0.15
_COLOURFUL = 45.0

_SHEET_PAPER = {"a4": "a5", "297x210": "210x148"}
"""The sheet's drawings are made at half the size: several times faster, and A4 detail
would not show in a tile."""

Progress = Callable[[int, int], None]


@dataclass(frozen=True)
class PhotoFacts:
    """Measurements of one photo. Shares are 0 - 1 of the picture.

    Attributes
    ----------
    width, height : int
        Size in pixels, as shown (EXIF orientation applied).
    noise : float
        Grain in the photo's calmest patches, as a standard deviation of 0 - 255.
    tone_range : float
        Distance between the 5 % darkest and 5 % lightest tones, 0 - 1.
    dark : float
        Share of dark pixels, on the subject when one was found.
    colour : float
        Colourfulness (Hasler and Suesstrunk 2003); 0 is grey, above 45 is vivid.
    flat_colour : float
        Share covered by the eight most common colours: near 1 for a logo.
    edges : float
        Share of pixels on an edge.
    straight : float
        Length of straight lines relative to all edges.
    upright : float
        Share of the strong edges that are level or vertical.
    skin : float
        Share that is skin, inside the people found when the model is there.
    subject : float | None
        Share the main subject covers; ``None`` when it was not looked for
        (no models, or a photo too grainy for them).
    background_edges : float | None
        Share of background pixels on an edge: how busy it is.
    background_ink : float
        Mean darkness of the background, 0 (white) - 1 (black): what hatching it would
        cost. 0 when no subject was found.
    person : bool
        Whether the subject looks like a person.
    """

    width: int
    height: int
    noise: float
    tone_range: float
    dark: float
    colour: float
    flat_colour: float
    edges: float
    straight: float
    upright: float
    skin: float
    subject: float | None = None
    background_edges: float | None = None
    background_ink: float = 0.0
    person: bool = False

    @property
    def cut_out(self) -> bool:
        """The subject reads better alone: what is round it is busy, or not nearly white."""
        busy = self.background_edges is not None and self.background_edges >= _BUSY
        return busy or self.background_ink >= _NEARLY_WHITE


@dataclass(frozen=True)
class Suggestion:
    """One way to draw the photo.

    Attributes
    ----------
    pfm : str
        Style, as ``PFM`` or ``PFM:PRESET``.
    reason : str
        One sentence on why it suits this photo.
    settings : dict[str, object]
        Style settings (``-s``).
    filters : tuple[str, ...]
        Image filters (``-f``), in order.
    image : dict[str, object]
        :class:`~penpath.core.models.ImageRef` fields, e.g. ``remove_background``.
    paper : str
        Paper preset or ``WIDTHxHEIGHT``.
    """

    pfm: str
    reason: str
    settings: dict[str, object] = field(default_factory=dict)
    filters: tuple[str, ...] = ()
    image: dict[str, object] = field(default_factory=dict)
    paper: str = "a4"

    def arguments(self, photo: str | Path, output: str | Path) -> list[str]:
        """``penpath`` arguments that draw this suggestion to ``output``."""
        args = ["convert", str(photo), "-o", str(output), "--pfm", self.pfm]
        for key, value in self.settings.items():
            text = str(value).lower() if isinstance(value, bool) else str(value)
            args += ["-s", f"{key}={text}"]
        for spec in self.filters:
            args += ["-f", spec]
        for key, value in self.image.items():
            args.append(_IMAGE_OPTIONS[key].format(value))
        return [*args, "--paper", self.paper]

    def command(self, photo: str | Path, output: str | Path) -> str:
        """Return the same as one line to paste in a shell."""
        return shlex.join(["penpath", *self.arguments(photo, output)])

    def project(self, photo: str | Path, output: str | Path) -> Project:
        """Build the project that :meth:`command` draws."""
        project = build_project(
            photo,
            pfm=self.pfm,
            paper=self.paper,
            settings=self.settings,
            filters=self.filters or None,
            output_path=output,
        )
        project.image = project.image.model_copy(update=self.image)
        return project

    def values(self) -> dict[str, object]:
        """Dotted project values that turn any project into this drawing, for a session step.

        For :func:`penpath.core.session.variants.with_values`. The image settings a
        suggestion can choose are all set, so none is left over from another one; the
        page, pens, texts and frame are not touched.
        """
        keys = ("background_density", *_IMAGE_OPTIONS)
        image = {key: ImageRef.model_fields[key].default for key in keys} | self.image
        filters = build_filter_pipeline(self.filters or ("grayscale:method=luminance",))
        return {
            "pfm": self.pfm,
            **{f"pfm.settings.{key}": value for key, value in self.settings.items()},
            "image.filters": filters.model_dump(mode="json"),
            **{f"image.{key}": value for key, value in image.items()},
        }


_IMAGE_OPTIONS = {
    "remove_background": "--remove-background={}",
    "upscale": "--upscale={}",
    "auto_levels_clip": "--auto-levels-clip={}",
    "background_pfm": "--background-pfm={}",
    "background_subject": "--background-subject={}",
    "background_gap": "--background-gap={}",
    "skin": "--skin={}",
    "skin_share": "--skin-share={}",
    "skin_island": "--skin-island={}",
}


@dataclass(frozen=True)
class Advice:
    """What :func:`suggest` found out: the facts, the kind and the suggestions, best first.

    ``notes`` say in words what ``needs`` names; ``models`` is whether the subject models
    could be used.
    """

    facts: PhotoFacts
    kind: Kind
    suggestions: tuple[Suggestion, ...]
    notes: tuple[str, ...] = ()
    needs: tuple[Need, ...] = ()
    models: bool = True


def _calm_noise(grey: NDArray[np.float64]) -> float:
    """Grain in the calmest tenth of the blocks, so brick or leaves don't count as noise."""
    step = _NOISE_BLOCK
    levels = []
    for top in range(0, grey.shape[0] - step + 1, step):
        for left in range(0, grey.shape[1] - step + 1, step):
            block = grey[top : top + step, left : left + step]
            if 20.0 < block.mean() < 235.0:  # clipped tones hide the grain
                levels.append(estimate_noise(block))
    return float(np.quantile(levels, 0.1)) if levels else estimate_noise(grey)


def _line_facts(grey: NDArray[np.float64]) -> tuple[NDArray[np.bool_], float, float]:
    """Edge pixels, straight-line length over edge length, and the level/vertical share."""
    from skimage.feature import canny
    from skimage.transform import probabilistic_hough_line

    edges = np.asarray(canny(grey, sigma=2.0, low_threshold=0.04, high_threshold=0.1))  # type: ignore[no-untyped-call]
    lines = probabilistic_hough_line(  # type: ignore[no-untyped-call]
        edges, threshold=10, line_length=40, line_gap=3, rng=1
    )
    length = sum(float(np.hypot(a[0] - b[0], a[1] - b[1])) for a, b in lines)
    gy, gx = np.gradient(ndimage.gaussian_filter(grey, 1.5))
    weight = np.hypot(gx, gy)
    strong = weight * (weight > np.quantile(weight, 0.8))
    angle = np.degrees(np.arctan2(gy, gx)) % 90.0
    square = np.minimum(angle, 90.0 - angle) < 8.0
    total = float(strong.sum())
    upright = float((strong * square).sum()) / total if total > 0.0 else 0.0
    return edges, length / max(int(edges.sum()), 1), upright


def _colourfulness(rgb: NDArray[np.float64]) -> float:
    red_green = rgb[..., 0] - rgb[..., 1]
    yellow_blue = 0.5 * (rgb[..., 0] + rgb[..., 1]) - rgb[..., 2]
    spread = np.hypot(red_green.std(), yellow_blue.std())
    return float(spread + 0.3 * np.hypot(red_green.mean(), yellow_blue.mean()))


def _flat_colour(rgb: NDArray[np.float64]) -> float:
    codes = (rgb.astype(np.int64) // 8) @ np.array([1024, 32, 1])
    counts = np.sort(np.bincount(codes.ravel()))[::-1]
    return float(counts[:8].sum() / codes.size)


def _subject_masks(
    path: Path,
    photo: Image.Image,
    size: tuple[int, int],
    *,
    download: bool,
    progress: Progress | None,
) -> dict[str, NDArray[np.bool_]]:
    """People and main-subject masks at ``size`` (cached). Raises ModelError without the models."""
    from penpath.core.image.cutout import MODELS, auto_mask_path, load_mask

    for model in MODELS.values():
        model_path(model.file, download=download, progress=progress)
    return {
        subject: load_mask(auto_mask_path(path, photo, subject), size) > 0.5 for subject in MODELS
    }


def measure_photo(
    path: str | Path,
    *,
    models: bool = True,
    download: bool = True,
    progress: Progress | None = None,
) -> PhotoFacts:
    """Measure a photo.

    Parameters
    ----------
    path : str | Path
        The photo.
    models : bool
        Find the subject with the cut-out models (default). They need the ``ml`` extra.
    download : bool
        Download the models (about 355 MB in all, once) when they are missing.
    progress : Callable[[int, int], None] | None
        Called with ``(bytes_done, bytes_total)`` while downloading.

    Raises
    ------
    ModelError
        If ``models`` is true and the extra or a model is missing.
    ImageLoadError
        If the photo cannot be read.
    """
    photo = load_image(path)
    flat = flatten_alpha(photo).convert("RGB")
    scale = min(1.0, _SIDE / max(flat.size))
    size = (max(1, round(flat.width * scale)), max(1, round(flat.height * scale)))
    small = flat.resize(size, Image.Resampling.LANCZOS)
    rgb = np.asarray(small, np.float64)
    grey = np.asarray(small.convert("L"), np.float64) / 255.0
    edges, straight, upright = _line_facts(grey)
    skin = skin_mask(small)
    low, high = np.quantile(grey, (0.05, 0.95))
    facts = PhotoFacts(
        width=photo.width,
        height=photo.height,
        noise=_calm_noise(np.asarray(flat.convert("L"), np.float64)),
        tone_range=float(high - low),
        dark=float((grey < 0.25).mean()),
        colour=_colourfulness(rgb),
        flat_colour=_flat_colour(rgb),
        edges=float(edges.mean()),
        straight=straight,
        upright=upright,
        skin=float(skin.mean()),
    )
    if not models or facts.noise >= _GRAINY:  # the models misread grainy photos
        return facts
    masks = _subject_masks(Path(path), photo, size, download=download, progress=progress)
    people, anything = masks["people"], masks["any"]
    # The people model also fires on animals and flowers; skin tells them apart.
    skin_in_people = float((skin & people).sum() / max(int(people.sum()), 1))
    person = bool(people.mean() >= _SUBJECT_SHARE and skin_in_people >= 0.15)
    mask = people if person or anything.mean() < 0.05 else anything
    around = ~ndimage.binary_dilation(mask, iterations=6)
    return replace(
        facts,
        skin=float((skin & people).mean()) if person else facts.skin,
        dark=float((grey[mask] < 0.25).mean()) if mask.mean() >= _SUBJECT_SHARE else facts.dark,
        subject=float(mask.mean()),
        background_ink=float(1.0 - grey[around].mean()) if mask.any() and around.any() else 0.0,
        background_edges=float(edges[around].mean()) if around.any() else 0.0,
        person=person,
    )


def picture_kind(facts: PhotoFacts) -> Kind:
    """Name what the photo mostly shows, from its measurements."""
    if facts.flat_colour >= 0.9:
        return "graphic"
    if facts.person:
        return "person"
    nothing = facts.subject is not None and facts.subject < 0.05
    if facts.edges >= 0.05 and facts.straight >= 0.12 and (facts.upright >= 0.5 or nothing):
        return "building"
    if facts.subject is not None and facts.subject >= _SUBJECT_SHARE:
        return "subject"
    return "scene"


def _soft(mask: str) -> str:
    return f"soft_background:mask={mask},strength=0.8,contrast=0.5,floor=0.1"


def _person(facts: PhotoFacts) -> list[Suggestion]:
    cut: dict[str, object] = {"remove_background": "people"} if facts.cut_out else {}
    without = ", without the background" if cut else ""
    return [
        Suggestion(
            "pen_and_ink",
            f"engraving-like hatching that keeps faces light{without}",
            {"skin": "auto"},
            image=cut,
        ),
        Suggestion(
            "flow_hatch",
            "lines that follow the face and the folds of the clothes",
            filters=(_soft("people"),) if facts.cut_out else (),
            image={"skin": "auto", "skin_share": 0.5, "skin_island": 5},
        ),
        Suggestion("contour:portrait", f"outlines only{without}: the quickest to plot", image=cut),
        Suggestion(
            "sketch_squares:clean", "loose, textured strokes that leave light skin empty", image=cut
        ),
        Suggestion(
            "squiggle", "one wavy line per row: few pen lifts, reads from a distance", image=cut
        ),
    ]


def _subject(facts: PhotoFacts) -> list[Suggestion]:
    cut: dict[str, object] = {"remove_background": "any"} if facts.cut_out else {}
    without = ", cut out of its background" if cut else ""
    return [
        Suggestion(
            "flow_hatch",
            "lines that follow the subject's shape; the background stays faint",
            filters=(_soft("any"),),
        ),
        Suggestion("pen_and_ink", f"engraving-like subject{without}", image=cut),
        Suggestion("contour:portrait", f"outlines only{without}: the quickest to plot", image=cut),
        Suggestion(
            "patch_hatch",
            f"small patches of hand-like hatching for the texture{without}",
            image=cut,
        ),
        Suggestion(
            "flow_hatch",
            "the subject in lines and the background in dots, so it stands out",
            image={"background_pfm": "stipple", "background_gap": 2.0},
        ),
    ]


def _building(_facts: PhotoFacts) -> list[Suggestion]:
    return [
        Suggestion(
            "regions",
            "each wall, roof and window gets its own line direction",
            {"merge": 20, "scribble": False},
        ),
        Suggestion("edge_sketch", "short strokes along the edges: a quick notebook sketch"),
        Suggestion("patch_hatch", "small patches of hatching for stone and leaves"),
        Suggestion("hatch", "even, ruled lines: an architect's drawing"),
        Suggestion("sketch_lines", "long loose strokes in the shadows, walls left empty"),
    ]


def _scene(facts: PhotoFacts) -> list[Suggestion]:
    regions = Suggestion("regions", "each part of the picture gets its own line direction")
    sketch = Suggestion("edge_sketch", "short strokes along the edges: a quick notebook sketch")
    flow = Suggestion("flow_hatch", "lines that follow the shapes in the picture")
    # When nobody looked for a subject there may be one, and regions breaks up faces and fur.
    first = [regions, sketch, flow] if facts.subject is not None else [flow, sketch, regions]
    return [
        *first,
        Suggestion("squiggle", "one wavy line per row: few pen lifts, reads from a distance"),
        Suggestion("stipple", "soft marks that gather in the dark; fine detail is lost"),
    ]


def _graphic(_facts: PhotoFacts) -> list[Suggestion]:
    return [
        Suggestion("contour", "flat colours have clean outlines"),
        Suggestion("hatch", "even lines, one density per colour"),
        Suggestion("regions", "each shape gets its own line direction"),
        Suggestion("edge_sketch", "short strokes along the edges: a quick notebook sketch"),
        Suggestion("tsp", "the whole picture as one line, without lifting the pen"),
    ]


RULES: dict[Kind, Callable[[PhotoFacts], list[Suggestion]]] = {
    "person": _person,
    "subject": _subject,
    "building": _building,
    "scene": _scene,
    "graphic": _graphic,
}
"""Candidates for each kind of picture, best first."""


def _prepare(suggestion: Suggestion, facts: PhotoFacts, *, models: bool) -> Suggestion:
    """Add the preparation the photo needs, a fixed seed and the paper's orientation."""
    before: list[str] = []
    image = dict(suggestion.image)
    if facts.noise >= _GRAINY:
        before.append("denoise")
    if facts.dark >= _DARK_SHARE:
        before.append("shadows_highlights:shadows=0.6")
    if models and max(facts.width, facts.height) < _SMALL_PX:
        image["upscale"] = "auto"
    if facts.tone_range < _FLAT_RANGE:
        image["auto_levels_clip"] = 0.5
    settings = dict(suggestion.settings)
    _draw, settings_model = get_pfm(suggestion.pfm.partition(":")[0])
    if "seed" in settings_model.model_fields:
        settings["seed"] = 42
    return replace(
        suggestion,
        settings=settings,
        filters=(*before, *suggestion.filters),
        image=image,
        paper="297x210" if facts.width > facts.height else "a4",
    )


def photo_needs(facts: PhotoFacts) -> tuple[Need, ...]:
    """Name what the photo needs before drawing, or invites (``colourful``: several pens)."""
    checks: dict[Need, bool] = {
        "grainy": facts.noise >= _GRAINY,
        "small": max(facts.width, facts.height) < _SMALL_PX,
        "flat": facts.tone_range < _FLAT_RANGE,
        "dark": facts.dark >= _DARK_SHARE,
        "colourful": facts.colour >= _COLOURFUL,
    }
    return tuple(need for need, found in checks.items() if found)


_NOTES: dict[Need, str] = {
    "grainy": "The photo is grainy: each command removes the noise first, and the subject "
    "was not looked for.",
    "small": "The photo is small: each command enlarges it first.",
    "flat": "The photo is flat: each command stretches its tones.",
    "dark": "The photo is dark: each command opens the shadows first.",
    "colourful": "The photo is colourful: try adding --palette stabilo_88 for coloured pens "
    "(slower, flow_hatch most of all).",
}


def _notes(needs: tuple[Need, ...], *, models: bool) -> tuple[str, ...]:
    notes = dict(_NOTES)
    if not models:
        notes["small"] = "The photo is small: with the 'ml' extra, add --upscale."
    return tuple(notes[need] for need in needs)


def advise(facts: PhotoFacts, *, models: bool = True) -> Advice:
    """Apply the rules to measured facts. ``models``: commands may use the ``ml`` extra."""
    kind = picture_kind(facts)
    used: Counter[str] = Counter()
    chosen: list[Suggestion] = []
    for suggestion in RULES[kind](facts):
        style = suggestion.pfm.partition(":")[0]
        if used[style] < MAX_PER_STYLE and len(chosen) < SUGGESTIONS:
            used[style] += 1
            chosen.append(_prepare(suggestion, facts, models=models))
    needs = photo_needs(facts)
    return Advice(facts, kind, tuple(chosen), _notes(needs, models=models), needs, models)


def _sheet_project(suggestion: Suggestion, photo: Path, folder: Path) -> Project | str:
    """Return what the sheet draws for a suggestion, or the error message."""
    try:
        small = replace(suggestion, paper=_SHEET_PAPER[suggestion.paper])
        return share_masks(small.project(photo, folder / "preview.svg"), folder)
    except (ValueError, OSError, ModelError) as error:
        return f"{type(error).__name__}: {error}"


def _render_one(project: Project | str) -> Image.Image | str:
    """Preview of one suggestion, or the error message; runs in a worker process."""
    from penpath.core.convert import draw_project
    from penpath.core.preview import preview

    if isinstance(project, str):
        return project
    try:
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "preview.png"
            preview(draw_project(project), target, px_per_mm=5.0)
            with Image.open(target) as image:
                return image.convert("RGB")
    except Exception as error:  # ruff: ignore[catch-exception-or-base-exception]  # one failure must not lose the sheet
        return f"{type(error).__name__}: {error}"


def share_masks(project: Project, folder: Path) -> Project:
    """Return ``project`` with its automatic subject masks replaced by files.

    The drawing is the same, but it loads no cut-out model (seconds and about 2 GB each
    time), so several can be drawn at once. The masks are the cached ones
    :func:`measure_photo` left, and ``folder`` keeps one cut-out photo per subject.
    A project that enlarges the photo first is returned as it is: its cut-out is made
    from the enlarged photo.
    """
    from penpath.core.image.cutout import MODELS, apply_mask, auto_mask_path, load_mask

    if project.image.upscale is not None:
        return project
    shared = project.model_copy(deep=True)
    image = shared.image
    photo = load_image(image.path, auto_orient=image.auto_orient)
    source = image.path
    for step in image.filters.steps:
        subject = step.kwargs.get("mask")
        if step.enabled and subject in MODELS:
            step.kwargs["mask"] = str(auto_mask_path(source, photo, subject))
    subject = image.background_subject
    if subject in MODELS and (image.background_pfm is not None or image.background_gap > 0):
        image.background_subject = str(auto_mask_path(source, photo, subject))
    if image.remove_background is not None:
        target = folder / f"{image.remove_background}.png"
        if not target.exists():
            mask = load_mask(auto_mask_path(source, photo, image.remove_background), photo.size)
            apply_mask(photo, mask).save(target)
        image.path = target
        image.remove_background = None
    return shared


def render_suggestions(
    advice: Advice, path: str | Path, *, workers: int = 3, tile_px: int = 700
) -> tuple[Image.Image, dict[int, str]]:
    """Draw every suggestion at A5 and lay the previews on one sheet, after the photo.

    Parameters
    ----------
    advice : Advice
        From :func:`suggest`, for this photo.
    path : str | Path
        The photo.
    workers : int
        Drawings made at the same time.
    tile_px : int
        Side of each picture on the sheet.

    Returns
    -------
    tuple[PIL.Image.Image, dict[int, str]]
        The sheet, and the error of each suggestion (numbered from 1) that failed.
    """
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context

    from penpath.core.contact_sheet import render_picture_sheet

    with tempfile.TemporaryDirectory() as folder:
        jobs = [_sheet_project(item, Path(path), Path(folder)) for item in advice.suggestions]
        with ProcessPoolExecutor(max(1, workers), mp_context=get_context("spawn")) as pool:
            results = list(pool.map(_render_one, jobs))
    pictures: list[tuple[Image.Image, list[str]]] = [
        (flatten_alpha(load_image(path)), ["Photo", advice.kind])
    ]
    errors: dict[int, str] = {}
    for number, (suggestion, result) in enumerate(
        zip(advice.suggestions, results, strict=True), start=1
    ):
        if isinstance(result, str):
            errors[number] = result
        picture = (
            Image.new("RGB", (tile_px, tile_px), "white") if isinstance(result, str) else result
        )
        pictures.append(
            (picture, [f"{number}. {suggestion.pfm}", *textwrap.wrap(suggestion.reason, 46)])
        )
    return render_picture_sheet(pictures, columns=3, tile_px=tile_px), errors


def suggest(
    path: str | Path,
    *,
    models: bool = True,
    download: bool = True,
    progress: Progress | None = None,
) -> Advice:
    """Measure a photo and suggest up to five ways to draw it, best first.

    Parameters are those of :func:`measure_photo`, but a missing extra or model
    is not an error: the photo is measured without it and a note says so.

    Examples
    --------
    >>> advice = suggest("owl.jpg")  # doctest: +SKIP
    >>> print(advice.suggestions[0].command("owl.jpg", "owl.svg"))  # doctest: +SKIP
    """
    missing = ""
    if models:
        try:
            facts = measure_photo(path, download=download, progress=progress)
        except ModelError as error:
            models, missing = False, f" ({error})"
    if not models:
        facts = measure_photo(path, models=False)
    advice = advise(facts, models=models)
    if models:
        return advice
    note = f"The subject was not looked for, so the suggestions are more general{missing}."
    return replace(advice, notes=(note, *advice.notes))


__all__ = [
    "RULES",
    "SUGGESTIONS",
    "Advice",
    "Kind",
    "Need",
    "PhotoFacts",
    "Suggestion",
    "advise",
    "measure_photo",
    "photo_needs",
    "picture_kind",
    "render_suggestions",
    "share_masks",
    "suggest",
]
