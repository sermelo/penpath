"""Describe a machine by answering questions, and get its profile (#451).

One set of questions for every front end (command line, GUI, AI skill).
:func:`questions` returns the ones that apply to the answers given so far, in
order: the first is the kind of machine, and the later ones depend on it and on
the firmware. :func:`build_machine` turns the answers into a validated
:class:`~penpath.core.profiles.MachineProfile` and says which values nobody gave.

A question without a default has to be answered: penpath cannot guess a bed size
or a servo angle. The firmware decides the commands, because the same line means
different things: ``G4 P300`` waits 0.3 s on Marlin and Klipper and five minutes on
GRBL and FluidNC, which count in seconds.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Final, Literal, Self, TypeAlias

from pydantic import ValidationError

from penpath.core.profiles import (
    BedProfile,
    FeedProfile,
    GcodeProfile,
    MachineProfile,
    PageProfile,
    PenChangeProfile,
    PenChangeStep,
    PenProfile,
    VPlotterProfile,
    load_builtin_profile,
)

QuestionKind = Literal["text", "choice", "number", "size", "point", "yes_no", "code"]
"""``size`` is width x height, ``point`` is x,y (both in mm), ``code`` is G-code."""

Answer: TypeAlias = str | bool | float | tuple[float, float]
Answers: TypeAlias = Mapping[str, Answer]

MIN_AREA_MM: Final = 10.0
"""Smallest side of the area left to draw in; less means a wrong answer."""


class MachineAnswerError(ValueError):
    """An answer is missing or wrong; ``keys`` names the questions concerned."""

    def __init__(self, message: str, keys: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.keys = keys


@dataclass(frozen=True, slots=True)
class Question:
    """One question about a machine.

    Parameters
    ----------
    key : str
        Name of the answer.
    text : str
        The question, in plain words.
    kind : QuestionKind
        What sort of answer it takes.
    help : str
        How to find or measure the answer.
    choices : tuple[tuple[str, str], ...]
        ``(value, label)`` pairs of a ``choice``.
    unit : str
        Unit of a number, for example ``mm/s``.
    default : Answer | None
        Value used when the question is not answered. ``None``: an answer is needed.
    least, most : float | None
        Limits of a number, or of each side of a size.
    """

    key: str
    text: str
    kind: QuestionKind
    help: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    unit: str = ""
    default: Answer | None = None
    least: float | None = None
    most: float | None = None

    @property
    def required(self) -> bool:
        """Whether the question has no default and must be answered."""
        return self.default is None


class Note(str):  # ruff: ignore[subclass-builtin]  # it is a text wherever one is wanted
    """Something to check before the first plot: a text, also kept in parts to translate it.

    ``template`` is the text with ``{name}`` fields and ``values`` what goes in them.
    """

    template: str
    values: dict[str, str]

    def __new__(cls, template: str, **values: str) -> Self:
        """Fill in the text."""
        note = super().__new__(cls, template.format(**values))
        note.template, note.values = template, values
        return note


@dataclass(frozen=True, slots=True)
class MachineSetup:
    """What the answers describe.

    Parameters
    ----------
    profile : MachineProfile
        The machine, ready for ``build_gcode``.
    answers : dict[str, Answer]
        Every answer used, defaults included.
    assumed : tuple[str, ...]
        Questions nobody answered, whose default was used.
    notes : tuple[Note, ...]
        What to check or do before the first plot.
    """

    profile: MachineProfile
    answers: dict[str, Answer]
    assumed: tuple[str, ...]
    notes: tuple[Note, ...]


# -- firmware ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Firmware:
    """How one firmware spells the commands a profile needs."""

    label: str
    dwell_unit_s: float  # what G4 P counts in
    pause: str = ""  # empty: asked
    home: str = ""  # empty: asked
    home_xy: str = ""  # for a machine without a Z axis
    solenoid: tuple[str, str] | None = None  # up, down

    def dwell(self, seconds: float) -> str:
        """Return the command that waits, for a pen that needs time to move."""
        return f"G4 P{seconds / self.dwell_unit_s:g}"


_GRBL_SOLENOID: Final = ("M5", "M3 S1000")
_FIRMWARE: Final[dict[str, _Firmware]] = {
    "marlin": _Firmware("Marlin", 0.001, "M0 {message}", "G28", "G28 X Y"),
    "klipper": _Firmware("Klipper", 0.001, "", "G28", "G28 X Y"),
    "grbl": _Firmware("GRBL", 1.0, "M0", "$H", "$H", _GRBL_SOLENOID),
    "fluidnc": _Firmware("FluidNC", 1.0, "M0", "$H", "$H", _GRBL_SOLENOID),
    "other": _Firmware("Other", 1.0),
}
_FIRMWARE_FOR: Final[dict[str, tuple[str, ...]]] = {
    "printer": ("marlin", "klipper", "other"),
    "plotter": ("grbl", "fluidnc", "marlin", "klipper", "other"),
    "vplotter": ("marlin", "fluidnc", "other"),
}

# -- the questions -------------------------------------------------------------------

_SPEEDS: Final = {"printer": (100.0, 25.0), "plotter": (100.0, 50.0), "vplotter": (40.0, 25.0)}
_MARGINS: Final = {"printer": 10.0, "plotter": 5.0, "vplotter": 10.0}
_TOUCH_Z_MM: Final = 10.0
_ORIGINS: Final = (
    ("front-left", "Front left"),
    ("front-right", "Front right"),
    ("back-left", "Back left"),
    ("back-right", "Back right"),
)


def _is(key: str, *values: Answer) -> Callable[[Answers], bool]:
    return lambda answers: answers.get(key) in values


def _always(_answers: Answers) -> bool:
    return True


def _by_commands(answers: Answers) -> bool:
    """Whether G-code commands, not the Z axis, move the pen."""
    return answers.get("type") == "vplotter" or answers.get("lift") in ("servo", "solenoid")


def _is_servo(answers: Answers) -> bool:
    """Whether penpath writes the servo commands itself."""
    return (
        _by_commands(answers)
        and answers.get("lift") != "solenoid"
        and answers.get("firmware") != "other"
    )


def _asks_pen_codes(answers: Answers) -> bool:
    return _by_commands(answers) and not _is_servo(answers)


def _solenoid_code(index: int) -> Callable[[Answers], Answer | None]:
    def default(answers: Answers) -> Answer | None:
        codes = _FIRMWARE[str(answers["firmware"])].solenoid
        return None if codes is None else codes[index]

    return default


@dataclass(frozen=True, slots=True)
class _Ask:
    """A question, when it applies and how its default follows from earlier answers."""

    question: Question
    when: Callable[[Answers], bool] = _always
    default: Callable[[Answers], Answer | None] | None = None


def _suggested_area(answers: Answers) -> Answer:
    """Return an area the cords can hold: the middle 60 % between the motors, square."""
    side = math.floor(_number(answers, "motor_distance") * 0.06) * 10.0
    return (side, side)


_ASKS: Final[tuple[_Ask, ...]] = (
    _Ask(
        Question(
            "type",
            "What kind of machine is it?",
            "choice",
            choices=(
                ("printer", "3D printer with a pen holder"),
                ("plotter", "Pen plotter"),
                ("vplotter", "V-plotter: a pen hung from two cords"),
            ),
        )
    ),
    _Ask(
        Question(
            "name",
            "What do you want to call it?",
            "text",
            help="A short name to choose it by, for example my_printer.",
        ),
        lambda answers: "type" in answers,
    ),
    _Ask(
        Question(
            "firmware",
            "Which firmware does it run?",
            "choice",
            help="The program on the machine's board. Its start screen, its manual or the first "
            "lines it sends over USB say so.",
        ),
        lambda answers: "type" in answers,
    ),
    _Ask(
        Question(
            "bed",
            "How big is the bed?",
            "size",
            help="Width (X) x depth (Y), from the printer's specifications.",
            unit="mm",
            least=MIN_AREA_MM,
        ),
        _is("type", "printer"),
    ),
    _Ask(
        Question(
            "area",
            "How big is the area the pen can reach?",
            "size",
            help="Width (X) x depth (Y), as far as the pen can travel.",
            unit="mm",
            least=MIN_AREA_MM,
        ),
        _is("type", "plotter"),
    ),
    _Ask(
        Question(
            "origin",
            "In which corner is X0 Y0?",
            "choice",
            help="Stand where X grows to your right and look down at the machine. X0 Y0 is where "
            "the pen is after homing, or where you put it before switching on.",
            choices=_ORIGINS,
            default="front-left",
        ),
        _is("type", "plotter"),
    ),
    _Ask(
        Question(
            "y_away",
            "When Y grows, does the pen move away from you?",
            "yes_no",
            help="Send a small move such as G0 Y10 and watch.",
            default=True,
        ),
        _is("origin", "back-left", "back-right"),
    ),
    _Ask(
        Question(
            "homes",
            "Does it find X0 Y0 by itself, with end stops?",
            "yes_no",
            help="Without end stops you put the pen over X0 Y0 by hand before each plot.",
        ),
        _is("type", "plotter"),
    ),
    _Ask(
        Question(
            "home_code",
            "Which command homes the machine?",
            "code",
            help="G28 on most 3D printers, $H on GRBL-like firmware.",
        ),
        lambda answers: (
            answers.get("firmware") == "other"
            and (answers.get("type") == "printer" or answers.get("homes") is True)
        ),
    ),
    _Ask(
        Question(
            "motor_distance",
            "How far apart are the two motors?",
            "number",
            help="Between the points where the cords leave the motors.",
            unit="mm",
            least=100.0,
        ),
        _is("type", "vplotter"),
    ),
    _Ask(
        Question(
            "motor_height",
            "How far above the pen's starting point are the motors?",
            "number",
            help="Mark a starting point halfway between the motors, at the top of where you want "
            "to draw. Measure straight up from it to the level where the cords leave the motors.",
            unit="mm",
            least=1.0,
        ),
        _is("type", "vplotter"),
    ),
    _Ask(
        Question(
            "area",
            "How big is the area to draw in?",
            "size",
            help="Width x height, centred between the motors and down from the starting point. The "
            "suggestion is what the cords can hold; it must also fit on your board.",
            unit="mm",
            least=MIN_AREA_MM,
        ),
        _is("type", "vplotter"),
        _suggested_area,
    ),
    _Ask(
        Question(
            "lift",
            "What lifts the pen?",
            "choice",
            choices=(("servo", "A servo"), ("solenoid", "A solenoid"), ("z", "The Z axis")),
        ),
        _is("type", "plotter"),
    ),
    _Ask(
        Question(
            "servo",
            "Which servo lifts the pen?",
            "text",
            help='Its name in printer.cfg: "pen" for a [servo pen] section.',
        ),
        lambda answers: _is_servo(answers) and answers.get("firmware") == "klipper",
    ),
    _Ask(
        Question(
            "servo",
            "Which servo lifts the pen?",
            "number",
            help="The number after P in M280. The first servo is 0.",
            default=0.0,
            least=0.0,
        ),
        lambda answers: _is_servo(answers) and answers.get("firmware") == "marlin",
    ),
    *(
        _Ask(
            Question(
                f"servo_{state}",
                f"Which servo position {verb} the pen?",
                "number",
                help="Try values by hand in small steps. It is the angle in degrees on Marlin and "
                "Klipper, and the S value after M3 on GRBL and FluidNC.",
                least=0.0,
            ),
            _is_servo,
        )
        for state, verb in (("up", "lifts"), ("down", "lowers"))
    ),
    *(
        _Ask(
            Question(
                f"{state}_code",
                f"Which command {verb} the pen?",
                "code",
                help="Try it by hand first.",
            ),
            _asks_pen_codes,
            _solenoid_code(index),
        )
        for index, (state, verb) in enumerate((("up", "lifts"), ("down", "lowers")))
    ),
    _Ask(
        Question(
            "pen_wait",
            "How long does the pen take to go up or down?",
            "number",
            help="The machine waits this long after each lift. Raise it if lines start late or "
            "have tails.",
            unit="s",
            default=0.3,
            least=0.0,
            most=5.0,
        ),
        lambda answers: _by_commands(answers) and answers.get("firmware") != "other",
    ),
    *(
        _Ask(
            Question(
                f"z_{state}",
                f"At which Z height is the pen {place}?",
                "number",
                help="Lower the pen in small steps and read Z.",
                unit="mm",
            ),
            _is("lift", "z"),
        )
        for state, place in (("up", "clear of the paper"), ("down", "drawing"))
    ),
    _Ask(
        Question(
            "z_speed",
            "How fast may the Z axis move?",
            "number",
            help="A Z axis on a screw is slow; one on a belt can go faster.",
            unit="mm/s",
            default=10.0,
            least=0.1,
        ),
        _is("lift", "z"),
    ),
    _Ask(
        Question(
            "pen_offset",
            "Where is the pen, seen from the nozzle?",
            "point",
            help="X to the right and Y to the back, so a pen 20 mm left of the nozzle and 30 mm in "
            "front of it is -20,-30. Leave it at 0,0 until you measure it: the drawing from "
            "'penpath machine test' has a cross for that.",
            unit="mm",
            default=(0.0, 0.0),
        ),
        _is("type", "printer"),
    ),
    _Ask(
        Question(
            "pen_press",
            "How far is the pen pressed into its spring while it draws?",
            "number",
            help="Less for a holder without a spring, for example 0.2.",
            unit="mm",
            default=1.0,
            least=0.05,
            most=5.0,
        ),
        _is("type", "printer"),
    ),
    _Ask(
        Question(
            "pause_code",
            "Which command pauses the job without moving the head?",
            "code",
            help="Klipper: PAUSE_BASE if you use Mainsail's or Fluidd's macros, because their "
            "PAUSE parks the head; PAUSE if you have no such macro. Other firmware: often M0. The "
            "job must wait until you resume it.",
        ),
        _is("firmware", "klipper", "other"),
    ),
    _Ask(
        Question(
            "travel_speed",
            "How fast may it move with the pen up?",
            "number",
            unit="mm/s",
            least=0.1,
        ),
        lambda answers: "type" in answers,
        lambda answers: _SPEEDS[str(answers["type"])][0],
    ),
    _Ask(
        Question(
            "draw_speed",
            "How fast should it draw?",
            "number",
            help="Slower gives darker, steadier lines.",
            unit="mm/s",
            least=0.1,
        ),
        lambda answers: "type" in answers,
        lambda answers: _SPEEDS[str(answers["type"])][1],
    ),
    _Ask(
        Question(
            "margin",
            "How much space should stay empty at the edges?",
            "number",
            help="Room for clips, tape or magnets.",
            unit="mm",
            least=0.0,
        ),
        lambda answers: "type" in answers,
        lambda answers: _MARGINS[str(answers["type"])],
    ),
)
_FIRMWARE_ANSWERS: Final = frozenset(
    ("servo", "servo_up", "servo_down", "up_code", "down_code", "home_code", "pause_code")
)
_FACTS: Final = frozenset(("origin", "y_away", "area", "servo", "pen_offset"))
_KEYS: Final = tuple(dict.fromkeys(ask.question.key for ask in _ASKS))


def _resolved(ask: _Ask, answers: Answers) -> Question:
    """Return the question with the default and choices the earlier answers give."""
    question = ask.question
    if ask.default is not None:
        question = replace(question, default=ask.default(answers))
    if question.key == "firmware":
        names = _FIRMWARE_FOR[str(answers["type"])]
        question = replace(question, choices=tuple((n, _FIRMWARE[n].label) for n in names))
    return question


# -- reading an answer ---------------------------------------------------------------


def _wrong(question: Question, expected: str, raw: object) -> MachineAnswerError:
    return MachineAnswerError(f"{question.key}: expected {expected}, got {raw!r}", (question.key,))


def _to_float(question: Question, raw: object, expected: str, whole: object) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise _wrong(question, expected, whole)
    try:
        value = float(raw)
    except ValueError:
        raise _wrong(question, expected, whole) from None
    if not math.isfinite(value):
        raise _wrong(question, expected, whole)
    for limit, bad, word in (
        (question.least, question.least is not None and value < question.least, "at least"),
        (question.most, question.most is not None and value > question.most, "at most"),
    ):
        if bad:
            raise _wrong(question, f"{word} {limit:g} {question.unit}".rstrip(), whole)
    return value


def _to_pair(question: Question, raw: object) -> tuple[float, float]:
    is_size = question.kind == "size"
    expected = "width x height, for example 220x220" if is_size else "x,y, for example -20,-30"
    parts: object = raw
    if isinstance(raw, str):
        parts = raw.lower().split("x" if is_size else ",")
    if not isinstance(parts, (list, tuple)) or len(parts) != 2:
        raise _wrong(question, expected, raw)
    first, second = (_to_float(question, part, expected, raw) for part in parts)
    return first, second


def _to_yes_no(question: Question, raw: object) -> bool:
    if isinstance(raw, bool):
        return raw
    word = raw.strip().lower() if isinstance(raw, str) else ""
    if word in ("yes", "y", "true"):
        return True
    if word in ("no", "n", "false"):
        return False
    raise _wrong(question, "yes or no", raw)


def _to_text(question: Question, raw: object) -> str:
    text = raw.strip() if isinstance(raw, str) else ""
    if not text:
        raise _wrong(question, "some text", raw)
    if question.kind == "code":
        if "{" in text or "}" in text:
            raise _wrong(question, "G-code without { or }", raw)
        return text
    if not text.isprintable():
        raise _wrong(question, "text on one line", raw)
    if question.key == "servo" and len(text.split()) > 1:
        raise _wrong(question, "a name without spaces", raw)
    return text


def parse_answer(question: Question, raw: object) -> Answer:
    """Read one answer, typed by a person (``"220x220"``, ``"yes"``) or already a value.

    Raises
    ------
    MachineAnswerError
        The answer doesn't fit the question; the message says what is expected.
    """
    if question.kind == "choice":
        values = [value for value, _ in question.choices]
        word = raw.strip().lower() if isinstance(raw, str) else raw
        if not isinstance(word, str) or word not in values:
            raise _wrong(question, "one of " + ", ".join(values), raw)
        return word
    if question.kind == "yes_no":
        return _to_yes_no(question, raw)
    if question.kind in ("size", "point"):
        return _to_pair(question, raw)
    if question.kind == "number":
        value = _to_float(question, raw, "a number", raw)
        if question.key == "servo" and not value.is_integer():
            raise _wrong(question, "a whole number", raw)
        return value
    return _to_text(question, raw)


def answer_text(question: Question, value: Answer) -> str:
    """Write an answer the way a person types it; :func:`parse_answer` reads it back."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, str):
        return value
    if isinstance(value, tuple):
        return ("x" if question.kind == "size" else ",").join(f"{part:.10g}" for part in value)
    return f"{value:.10g}"


