"""``penpath machine`` - describe your own machine by answering questions."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path

import click

from penpath.core.calibration import (
    MachineTest,
    drawing_test,
    lifted_test,
    measured_offset,
    read_cross,
)
from penpath.core.machine import (
    MachineAnswerError,
    MachineSetup,
    Question,
    answer_text,
    build_machine,
    change_answers,
    parse_answer,
    questions,
)
from penpath.core.machine_files import (
    SavedMachine,
    check_new_name,
    create_machine,
    open_machine,
    replace_machine,
)
from penpath.core.machine_report import read_report
from penpath.core.output.gcode import GcodeError
from penpath.core.profiles import (
    MachineProfile,
    ProfileError,
    UnknownProfileError,
    load_profile,
)

_FORMATS = {
    "text": "text",
    "choice": "one of the choices",
    "number": "a number",
    "size": "WIDTHxHEIGHT, for example 220x220",
    "point": "X,Y, for example -20,-30",
    "yes_no": "yes or no",
    "code": r"G-code; \n between lines",
}


def _can_ask() -> bool:
    """Whether somebody is there to answer."""
    return sys.stdin.isatty()


def _parse_set(
    _ctx: click.Context, param: click.Parameter, values: tuple[str, ...]
) -> dict[str, object]:
    """Read repeated ``KEY=VALUE`` options."""
    answers: dict[str, object] = {}
    for value in values:
        key, equals, answer = value.partition("=")
        if not equals:
            raise click.BadParameter(f"expected KEY=VALUE, got {value!r}", param=param)
        key = key.strip()
        answers[key] = answer.replace("\\n", "\n") if key.endswith("_code") else answer
    return answers


_set_option = click.option(
    "--set",
    "given",
    multiple=True,
    metavar="KEY=VALUE",
    callback=_parse_set,
    help="Answer a question; repeat for more. 'penpath machine questions' lists the keys.",
)


_report_option = click.option(
    "--report",
    metavar="FILE",
    type=click.Path(exists=True, dir_okay=False, allow_dash=True),
    help="Take answers from what the machine says about itself: a text file with its answer "
    "to M115 (Marlin, Klipper) or $$ (GRBL, FluidNC). '-' lets you paste it.",
)


def _report_text(source: str) -> str:
    """Return a machine's report from a file, a pipe or what the user pastes."""
    if source != "-":
        return Path(source).read_text(encoding="utf-8", errors="replace")
    if not _can_ask():
        return sys.stdin.read()
    click.echo("Paste what the machine answered, then press Enter until the questions go on:")
    lines: list[str] = []
    while True:
        line = sys.stdin.readline()
        # One empty line can be part of what the machine sent.
        if not line or (any(lines) and not line.strip() and not lines[-1]):
            return "\n".join(lines)
        lines.append(line.strip())


def _from_report(source: str | None, kind: object, given: dict[str, object]) -> dict[str, object]:
    """Add the answers a report settles; what the user gave with ``--set`` wins."""
    if source is None:
        return given
    report = read_report(_report_text(source))
    asked = questions({"type": kind})  # refuses a wrong kind
    assert asked
    found = {key: v for key, v in report.answers(str(kind)).items() if key not in given}
    answers = found | given
    by_key = {question.key: question for question in questions(answers | {"type": kind})}
    click.echo("From the report:" if found else "The report answers none of the questions.")
    for key, value in found.items():
        click.echo(f"  {key} = {_with_unit(by_key[key], answer_text(by_key[key], value))}")
    for note in report.notes:
        click.echo(f"  - {note}")
    return answers


def _with_unit(question: Question, text: str) -> str:
    return f"{text} {question.unit}" if question.unit else text


def _read(question: Question, typed: str) -> object:
    """Turn what was typed into an answer; a choice can be given by its number."""
    if question.kind == "code":
        return parse_answer(question, typed.replace("\\n", "\n"))
    if question.kind == "choice" and typed.isdigit() and 0 < int(typed) <= len(question.choices):
        return question.choices[int(typed) - 1][0]
    return parse_answer(question, typed)


