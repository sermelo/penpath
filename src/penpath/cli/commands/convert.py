"""Convert command for penpath - photo to SVG conversion."""

from __future__ import annotations

import math
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

import click
from click.core import ParameterSource
from pydantic import ValidationError
from rich.console import Console

from penpath.api import convert
from penpath.cli.config import Config, load_config
from penpath.cli.palettes import resolve_palette as _resolve_palette
from penpath.cli.progress import StageReporter
from penpath.core import resolve as _resolve
from penpath.core.image.background import DEFAULT_BACKGROUND_THRESHOLD
from penpath.core.image.load import ImageLoadError
from penpath.core.image.pipeline import FilterPipeline
from penpath.core.models import ColourPen, Palette, Paper, Pen, PFMSettingsUnion, Project
from penpath.core.project import ProjectLoadError, load_yaml
from penpath.core.styles import STYLE_NAMES, StyleName
from penpath.presets.palettes import list_palettes


def _click_error(error: _resolve.ResolutionError) -> click.BadParameter:
    """Render a core resolution error as a Click usage error."""
    return click.BadParameter(error.message, param_hint=error.param_hint)


def _parse_pfm_settings(settings: Iterable[str]) -> dict[str, str]:
    """Parse PFM settings like 'line_density=0.5' into a dict."""
    result = {}
    for setting in settings:
        if "=" not in setting:
            raise click.BadParameter(f"Invalid PFM setting format: {setting}. Use KEY=VALUE")
        key, value = setting.split("=", 1)
        result[key.strip()] = value.strip()
    return result


def _build_filter_pipeline(filter_specs: list[str]) -> FilterPipeline:
    """Build a filter pipeline from filter specifications."""
    try:
        return _resolve.build_filter_pipeline(filter_specs)
    except _resolve.ResolutionError as e:
        raise _click_error(e) from e


def _resolve_pen(pen_spec: str | None, config: Config) -> Pen:
    """Resolve a pen preset or inline spec with config presets taking precedence."""
    try:
        return _resolve.resolve_pen(pen_spec, default_pen=config.default_pen, presets=config.pens)
    except _resolve.ResolutionError as e:
        raise _click_error(e) from e


def _apply_region_pens(
    project: Project,
    background_pen_opt: str | None,
    colour_pen_opts: tuple[str, ...],
    config: Config,
) -> None:
    """Apply ``--background-pen`` and ``--colour-pen`` (one main pen only)."""
    if background_pen_opt is not None:
        if project.pens:
            raise click.UsageError("--background-pen works with one pen, not with --palette")
        project.background_pen = _resolve_pen(background_pen_opt, config)
    if colour_pen_opts:
        if project.pens:
            raise click.UsageError("--colour-pen works with one pen, not with --palette")
        project.colour_pens = [_resolve_colour_pen(spec, config) for spec in colour_pen_opts]


def _resolve_colour_pen(spec: str, config: Config) -> ColourPen:
    """Resolve a ``--colour-pen PEN[@KEY=VALUE,...]`` spec."""
    from penpath.core.image.colour_region import parse_colour_pen_spec

    try:
        pen_spec, options = parse_colour_pen_spec(spec)
        return ColourPen(pen=_resolve_pen(pen_spec, config), **options)  # type: ignore[arg-type]
    except (ValueError, ValidationError) as error:
        raise click.BadParameter(str(error), param_hint="--colour-pen") from error


def _apply_palette(project: Project, palette: Palette) -> None:
    """Put an ordered palette on a project, replacing any single pen."""
    if project.background_pen is not None:
        raise click.UsageError(
            "--palette cannot be combined with --background-pen / project background_pen "
            "(one pen only)"
        )
    if project.colour_pens:
        raise click.UsageError(
            "--palette cannot be combined with --colour-pen / project colour_pens (one pen only)"
        )
    if project.layers:
        raise click.UsageError("--palette cannot be combined with project layers (one pen only)")
    project.pens = list(palette.pens)
    project.pen = None
    project.palette_name = palette.name if palette.name in list_palettes() else None


def _parse_margin_parts(
    parts: list[str], param_hint: str
) -> float | tuple[float, float, float, float]:
    """Parse one or four comma-separated, non-negative millimetre margins."""
    try:
        return _resolve.parse_margin_parts(parts, param_hint)
    except _resolve.ResolutionError as e:
        raise _click_error(e) from e


def _check_drawable_area(paper: Paper, param_hint: str) -> None:
    """Reject margins that leave no room to draw on the resolved paper."""
    try:
        _resolve.check_drawable_area(paper, param_hint)
    except _resolve.ResolutionError as e:
        raise _click_error(e) from e


def _resolve_paper(paper_spec: str | None, config: Config) -> Paper:
    """Resolve paper from a preset or inline spec with config presets first."""
    try:
        return _resolve.resolve_paper(
            paper_spec, default_paper=config.default_paper, presets=config.papers
        )
    except _resolve.ResolutionError as e:
        raise _click_error(e) from e


