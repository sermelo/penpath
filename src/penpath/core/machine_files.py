"""Save the machines made from answers, one file each (#451).

A file holds the ``answers`` somebody gave, the ``defaults`` used for the rest and
the ``profile`` made from both. The profile is what plots; the answers are there to
change one later. The profile can also be edited by hand: ``written`` is a checksum
of the text below it, so a hand edit is noticed before new answers replace it.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import yaml

from penpath.core.machine import Answer, MachineSetup
from penpath.core.profiles import (
    InvalidProfileError,
    ProfileFileError,
    UnknownProfileError,
    get_machines_dir,
    list_profile_sources,
    machine_files,
    read_machine_file,
)
from penpath.core.session.store import write_bytes_atomic

_NAME: Final = re.compile(r"\w(?:[\w .-]*[\w-])?")
_WINDOWS_DEVICE: Final = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", re.IGNORECASE)
_WRITTEN: Final = re.compile(r"^written: (\S+)\n", re.MULTILINE)
_HEADER: Final = """\
# A machine made with penpath. To change an answer: penpath machine edit "{name}"
# You can also change the profile below by hand.
"""


@dataclass(frozen=True, slots=True)
class SavedMachine:
    """What a machine's file says about how it was made.

    Parameters
    ----------
    path : Path
        The file.
    answers : dict[str, object]
        Answers somebody gave, by question key.
    assumed : tuple[str, ...]
        Questions nobody answered, whose default was used.
    by_hand : bool
        Whether the file was edited since penpath wrote it.
    """

    path: Path
    answers: dict[str, object]
    assumed: tuple[str, ...]
    by_hand: bool


class _Dumper(yaml.SafeDumper):
    """Writes G-code as a block and number pairs on one line, to read and edit."""


def _write_str(dumper: yaml.SafeDumper, text: str) -> yaml.ScalarNode:
    style = "|" if "\n" in text else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", text, style=style)


def _write_list(dumper: yaml.SafeDumper, items: list[object]) -> yaml.SequenceNode:
    numbers = all(isinstance(item, (int, float)) for item in items)
    return dumper.represent_sequence("tag:yaml.org,2002:seq", items, flow_style=numbers)


_Dumper.add_representer(str, _write_str)
_Dumper.add_representer(list, _write_list)


def _checksum(text: str) -> str:
    return "sha256-" + hashlib.sha256(text.encode()).hexdigest()[:16]


def _plain(answers: Mapping[str, Answer]) -> dict[str, object]:
    return {k: list(v) if isinstance(v, tuple) else v for k, v in answers.items()}


def machine_text(setup: MachineSetup) -> str:
    """Return the file that saves ``setup``."""
    given = {k: v for k, v in setup.answers.items() if k not in setup.assumed}
    defaults = {k: v for k, v in setup.answers.items() if k in setup.assumed}
    body = yaml.dump(
        {
            "answers": _plain(given),
            "defaults": _plain(defaults),
            "profile": setup.profile.model_dump(mode="json", exclude_none=True),
        },
        Dumper=_Dumper,
        sort_keys=False,
        allow_unicode=True,
        width=1000,
    )
    return _HEADER.format(name=setup.profile.name) + f"written: {_checksum(body)}\n" + body


def check_new_name(name: str) -> None:
    """Check that a new machine can have this name.

    Raises
    ------
    InvalidProfileError
        The name is taken, or can't be a file name on every system.
    """
    if not _NAME.fullmatch(name) or _WINDOWS_DEVICE.fullmatch(name) or len(name) > 60:
        raise InvalidProfileError(
            f"{name!r} can't be a machine's name: use up to 60 letters, digits, spaces, "
            "'_', '-' or '.', starting with a letter or digit"
        )
    # Windows and macOS take My_printer.yaml and my_printer.yaml for the same file.
    wanted = unicodedata.normalize("NFC", name).casefold()
    for taken, source in list_profile_sources().items():
        if taken.casefold() == wanted:
            whose = "it comes with penpath" if source == "built-in" else "it is yours"
            raise InvalidProfileError(
                f"There is already a profile called {taken!r} ({whose}); choose another name"
            )


def create_machine(setup: MachineSetup) -> Path:
    """Save a new machine and return its file; never replaces another profile.

    Raises
    ------
    InvalidProfileError
        The name is taken or can't be a file name.
    ProfileFileError
        The file can't be written.
    """
    name = setup.profile.name
    check_new_name(name)
    return _write(get_machines_dir() / f"{unicodedata.normalize('NFC', name)}.yaml", setup)


def replace_machine(saved: SavedMachine, setup: MachineSetup) -> Path:
    """Write new answers over a machine's file, hand edits included."""
    return _write(saved.path, setup)


def _write(path: Path, setup: MachineSetup) -> Path:
    try:
        write_bytes_atomic(path, machine_text(setup).encode())
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise ProfileFileError(f"Cannot write machine file {path}: {reason}") from exc
    return path


def open_machine(name: str) -> SavedMachine:
    """Return the answers behind a machine.

    Raises
    ------
    UnknownProfileError
        No machine of this name was made from answers.
    ProfileFileError
        Its file can't be read or holds no answers.
    ProfileParseError
        Its file is not valid YAML.
    """
    machines = machine_files()
    if name not in machines:
        names = ", ".join(sorted(machines)) or "none yet"
        if name in list_profile_sources():
            raise UnknownProfileError(
                f"{name!r} was not made with 'penpath machine new', so it has no answers to "
                f"change. Machines that have: {names}"
            )
        raise UnknownProfileError(f"Unknown machine {name!r}. Your machines: {names}")
    path = machines[name]
    data = read_machine_file(path)
    answers, defaults = data.get("answers"), data.get("defaults") or {}
    if not isinstance(answers, dict) or not isinstance(defaults, dict):
        raise ProfileFileError(f"Machine file {path} has no answers to change; edit it by hand")
    text = path.read_text(encoding="utf-8")
    mark = _WRITTEN.search(text)
    by_hand = mark is None or mark[1] != _checksum(text[mark.end() :])
    return SavedMachine(path, answers, tuple(str(key) for key in defaults), by_hand)


__all__ = [
    "SavedMachine",
    "check_new_name",
    "create_machine",
    "machine_text",
    "open_machine",
    "replace_machine",
]
