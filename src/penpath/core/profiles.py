"""Machine profiles: the validated model, the YAML loader and actionable errors.

Every machine value penpath uses lives in a profile YAML file, never in code.
Built-ins are read from ``penpath.presets.profiles`` with ``importlib.resources``;
the user file at ``$XDG_CONFIG_HOME/penpath/profiles.yaml`` (or the platform's
per-user config directory, e.g. ``~/.config/penpath/profiles.yaml`` on Linux)
maps names to profiles and overrides a built-in of the same name. Machines set up
with ``penpath machine`` have a file each in the ``machines`` folder beside it
(written by :mod:`penpath.core.machine_files`).
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterator, Sequence
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Annotated, Final, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from penpath.core.paths import config_dir

_TENSION_STEPS: Final = 20
"""Points checked along each side of a V-plotter's drawing area."""
PROFILE_FILE_VERSION: Final[Literal[1]] = 1
BUILTIN_PROFILES_PACKAGE = "penpath.presets.profiles"
USER_PROFILES_FILENAME = "profiles.yaml"
MACHINES_DIRNAME = "machines"

_MmPositive = Annotated[float, Field(gt=0.0)]
_MmNonNegative = Annotated[float, Field(ge=0.0)]
_MarginValue = (
    _MmNonNegative | tuple[_MmNonNegative, _MmNonNegative, _MmNonNegative, _MmNonNegative]
)


class ProfileError(Exception):
    """Base class for machine profile errors."""


class ProfileFileError(ProfileError):
    """Raised when a profile file is missing, unreadable or has the wrong shape."""


class ProfileParseError(ProfileError):
    """Raised when a profile file is not valid YAML."""


class InvalidProfileError(ProfileError):
    """Raised when a profile value does not match the profile schema."""


class UnknownProfileError(ProfileError):
    """Raised when a requested profile name is not available."""


class _ProfileModel(BaseModel):
    """Base for profile sections: unknown keys are typos, so reject them."""

    model_config = ConfigDict(extra="forbid")


class PageProfile(_ProfileModel):
    """Where the paper sits on the machine bed."""

    placement: Literal["fixed", "reachable_corner"] = "fixed"
    origin_mm: tuple[float, float] = (0.0, 0.0)


class BedProfile(_ProfileModel):
    """Bed geometry and the area the pen can reach."""

    size_mm: tuple[_MmPositive, _MmPositive]
    pen_offset_mm: tuple[float, float] = (0.0, 0.0)
    nozzle_range_mm: tuple[tuple[float, float], tuple[float, float]] | None = None
    margin_mm: _MarginValue = 0.0
    """Safety margin from the drawable edge, in millimetres.

    A single non-negative number is used on all four sides. A list or tuple of
    exactly four non-negative numbers sets ``[top, right, bottom, left]``: in
    pen space ``top`` is the back (maximum Y), ``right`` the maximum X,
    ``bottom`` the front (minimum Y) and ``left`` the minimum X. The raw value
    is kept for display and serialization; use ``margins_mm`` for the normalized
    four floats in ``(top, right, bottom, left)`` order.
    """
    page: PageProfile = Field(default_factory=PageProfile)
    invert_y: bool = True

    @property
    def margins_mm(self) -> tuple[float, float, float, float]:
        """The four margins in ``(top, right, bottom, left)`` pen-space order."""
        if isinstance(self.margin_mm, tuple):
            return self.margin_mm
        return (self.margin_mm, self.margin_mm, self.margin_mm, self.margin_mm)

    @property
    def drawable_mm(self) -> tuple[tuple[float, float], tuple[float, float]]:
        """The pen-space rectangle the pen can reach, clipped to the bed."""
        bed_width, bed_height = self.size_mm
        offset_x, offset_y = self.pen_offset_mm
        if self.nozzle_range_mm is None:
            return (0.0, 0.0), (bed_width, bed_height)
        (xmin, xmax), (ymin, ymax) = self.nozzle_range_mm
        return (
            (max(0.0, xmin + offset_x), max(0.0, ymin + offset_y)),
            (min(bed_width, xmax + offset_x), min(bed_height, ymax + offset_y)),
        )

    @property
    def usable_mm(self) -> tuple[tuple[float, float], tuple[float, float]]:
        """``drawable_mm`` inset by the four margins."""
        (xmin, ymin), (xmax, ymax) = self.drawable_mm
        top, right, bottom, left = self.margins_mm
        return (xmin + left, ymin + bottom), (xmax - right, ymax - top)

    @model_validator(mode="after")
    def _check_nozzle_range(self) -> Self:
        if self.nozzle_range_mm is not None:
            x_range, y_range = self.nozzle_range_mm
            if x_range[0] >= x_range[1]:
                raise ValueError("bed.nozzle_range_mm X values must increase")
            if y_range[0] >= y_range[1]:
                raise ValueError("bed.nozzle_range_mm Y values must increase")
        return self