def _resolve_pfm(
    pfm_name: str | None,
    pfm_settings: dict[str, str],
    style_name: str | None = None,
    base_pfm: PFMSettingsUnion | None = None,
) -> PFMSettingsUnion:
    """Resolve a PFM name, saved look, project base and ``-s`` overrides."""
    try:
        return _resolve.resolve_pfm(pfm_name, pfm_settings, style_name, base_pfm)
    except _resolve.ResolutionError as e:
        raise _click_error(e) from e


def _determine_output_path(input_path: Path, output_path: str | None) -> Path:
    """Determine output SVG path."""
    return _resolve.resolve_output_path(input_path, output_path)


def _resolve_output_path(
    input_path: Path, positional: Path | None, option: Path | None
) -> Path | None:
    """Resolve the output path from the positional argument and -o/--output."""
    if positional is None and option is None:
        return None

    positional_path = (
        _determine_output_path(input_path, str(positional)) if positional is not None else None
    )
    option_path = _determine_output_path(input_path, str(option)) if option is not None else None

    if positional_path is not None and option_path is not None and positional_path != option_path:
        raise click.UsageError(
            f"Conflicting output paths: '{positional_path}' (OUTPUT_PATH) and "
            f"'{option_path}' (-o/--output). Give only one."
        )

    return positional_path if positional_path is not None else option_path


def _validate_convert_args(
    ctx: click.Context,
    input_path: Path,
    output_path: Path | None,
    output_option: Path | None,
    margin_spec: str | None,
    max_resolution_px: int | None,
    background_threshold: float | None,
    saturation: float,
    pen_spec: str | None,
    palette_spec: str | None,
) -> tuple[bool, bool, float | tuple[float, float, float, float] | None, Path | None]:
    """Validate scalar flags, pen/palette exclusivity, margins and output paths."""
    if max_resolution_px is not None and max_resolution_px <= 0:
        raise click.BadParameter(
            "must be a positive number of pixels", param_hint="--max-resolution"
        )

    if background_threshold is not None and (
        not math.isfinite(background_threshold) or background_threshold < 0
    ):
        raise click.BadParameter(
            "must be a finite, non-negative Lab distance", param_hint="--background-threshold"
        )

    explicit_background_method = (
        ctx.get_parameter_source("background_method") is ParameterSource.COMMANDLINE
    )
    explicit_saturation = ctx.get_parameter_source("saturation") is ParameterSource.COMMANDLINE
    if not math.isfinite(saturation) or not 0.0 <= saturation <= 3.0:
        raise click.BadParameter("must be a finite number in [0, 3]", param_hint="--saturation")

    try:
        _resolve.check_pen_palette_conflict(pen_spec, palette_spec)
    except _resolve.ResolutionError as e:
        raise click.UsageError(e.message) from e

    margins = (
        _parse_margin_parts(margin_spec.split(","), "--margin") if margin_spec is not None else None
    )
    resolved_output = _resolve_output_path(input_path, output_path, output_option)
    return explicit_background_method, explicit_saturation, margins, resolved_output


def _override_project_selection(
    project: Project,
    config: Config,
    *,
    filter_specs: tuple[str, ...],
    style_name: StyleName | None,
    pfm_name: str | None,
    pfm_settings: tuple[str, ...],
    pen_spec: str | None,
    palette_spec: str | None,
    paper_spec: str | None,
    resolved_output: Path | None,
) -> None:
    """Apply filter, PFM, pen, palette, paper and output flags to a loaded project."""
    if filter_specs:
        project.image.filters = _build_filter_pipeline(list(filter_specs))
    if style_name is not None:
        project.style = style_name
    if pfm_name or pfm_settings or style_name:
        project.pfm = _resolve_pfm(
            pfm_name,
            _parse_pfm_settings(pfm_settings),
            style_name,
            base_pfm=project.pfm if not (pfm_name or style_name) else None,
        )
    if pen_spec:
        project.pen = _resolve_pen(pen_spec, config)
    if palette_spec:
        _apply_palette(project, _resolve_palette(palette_spec))
    if paper_spec:
        project.paper = _resolve_paper(paper_spec, config)
    if resolved_output:
        project.output_path = resolved_output


def _override_project_processing(
    project: Project,
    *,
    dpi: int,
    no_auto_orient: bool,
    auto_equalize_flag: bool | None,
    equalize_levels_flag: bool | None,
    auto_levels_clip_opt: float | None,
    tone_feedback_opt: int | None,
    max_coverage_opt: float | None,
    key_layer_flag: bool | None,
    outline_method_opt: Literal["canny", "fdog"] | None = None,
) -> None:
    """Apply image-processing flags to a loaded project."""
    if dpi != 300:
        project.image.dpi = dpi
    if no_auto_orient:
        project.image.auto_orient = False
    if auto_equalize_flag is not None:
        project.image.auto_equalize = auto_equalize_flag
    if equalize_levels_flag is not None:
        project.image.equalize_levels = equalize_levels_flag
    if auto_levels_clip_opt is not None:
        project.image.auto_levels_clip = auto_levels_clip_opt
    if tone_feedback_opt is not None:
        project.image.tone_feedback = tone_feedback_opt
    if max_coverage_opt is not None:
        project.image.max_coverage = max_coverage_opt
    if key_layer_flag is not None:
        project.image.key_layer = key_layer_flag
    if outline_method_opt is not None:
        project.image.outline_method = outline_method_opt