def _walk(raw: Mapping[str, object]) -> tuple[list[Question], dict[str, Answer], list[Question]]:
    """Return the questions that apply, their answers and the unanswered ones."""
    asked: list[Question] = []
    answers: dict[str, Answer] = {}
    missing: list[Question] = []
    for ask in _ASKS:
        if not ask.when(answers):
            continue
        # A default or a choice can need an earlier answer that is still missing.
        try:
            question = _resolved(ask, answers)
        except KeyError:
            continue
        asked.append(question)
        if raw.get(question.key) is not None:
            answers[question.key] = parse_answer(question, raw[question.key])
        elif question.default is not None:
            answers[question.key] = question.default
        else:
            missing.append(question)
    return asked, answers, missing


def _check_keys(raw: Mapping[str, object]) -> None:
    unknown = tuple(key for key in raw if key not in _KEYS)
    if unknown:
        raise MachineAnswerError(
            f"Unknown answer {', '.join(unknown)}; the answers are {', '.join(_KEYS)}", unknown
        )


def questions(answers: Mapping[str, object] | None = None) -> list[Question]:
    """Return the questions that apply to the answers given so far, in order.

    Ask again after each answer, or at least after ``type``, ``firmware``,
    ``origin``, ``homes``, ``lift`` and ``motor_distance``: they decide which
    questions follow and some of the defaults.

    Parameters
    ----------
    answers : Mapping[str, object] | None
        Answers so far, by question key; the answered questions are listed too.

    Raises
    ------
    MachineAnswerError
        An answer doesn't fit its question, or its key is unknown.
    """
    raw = answers or {}
    _check_keys(raw)
    return _walk(raw)[0]