class FeedProfile(_ProfileModel):
    """Travel, drawing and Z feed rates in millimetres per second."""

    travel_mm_s: _MmPositive
    draw_mm_s: _MmPositive
    z_mm_s: _MmPositive | None = None

    @property
    def effective_z_mm_s(self) -> float:
        """Z feed, falling back to travel feed when the profile omits it."""
        return self.travel_mm_s if self.z_mm_s is None else self.z_mm_s


class PenProfile(_ProfileModel):
    """How the machine lifts and lowers the pen.

    Either Z heights (``z_up``/``z_down``, the pen rides on a Z axis, as on a
    3D printer with a pen holder) or commands (``up_code``/``down_code``, for
    a servo or solenoid lift such as ``M3 S90``/``M5``). With commands, the Z
    heights are optional and only used by pen-change steps that name them.
    """

    z_up: float | None = None
    z_down: float | None = None
    z_touch: float | None = None
    z_hover: float | None = None
    ramp_mm: _MmNonNegative | None = None
    touch_xy_mm: tuple[float, float] | None = None
    up_code: str | None = None
    down_code: str | None = None

    @property
    def uses_commands(self) -> bool:
        """True when the pen moves with ``up_code``/``down_code``, not Z."""
        return self.up_code is not None

    @model_validator(mode="after")
    def _check_lift(self) -> Self:
        if (self.up_code is None) != (self.down_code is None):
            raise ValueError("pen.up_code and pen.down_code must be set together")
        if (self.z_up is None) != (self.z_down is None):
            raise ValueError("pen.z_up and pen.z_down must be set together")
        if self.up_code is None and self.z_up is None:
            raise ValueError(
                "pen needs z_up and z_down (Z-axis lift) or up_code and down_code "
                "(servo or solenoid commands)"
            )
        if self.uses_commands and self.ramp_mm:
            raise ValueError("pen.ramp_mm needs a Z-axis lift; remove it or the up/down codes")
        return self

    @model_validator(mode="after")
    def _check_heights(self) -> Self:
        if self.z_up is None or self.z_down is None:
            if self.z_touch is not None or self.z_hover is not None:
                raise ValueError("pen.z_touch and pen.z_hover need pen.z_up and pen.z_down")
            return self
        if self.z_down >= self.z_up:
            raise ValueError("pen.z_down must be lower than pen.z_up")
        if self.z_touch is not None and not self.z_down <= self.z_touch <= self.z_up:
            raise ValueError("pen.z_touch must be between pen.z_down and pen.z_up")
        if self.z_hover is not None and not self.z_down <= self.z_hover <= self.z_up:
            raise ValueError("pen.z_hover must be between pen.z_down and pen.z_up")
        if self.ramp_mm and (self.z_touch is None or self.z_hover is None):
            raise ValueError("pen.ramp_mm requires pen.z_touch and pen.z_hover")
        if self.ramp_mm and self.z_touch is not None and self.z_touch <= self.z_down:
            raise ValueError("pen.z_touch must be above pen.z_down when pen.ramp_mm is set")
        if (
            self.ramp_mm
            and self.z_hover is not None
            and self.z_touch is not None
            and self.z_hover < self.z_touch
        ):
            raise ValueError("pen.z_hover must not be below pen.z_touch when ramping")
        return self