def _override_project_background(
    project: Project,
    *,
    background_flag: bool | None,
    background_threshold: float | None,
    explicit_background_method: bool,
    background_method: Literal["global", "local"],
    saturation: float,
    explicit_saturation: bool,
    palette_adapt: bool,
) -> None:
    """Apply background and saturation flags to a loaded project."""
    if background_flag is not None:
        project.image.background = background_flag
    if background_threshold is not None:
        project.image.background_threshold = background_threshold
        if background_flag is None:
            project.image.background = True
    if explicit_background_method:
        project.image.background_method = background_method
        if background_flag is None:
            project.image.background = True
    if explicit_saturation:
        project.image.saturation = saturation
        project.image.palette_adapt = False
    elif palette_adapt:
        project.image.palette_adapt = True
        project.image.saturation = 1.0


def _load_project_with_overrides(
    project_path: Path,
    input_path: Path,
    config: Config,
    *,
    filter_specs: tuple[str, ...],
    style_name: StyleName | None,
    pfm_name: str | None,
    pfm_settings: tuple[str, ...],
    pen_spec: str | None,
    palette_spec: str | None,
    paper_spec: str | None,
    resolved_output: Path | None,
    dpi: int,
    no_auto_orient: bool,
    auto_equalize_flag: bool | None,
    equalize_levels_flag: bool | None,
    auto_levels_clip_opt: float | None,
    tone_feedback_opt: int | None,
    max_coverage_opt: float | None,
    background_flag: bool | None,
    key_layer_flag: bool | None,
    outline_method_opt: Literal["canny", "fdog"] | None = None,
    background_threshold: float | None,
    explicit_background_method: bool,
    background_method: Literal["global", "local"],
    saturation: float,
    explicit_saturation: bool,
    palette_adapt: bool,
) -> Project:
    """Load a project YAML and override its settings with CLI flags."""
    try:
        project = load_yaml(project_path)
    except ProjectLoadError as e:
        raise click.ClickException(f"Failed to load project: {e}") from e

    _override_project_selection(
        project,
        config,
        filter_specs=filter_specs,
        style_name=style_name,
        pfm_name=pfm_name,
        pfm_settings=pfm_settings,
        pen_spec=pen_spec,
        palette_spec=palette_spec,
        paper_spec=paper_spec,
        resolved_output=resolved_output,
    )
    _override_project_processing(
        project,
        dpi=dpi,
        no_auto_orient=no_auto_orient,
        auto_equalize_flag=auto_equalize_flag,
        equalize_levels_flag=equalize_levels_flag,
        auto_levels_clip_opt=auto_levels_clip_opt,
        tone_feedback_opt=tone_feedback_opt,
        max_coverage_opt=max_coverage_opt,
        key_layer_flag=key_layer_flag,
        outline_method_opt=outline_method_opt,
    )
    _override_project_background(
        project,
        background_flag=background_flag,
        background_threshold=background_threshold,
        explicit_background_method=explicit_background_method,
        background_method=background_method,
        saturation=saturation,
        explicit_saturation=explicit_saturation,
        palette_adapt=palette_adapt,
    )
    project.image.path = input_path  # Always use CLI input path
    return project


def _build_project_from_args(
    input_path: Path,
    config: Config,
    *,
    pfm_name: str | None,
    paper_spec: str | None,
    palette_spec: str | None,
    pen_spec: str | None,
    pfm_settings: tuple[str, ...],
    filter_specs: tuple[str, ...],
    style_name: StyleName | None,
    dpi: int,
    resolved_output: Path | None,
    background_flag: bool | None,
    background_threshold: float | None,
    background_method: Literal["global", "local"],
    explicit_background_method: bool,
    saturation: float,
    explicit_saturation: bool,
    palette_adapt: bool,
    key_layer_flag: bool | None,
    outline_method_opt: Literal["canny", "fdog"] | None = None,
    no_auto_orient: bool,
    auto_equalize_flag: bool | None,
    equalize_levels_flag: bool | None,
    auto_levels_clip_opt: float | None,
    tone_feedback_opt: int | None,
    max_coverage_opt: float | None,
) -> Project:
    """Build a project from CLI flags when no project file is given."""
    try:
        return _resolve.build_project(
            input_path,
            pfm=pfm_name,
            paper=paper_spec,
            palette=palette_spec,
            pen=pen_spec,
            settings=_parse_pfm_settings(pfm_settings),
            filters=list(filter_specs) if filter_specs else None,
            style=style_name,
            dpi=dpi,
            output_path=resolved_output,
            background=background_flag,
            background_threshold=background_threshold,
            background_method=background_method if explicit_background_method else None,
            saturation=saturation if explicit_saturation else None,
            palette_adapt=palette_adapt,
            key_layer=key_layer_flag,
            outline_method=outline_method_opt or "canny",
            auto_orient=not no_auto_orient,
            auto_equalize=True if auto_equalize_flag is None else auto_equalize_flag,
            equalize_levels=bool(equalize_levels_flag),
            auto_levels_clip=auto_levels_clip_opt or 0.0,
            tone_feedback=tone_feedback_opt or 0,
            max_coverage=0.8 if max_coverage_opt is None else max_coverage_opt,
            default_pen=config.default_pen,
            default_paper=config.default_paper,
            pen_presets=config.pens,
            paper_presets=config.papers,
        )
    except _resolve.ResolutionError as e:
        raise _click_error(e) from e