def change_answers(
    answers: Mapping[str, object], changes: Mapping[str, object]
) -> tuple[dict[str, object], tuple[str, ...]]:
    """Change some answers, and drop the old ones that no longer hold.

    Another firmware needs other commands and servo positions (an angle on Marlin
    is a spindle speed on GRBL), so those are dropped unless they are in
    ``changes``. So are answers to questions that no longer apply.

    Returns
    -------
    tuple[dict[str, object], tuple[str, ...]]
        The new answers, and the questions whose old answer was dropped.

    Raises
    ------
    MachineAnswerError
        A change is wrong or unknown, or it would change ``type``.
    """
    merged = dict(answers) | dict(changes)
    asked = {question.key: question for question in questions({"type": merged.get("type")})}
    changed = {
        key
        for key in ("type", "firmware")
        if key in answers
        and key in changes
        and parse_answer(asked[key], changes[key]) != answers[key]
    }
    if "type" in changed:
        raise MachineAnswerError(
            "type: can't be changed; make a new machine for another kind", ("type",)
        )
    if "firmware" in changed:
        merged = {k: v for k, v in merged.items() if k in changes or k not in _FIRMWARE_ANSWERS}
    applies = {question.key for question in questions(merged)}
    kept = {key: value for key, value in merged.items() if key in applies or key in changes}
    return kept, tuple(key for key in answers if key not in kept)


