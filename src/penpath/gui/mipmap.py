"""Pictures shrunk without aliasing (#376).

Qt draws a scaled pixmap bilinearly, from a 2x2 neighbourhood of each screen
pixel. Shrunk a lot, a dense drawing's thin lines fall between the samples and
turn into grainy moiré instead of grey tones. :class:`Mipmap` keeps copies of a
picture made with :meth:`QImage.scaled` (``SmoothTransformation`` averages the
whole area of each new pixel, like a box filter), at half-octave steps; a view
shows the smallest copy that is still at least as big as the screen size, so
what the view itself scales is between 1 and 1/sqrt(2): too little to alias.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QGraphicsPixmapItem

SHRINK_BELOW = 0.75
"""Shown at less than this (screen pixels per picture pixel), a shrunk copy is used."""

STEPS_PER_OCTAVE = 2
"""Copies per halving of the size: the view never shrinks a copy by more than 2**(-1/2)."""


def level(zoom: float) -> int:
    """Return which copy to show at ``zoom``: 0 = the picture, k = shrunk ``k`` steps.

    The copy is the smallest that is still at least ``zoom`` times the picture.
    """
    if zoom >= SHRINK_BELOW or zoom <= 0:
        return 0
    return math.floor(-math.log2(zoom) * STEPS_PER_OCTAVE + 1e-9)


def level_scale(zoom: float) -> float:
    """Return the size of the copy shown at ``zoom``, relative to the picture."""
    return float(2 ** (-level(zoom) / STEPS_PER_OCTAVE))


class Mipmap:
    """A picture and its area-averaged smaller copies, made when first needed."""

    def __init__(self, image: QImage | None = None) -> None:
        self.image = image if image is not None else QImage()
        self._levels: dict[int, QImage] = {}

    def size(self) -> QSize:
        """Size of the full picture."""
        return self.image.size()

    def isNull(self) -> bool:  # ruff: ignore[non-lowercase-function-name] (QImage-style)
        """Whether there is no picture."""
        return self.image.isNull()

    def at(self, zoom: float) -> QImage:
        """Return the copy to draw when the picture is shown at ``zoom`` (screen px per px)."""
        step = level(zoom)
        if step == 0 or self.image.isNull():
            return self.image
        if step not in self._levels:
            scale = level_scale(zoom)
            width = max(1, round(self.image.width() * scale))
            height = max(1, round(self.image.height() * scale))
            self._levels[step] = self.image.scaled(
                width,
                height,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        return self._levels[step]


class MipmapItem(QGraphicsPixmapItem):
    """A pixmap item that shows a :class:`Mipmap` copy fitting the view's zoom.

    The item keeps the full picture's size in scene coordinates whatever copy
    it shows, so fitting, scrolling and mapping points work as with the full
    picture. Call :meth:`set_zoom` when the view's scale changes.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.mipmap = Mipmap()
        self._shown: QImage | None = None

    def set_image(self, image: QImage | None, zoom: float = 1.0) -> None:
        """Show a new picture (``None`` = nothing)."""
        self.mipmap = Mipmap(image)
        self._shown = None
        self.set_zoom(zoom)

    def full_size(self) -> QSize:
        """Size of the full picture in pixels."""
        return self.mipmap.size()

    def full_rect(self) -> QRectF:
        """Return the full picture's rectangle in scene coordinates."""
        size = self.full_size()
        return QRectF(0, 0, size.width(), size.height())

    def set_zoom(self, zoom: float) -> None:
        """Pick the copy for a view showing the picture at ``zoom`` device pixels per pixel."""
        image = self.mipmap.at(zoom)
        if image is self._shown:
            return
        self._shown = image
        if image.isNull():
            self.setPixmap(QPixmap())
            self.setScale(1.0)
            return
        self.setPixmap(QPixmap.fromImage(image))
        self.setScale(self.mipmap.image.width() / image.width())


__all__ = ["SHRINK_BELOW", "STEPS_PER_OCTAVE", "Mipmap", "MipmapItem", "level", "level_scale"]