def _finalize_paper(
    project: Project,
    margins: float | tuple[float, float, float, float] | None,
    fit_mode: Literal["fit", "fill", "none"] | None,
    paper_spec: str | None,
) -> None:
    """Apply margin and fit overrides, then check the paper has room to draw."""
    if margins is not None:
        project.paper.margin_mm = margins
    if fit_mode is not None:
        project.paper.fit = fit_mode
    margin_hint = "--margin" if margins is not None else "--paper" if paper_spec else "paper"
    _check_drawable_area(project.paper, margin_hint)


def _run_conversion(
    input_path: Path,
    project: Project,
    *,
    no_vpype: bool,
    vpype_path: str,
    max_resolution_px: int | None,
    no_downscale: bool,
    quiet: bool,
) -> None:
    """Run the conversion pipeline and report stages and the result on stderr."""
    # Report to stderr so stdout stays clean for pipelines and agents. The
    # console is created here so its terminal detection sees the current stderr.
    reporter = StageReporter(Console(stderr=True), quiet=quiet)
    try:
        with reporter:
            convert(
                input_path,
                project=project,
                dpi=project.image.dpi,
                output=project.output_path,
                use_vpype=not no_vpype,
                vpype_path=vpype_path,
                max_resolution_px=max_resolution_px,
                no_downscale=no_downscale,
                reporter=reporter,
            )
    except ImageLoadError as e:
        raise click.ClickException(f"Image load error: {e}") from e
    except Exception as e:
        raise click.ClickException(f"Conversion failed: {e}") from e

    reporter.summary()
    reporter.message(f"[green]✓[/green] SVG saved to: {project.output_path}")


def _apply_skin_options(
    project: Project,
    skin_opt: str | None,
    skin_share: float | None,
    skin_island: float | None,
    skin_ramp: float | None,
    skin_lines_flag: bool | None,
) -> None:
    """Apply the command line's generic skin options to the project."""
    if skin_opt is not None:
        project.image.skin = "" if skin_opt.lower() in {"off", "none"} else skin_opt
    if skin_share is not None:
        project.image.skin_share = skin_share
    if skin_island is not None:
        project.image.skin_island = skin_island
    if skin_ramp is not None:
        project.image.skin_ramp = skin_ramp
    if skin_lines_flag is not None:
        project.image.skin_lines = skin_lines_flag


def _apply_frame_options(project: Project, spec: str | None, pen: str | None) -> None:
    """Set the project's frame from --frame / --frame-pen; the options win."""
    if spec is not None:
        from penpath.core.frame import parse_frame_spec

        try:
            project.frame = parse_frame_spec(spec)
        except ValueError as error:
            raise click.BadParameter(str(error), param_hint="--frame") from error
    if pen is not None:
        if project.frame is None:
            raise click.UsageError("--frame-pen needs --frame (or a project with a frame)")
        project.frame = project.frame.model_copy(update={"pen": pen})


def _apply_text_options(
    project: Project,
    text_strings: tuple[str, ...],
    *,
    text_font: str,
    text_size: float,
    text_at: str,
    text_relative_to: Literal["page", "drawing"],
    text_position: str | None,
    text_inset: float,
    text_knockout: float,
    text_pen: str,
) -> None:
    """Append the command line's --text items to the project."""
    if not text_strings:
        return
    from penpath.core.models import TextItem

    position: tuple[float, float] | None = None
    if text_position is not None:
        try:
            left, right = (float(part) for part in text_position.split(",", 1))
        except ValueError as error:
            raise click.BadParameter(
                "text position must be X,Y in millimetres", param_hint="--text-position"
            ) from error
        position = (left, right)
    try:
        items = [
            TextItem(
                text=value,
                font=text_font,
                size_mm=text_size,
                at=text_at,
                relative_to=text_relative_to,
                position=position,
                pen=text_pen,
                inset_mm=text_inset,
                knockout_mm=text_knockout,
                line_index=index,
                line_count=len(text_strings),
            )
            for index, value in enumerate(text_strings)
        ]
    except ValueError as error:
        raise click.BadParameter(str(error), param_hint="--text") from error
    project.text = [*project.text, *items]


def _input_or_project_image(input_path: Path | None, project_path: Path | None) -> Path:
    """Return the photo to draw: INPUT_PATH, else the ``--project`` file's own image."""
    if input_path is not None:
        return input_path
    if project_path is None:
        raise click.UsageError("Missing argument 'INPUT_PATH' (or give --project).")
    try:
        return load_yaml(project_path).image.path  # validation checks that the image exists
    except ProjectLoadError as e:
        raise click.ClickException(f"Failed to load project: {e}") from e


