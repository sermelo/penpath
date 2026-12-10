"""Tests for the colour skin mask (no model)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from penpath.core.image.skin import auto_skin_path, drop_small, load_skin, skin_mask

SKIN = (224, 172, 140)  # light skin
DARK_SKIN = (120, 80, 60)
BLUE = (40, 70, 160)
HAIR = (150, 130, 110)  # greyish brown: inside the chroma box, greyer than skin


def _face(skin: tuple[int, int, int] = SKIN, size: int = 400) -> Image.Image:
    """A skin disc with dark eyes on a blue background."""
    image = Image.new("RGB", (size, size), BLUE)
    draw = ImageDraw.Draw(image)
    draw.ellipse((100, 100, 300, 300), fill=skin)
    draw.ellipse((150, 170, 170, 190), fill=(20, 20, 20))
    draw.ellipse((230, 170, 250, 190), fill=(20, 20, 20))
    return image


@pytest.mark.parametrize("tone", [SKIN, DARK_SKIN])
def test_finds_skin_of_any_tone_with_eyes_included(tone: tuple[int, int, int]) -> None:
    mask = skin_mask(_face(tone))
    assert mask[200, 200]
    assert mask[180, 160]  # an eye is a hole in the face, filled
    assert not mask[20, 20]  # blue background
    assert 0.8 < mask.sum() / (np.pi * 100**2) < 1.1


def test_transparent_and_grey_pixels_are_never_skin() -> None:
    image = Image.new("RGBA", (200, 200), (*SKIN, 0))
    ImageDraw.Draw(image).rectangle((50, 50, 150, 150), fill=(128, 128, 128, 255))
    assert not skin_mask(image).any()


def test_greyer_hair_is_split_from_the_face() -> None:
    image = _face()
    ImageDraw.Draw(image).pieslice((90, 90, 310, 310), 180, 360, fill=HAIR)  # hair on top
    ImageDraw.Draw(image).ellipse((120, 160, 280, 290), fill=SKIN)  # the face below it
    with_split = skin_mask(image)
    without = skin_mask(image, hair_split=False)
    assert without[110, 200]  # hair passes the chroma box
    assert not with_split[110, 200]  # but is greyer than the face
    assert with_split[230, 200]


def test_drop_small_removes_specks() -> None:
    mask = np.zeros((50, 50), dtype=bool)
    mask[5:7, 5:7] = True
    mask[20:40, 20:40] = True
    kept = drop_small(mask, 10)
    assert not kept[5, 5]
    assert kept[30, 30]


def test_auto_skin_path_is_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PENPATH_CACHE_DIR", str(tmp_path / "cache"))
    photo = tmp_path / "face.png"
    _face().save(photo)
    first = auto_skin_path(photo, Image.open(photo))
    assert first.parent.name == "skin"
    stamp = first.stat().st_mtime_ns
    assert auto_skin_path(photo, Image.open(photo)) == first
    assert first.stat().st_mtime_ns == stamp
    assert load_skin(first, (100, 100))[50, 50]


def test_load_skin_rejects_unresolved_auto() -> None:
    with pytest.raises(ValueError, match="skin=auto"):
        load_skin("auto", (10, 10))