class GcodeProfile(_ProfileModel):
    """Verbatim G-code blocks, the pause command and the comment prefix.

    ``pause_code`` stops the job until the user resumes it. ``{message}`` in it
    becomes the text to show. Marlin takes that text after ``M0``; GRBL and
    FluidNC reject the line, so use a plain ``M0`` there. Klipper has no ``M0``.
    """

    comment_prefix: str = ";"
    pause_code: str = "M0 {message}"
    start: str = ""
    end: str = ""
    layer_start: str = ""
    layer_end: str = ""

    @model_validator(mode="after")
    def _check_pause_code(self) -> Self:
        try:
            text = self.pause_code.format(message="")
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError("gcode.pause_code takes only the {message} placeholder") from exc
        if not text.strip():
            raise ValueError("gcode.pause_code must not be empty")
        return self


class PenChangeStep(_ProfileModel):
    """One ordered pen-change action, with an optional feed selection."""

    z: Literal["up", "down", "touch", "hover"] | float | None = None
    xy: Literal["touch"] | tuple[float, float] | None = None
    raw: str | None = None
    message: str | None = None
    pause: str | None = None
    feed: Literal["travel", "draw", "z"] | None = None

    @model_validator(mode="after")
    def _check_one_action(self) -> Self:
        actions = tuple(
            name
            for name in ("z", "xy", "raw", "message", "pause")
            if getattr(self, name) is not None
        )
        if len(actions) != 1:
            raise ValueError(
                "pen_change.steps entry needs exactly one of z, xy, raw, message or pause"
            )
        return self


_PowerPct = Annotated[float, Field(gt=0.0, le=100.0)]


class LaserPen(_ProfileModel):
    """Beam power and drawing speed for one named pen (SVG layer) of a laser job."""

    power_pct: _PowerPct | None = None
    draw_mm_s: _MmPositive | None = None

    @model_validator(mode="after")
    def _check_something_set(self) -> Self:
        if self.power_pct is None and self.draw_mm_s is None:
            raise ValueError("a laser.pens entry needs power_pct, draw_mm_s or both")
        return self


class LaserProfile(_ProfileModel):
    """Beam power per pen for a laser that burns each SVG layer as a grey.

    Each layer's power follows its pen's darkness: ``power_pct`` is
    ``[lightest, darkest]``, a black pen burns at the second value, a white
    one at the first and a grey in between (by CIE lightness). An entry in
    ``pens`` with the layer's name sets that layer's power and speed instead.
    The ``S`` value written is ``power_pct`` percent of ``s_max`` (GRBL's
    ``$30``), rounded to an integer.
    """

    s_max: Annotated[int, Field(gt=0)] = 1000
    power_pct: tuple[_PowerPct, _PowerPct]
    pens: dict[str, LaserPen] = Field(default_factory=dict)

    def s_value(self, power_pct: float) -> int:
        """Return the ``S`` value for a power in percent of ``s_max``."""
        return round(self.s_max * power_pct / 100.0)

    def pen_power_pct(self, pen: str, darkness: float) -> float:
        """Return a pen's power in percent: its ``pens`` entry, else by darkness.

        ``darkness`` runs from 0 (white) to 1 (black) and is clamped to that range.
        """
        entry = self.pens.get(pen)
        if entry is not None and entry.power_pct is not None:
            return entry.power_pct
        lightest, darkest = self.power_pct
        return lightest + (darkest - lightest) * min(1.0, max(0.0, darkness))

    def pen_draw_mm_s(self, pen: str) -> float | None:
        """Return a pen's own drawing speed, or ``None`` to use ``feed.draw_mm_s``."""
        entry = self.pens.get(pen)
        return entry.draw_mm_s if entry is not None else None

    @model_validator(mode="after")
    def _check_power(self) -> Self:
        lightest, darkest = self.power_pct
        if lightest > darkest:
            raise ValueError(
                f"laser.power_pct is [lightest, darkest]; {lightest:g} must not be "
                f"above {darkest:g}"
            )
        checks = [("laser.power_pct", lightest)] + [
            (f"laser.pens.{name}.power_pct", entry.power_pct)
            for name, entry in self.pens.items()
            if entry.power_pct is not None
        ]
        for key, power in checks:
            if self.s_value(power) < 1:
                raise ValueError(
                    f"{key} {power:g}% of s_max {self.s_max} rounds to S0; raise the power or s_max"
                )
        return self