def to_check(assumed: Iterable[str]) -> tuple[str, ...]:
    """Return the defaults that describe the machine itself, so may be wrong for it.

    The others are preferences, such as speeds, that work as they are.
    """
    return tuple(key for key in assumed if key in _FACTS)


# -- answers to profile --------------------------------------------------------------


def _number(answers: Answers, key: str) -> float:
    value = answers[key]
    assert isinstance(value, float)
    return value


def _pair(answers: Answers, key: str) -> tuple[float, float]:
    value = answers[key]
    assert isinstance(value, tuple)
    return value


def _lines(*parts: str) -> str:
    """Join G-code blocks, one command per line, without empty ones."""
    return "\n".join(line for part in parts for line in part.splitlines() if line.strip()) + "\n"


def _pause_code(answers: Answers) -> str:
    firmware = str(answers["firmware"])
    if firmware == "klipper":  # it shows no text with the pause
        return _lines("M117 {message}", str(answers["pause_code"]))
    return _FIRMWARE[firmware].pause or str(answers["pause_code"])


def _feed(answers: Answers, z_mm_s: float | None = None) -> FeedProfile:
    return FeedProfile(
        travel_mm_s=_number(answers, "travel_speed"),
        draw_mm_s=_number(answers, "draw_speed"),
        z_mm_s=z_mm_s,
    )