def _ask(question: Question, current: object) -> object | None:
    """Ask one question until the answer fits; ``None`` keeps what is in brackets."""
    click.echo()
    click.secho(question.text, bold=True)
    if question.help:
        click.echo(question.help)
    for number, (value, label) in enumerate(question.choices, start=1):
        click.echo(f"  {number}. {value}: {label}")
    kept = question.default if current is None else parse_answer(question, current)
    shown = "" if kept is None else answer_text(question, kept).replace("\n", "\\n")
    hint = f" [{_with_unit(question, shown)}]" if shown else ""
    unit = f" in {question.unit}" if question.unit and not shown else ""
    while True:
        typed = click.prompt(f"{question.key}{unit}{hint}", default="", show_default=False).strip()
        if not typed:
            if kept is not None:
                return None
            click.echo("This one needs an answer.")
            continue
        try:
            answer = _read(question, typed)
            if question.key == "name":
                check_new_name(str(answer))
        except (MachineAnswerError, ProfileError) as exc:
            click.echo(str(exc))
        else:
            return answer


def _ask_all(
    answers: dict[str, object], *, only: tuple[str, ...] = (), skip: tuple[str, ...] = ()
) -> dict[str, object]:
    """Ask the questions that apply, in order, following where the answers lead.

    With ``only``, ask those and whatever still needs an answer.
    """
    asked = set(skip)
    while True:
        waiting = [
            question
            for question in questions(answers)
            if question.key not in asked
            and (not only or question.key in only or _needs(question, answers))
        ]
        if not waiting:
            return answers
        question = waiting[0]
        asked.add(question.key)
        answer = _ask(question, answers.get(question.key))
        if answer is not None:
            answers, _ = change_answers(answers, {question.key: answer})


def _needs(question: Question, answers: Mapping[str, object]) -> bool:
    return question.required and question.key not in answers


def _ask_until_it_works(
    answers: dict[str, object], *, skip: tuple[str, ...], only: tuple[str, ...] = ()
) -> MachineSetup:
    """Ask, then ask again only what doesn't fit together."""
    answers = _ask_all(answers, only=only, skip=skip)
    while True:
        try:
            return build_machine(answers)
        except MachineAnswerError as exc:
            if not exc.keys:
                raise
            click.echo()
            click.secho(str(exc), fg="yellow")
            answers = _ask_all(answers, only=exc.keys)


def _report(setup: MachineSetup, path: object) -> None:
    """Say what was saved, what nobody answered and what to do next."""
    name = setup.profile.name
    click.echo()
    click.echo(f"Saved {name!r} to {path}")
    if setup.assumed:
        click.echo("\nNot answered, so these are penpath's defaults:")
        by_key = {question.key: question for question in questions(_answered(setup))}
        for key in setup.assumed:
            text = answer_text(by_key[key], setup.answers[key]).replace("\n", "\\n")
            click.echo(f"  {key} = {_with_unit(by_key[key], text)}")
    if setup.notes:
        click.echo("\nBefore the first plot:")
        for note in setup.notes:
            click.echo(f"  - {note}")
    quoted = _quoted(name)
    click.echo(f"\nTry it:    penpath machine test {quoted} --lifted")
    click.echo(f"Use it:    penpath gcode drawing.svg --profile {quoted}")
    click.echo(f"Change it: penpath machine edit {quoted}")


def _quoted(text: str) -> str:
    return f'"{text}"' if " " in text else text


def _keep_hand_edits(saved: SavedMachine, force: bool) -> None:
    """Stop, or ask, before new answers undo what somebody changed by hand."""
    if not saved.by_hand or force:
        return
    warning = f"{saved.path} was changed by hand, and this would undo those changes."
    if not _can_ask():
        raise click.ClickException(f"{warning} Add --force to go on.")
    click.confirm(f"{warning} Go on?", abort=True)


def _answered(setup: MachineSetup) -> dict[str, object]:
    return {key: value for key, value in setup.answers.items() if key not in setup.assumed}


@click.group(name="machine")
def machine_group() -> None:
    """Set up your own machine by answering questions."""