LASER_PLACEHOLDERS: Final = ("power", "power_pct", "s_max")
"""Placeholders filled per layer only when a profile has a ``laser`` section."""
_LASER_PLACEHOLDER_RE: Final = re.compile(r"\{(" + "|".join(LASER_PLACEHOLDERS) + r")\}")


class VPlotterProfile(_ProfileModel):
    """Geometry of a V-plotter: a gondola hung from two motor-driven cords (#271).

    The firmware turns X/Y into cord lengths (Marlin's ``POLARGRAPH``, FluidNC's
    ``WallPlotter``). It moves in straight lines between cord lengths, not
    between points, so a long line on the paper would bow: ``segment_mm`` is
    the longest piece penpath writes. The motors are in the bed's coordinates and may lie
    outside it.

    ``cord_tension`` is the least and most each cord may pull, in weights of the
    gondola. High up the cords are nearly flat and pull hard; far to one side
    the other cord hangs almost loose and the pen swings.
    """

    left_motor_mm: tuple[float, float]
    right_motor_mm: tuple[float, float]
    segment_mm: _MmPositive = 5.0
    cord_tension: tuple[_MmNonNegative, _MmPositive] = (0.2, 1.5)

    @model_validator(mode="after")
    def _check_geometry(self) -> Self:
        if self.left_motor_mm[0] >= self.right_motor_mm[0]:
            raise ValueError("vplotter.left_motor_mm must be left of vplotter.right_motor_mm")
        if self.cord_tension[0] >= self.cord_tension[1]:
            raise ValueError("vplotter.cord_tension is [least, most]; the values must increase")
        return self

    def tensions(self, point: tuple[float, float]) -> tuple[float, float] | None:
        """Return the left and right cords' pull at a point, in gondola weights.

        ``None`` where the gondola cannot hang still: level with or above a
        motor, or not between the two.
        """
        x, y = point
        left = (x - self.left_motor_mm[0], self.left_motor_mm[1] - y)
        right = (self.right_motor_mm[0] - x, self.right_motor_mm[1] - y)
        if min(*left, *right) <= 0.0:
            return None
        # The sideways pulls cancel and the upward ones carry the weight.
        across = left[0] * right[1] + right[0] * left[1]
        return (
            right[0] * math.hypot(*left) / across,
            left[0] * math.hypot(*right) / across,
        )


class PenChangeProfile(_ProfileModel):
    """When to change pens and the ordered steps of one change."""

    mode: Literal["between", "each", "none"] = "none"
    steps: list[PenChangeStep] = Field(default_factory=list)


