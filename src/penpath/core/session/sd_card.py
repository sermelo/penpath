"""Save G-code to a plotter's SD card (part of #330).

Finding the mounted cards needs the operating system's list of drives, which
the GUI gets from Qt (:func:`is_card` decides which of them are cards). Writing
checks the free space, never leaves half a file under the final name, and reads
the file back, because a damaged card shows up as a stopped plot otherwise.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path, PurePath
from typing import Final

from penpath.core.session.export import ExportError

NAME_LENGTH: Final = 8
"""Longest suggested name: small printer screens cut longer ones."""
CARD_FILE_SYSTEMS: Final = frozenset({"vfat", "msdos", "exfat", "fat", "fat16", "fat32"})
"""What printers read, as Linux, macOS and Windows call it (lower case)."""
_MOUNTS: Final = ("/media/", "/run/media/", "/mnt/", "/Volumes/")


def is_card(root: str, file_system: str, *, removable: bool | None = None) -> bool:
    """Return whether a mounted drive looks like a memory card or USB stick.

    Parameters
    ----------
    root : str
        Where it is mounted.
    file_system : str
        Its file system, as the operating system names it.
    removable : bool | None, optional
        What the system says (Windows); ``None`` judges by the mount folder,
        so a boot partition (``/boot/efi``) is not taken for a card.
    """
    if file_system.lower() not in CARD_FILE_SYSTEMS:
        return False
    return removable if removable is not None else root.startswith(_MOUNTS)


def card_name(name: str, folder: str | Path | None = None) -> str:
    """Return a short name (no suffix) that a printer's menu shows whole.

    Capitals, digits and ``_``, at most :data:`NAME_LENGTH`; with ``folder``, a
    number is added when the name is taken there: ``OWL``, ``OWL2``, ``OWL3``.
    """
    stem = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")[:NAME_LENGTH].strip("_") or "PLOT"
    if folder is None:
        return stem
    taken = {PurePath(p.name).stem.upper() for p in Path(folder).iterdir()}
    result, number = stem, 2
    while result in taken:
        suffix = str(number)
        result = stem[: NAME_LENGTH - len(suffix)] + suffix
        number += 1
    return result


def save_to_card(source: str | Path, folder: str | Path, name: str, *, overwrite: bool) -> Path:
    """Copy a G-code file to a card and check what was written.

    Parameters
    ----------
    source : str | Path
        The G-code file.
    folder : str | Path
        The card's folder; it must exist.
    name : str
        File name without suffix.
    overwrite : bool
        Whether a file of that name may be replaced.

    Returns
    -------
    Path
        The file on the card.

    Raises
    ------
    ExportError
        If the card is gone, full or read-only, the file exists, or it reads
        back differently.
    """
    source, folder = Path(source), Path(folder)
    target = folder / f"{name}.gcode"
    if not folder.is_dir():
        raise ExportError(f"{folder} is not there: is the card still in?")
    if target.exists() and not overwrite:
        raise ExportError(f"{target.name} is already on the card")
    part = folder / f"{name}.part"
    try:
        data = source.read_bytes()
        free = shutil.disk_usage(folder).free
        if free < len(data):
            raise ExportError(f"the card is full: {len(data)} bytes needed, {free} free")
        try:
            with part.open("xb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            if part.read_bytes() != data:
                raise ExportError("the card gave back a different file: try another card")
            part.replace(target)
        except FileExistsError:
            raise ExportError(f"{part.name} is in the way on the card: move it first") from None
        except BaseException:
            part.unlink(missing_ok=True)
            raise
    except OSError as error:
        raise ExportError(f"cannot write to the card: {error}") from error
    return target


__all__ = ["CARD_FILE_SYSTEMS", "NAME_LENGTH", "card_name", "is_card", "save_to_card"]