@click.command(name="convert")
@click.argument("input_path", required=False, type=click.Path(exists=True, path_type=Path))
@click.argument("output_path", required=False, type=click.Path(path_type=Path))
@click.option(
    "-o", "--output", "output_option", type=click.Path(path_type=Path), help="Output SVG path"
)
@click.option(
    "--project",
    "-p",
    "project_path",
    type=click.Path(exists=True, path_type=Path),
    help="Project YAML file",
)
@click.option(
    "--filter",
    "-f",
    "filter_specs",
    multiple=True,
    help="Filter to apply (repeatable). Format: name:param=value",
)
@click.option("--no-auto-orient", is_flag=True, help="Disable EXIF auto-orientation")
@click.option(
    "--auto-equalize/--no-auto-equalize",
    "auto_equalize_flag",
    default=None,
    help="Normalize tonal range before drawing (default: on; use --no-auto-equalize to keep tones)",
)
@click.option(
    "--max-coverage",
    "max_coverage_opt",
    type=click.FloatRange(0.0, 1.0, min_open=True),
    default=None,
    help=(
        "Largest share of the paper ink may cover where the image is black, measured "
        "with the pen width (default: 0.8; 1 turns the cap off)"
    ),
)
@click.option(
    "--tone-feedback",
    "tone_feedback_opt",
    type=click.IntRange(0, 3),
    default=None,
    help=(
        "Correction passes that compare the plotted ink with the image's tone and "
        "redraw with the difference fixed (default: 0 = off; 1 is usually enough)"
    ),
)
@click.option(
    "--auto-levels-clip",
    "auto_levels_clip_opt",
    type=click.FloatRange(0.0, 10.0),
    default=None,
    help=(
        "Percent of pixels ignored at each end when auto equalize measures the range "
        "(default: 0; 0.5 ignores a few extreme pixels so flat photos get stretched)"
    ),
)
@click.option(
    "--equalize-levels/--no-equalize-levels",
    "equalize_levels_flag",
    default=None,
    help=(
        "Equalise the image onto the drawing algorithm's own tone steps, so every "
        "step gets the same share of inked pixels (default: off)"
    ),
)
@click.option(
    "--background/--no-background",
    "background_flag",
    default=None,
    help="Mask paper pixels as no ink (default: on with --palette, off for a single pen)",
)
@click.option(
    "--background-threshold",
    "background_threshold",
    type=float,
    default=None,
    help=(
        "Max CIE Lab distance from the paper colour to mask "
        f"(default: {DEFAULT_BACKGROUND_THRESHOLD:g}; implies --background)"
    ),
)
@click.option(
    "--background-method",
    "background_method",
    type=click.Choice(["global", "local"]),
    default="local",
    show_default=True,
    help=(
        "How to find paper: local follows lighting gradients, "
        "global uses one detected colour; implies --background"
    ),
)
@click.option(
    "--saturation",
    "saturation",
    type=float,
    default=1.0,
    show_default=True,
    help="CIE Lab chroma multiplier for palette mode (0-3; 1.0 is off)",
)
@click.option(
    "--palette-adapt",
    is_flag=True,
    help="Choose the chroma multiplier from the image and palette; --saturation wins",
)
@click.option(
    "--style",
    "style_name",
    type=click.Choice(STYLE_NAMES),
    help="Saved look: sketch (the default) or outline. -s overrides its values",
)
@click.option(
    "--pfm",
    "pfm_name",
    help=(
        "Registered PFM algorithm, legacy preset or qualified PFM:PRESET id "
        "(default: sketch_lines). Run 'penpath info pfms' to list them."
    ),
)
@click.option(
    "--pfm-setting",
    "-s",
    "pfm_settings",
    multiple=True,
    help="PFM setting override (repeatable). Format: KEY=VALUE",
)
@click.option(
    "--pen",
    "pen_spec",
    help=(
        "Pen preset or inline 'WIDTH[,COLOR[,TYPE]]' (default: fine). "
        "Colour: #RRGGBB or named CSS colour. "
        "Types: ballpoint, fineliner, fountain, brush, marker, rollerball, gel"
    ),
)
@click.option(
    "--palette",
    "palette_spec",
    help=(
        "Built-in palette name or inline 'name=width,#hex;...': "
        "split by colour, one layer per used pen"
    ),
)
@click.option(
    "--key-layer/--no-key-layer",
    "key_layer_flag",
    default=None,
    help="Trace a final black edge layer (default: on with --palette, off for a single pen)",
)
@click.option(
    "--upscale",
    "upscale_opt",
    type=click.Choice(["auto", "always"]),
    is_flag=False,
    flag_value="auto",
    default=None,
    help=(
        "Enlarge a small or blurry photo 4x with a local model first (optional ml extra): "
        "only when it is smaller than the working resolution, or --upscale=always"
    ),
)
@click.option(
    "--remove-background",
    "remove_background_opt",
    type=click.Choice(["people", "any"]),
    is_flag=False,
    flag_value="people",
    default=None,
    help=(
        "Remove the photo's background with a local model first (optional ml extra), "
        "keeping the people, or any main subject with --remove-background=any"
    ),
)
@click.option(
    "--background-density",
    "background_density_opt",
    type=click.FloatRange(0.2, 1.0),
    default=None,
    help=(
        "Draw the background with fewer lines, e.g. 0.5 = half as many (hatch, patch_hatch, "
        "flow_hatch); the subject comes from --background-subject"
    ),
)
@click.option(
    "--background-subject",
    "background_subject_opt",
    default=None,
    metavar="any|people|PATH",
    help=(
        "Subject for the --background-* options: found with the cut-out model (any, the default, "
        "or people; ml extra) or a mask file (transparency, or white = subject)"
    ),
)
@click.option(
    "--background-pfm",
    "background_pfm_opt",
    default=None,
    metavar="PFM[:PRESET]",
    help=(
        "Draw the background in another style (default settings or a preset), e.g. hatch "
        "or flow_hatch:single; the subject comes from --background-subject"
    ),
)
@click.option(
    "--background-gap",
    "background_gap_opt",
    type=click.FloatRange(0.0, 20.0),
    default=None,
    help="Leave this many mm blank between the subject and the background",
)
@click.option(
    "--background-pen",
    "background_pen_opt",
    default=None,
    metavar="PEN",
    help=(
        "Draw the background with this pen (preset or WIDTH[,COLOR]) as its own layer, "
        "e.g. a lighter colour; one pen only, the subject comes from --background-subject"
    ),
)
@click.option(
    "--colour-pen",
    "colour_pen_opts",
    multiple=True,
    metavar="PEN[@KEY=VALUE,...]",
    help=(
        "Draw the part of the photo near this pen's colour with this pen, as its own "
        "layer, e.g. '0.4,#E4002B' for red hats (repeatable; one main pen only). "
        "Options after @: hue, width, min_chroma, min_saturation, min_area, protect=skin|none, "
        "mask=PATH"
    ),
)
@click.option(
    "--subject-outline",
    "subject_outline_opt",
    is_flag=True,
    default=None,
    help="Draw the subject's silhouette (from --background-subject) with the main pen",
)
@click.option(
    "--palette-split",
    "palette_split_opt",
    type=click.Choice(["mix", "nearest"]),
    default=None,
    help=(
        "How --palette splits colours across pens: mix (default) blends up to two colour "
        "pens plus black, so colours mix like printed inks; nearest gives each pixel one pen"
    ),
)
@click.option(
    "--outline-method",
    "outline_method_opt",
    type=click.Choice(["canny", "fdog"]),
    default=None,
    help=(
        "Edge detector for the key layer and --style outline: canny (default) or fdog "
        "(flow-based Difference of Gaussians: more connected inner lines on portraits)"
    ),
)
@click.option(
    "--paper",
    "paper_spec",
    help="Paper preset or inline 'WIDTHxHEIGHT[,MARGINS]' (one margin or top,right,bottom,left)",
)
@click.option(
    "--margin",
    "margin_spec",
    help=(
        "Override the paper margin in mm for this run: one value for all sides or four "
        "in top,right,bottom,left order (e.g. 10 or 20,5,20,5)"
    ),
)
@click.option(
    "--fit",
    "fit_mode",
    type=click.Choice(["fit", "fill", "none"]),
    default=None,
    help=(
        "Image placement: fit (default, contain in the drawable area), fill (cover and crop), "
        "or none (use the --dpi pixel size). --dpi sets the drawn size only with --fit none"
    ),
)
@click.option("--no-vpype", is_flag=True, help="Skip vpype optimization (use direct SVG export)")
@click.option("--vpype-path", default="vpype", help="Path to vpype executable")
@click.option(
    "--dpi",
    type=int,
    default=300,
    help=(
        "Image DPI; sets the drawn size only with --fit none, because fit and fill "
        "scale the image to the paper"
    ),
)
@click.option(
    "--max-resolution",
    "max_resolution_px",
    type=int,
    default=None,
    help="Longest side of the working image in pixels (overrides the derived value)",
)
@click.option(
    "--no-downscale",
    is_flag=True,
    help="Keep the source pixels (do not downscale before drawing)",
)
@click.option(
    "--points",
    "points_spec",
    default=None,
    metavar="KEY=VALUE,...",
    help=(
        "Draw small bright points (fairy lights, bokeh, catchlights) as clean discs with marks, "
        "e.g. mark=star,size=1.5,max=80 (mark=none|ring|star; off by default)"
    ),
)
@click.option(
    "--skin",
    "skin_opt",
    default=None,
    metavar="auto|PATH|off",
    help=(
        "Keep faces light and readable: skin mask path, 'auto' to find skin by colour, "
        "or 'off' (default off). Applies to every tone style"
    ),
)
@click.option(
    "--skin-share",
    type=click.FloatRange(0.0, 1.0),
    default=None,
    help="Share of each skin patch's darkest pixels kept visible (default 0.15)",
)
@click.option(
    "--skin-island",
    type=click.FloatRange(min=0.0),
    default=None,
    help="Smallest skin patch treated, in square millimetres (default 25)",
)
@click.option(
    "--skin-ramp",
    type=click.FloatRange(min=0.0),
    default=None,
    help="Tone ramp width at the skin mask edge in mm (default 1.5; 0 = hard cut-out)",
)
@click.option(
    "--skin-lines/--no-skin-lines",
    "skin_lines_flag",
    default=None,
    help="Draw fine eyes/mouth feature lines on top of styles without their own (default on)",
)
@click.option(
    "--frame",
    "frame_spec",
    metavar="STYLE[:KEY=VALUE,...]",
    help=(
        "Draw a decorative frame round the picture: plain, rounded, cut, notched, oval, arch, "
        "band, corners or sketch. The picture is made smaller to fit inside. Options: lines, "
        "gap, size, margin, padding (mm), around=picture|page, seed; e.g. rounded:lines=2,gap=2"
    ),
)
@click.option(
    "--frame-pen",
    "frame_pen",
    metavar="PEN",
    help=(
        "Pen for --frame (existing pen name, preset or WIDTH[,COLOR]), as its own layer; "
        "default: the main pen"
    ),
)
@click.option(
    "--text",
    "text_strings",
    multiple=True,
    help=(
        "Single-stroke caption placed on the page (repeatable). The --text-* options apply "
        "to every --text in the call; use a project file for per-line styles"
    ),
)
@click.option(
    "--text-font",
    default="futural",
    show_default=True,
    help="Hershey single-stroke font for --text (futural, scripts, gothic, ...)",
)
@click.option(
    "--text-size",
    type=click.FloatRange(min=0.1),
    default=12.0,
    show_default=True,
    help="Font height of --text in millimetres",
)
@click.option(
    "--text-at",
    default="right,bottom",
    show_default=True,
    help="Anchor of --text: horizontal,vertical (left|center|right,top|middle|bottom)",
)
@click.option(
    "--text-relative-to",
    type=click.Choice(["page", "drawing"]),
    default="page",
    show_default=True,
    help="What --text-at is anchored to: the drawable page or the drawing's ink",
)
@click.option(
    "--text-position",
    default=None,
    metavar="X,Y",
    help="Explicit anchor point in mm for --text, instead of --text-at on the page/drawing",
)
@click.option(
    "--text-inset",
    type=click.FloatRange(min=0.0),
    default=2.0,
    show_default=True,
    help="Inset in mm from the page margin / drawing ink for --text anchors (0 = edge)",
)
@click.option(
    "--text-knockout",
    type=click.FloatRange(min=0.0),
    default=0.0,
    show_default=True,
    help=(
        "Clear drawing strokes within this many mm of the text so the caption sits on clean "
        "paper (0 = off)"
    ),
)
@click.option(
    "--text-pen",
    default="",
    metavar="PEN",
    help=(
        "Pen for --text (existing pen name, preset or WIDTH[,COLOR]); default gives the text "
        "its own 'text' layer using the main pen's width and colour"
    ),
)
@click.option(
    "--quiet",
    "-q",
    is_flag=True,
    help="Suppress progress and other non-error output on stderr",
)
@click.option(
    "--config", "-c", "config_path", type=click.Path(path_type=Path), help="Config file path"
)
@click.pass_context
def convert_cmd(
    ctx: click.Context,
    input_path: Path | None,
    output_path: Path | None,
    output_option: Path | None,
    project_path: Path | None,
    filter_specs: tuple[str, ...],
    no_auto_orient: bool,
    auto_equalize_flag: bool | None,
    equalize_levels_flag: bool | None,
    auto_levels_clip_opt: float | None,
    tone_feedback_opt: int | None,
    max_coverage_opt: float | None,
    background_flag: bool | None,
    background_threshold: float | None,
    background_method: Literal["global", "local"],
    saturation: float,
    palette_adapt: bool,
    style_name: StyleName | None,
    pfm_name: str | None,
    pfm_settings: tuple[str, ...],
    pen_spec: str | None,
    palette_spec: str | None,
    key_layer_flag: bool | None,
    outline_method_opt: Literal["canny", "fdog"] | None,
    palette_split_opt: Literal["mix", "nearest"] | None,
    background_density_opt: float | None,
    background_subject_opt: str | None,
    background_pfm_opt: str | None,
    background_gap_opt: float | None,
    background_pen_opt: str | None,
    colour_pen_opts: tuple[str, ...],
    subject_outline_opt: bool | None,
    remove_background_opt: Literal["people", "any"] | None,
    upscale_opt: Literal["auto", "always"] | None,
    paper_spec: str | None,
    margin_spec: str | None,
    fit_mode: Literal["fit", "fill", "none"] | None,
    no_vpype: bool,
    vpype_path: str,
    dpi: int,
    max_resolution_px: int | None,
    no_downscale: bool,
    points_spec: str | None,
    skin_opt: str | None,
    skin_share: float | None,
    skin_island: float | None,
    skin_ramp: float | None,
    skin_lines_flag: bool | None,
    frame_spec: str | None,
    frame_pen: str | None,
    text_strings: tuple[str, ...],
    text_font: str,
    text_size: float,
    text_at: str,
    text_relative_to: Literal["page", "drawing"],
    text_position: str | None,
    text_inset: float,
    text_knockout: float,
    text_pen: str,
    quiet: bool,
    config_path: Path | None,
) -> None:
    """Convert a raster image to a plottable SVG with the selected PFM.

    INPUT_PATH: Path to input image (PNG, JPG, TIFF, BMP); optional with
    --project, which then draws the project's own image
    OUTPUT_PATH: Output SVG path (default: <input>_plot.svg beside input)
    """
    input_path = _input_or_project_image(input_path, project_path)
    (
        explicit_background_method,
        explicit_saturation,
        margins,
        resolved_output,
    ) = _validate_convert_args(
        ctx,
        input_path,
        output_path,
        output_option,
        margin_spec,
        max_resolution_px,
        background_threshold,
        saturation,
        pen_spec,
        palette_spec,
    )

    # Load config
    config = load_config(config_path)

    if project_path:
        project = _load_project_with_overrides(
            project_path,
            input_path,
            config,
            filter_specs=filter_specs,
            style_name=style_name,
            pfm_name=pfm_name,
            pfm_settings=pfm_settings,
            pen_spec=pen_spec,
            palette_spec=palette_spec,
            paper_spec=paper_spec,
            resolved_output=resolved_output,
            dpi=dpi,
            no_auto_orient=no_auto_orient,
            auto_equalize_flag=auto_equalize_flag,
            equalize_levels_flag=equalize_levels_flag,
            auto_levels_clip_opt=auto_levels_clip_opt,
            tone_feedback_opt=tone_feedback_opt,
            max_coverage_opt=max_coverage_opt,
            background_flag=background_flag,
            key_layer_flag=key_layer_flag,
            outline_method_opt=outline_method_opt,
            background_threshold=background_threshold,
            explicit_background_method=explicit_background_method,
            background_method=background_method,
            saturation=saturation,
            explicit_saturation=explicit_saturation,
            palette_adapt=palette_adapt,
        )
    else:
        project = _build_project_from_args(
            input_path,
            config,
            pfm_name=pfm_name,
            paper_spec=paper_spec,
            palette_spec=palette_spec,
            pen_spec=pen_spec,
            pfm_settings=pfm_settings,
            filter_specs=filter_specs,
            style_name=style_name,
            dpi=dpi,
            resolved_output=resolved_output,
            background_flag=background_flag,
            background_threshold=background_threshold,
            background_method=background_method,
            explicit_background_method=explicit_background_method,
            saturation=saturation,
            explicit_saturation=explicit_saturation,
            palette_adapt=palette_adapt,
            key_layer_flag=key_layer_flag,
            outline_method_opt=outline_method_opt,
            no_auto_orient=no_auto_orient,
            auto_equalize_flag=auto_equalize_flag,
            equalize_levels_flag=equalize_levels_flag,
            auto_levels_clip_opt=auto_levels_clip_opt,
            tone_feedback_opt=tone_feedback_opt,
            max_coverage_opt=max_coverage_opt,
        )

    if remove_background_opt is not None:
        project.image.remove_background = remove_background_opt
    if upscale_opt is not None:
        project.image.upscale = upscale_opt
    if palette_split_opt is not None:
        project.image.palette_split = palette_split_opt
    if background_density_opt is not None:
        project.image.background_density = background_density_opt
    if background_subject_opt is not None:
        project.image.background_subject = background_subject_opt
    if background_pfm_opt is not None:
        project.image.background_pfm = background_pfm_opt
    if background_gap_opt is not None:
        project.image.background_gap = background_gap_opt
    if subject_outline_opt:
        project.image.subject_outline = True
    _apply_region_pens(project, background_pen_opt, colour_pen_opts, config)
    if points_spec is not None:
        from penpath.core.drawing.points import parse_points_spec

        try:
            project.image.points = parse_points_spec(points_spec)
        except ValueError as error:
            raise click.BadParameter(str(error), param_hint="--points") from error
    _apply_skin_options(project, skin_opt, skin_share, skin_island, skin_ramp, skin_lines_flag)
    _apply_frame_options(project, frame_spec, frame_pen)
    _apply_text_options(
        project,
        text_strings,
        text_font=text_font,
        text_size=text_size,
        text_at=text_at,
        text_relative_to=text_relative_to,
        text_position=text_position,
        text_inset=text_inset,
        text_knockout=text_knockout,
        text_pen=text_pen,
    )
    _finalize_paper(project, margins, fit_mode, paper_spec)
    _run_conversion(
        input_path,
        project,
        no_vpype=no_vpype,
        vpype_path=vpype_path,
        max_resolution_px=max_resolution_px,
        no_downscale=no_downscale,
        quiet=quiet,
    )


__all__ = ["convert_cmd"]