@machine_group.command(name="new")
@_set_option
@click.option("--as", "name", metavar="NAME", help="Name of the machine; same as --set name=NAME.")
@_report_option
def machine_new(given: dict[str, object], name: str | None, report: str | None) -> None:
    """Make a machine profile for a 3D printer, a pen plotter or a V-plotter.

    Asks step by step and saves the machine in a file of its own:

        penpath machine new

    With every needed answer given, it asks nothing. Without a terminal a
    missing answer is an error that names it:

        penpath machine new --set type=printer --set firmware=marlin
        --set bed=220x220 --as my_printer

    The machine can answer some questions itself. Send it M115 (Marlin,
    Klipper) or $$ (GRBL, FluidNC), and paste or save what it answers:

        penpath machine new --report -

    It never replaces a profile you already have.
    """
    if name is not None:
        if "name" in given:
            raise click.UsageError("Give the name with --as or --set name=..., not both.")
        given = given | {"name": name}
    try:
        if "name" in given:
            check_new_name(str(given["name"]).strip())
        if report is not None:
            if "type" not in given:  # it decides what a report can answer
                if not _can_ask():
                    raise click.UsageError("Say what the machine is: add --set type=TYPE.")
                given = given | {"type": _ask(questions()[0], None)}
            given = _from_report(report, given["type"], given)
        missing = any(_needs(question, given) for question in questions(given))
        if missing and _can_ask():
            click.echo("Press Enter to keep the value in brackets, Ctrl+C to stop without saving.")
            setup = _ask_until_it_works(dict(given), skip=tuple(given))
        else:
            setup = build_machine(given)
        path = create_machine(setup)
    except MachineAnswerError as exc:
        raise click.UsageError(str(exc)) from exc
    except ProfileError as exc:
        raise click.ClickException(str(exc)) from exc
    _report(setup, path)


@machine_group.command(name="edit")
@click.argument("name")
@_set_option
@click.option("--force", is_flag=True, help="Replace changes made to the file by hand.")
@_report_option
def machine_edit(name: str, given: dict[str, object], force: bool, report: str | None) -> None:
    """Change answers of machine NAME.

    Asks the same questions, with your answers in brackets. Or change only
    some of them:

        penpath machine edit my_printer --set pen_offset=-22.7,-28.6

    The profile is made again from the answers. If you changed the file by
    hand, those changes would be lost, so it asks first (or needs --force).
    """
    try:
        saved = open_machine(name)
        if "name" in given:
            raise click.UsageError("A machine can't be renamed here; make a new one.")
        _keep_hand_edits(saved, force)
        given = _from_report(report, saved.answers["type"], given)
        answers, dropped = change_answers(saved.answers, given)
        if dropped:
            click.echo(f"No longer valid, so dropped: {', '.join(dropped)}")
        if not given:
            if not _can_ask():
                raise click.UsageError("Nothing to change: add --set KEY=VALUE.")
            click.echo("Press Enter to keep the value in brackets, Ctrl+C to stop without saving.")
            setup = _ask_until_it_works(answers, skip=("type", "name"))
        elif _can_ask() and any(_needs(q, answers) for q in questions(answers)):
            setup = _ask_until_it_works(answers, skip=tuple(given), only=tuple(given))
        else:
            setup = build_machine(answers)
        path = replace_machine(saved, setup)
    except MachineAnswerError as exc:
        raise click.UsageError(str(exc)) from exc
    except ProfileError as exc:
        raise click.ClickException(str(exc)) from exc
    _report(setup, path)


def _pair_option(
    _ctx: click.Context, param: click.Parameter, value: str | None
) -> tuple[float, float] | None:
    """Read ``--size WxH`` or ``--nozzle X,Y`` as the questions read them."""
    if value is None:
        return None
    question = Question(param.name or "", "", "size" if param.name == "size" else "point")
    try:
        pair = parse_answer(question, value)
    except MachineAnswerError as exc:
        raise click.BadParameter(str(exc), param=param) from exc
    assert isinstance(pair, tuple)
    return pair