def _command_pen(answers: Answers) -> PenProfile:
    """Return the pen of a machine with a servo or a solenoid."""
    firmware = str(answers["firmware"])
    codes = {}
    for state in ("up", "down"):
        if not _is_servo(answers):
            code = str(answers[f"{state}_code"])
        else:
            value = f"{_number(answers, f'servo_{state}'):g}"
            if firmware == "marlin":
                # M280 doesn't wait for the moves before it; M400 does.
                code = f"M400\nM280 P{_number(answers, 'servo'):g} S{value}"
            elif firmware == "klipper":
                code = f"SET_SERVO SERVO={answers['servo']} ANGLE={value}"
            else:
                code = f"M3 S{value}"
        wait = answers.get("pen_wait")
        dwell = _FIRMWARE[firmware].dwell(wait) if isinstance(wait, float) and wait > 0 else ""
        codes[state] = _lines(code, dwell)
    return PenProfile(up_code=codes["up"], down_code=codes["down"])


def _pen_swap() -> PenChangeProfile:
    """Return a change between pens: pen up, go to X0 Y0, wait."""
    return PenChangeProfile(
        mode="between",
        steps=[
            PenChangeStep(raw="; ---- pen {pen_index}: {pen} ----"),
            PenChangeStep(z="up"),
            PenChangeStep(raw="G0 X0 Y0 F{feed_travel}"),
            PenChangeStep(pause="Change the pen: {pen}"),
        ],
    )


