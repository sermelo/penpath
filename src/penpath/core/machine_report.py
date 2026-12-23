"""Read what a machine's firmware says about itself, to answer questions with it (#451).

Two reports hold answers: ``M115`` (Marlin, Klipper) and ``$$`` (GRBL, FluidNC).
Only what they really settle is used:

- Marlin names itself, and gives the area it can work in if it was built to
  (``M115_GEOMETRY_REPORT``). Klipper only names itself.
- ``$22`` says whether GRBL homes. Its travel, ``$130`` and ``$131``, is checked by
  nothing unless soft limits (``$20``) are on, so without them it is left out.
- GRBL and FluidNC print the same settings. The line each sends when it starts
  tells them apart; without it the firmware stays a question.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from penpath.core.machine import (
    MIN_AREA_MM,
    Answer,
    MachineAnswerError,
    Note,
    questions,
)

_NAME: Final = re.compile(r"FIRMWARE_NAME:\s*([^\s:]+)")
_GRBL_START: Final = re.compile(r"\bGrbl \d")
_SETTING: Final = re.compile(r"^\s*\$(\d+)\s*=\s*(\d+(?:\.\d+)?)", re.MULTILINE)
_WORK_AREA: Final = re.compile(r"work:\{min:\{([^}]*)\},max:\{([^}]*)\}")
_AXIS: Final = re.compile(r"([a-z]):(-?\d+(?:\.\d+)?)")
_KNOWN: Final = {"marlin": "marlin", "klipper": "klipper"}


@dataclass(frozen=True, slots=True)
class MachineReport:
    """What a report settles; ``None`` is what it doesn't say.

    Parameters
    ----------
    firmware : str | None
        The firmware, as the questions name it.
    size : tuple[float, float] | None
        Width and depth the machine can move over, in mm.
    homes : bool | None
        Whether it finds X0 Y0 with end stops.
    notes : tuple[Note, ...]
        What the report leaves open, and why.
    """

    firmware: str | None = None
    size: tuple[float, float] | None = None
    homes: bool | None = None
    notes: tuple[Note, ...] = ()

    def answers(self, kind: str) -> dict[str, Answer]:
        """Return the answers for a kind of machine: ``printer``, ``plotter`` or ``vplotter``.

        A V-plotter only gets its firmware: its size follows from its motors.
        """
        asked = {question.key: question for question in questions({"type": kind})}
        found: dict[str, Answer] = {}
        if self.firmware in {value for value, _ in asked["firmware"].choices}:
            found["firmware"] = str(self.firmware)
        if self.size is not None and kind in ("printer", "plotter"):
            found["bed" if kind == "printer" else "area"] = self.size
        if self.homes is not None and kind == "plotter":
            found["homes"] = self.homes
        return found


def _work_area(text: str) -> tuple[float, float] | None:
    """Return the area Marlin says it can work in."""
    match = _WORK_AREA.search("".join(text.split()))  # a terminal may have wrapped the line
    if match is None:
        return None
    least, most = (
        {axis: float(value) for axis, value in _AXIS.findall(part)} for part in match.groups()
    )
    if not {"x", "y"} <= least.keys() & most.keys():
        return None
    return (round(most["x"] - least["x"], 2), round(most["y"] - least["y"], 2))


def _firmware(text: str) -> tuple[str | None, list[Note]]:
    """Return the firmware a report names, and what to say about one penpath doesn't know."""
    if "FluidNC" in text:
        return "fluidnc", []
    if _GRBL_START.search(text):
        return "grbl", []
    match = _NAME.search(text)
    if match is None:
        return None, []
    firmware = _KNOWN.get(match[1].lower())
    if firmware is not None:
        return firmware, []
    return None, [
        Note("The firmware calls itself {name}, which penpath doesn't know.", name=match[1])
    ]


def read_report(text: str) -> MachineReport:
    """Read the answer to ``M115`` or ``$$``; other lines around it don't matter.

    Raises
    ------
    MachineAnswerError
        Nothing in it is a report penpath knows.
    """
    firmware, notes = _firmware(text)
    settings = {int(number): float(value) for number, value in _SETTING.findall(text)}
    if firmware is None and not notes and not settings.keys() & {20, 22, 130, 131}:
        raise MachineAnswerError(
            "No machine report in this text. Send M115 (Marlin, Klipper) or $$ (GRBL, FluidNC) "
            "to the machine and give everything it answers."
        )
    size = _work_area(text)
    homes = None
    if settings:
        homes = settings[22] != 0 if 22 in settings else None
        if {130, 131} <= settings.keys():
            if settings.get(20):
                size = (settings[130], settings[131])
            else:
                notes.append(
                    Note(
                        "Its travel ({x} x {y} mm) is not used: soft limits ($20) are off, so "
                        "nothing checks that number. Measure it.",
                        x=f"{settings[130]:g}",
                        y=f"{settings[131]:g}",
                    )
                )
        if firmware is None:
            notes.append(
                Note(
                    "GRBL and FluidNC print the same settings, so the report doesn't say which "
                    "one it is. The line the machine sends when it starts does."
                )
            )
    elif firmware == "marlin" and size is None:
        notes.append(Note("This Marlin doesn't report the size of its bed."))
    if size is not None and min(size) < MIN_AREA_MM:
        size = None
    return MachineReport(firmware, size, homes, tuple(notes))


__all__ = ["MachineReport", "read_report"]