class MachineProfile(_ProfileModel):
    """A complete, validated machine profile.

    Parameters
    ----------
    version : int
        Profile format version, currently 1.
    name : str
        Profile name; the loader uses the YAML file name or user mapping key.
    description : str
        Human-readable description for ``penpath info profiles``.
    bed : BedProfile
        Bed size, pen offset, nozzle range, page placement and Y direction.
    feed : FeedProfile
        Travel, draw and Z feed rates.
    pen : PenProfile
        Pen up/down heights and the optional landing ramp.
    gcode : GcodeProfile
        Verbatim start/end and per-layer code blocks.
    pen_change : PenChangeProfile
        Pen-change mode and ordered steps.
    laser : LaserProfile | None
        Per-layer beam power and speed for a laser; ``None`` for a pen machine.
        A laser profile switches the beam with ``pen.up_code`` (off) and
        ``pen.down_code`` (on, with ``{power}``) and never moves Z.
    vplotter : VPlotterProfile | None
        Motor positions of a V-plotter, whose lines are cut into short pieces;
        ``None`` for any other machine. The whole usable area must keep both
        cords within ``cord_tension``.
    """

    version: Literal[1] = PROFILE_FILE_VERSION
    name: str = Field(..., min_length=1)
    description: str = ""
    bed: BedProfile
    feed: FeedProfile
    pen: PenProfile
    gcode: GcodeProfile = Field(default_factory=GcodeProfile)
    pen_change: PenChangeProfile = Field(default_factory=PenChangeProfile)
    laser: LaserProfile | None = None
    vplotter: VPlotterProfile | None = None

    def _code_texts(self) -> Iterator[tuple[str, str]]:
        """Yield ``(key, text)`` for every text that placeholders are filled in."""
        for key in ("up_code", "down_code"):
            text = getattr(self.pen, key)
            if text is not None:
                yield f"pen.{key}", text
        for key in ("start", "end", "layer_start", "layer_end"):
            yield f"gcode.{key}", getattr(self.gcode, key)
        for number, step in enumerate(self.pen_change.steps, start=1):
            for key in ("raw", "message", "pause"):
                text = getattr(step, key)
                if text is not None:
                    yield f"pen_change.steps[{number}].{key}", text

    @model_validator(mode="after")
    def _check_vplotter(self) -> Self:
        machine = self.vplotter
        if machine is None:
            return self
        if not self.pen.uses_commands:
            raise ValueError(
                "a vplotter has no Z axis: lift the pen with pen.up_code and pen.down_code"
            )
        (xmin, ymin), (xmax, ymax) = self.bed.usable_mm
        least, most = machine.cord_tension
        # The pull changes smoothly, and is worst on the outline of the area.
        steps = [index / _TENSION_STEPS for index in range(_TENSION_STEPS + 1)]
        outline = [(xmin + t * (xmax - xmin), y) for y in (ymax, ymin) for t in steps]
        outline += [(x, ymin + t * (ymax - ymin)) for x in (xmin, xmax) for t in steps]
        for x, y in outline:
            pulls = machine.tensions((x, y))
            where = f"the drawing area reaches X {x:g}, Y {y:g} mm, where"
            if pulls is None:
                raise ValueError(
                    f"{where} the gondola cannot hang: keep the area below both "
                    "vplotter motors and between them"
                )
            if max(pulls) > most:
                raise ValueError(
                    f"{where} a cord pulls {max(pulls):.2f} times the gondola's weight (most: "
                    f"{most:g}, vplotter.cord_tension); lower the area's top edge"
                )
            if min(pulls) < least:
                raise ValueError(
                    f"{where} a cord pulls only {min(pulls):.2f} times the gondola's weight "
                    f"(least: {least:g}, vplotter.cord_tension); make the area narrower or "
                    "less tall"
                )
        return self

    @model_validator(mode="after")
    def _check_laser(self) -> Self:
        if self.laser is None:
            for key, text in self._code_texts():
                match = _LASER_PLACEHOLDER_RE.search(text)
                if match is not None:
                    raise ValueError(
                        f"{key} uses {{{match.group(1)}}}, which needs a laser section "
                        "with the per-layer power (see docs/LASER.md)"
                    )
            return self
        pen = self.pen
        if not pen.uses_commands:
            raise ValueError(
                "a laser profile switches the beam with pen.up_code (off, e.g. M5) and "
                "pen.down_code (on, e.g. M4 S{power}); set both"
            )
        if any(
            value is not None for value in (pen.z_up, pen.z_down, pen.z_touch, pen.z_hover)
        ) or any(step.z is not None for step in self.pen_change.steps):
            raise ValueError(
                "a laser profile never moves Z: remove the pen Z heights and pen_change "
                "z steps; put a single focus move in gcode.start if your machine needs one"
            )
        if "{power}" not in (pen.down_code or ""):
            raise ValueError(
                "pen.down_code must set the beam power with {power}, for example M4 S{power}"
            )
        return self