_KLIPPER_PRINTER_START: Final = """\
; BEFORE STARTING: paper held down, pen OUT of the holder. Never home with a pen in.
G21
G90
TURN_OFF_HEATERS
M107
SET_IDLE_TIMEOUT TIMEOUT=3600 ; keep the motors on during the pauses
M117 Pen OUT? Homing in 10s
G4 P10000
G28
G1 Z{z_up} F{feed_z}
"""
_KLIPPER_PRINTER_END: Final = """\
G91
G1 Z30 F{feed_z} ; lift well clear of the paper
G90
G28 X ; move the head to the side
M84
M117 Plot done
"""


def _printer_gcode(answers: Answers, template: MachineProfile) -> GcodeProfile:
    firmware = answers["firmware"]
    if firmware == "marlin":
        return template.gcode
    if firmware == "klipper":
        start, end = _KLIPPER_PRINTER_START, _KLIPPER_PRINTER_END
    else:
        start = _lines(
            "; BEFORE STARTING: heaters off, paper held down, pen OUT of the holder.",
            "; Never home with a pen in. Resume when the pen is out.",
            str(answers["pause_code"]),
            "G21\nG90",
            str(answers["home_code"]),
            "G1 Z{z_up} F{feed_z}",
        )
        end = "G91\nG1 Z30 F{feed_z} ; lift well clear of the paper\nG90\n"
    return GcodeProfile(start=start, end=end, pause_code=_pause_code(answers))


def _printer(answers: Answers) -> MachineProfile:
    template = load_builtin_profile("marlin_pen")
    width, depth = _pair(answers, "bed")
    bed = BedProfile(
        size_mm=(width, depth),
        pen_offset_mm=_pair(answers, "pen_offset"),
        nozzle_range_mm=((0.0, width), (0.0, depth)),
        margin_mm=_number(answers, "margin"),
        page=PageProfile(placement="reachable_corner"),
    )
    steps = template.pen_change.steps
    if answers["firmware"] != "marlin":  # the beep and the messages are Marlin's
        steps = [
            step.model_copy(update={"pause": step.pause.replace("press knob", "then resume")})
            if step.pause
            else step
            for step in steps
            if step.message is None and not (step.raw or "").startswith("M300")
        ]
    (reach_x, reach_y), _ = bed.drawable_mm
    # A few mm inside the corner the pen can reach, whichever side of the nozzle it is on.
    pen = template.pen.model_copy(
        update={
            "z_touch": _TOUCH_Z_MM,
            "z_down": _TOUCH_Z_MM - _number(answers, "pen_press"),
            "touch_xy_mm": (reach_x + 5.0, reach_y + 5.0),
        }
    )
    return MachineProfile(
        name=str(answers["name"]),
        description=f"3D printer with a pen holder ({_label(answers)})",
        bed=bed,
        feed=_feed(answers, template.feed.z_mm_s),
        pen=pen,
        gcode=_printer_gcode(answers, template),
        pen_change=PenChangeProfile(mode="each", steps=steps),
    )