def _saved(name: str) -> SavedMachine | None:
    """Return a machine's answers, or ``None`` for a profile that has none."""
    try:
        return open_machine(name)
    except UnknownProfileError:
        return None


def _has_nozzle(profile: MachineProfile, saved: SavedMachine | None) -> bool:
    """Whether the pen hangs beside a printer's nozzle, so that its offset can be measured."""
    if saved is not None:
        return saved.answers.get("type") == "printer"
    return not profile.pen.uses_commands


@machine_group.command(name="test")
@click.argument("name")
@click.option(
    "-o",
    "--output",
    type=click.Path(dir_okay=False, path_type=Path),
    help="G-code file to write (default: NAME_test.gcode, or NAME_lifted.gcode).",
)
@click.option(
    "--size",
    metavar="WIDTHxHEIGHT",
    callback=_pair_option,
    help="Size of the test drawing in mm (default: 100x100, or what fits).",
)
@click.option(
    "--lifted",
    is_flag=True,
    help="Only move round the drawing area, with the pen up. Do this first.",
)
def machine_test(
    name: str, output: Path | None, size: tuple[float, float] | None, lifted: bool
) -> None:
    """Write a test drawing for machine NAME (any profile except a laser).

    First without drawing, to see that nothing is in the way:

        penpath machine test my_printer --lifted

    Then the drawing: a frame, a square with its diagonals, a cross and an
    arrow with "UP".

        penpath machine test my_printer
    """
    if lifted and size is not None:
        raise click.UsageError("--lifted goes round the whole drawing area; leave out --size.")
    try:
        profile = load_profile(name)
        test = lifted_test(profile) if lifted else drawing_test(profile, size)
        saved = _saved(name)
    except UnknownProfileError as exc:
        raise click.UsageError(str(exc)) from exc
    except (ProfileError, GcodeError) as exc:
        raise click.ClickException(str(exc)) from exc
    path = output or Path(f"{name}_{'lifted' if lifted else 'test'}.gcode")
    try:
        path.write_text(test.text, encoding="utf-8", newline="\n")
    except OSError as exc:
        raise click.ClickException(f"Cannot write {path}: {exc.strerror or exc}") from exc
    _explain_test(test, path, name, measures=_has_nozzle(profile, saved))


def _explain_test(test: MachineTest, path: Path, name: str, *, measures: bool) -> None:
    """Say what the machine will do and what to look at."""
    (x_lo, y_lo), (x_hi, y_hi) = test.area_mm
    where = f"X {x_lo:.0f} to {x_hi:.0f}, Y {y_lo:.0f} to {y_hi:.0f} mm"
    click.echo(f"Saved the test to {path}")
    if test.square_mm is None:
        click.echo(
            f"\nThe pen stays up and goes once round the drawing area: {where}.\n"
            "Run it without a pen and be ready to stop the machine.\n"
            "  - The head must not touch the machine's ends, clips or cables.\n"
            f"\nThen draw: penpath machine test {_quoted(name)}"
        )
        return
    side = test.square_mm
    click.echo(
        f"\nIt draws in {where}.\n"
        "Lay paper there, larger than the drawing. On the paper:\n"
        '  - "UP" reads normally. If not, an axis runs the other way than the profile says.\n'
        f"  - The square measures {side:.1f} mm on every side and {side * 2**0.5:.1f} mm along "
        "both diagonals.\n"
        "  - Lines start and end cleanly, with nothing drawn between them."
    )
    if measures:
        click.echo(
            "\nTo measure where the pen is: take the pen out, home the printer, move the nozzle "
            "over the\nmiddle of the cross and read X and Y on its screen. Then:\n"
            f"  penpath machine offset {_quoted(name)} {_quoted(str(path))} --nozzle X,Y"
        )