def with_margin_mm(profile: MachineProfile, margin_mm: float | Sequence[float]) -> MachineProfile:
    """Return a validated copy of ``profile`` with its bed margin overridden.

    Parameters
    ----------
    profile : MachineProfile
        Validated profile to copy; it is left unchanged.
    margin_mm : float | Sequence[float]
        One non-negative number for all four sides, or four numbers in
        ``[top, right, bottom, left]`` pen-space order.

    Returns
    -------
    MachineProfile
        The copy, revalidated so an invalid margin raises pydantic's error
        naming ``bed.margin_mm``.

    Raises
    ------
    pydantic.ValidationError
        The margin is negative, not numeric or has the wrong number of sides.
    """
    bed = profile.bed.model_dump()
    bed["margin_mm"] = margin_mm
    data = profile.model_dump()
    data["bed"] = bed
    return MachineProfile.model_validate(data)


def get_user_profiles_path() -> Path:
    """Return the user profiles file, honouring ``XDG_CONFIG_HOME`` and the OS."""
    return config_dir() / USER_PROFILES_FILENAME


def get_machines_dir() -> Path:
    """Return the folder with one file per machine made by ``penpath machine``."""
    return config_dir() / MACHINES_DIRNAME


def machine_files() -> dict[str, Path]:
    """Map the name of each machine made by ``penpath machine`` to its file."""
    folder = get_machines_dir()
    if not folder.is_dir():
        return {}
    # Some macOS disks store accented letters decomposed.
    return {unicodedata.normalize("NFC", path.stem): path for path in folder.glob("*.yaml")}


def read_machine_file(path: Path) -> dict[str, object]:
    """Read a machine's file: its ``profile`` and the answers behind it.

    Raises
    ------
    ProfileFileError
        The file can't be read or has no ``profile``.
    ProfileParseError
        The file is not valid YAML.
    """
    data = _read_yaml(path)
    if not isinstance(data, dict) or "profile" not in data:
        raise ProfileFileError(f"Machine file {path} must have a 'profile:' section")
    return data


def _user_sources(profiles_path: Path | None) -> tuple[Path, dict[str, object], dict[str, Path]]:
    """Return the profiles file, what it holds, and the machine files.

    An explicit profiles file stands for everything of the user's, so the
    machine files are left out then.
    """
    path = profiles_path if profiles_path is not None else get_user_profiles_path()
    return path, _load_user_profiles(path), machine_files() if profiles_path is None else {}


def _builtin_profiles() -> dict[str, Traversable]:
    """Map built-in profile names to their packaged YAML files."""
    package = resources.files(BUILTIN_PROFILES_PACKAGE)
    return {
        entry.name.removesuffix(".yaml"): entry
        for entry in package.iterdir()
        if entry.name.endswith(".yaml")
    }


def load_builtin_profile(name: str) -> MachineProfile:
    """Load a built-in profile, even when the user has one of the same name.

    Raises
    ------
    UnknownProfileError
        penpath ships no profile of this name.
    """
    source = _builtin_profiles().get(name)
    if source is None:
        raise UnknownProfileError(f"Unknown built-in profile {name!r}")
    return _validate_profile(_read_yaml(source), name, source)


def _read_yaml(source: Path | Traversable) -> object:
    """Read and parse a YAML file, with an error that names file, line and reason."""
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise ProfileFileError(f"Cannot read profile file {source}: {reason}") from exc

    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        if mark is None:
            mark = getattr(exc, "context_mark", None)
        line = f" at line {mark.line + 1}" if mark is not None else ""
        reason = getattr(exc, "problem", None) or str(exc).splitlines()[0]
        raise ProfileParseError(f"Invalid YAML in {source}{line}: {reason}") from exc