def _plotter(answers: Answers) -> MachineProfile:
    width, depth = _pair(answers, "area")
    origin = str(answers["origin"])
    y_away = answers.get("y_away", True) is True
    home_x = width if origin.endswith("right") else 0.0
    # With Y growing towards the user, the profile counts from the back edge.
    home_y = depth if origin.startswith("back") and y_away else 0.0
    margin = _number(answers, "margin")
    firmware = _FIRMWARE[str(answers["firmware"])]
    by_z = answers["lift"] == "z"
    if by_z:
        z_up, z_down = _number(answers, "z_up"), _number(answers, "z_down")
        if z_down >= z_up:
            raise MachineAnswerError(
                f"z_down ({z_down:g}) must be lower than z_up ({z_up:g})", ("z_up", "z_down")
            )
        pen = PenProfile(z_up=z_up, z_down=z_down)
    else:
        pen = _command_pen(answers)
    if answers["homes"] is True:
        zero = (firmware.home if by_z else firmware.home_xy) or str(answers["home_code"])
    elif answers["firmware"] == "klipper":  # it refuses to move before homing
        zero = "SET_KINEMATIC_POSITION X=0 Y=0"
    else:
        zero = "G92 X0 Y0 ; the pen starts over X0 Y0"
    # The pen goes up before anything moves; a Z axis has no known height until homed.
    start = _lines("G21\nG90", pen.up_code or "", zero, "G0 Z{z_up} F{feed_z}" if by_z else "")
    if zero == "$H":  # GRBL is locked after switching on: it refuses all else before homing
        start = _lines(zero, start.replace("$H\n", ""))
    return MachineProfile(
        name=str(answers["name"]),
        description=f"Pen plotter ({_label(answers)})",
        bed=BedProfile(
            size_mm=(width, depth),
            pen_offset_mm=(home_x, home_y),
            nozzle_range_mm=((-home_x, width - home_x), (-home_y, depth - home_y)),
            margin_mm=margin,
            page=PageProfile(placement="fixed", origin_mm=(margin, margin)),
            invert_y=y_away,
        ),
        feed=_feed(answers, _number(answers, "z_speed") if by_z else None),
        pen=pen,
        gcode=GcodeProfile(
            start=start,
            end="G0 X0 Y0 F{feed_travel}\n",
            pause_code=_pause_code(answers),
        ),
        pen_change=_pen_swap(),
    )


def _top_gap_mm(motors: VPlotterProfile, area: tuple[float, float], margin: float) -> float:
    """Return how much of the top must stay empty so that no cord pulls too hard."""
    width, height = area
    most = motors.cord_tension[1]
    gap = margin
    while gap < height - margin:
        pulls = [
            motors.tensions((margin + step / 20 * (width - 2 * margin), height - gap))
            for step in range(21)
        ]
        if all(pull is not None and max(pull) <= most for pull in pulls):
            break
        gap += 1.0
    return gap


def _vplotter(answers: Answers) -> MachineProfile:
    width, height = _pair(answers, "area")
    distance, above = _number(answers, "motor_distance"), _number(answers, "motor_height")
    if width >= distance:
        raise MachineAnswerError(
            f"area: {width:g} mm wide does not fit between motors {distance:g} mm apart", ("area",)
        )
    left = (width - distance) / 2
    motors = VPlotterProfile(
        left_motor_mm=(left, height + above), right_motor_mm=(left + distance, height + above)
    )
    margin = _number(answers, "margin")
    gap = _top_gap_mm(motors, (width, height), margin)
    pen = _command_pen(answers)
    return MachineProfile(
        name=str(answers["name"]),
        description=f"V-plotter ({_label(answers)})",
        bed=BedProfile(
            size_mm=(width, height),
            pen_offset_mm=(width / 2, height),
            margin_mm=margin if gap == margin else (gap, margin, margin, margin),
            page=PageProfile(placement="fixed", origin_mm=(margin, margin)),
        ),
        feed=_feed(answers),
        pen=pen,
        gcode=GcodeProfile(
            start=_lines("G21\nG90", pen.up_code or "", "G92 X0 Y0"),
            end="G0 X0 Y0 F{feed_travel}\n",
            pause_code=_pause_code(answers),
        ),
        pen_change=_pen_swap(),
        vplotter=motors,
    )


def _label(answers: Answers) -> str:
    firmware = str(answers["firmware"])
    return "other firmware" if firmware == "other" else _FIRMWARE[firmware].label


def _notes(answers: Answers, assumed: tuple[str, ...], profile: MachineProfile) -> tuple[Note, ...]:
    notes = []
    firmware = answers["firmware"]
    if answers["type"] == "printer":
        notes.append(
            Note("Home with no pen in the holder: the nozzle or probe goes down to the bed.")
        )
        if "pen_offset" in assumed:
            notes.append(
                Note(
                    "The pen's offset from the nozzle is not measured, so the drawing lands "
                    "beside where you expect and may miss the paper. Measure it with 'penpath "
                    "machine test'."
                )
            )
    elif answers["type"] == "vplotter":
        notes.append(
            Note("Hang the pen on its starting point before switching on: it becomes X0 Y0.")
        )
        notes += _vplotter_notes(answers, profile)
    else:
        notes += _plotter_notes(answers)
    if firmware == "klipper":
        notes.append(
            Note(
                "Check that {code} pauses without moving the head, and that you can resume.",
                code=str(answers["pause_code"]).replace("\n", " "),
            )
        )
    if _by_commands(answers):
        notes.append(Note("Try the pen up and pen down commands by hand before the first plot."))
    return tuple(notes)


