"""Saving G-code to a memory card (#330)."""

from __future__ import annotations

import shutil
from collections import namedtuple
from pathlib import Path

import pytest

from penpath.core.session.export import ExportError
from penpath.core.session.sd_card import NAME_LENGTH, card_name, is_card, save_to_card


@pytest.mark.parametrize(
    ("root", "file_system", "removable", "expected"),
    [
        ("/media/ana/AQUILA", "vfat", None, True),
        ("/run/media/ana/CARD", "exfat", None, True),
        ("/Volumes/CARD", "msdos", None, True),
        ("/boot/efi", "vfat", None, False),  # the computer's boot partition
        ("/media/ana/backup", "ext4", None, False),
        ("/", "ext4", None, False),
        ("E:/", "FAT32", True, True),
        ("D:/", "FAT32", False, False),  # a fixed disk
        ("C:/", "NTFS", False, False),
    ],
)
def test_which_drives_are_cards(
    root: str, file_system: str, removable: bool | None, expected: bool
) -> None:
    assert is_card(root, file_system, removable=removable) is expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [("owl", "OWL"), ("flow_hatch · single", "FLOW_HAT"), ("ñ 写真", "PLOT"), ("", "PLOT")],
)
def test_short_names(name: str, expected: str) -> None:
    assert card_name(name) == expected


def test_a_taken_name_gets_a_number(tmp_path: Path) -> None:
    for name in ("owl.gcode", "OWL2.GCO", "FLOW_HAT.gcode"):
        (tmp_path / name).touch()
    assert card_name("owl", tmp_path) == "OWL3"
    assert card_name("flow hatch", tmp_path) == "FLOW_HA2"
    assert len(card_name("flow hatch", tmp_path)) == NAME_LENGTH


def test_save_and_replace(tmp_path: Path) -> None:
    source, card = tmp_path / "a.gcode", tmp_path / "card"
    card.mkdir()
    (card / "OTHER.gcode").write_text("keep")
    source.write_bytes(b"G28\n")
    assert save_to_card(source, card, "OWL", overwrite=False).read_bytes() == b"G28\n"
    source.write_bytes(b"G1 X1\n")
    with pytest.raises(ExportError, match="already on the card"):
        save_to_card(source, card, "OWL", overwrite=False)
    assert (card / "OWL.gcode").read_bytes() == b"G28\n"
    save_to_card(source, card, "OWL", overwrite=True)
    assert (card / "OWL.gcode").read_bytes() == b"G1 X1\n"
    assert sorted(p.name for p in card.iterdir()) == ["OTHER.gcode", "OWL.gcode"]


def test_card_gone_full_or_damaged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source, card = tmp_path / "a.gcode", tmp_path / "card"
    source.write_bytes(b"G28\n")
    with pytest.raises(ExportError, match="still in"):
        save_to_card(source, card, "OWL", overwrite=False)
    card.mkdir()
    (card / "OWL.gcode").write_text("old")
    with monkeypatch.context() as patch:
        usage = namedtuple("usage", "total used free")
        patch.setattr(shutil, "disk_usage", lambda _path: usage(1, 1, 0))
        with pytest.raises(ExportError, match="full"):
            save_to_card(source, card, "OWL", overwrite=True)
    read = Path.read_bytes
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", lambda p: b"??" if p.suffix == ".part" else read(p))
        with pytest.raises(ExportError, match="different"):
            save_to_card(source, card, "OWL", overwrite=True)
    assert [p.name for p in card.iterdir()] == ["OWL.gcode"]  # the old file, no leftovers
    assert (card / "OWL.gcode").read_text() == "old"


def test_a_file_in_the_way_is_not_touched(tmp_path: Path) -> None:
    source = tmp_path / "a.gcode"
    source.write_bytes(b"G28\n")
    (tmp_path / "OWL.part").write_text("mine")
    with pytest.raises(ExportError, match="in the way"):
        save_to_card(source, tmp_path, "OWL", overwrite=False)
    assert (tmp_path / "OWL.part").read_text() == "mine"