def _validation_error(source: Path | Traversable, exc: ValidationError) -> str:
    """Format pydantic errors so each message names the offending key."""
    details = []
    for error in exc.errors():
        key = ".".join(str(part) for part in error["loc"]) or "profile"
        details.append(f"{key}: {error['msg']}")
    return f"Invalid profile in {source}: " + "; ".join(details)


def _load_user_profiles(path: Path) -> dict[str, object]:
    """Read the user mapping of profile names to raw profiles."""
    if not path.exists():
        return {}
    data = _read_yaml(path)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ProfileFileError(
            f"Profile file {path} must be a mapping of names to profiles, "
            "for example 'my_machine:' followed by an indented profile"
        )
    if any(
        key in data for key in ("bed", "feed", "pen", "gcode", "pen_change", "laser", "version")
    ):
        raise ProfileFileError(
            f"Profile file {path} must be a mapping of names to profiles; "
            "put your profile under a name, for example 'my_machine:'"
        )
    return data


def _validate_profile(
    raw: object,
    name: str,
    source: Path | Traversable,
) -> MachineProfile:
    """Validate a raw profile, filling in its name and version when omitted."""
    if not isinstance(raw, dict):
        raise ProfileFileError(f"Profile {name!r} in {source} must be a YAML mapping")

    data = dict(raw)
    if "name" in data and data["name"] != name:
        raise InvalidProfileError(
            f"Invalid profile in {source}: name: expected {name!r}, got {data['name']!r}"
        )
    data.setdefault("name", name)
    data.setdefault("version", PROFILE_FILE_VERSION)

    try:
        return MachineProfile.model_validate(data)
    except ValidationError as exc:
        raise InvalidProfileError(_validation_error(source, exc)) from exc


def list_profiles(profiles_path: Path | None = None) -> list[str]:
    """Return the sorted names of all available built-in and user profiles.

    A user profile with a built-in's name appears once, because it overrides the
    built-in.
    """
    _, in_file, machines = _user_sources(profiles_path)
    user_names = {key for key in in_file if isinstance(key, str)} | set(machines)
    return sorted(set(_builtin_profiles()) | user_names)


def list_profile_sources(profiles_path: Path | None = None) -> dict[str, str]:
    """Map each available profile name to its source, ``"built-in"`` or ``"user"``.

    A user profile overrides a built-in of the same name and is reported as
    ``"user"``, matching what :func:`load_profile` would load.
    """
    _, in_file, machines = _user_sources(profiles_path)
    user_names = {key for key in in_file if isinstance(key, str)} | set(machines)
    sources = dict.fromkeys(_builtin_profiles(), "built-in")
    sources.update((name, "user") for name in user_names)
    return dict(sorted(sources.items()))


def load_profile(name: str, profiles_path: Path | None = None) -> MachineProfile:
    """Load and validate a built-in or user machine profile.

    Parameters
    ----------
    name : str
        Profile name. A user profile of this name wins over a built-in.
    profiles_path : Path | None
        Explicit user profiles file. Defaults to the XDG config location.

    Returns
    -------
    MachineProfile
        The validated profile.

    Raises
    ------
    ProfileFileError
        The file is missing, unreadable, empty or has the wrong shape.
    ProfileParseError
        The file is not valid YAML; the error names the file, line and reason.
    InvalidProfileError
        A value is invalid; the error names each offending key. Or the name is
        both in the profiles file and a machine of its own.
    UnknownProfileError
        The name is not a built-in or a user profile; available names are listed.
    """
    path, user_profiles, machines = _user_sources(profiles_path)
    if name in user_profiles and name in machines:
        raise InvalidProfileError(
            f"There are two profiles called {name!r}, in {path} and {machines[name]}; "
            "rename or delete one of them"
        )
    if name in machines:
        source = machines[name]
        return _validate_profile(read_machine_file(source)["profile"], name, source)
    if name in user_profiles:
        return _validate_profile(user_profiles[name], name, path)

    if name in _builtin_profiles():
        return load_builtin_profile(name)

    available = ", ".join(list_profiles(profiles_path))
    raise UnknownProfileError(f"Unknown profile {name!r}. Available: {available}")