@machine_group.command(name="offset")
@click.argument("name")
@click.argument("test_gcode", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--nozzle",
    metavar="X,Y",
    callback=_pair_option,
    help="Where the nozzle is when it stands over the middle of the drawn cross.",
)
@click.option("--force", is_flag=True, help="Replace changes made to the file by hand.")
def machine_offset(
    name: str, test_gcode: Path, nozzle: tuple[float, float] | None, force: bool
) -> None:
    """Save where the pen is, seen from the nozzle of printer NAME.

    TEST_GCODE is the file from 'penpath machine test' that you plotted. Take
    the pen out, home the printer, move the nozzle over the middle of the cross
    and read X and Y on the printer's screen:

        penpath machine offset my_printer my_printer_test.gcode --nozzle 57.4,86.5
    """
    try:
        saved, profile = _saved(name), load_profile(name)
        if not _has_nozzle(profile, saved):
            raise click.UsageError(f"{name} is not a 3D printer: its pen has no offset to measure.")
        cross = read_cross(test_gcode.read_text(encoding="utf-8", errors="replace"))
        if cross is None:
            raise click.ClickException(
                f"{test_gcode} has no test cross. Use the file from: "
                f"penpath machine test {_quoted(name)}"
            )
        if cross[0] != name:
            raise click.ClickException(f"{test_gcode} is the test of {cross[0]!r}, not {name!r}.")
        if nozzle is None:
            if not _can_ask():
                raise click.UsageError("Say where the nozzle is: add --nozzle X,Y.")
            click.echo(
                "With the pen out, home the printer and move the nozzle over the middle of the "
                "drawn cross."
            )
            asked = Question("nozzle", "What do X and Y show on the printer's screen?", "point")
            answer = _ask(asked, None)
            assert isinstance(answer, tuple)
            nozzle = answer
        x, y = measured_offset(cross[1], nozzle)
        click.echo(
            f"The pen is {abs(x):g} mm to the {'left' if x < 0 else 'right'} of the nozzle and "
            f"{abs(y):g} mm {'in front of' if y < 0 else 'behind'} it."
        )
        if saved is None:
            click.echo(
                f"{name} was not made with 'penpath machine new', so write this in its profile, "
                f"under bed:\n  pen_offset_mm: [{x:g}, {y:g}]"
            )
            return
        _keep_hand_edits(saved, force)
        answers, _ = change_answers(saved.answers, {"pen_offset": (x, y)})
        path = replace_machine(saved, build_machine(answers))
    except MachineAnswerError as exc:
        raise click.ClickException(
            f"That offset can't be right, so nothing was saved. {exc}"
        ) from exc
    except ProfileError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Saved to {path}")


def _as_data(question: Question) -> dict[str, object]:
    """Describe a question for ``--json``; the default is written as ``--set`` takes it."""
    default = question.default
    return {
        "key": question.key,
        "text": question.text,
        "help": question.help,
        "answer": _FORMATS[question.kind],
        "choices": dict(question.choices),
        "unit": question.unit,
        "required": question.required,
        "default": None if default is None else answer_text(question, default),
        "least": question.least,
        "most": question.most,
    }


@machine_group.command(name="questions")
@click.option("--type", "kind", metavar="TYPE", help="Same as --set type=TYPE.")
@_set_option
@click.option("--json", "as_json", is_flag=True, help="Print JSON, for scripts and AI agents.")
def machine_questions(kind: str | None, given: dict[str, object], as_json: bool) -> None:
    """List the questions that apply to the answers given so far.

    The answers decide which questions follow, so ask again with what you know:

        penpath machine questions --type plotter --set firmware=grbl --set lift=servo
    """
    if kind is not None:
        given = {"type": kind} | given
    try:
        asked = questions(given)
    except MachineAnswerError as exc:
        raise click.UsageError(str(exc)) from exc
    if as_json:
        click.echo(json.dumps([_as_data(q) for q in asked], indent=2, ensure_ascii=False))
        return
    for question in asked:
        if question.default is None:
            state = _with_unit(question, f"needed: {_FORMATS[question.kind]}")
        else:
            default = answer_text(question, question.default).replace("\n", "\\n")
            state = f"default {_with_unit(question, default)}"
        if question.key in given:
            state = "answered"
        click.echo(f"{question.key} ({state}): {question.text}")
        if question.help:
            click.echo(f"    {question.help}")
        for value, label in question.choices:
            click.echo(f"    - {value}: {label}")


__all__ = ["machine_group"]
