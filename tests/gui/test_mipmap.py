"""Shrunk pictures are area-averaged, not aliased (#376)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from PySide6.QtGui import QImage
from pytestqt.qtbot import QtBot

import penpath.gui.mipmap as mipmap_module
from penpath.gui.canvas import PreviewCanvas
from penpath.gui.mipmap import Mipmap, MipmapItem, level, level_scale

SIZE = 1400


@pytest.mark.parametrize(
    ("zoom", "step"), [(1.0, 0), (0.8, 0), (0.74, 0), (0.7, 1), (0.5, 2), (0.46, 2), (0.1, 6)]
)
def test_level_is_the_smallest_copy_still_at_least_the_zoom(zoom: float, step: int) -> None:
    assert level(zoom) == step
    assert level_scale(zoom) >= zoom - 1e-9
    if step:
        assert zoom / level_scale(zoom) > 2**-0.5 - 1e-9  # what the view still shrinks


def _lines(path: Path) -> Path:
    """A dense drawing: 2-pixel black lines every 7 pixels, both ways (a hatch)."""
    pixels = np.full((SIZE, SIZE), 255, np.uint8)
    for x in range(0, SIZE, 7):
        pixels[:, x : x + 2] = 0
        pixels[x : x + 2, :] = 0
    Image.fromarray(pixels).convert("RGB").save(path)
    return path


def test_copies_are_made_once_and_keep_the_aspect(qapp: object, tmp_path: Path) -> None:
    image = QImage(str(_lines(tmp_path / "lines.png"))).scaled(1400, 700)
    mip = Mipmap(image)
    assert mip.at(1.0) is image
    small = mip.at(0.3)
    assert mip.at(0.3) is small
    assert (small.width(), small.height()) == (495, 247)  # 2**-1.5 of 1400 x 700
    item = MipmapItem()
    item.set_image(image, 0.3)
    assert item.pixmap().width() == 495
    assert item.sceneBoundingRect().width() == pytest.approx(1400)
    item.set_image(None)
    assert item.pixmap().isNull() and item.full_size().isEmpty()


def _blocks(pixels: np.ndarray, n: int = 8) -> np.ndarray:
    """Mean of each n x n block: the tone a viewer sees, without the hatch's own pattern."""
    h, w = (pixels.shape[0] // n) * n, (pixels.shape[1] // n) * n
    return pixels[:h, :w].reshape(h // n, n, w // n, n).mean(axis=(1, 3))


def _shown(canvas: PreviewCanvas) -> np.ndarray:
    """Grey pixels of the picture as the fitted canvas shows it (edges left out)."""
    canvas.fit()
    shot = canvas.viewport().grab().toImage().convertToFormat(QImage.Format.Format_Grayscale8)
    rect = canvas.mapFromScene(canvas._item.full_rect()).boundingRect()
    shot = shot.copy(rect.intersected(canvas.viewport().rect()).adjusted(3, 3, -3, -3))
    pixels = np.frombuffer(shot.constBits(), np.uint8).reshape(shot.height(), shot.bytesPerLine())
    return pixels[:, : shot.width()].astype(float)


def test_fitted_dense_drawing_shows_its_tone_not_moire(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    canvas = PreviewCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(420, 420)
    canvas.show()
    path = _lines(tmp_path / "lines.png")
    canvas.show_photo(path)
    assert canvas.zoom < 0.35
    shown = _shown(canvas)
    side = round(SIZE * canvas.zoom)
    box = np.asarray(Image.open(path).convert("L").resize((side, side), Image.Resampling.BOX))
    box_blocks = _blocks(box[3:-3, 3:-3].astype(float))
    # Control: the same view without the shrunk copies (Qt's own bilinear scaling).
    monkeypatch.setattr(mipmap_module, "SHRINK_BELOW", 0.0)
    canvas.show_photo(path)
    plain = _shown(canvas)

    # Same mean tone, and as even as the box-filtered shrink (beats show as block-to-block swings).
    assert abs(shown.mean() - box_blocks.mean()) < 4
    assert _blocks(shown).std() < box_blocks.std() + 3
    assert _blocks(plain).std() > 4 * box_blocks.std()  # the moiré this fixes


def test_zooming_in_shows_the_full_picture_again(qtbot: QtBot, tmp_path: Path) -> None:
    canvas = PreviewCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(420, 420)
    canvas.show_photo(_lines(tmp_path / "lines.png"))
    assert canvas._item.pixmap().width() < SIZE
    assert canvas.image_size() == (SIZE, SIZE)
    canvas.actual_size()
    assert canvas._item.pixmap().width() == SIZE