def _plotter_notes(answers: Answers) -> list[Note]:
    notes = []
    if answers["homes"] is not True:
        notes.append(Note("Put the pen over X0 Y0 by hand before each plot."))
        if answers["firmware"] == "klipper":
            notes.append(
                Note(
                    "Klipper needs enable_force_move: True in the [force_move] section of "
                    "printer.cfg to plot without homing."
                )
            )
    elif answers["firmware"] in ("grbl", "fluidnc"):
        notes.append(
            Note(
                "Homing doesn't set the work zero. Once, after homing, move the pen to the X0 Y0 "
                "corner and send G10 L20 P1 X0 Y0."
            )
        )
        if answers["lift"] != "z":
            notes.append(
                Note("Homing comes before the first pen-up command: start with the pen up.")
            )
    if answers["lift"] == "z":
        notes.append(Note("penpath uses the machine's own Z zero: set it before the first plot."))
    return notes


def _vplotter_notes(answers: Answers, profile: MachineProfile) -> list[Note]:
    notes = []
    half, above = _number(answers, "motor_distance") / 2, _number(answers, "motor_height")
    top, *_, margin = profile.bed.margins_mm
    if top > margin:
        notes.append(
            Note(
                "The top {top} mm of the area stays empty: up there the cords are nearly flat and "
                "pull too hard.",
                top=f"{top:g}",
            )
        )
    if answers["firmware"] == "marlin":
        bottom = _pair(answers, "area")[1]
        notes.append(
            Note(
                "Marlin needs these motor positions: M665 L-{half} R{half} T{above} B-{bottom}.",
                half=f"{half:g}",
                above=f"{above:g}",
                bottom=f"{bottom:g}",
            )
        )
    elif answers["firmware"] == "fluidnc":
        notes.append(
            Note(
                "FluidNC's WallPlotter needs left_anchor_x: -{half}, left_anchor_y: {above}, "
                "right_anchor_x: {half}, right_anchor_y: {above}.",
                half=f"{half:g}",
                above=f"{above:g}",
            )
        )
    return notes


def _check_room(profile: MachineProfile, answers: Answers) -> None:
    (xmin, ymin), (xmax, ymax) = profile.bed.usable_mm
    if min(xmax - xmin, ymax - ymin) < MIN_AREA_MM:
        raise MachineAnswerError(
            "Nothing is left to draw in: check the size, the margin and the pen's position",
            tuple(key for key in _SIZE_KEYS if key in answers),
        )


_SIZE_KEYS: Final = ("bed", "motor_distance", "motor_height", "area", "margin", "pen_offset")
_BUILDERS: Final = {"printer": _printer, "plotter": _plotter, "vplotter": _vplotter}


def build_machine(answers: Mapping[str, object]) -> MachineSetup:
    """Turn the answers into a machine profile.

    Parameters
    ----------
    answers : Mapping[str, object]
        Answers by question key, as text or as values (see :func:`parse_answer`).

    Returns
    -------
    MachineSetup
        The profile, every answer used, which of them were defaults, and notes
        for the first plot. Nothing is saved.

    Raises
    ------
    MachineAnswerError
        Answers are missing (all of them are named), unknown, wrong, about
        another kind of machine, or leave nothing to draw in.
    """
    _check_keys(answers)
    asked, used, missing = _walk(answers)
    if missing:
        listed = "; ".join(f"{question.key} ({question.text})" for question in missing)
        raise MachineAnswerError(f"Missing answers: {listed}", tuple(q.key for q in missing))
    given = {key for key, value in answers.items() if value is not None}
    spare = tuple(key for key in answers if key in given and key not in used)
    if spare:
        raise MachineAnswerError(f"{', '.join(spare)}: not asked for this machine", spare)
    try:
        profile = _BUILDERS[str(used["type"])](used)
    except ValidationError as exc:
        reasons = "; ".join(str(error["msg"]) for error in exc.errors())
        raise MachineAnswerError(
            f"These answers don't make a working machine: {reasons}",
            tuple(key for key in _SIZE_KEYS if key in used),
        ) from exc
    _check_room(profile, used)
    assumed = tuple(question.key for question in asked if question.key not in given)
    return MachineSetup(profile, used, assumed, _notes(used, assumed, profile))


__all__ = [
    "Answer",
    "MachineAnswerError",
    "MachineSetup",
    "Note",
    "Question",
    "QuestionKind",
    "answer_text",
    "build_machine",
    "change_answers",
    "parse_answer",
    "questions",
    "to_check",
]
