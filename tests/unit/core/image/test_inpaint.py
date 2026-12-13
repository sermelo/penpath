"""Tests for erasing objects (no network, no onnxruntime needed)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image

from penpath.cli.main import main
from penpath.core.image import inpaint as inpaint_module
from penpath.core.image.depth_model import ModelError
from penpath.core.image.inpaint import (
    INPUT_SIZE,
    LAMA_MODEL,
    crop_box,
    erase,
    erase_region,
    grow_mask,
)


class _Session:
    """LaMa stand-in: paints the hole pure green (0-255 output, like the export)."""

    feeds: ClassVar[list[dict[str, np.ndarray]]] = []

    def run(self, _outputs: object, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        _Session.feeds.append(feeds)
        image = feeds["image"][0] * 255.0
        hole = feeds["mask"][0, 0] > 0
        image[:, hole] = np.array([0.0, 255.0, 0.0])[:, None]
        return [image[None]]


@pytest.fixture
def fake_lama(monkeypatch: pytest.MonkeyPatch) -> None:
    _Session.feeds = []
    monkeypatch.setattr(inpaint_module, "model_path", lambda *_a, **_k: Path("lama.onnx"))
    monkeypatch.setattr(inpaint_module, "onnx_session", lambda *_a: _Session())


def _photo(width: int = 900, height: int = 600) -> Image.Image:
    return Image.new("RGB", (width, height), (200, 50, 50))


def _square(width: int, height: int, box: tuple[int, int, int, int]) -> np.ndarray:
    mask = np.zeros((height, width))
    left, top, right, bottom = box
    mask[top:bottom, left:right] = 1.0
    return mask


def test_grow_mask_grows_by_a_disc() -> None:
    mask = np.zeros((11, 11), dtype=bool)
    mask[5, 5] = True
    grown = grow_mask(mask, 2)
    assert grown.sum() == 13
    assert grown[5, 3] and grown[3, 5] and not grown[3, 3]
    assert grow_mask(mask, 0) is mask


def test_erase_region_default_growth_follows_the_photo_size() -> None:
    region = erase_region(_square(1000, 500, (500, 250, 501, 251)), (1000, 500))
    assert region[250, 508] and not region[250, 509]
    small = erase_region(_square(100, 50, (50, 25, 51, 26)), (100, 50))
    assert small[25, 53] and not small[25, 54]


def test_crop_box_is_a_square_round_the_region_inside_the_photo() -> None:
    region = _square(2000, 1500, (100, 100, 400, 300)).astype(bool)
    left, top, right, bottom = crop_box(region, (2000, 1500))
    assert right - left == bottom - top == 600
    assert (left, top) == (0, 0)
    small = _square(2000, 1500, (1000, 700, 1010, 710)).astype(bool)
    left, top, right, bottom = crop_box(small, (2000, 1500))
    assert right - left == INPUT_SIZE
    assert left <= 1000 and right >= 1010


def test_crop_box_of_a_wide_region_covers_its_width() -> None:
    region = _square(900, 300, (10, 100, 890, 120)).astype(bool)
    left, top, right, bottom = crop_box(region, (900, 300))
    assert (top, bottom) == (0, 300)
    assert left <= 10 and right >= 890


@pytest.mark.usefixtures("fake_lama")
def test_erase_changes_only_the_grown_region() -> None:
    photo = _photo()
    mask = _square(900, 600, (400, 300, 450, 350))
    result = np.asarray(erase(photo, mask, grow=5))
    region = erase_region(mask, photo.size, 5)
    assert (result[~region] == (200, 50, 50)).all()
    assert (result[300:350, 400:450, 1] > 200).all()
    assert _Session.feeds[0]["image"].shape == (1, 3, INPUT_SIZE, INPUT_SIZE)
    assert _Session.feeds[0]["mask"].shape == (1, 1, INPUT_SIZE, INPUT_SIZE)


@pytest.mark.usefixtures("fake_lama")
def test_erase_with_an_empty_mask_skips_the_model() -> None:
    result = erase(_photo(), np.zeros((600, 900)))
    assert _Session.feeds == []
    assert np.array_equal(np.asarray(result), np.asarray(_photo()))


def test_erase_rejects_bad_arguments() -> None:
    with pytest.raises(ValueError, match="does not match"):
        erase(_photo(), np.zeros((10, 10)))
    with pytest.raises(ValueError, match="grow"):
        erase(_photo(), np.zeros((600, 900)), grow=-1)


def test_model_is_pinned() -> None:
    assert "aee6d22f0a13e5e35af1c9a1c3afd62841fc6f3f" in LAMA_MODEL.url
    assert len(LAMA_MODEL.sha256) == 64
    assert LAMA_MODEL.licence == "Apache-2.0"


@pytest.mark.usefixtures("fake_lama")
def test_erase_command_with_a_mask_file(tmp_path: Path) -> None:
    photo = tmp_path / "photo.png"
    _photo(90, 60).save(photo)
    mask = tmp_path / "mask.png"
    Image.fromarray((_square(90, 60, (40, 30, 50, 40)) * 255).astype(np.uint8)).save(mask)
    region = tmp_path / "region.png"
    args = ["erase", str(photo), "--mask", str(mask), "--grow", "2", "--save-mask", str(region)]
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 0, result.output
    erased = np.asarray(Image.open(tmp_path / "photo_erased.png"))
    assert (erased[35, 45] == (0, 255, 0)).all()
    assert (erased[5, 5] == (200, 50, 50)).all()
    saved = np.asarray(Image.open(region)) > 0
    assert saved.sum() == erase_region(_square(90, 60, (40, 30, 50, 40)), (90, 60), 2).sum()


@pytest.mark.usefixtures("fake_lama")
def test_erase_command_with_points(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    def fake(image: Image.Image, points: Any, **kwargs: Any) -> np.ndarray:
        seen.update(points=points, **kwargs)
        return _square(image.width, image.height, (10, 10, 20, 20))

    monkeypatch.setattr("penpath.cli.commands.erase.prompt_mask", fake)
    photo = tmp_path / "photo.png"
    _photo(90, 60).save(photo)
    out = tmp_path / "out.png"
    args = ["erase", str(photo), "--point", "15,15", "--exclude", "50,50", "-o", str(out)]
    result = CliRunner().invoke(main, [*args, "--part", "whole"])
    assert result.exit_code == 0, result.output
    assert seen["points"] == [(15.0, 15.0)]
    assert seen["exclude"] == [(50.0, 50.0)]
    assert seen["part"] == "whole"
    assert (np.asarray(Image.open(out))[15, 15] == (0, 255, 0)).all()


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ([], "give either --point/--box or --mask"),
        (["--exclude", "1,2"], "give either --point/--box or --mask"),
        (["--box", "1,2,30,40", "--mask", "MASK"], "give either --point/--box or --mask"),
        (["--mask", "MASK", "--exclude", "1,2"], "--exclude needs --point or --box"),
    ],
)
def test_erase_command_reports_bad_options(tmp_path: Path, args: list[str], message: str) -> None:
    photo = tmp_path / "photo.png"
    _photo(90, 60).save(photo)
    mask = tmp_path / "mask.png"
    Image.new("L", (90, 60), 255).save(mask)
    args = [str(mask) if arg == "MASK" else arg for arg in args]
    result = CliRunner().invoke(main, ["erase", str(photo), *args])
    assert result.exit_code == 2
    assert message in result.output


def test_erase_command_reports_an_empty_mask_and_a_missing_extra(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    photo = tmp_path / "photo.png"
    _photo(90, 60).save(photo)
    mask = tmp_path / "mask.png"
    Image.new("L", (90, 60), 0).save(mask)
    result = CliRunner().invoke(main, ["erase", str(photo), "--mask", str(mask)])
    assert result.exit_code == 1
    assert "empty" in result.output

    def missing(*_a: object, **_k: object) -> Image.Image:
        raise ModelError("erasing objects needs the optional 'ml' extra: pip install 'penpath[ml]'")

    monkeypatch.setattr("penpath.cli.commands.erase.erase", missing)
    Image.new("L", (90, 60), 255).save(mask)
    result = CliRunner().invoke(main, ["erase", str(photo), "--mask", str(mask)])
    assert result.exit_code == 1
    assert "penpath[ml]" in result.output