def profile_template(
    name: str, as_name: str | None = None, profiles_path: Path | None = None
) -> str:
    """Return a profile as a ``profiles.yaml`` entry, ready to append and edit.

    A built-in profile keeps its file's comments, which explain each value. A
    user profile is written out from its validated values.

    Parameters
    ----------
    name : str
        Profile to copy, built-in or user (a user profile wins).
    as_name : str | None
        Name for the copy; defaults to ``name``.
    profiles_path : Path | None
        Explicit user profiles file. Defaults to the XDG config location.

    Returns
    -------
    str
        YAML text: ``<as_name>:`` followed by the indented profile.

    Raises
    ------
    UnknownProfileError
        The name is not a built-in or a user profile.
    InvalidProfileError
        ``as_name`` is empty.
    """
    new_name = name if as_name is None else as_name
    if not new_name.strip():
        raise InvalidProfileError("The new profile name must not be empty")
    profile = load_profile(name, profiles_path)  # raises for unknown or invalid profiles
    builtin = _builtin_profiles().get(name)
    if list_profile_sources(profiles_path)[name] == "built-in" and builtin is not None:
        lines = builtin.read_text(encoding="utf-8").splitlines()
        body = [f"name: {new_name}" if line.startswith("name:") else line for line in lines]
    else:
        data = profile.model_dump(mode="json", exclude_none=True) | {"name": new_name}
        body = yaml.safe_dump(data, sort_keys=False).splitlines()
    indented = [f"  {line}" if line.strip() else "" for line in body]
    return f"{new_name}:\n" + "\n".join(indented) + "\n"


def save_profile_template(
    name: str, as_name: str | None = None, profiles_path: Path | None = None
) -> Path:
    """Append a profile template to the user profiles file and return its path.

    Creates the config folder and file when missing. The appended entry is
    written as UTF-8 with LF line endings on every OS; an existing file is
    kept as it is, with a newline added first if it lacks a trailing one.

    Parameters
    ----------
    name : str
        Profile to copy, built-in or user (a user profile wins).
    as_name : str | None
        Name for the copy; defaults to ``name``.
    profiles_path : Path | None
        Explicit user profiles file. Defaults to the XDG config location.

    Returns
    -------
    Path
        The user profiles file that was written.

    Raises
    ------
    UnknownProfileError
        The name is not a built-in or a user profile.
    InvalidProfileError
        ``as_name`` is empty.
    ProfileFileError
        The profiles file cannot be read or written, or the copy name already
        exists in the user profiles file.
    """
    new_name = name if as_name is None else as_name
    path, in_file, machines = _user_sources(profiles_path)
    entry = profile_template(name, as_name, profiles_path)
    if new_name in machines:
        raise ProfileFileError(
            f"Profile {new_name!r} already exists in {machines[new_name]}; choose another name"
        )
    if new_name in in_file:
        raise ProfileFileError(
            f"Profile {new_name!r} already exists in {path}; choose another name"
        )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        needs_newline = (
            path.exists() and path.stat().st_size > 0 and not path.read_bytes().endswith(b"\n")
        )
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            if needs_newline:
                handle.write("\n")
            handle.write(entry)
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise ProfileFileError(f"Cannot write profile file {path}: {reason}") from exc
    return path


__all__ = [
    "LASER_PLACEHOLDERS",
    "PROFILE_FILE_VERSION",
    "BedProfile",
    "FeedProfile",
    "GcodeProfile",
    "InvalidProfileError",
    "LaserPen",
    "LaserProfile",
    "MachineProfile",
    "PageProfile",
    "PenChangeProfile",
    "PenChangeStep",
    "PenProfile",
    "ProfileError",
    "ProfileFileError",
    "ProfileParseError",
    "UnknownProfileError",
    "get_machines_dir",
    "get_user_profiles_path",
    "list_profile_sources",
    "list_profiles",
    "load_profile",
    "machine_files",
    "profile_template",
    "read_machine_file",
    "save_profile_template",
    "with_margin_mm",
]
