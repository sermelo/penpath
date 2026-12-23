"""``penpath machine`` - describe your own machine by answering questions."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping

import click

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
    check_new_name,
    create_machine,
    open_machine,
    replace_machine,
)
from penpath.core.profiles import ProfileError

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
    quoted = f'"{name}"' if " " in name else name
    click.echo(f"\nUse it:    penpath gcode drawing.svg --profile {quoted}")
    click.echo(f"Change it: penpath machine edit {quoted}")


def _answered(setup: MachineSetup) -> dict[str, object]:
    return {key: value for key, value in setup.answers.items() if key not in setup.assumed}


@click.group(name="machine")
def machine_group() -> None:
    """Set up your own machine by answering questions."""


@machine_group.command(name="new")
@_set_option
@click.option("--as", "name", metavar="NAME", help="Name of the machine; same as --set name=NAME.")
def machine_new(given: dict[str, object], name: str | None) -> None:
    """Make a machine profile for a 3D printer, a pen plotter or a V-plotter.

    Asks step by step and saves the machine in a file of its own:

        penpath machine new

    With every needed answer given, it asks nothing. Without a terminal a
    missing answer is an error that names it:

        penpath machine new --set type=printer --set firmware=marlin
        --set bed=220x220 --as my_printer

    It never replaces a profile you already have.
    """
    if name is not None:
        if "name" in given:
            raise click.UsageError("Give the name with --as or --set name=..., not both.")
        given = given | {"name": name}
    try:
        if "name" in given:
            check_new_name(str(given["name"]).strip())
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
def machine_edit(name: str, given: dict[str, object], force: bool) -> None:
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
        if saved.by_hand and not force:
            warning = f"{saved.path} was changed by hand, and this would undo those changes."
            if not _can_ask():
                raise click.ClickException(f"{warning} Add --force to go on.")
            click.confirm(f"{warning} Go on?", abort=True)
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
