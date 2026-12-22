"""The central canvas: a photo or a drawing's simulated plot, with zoom, pan and fit."""

from __future__ import annotations

import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from PIL import Image
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QWheelEvent
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView, QWidget

from penpath.core.image.load import load_image
from penpath.core.preview import DEFAULT_PX_PER_MM, PreviewError, preview
from penpath.core.svg_parse import list_svg_layers
from penpath.gui.language import tr
from penpath.gui.mipmap import MipmapItem
from penpath.gui.text_overlay import TextOverlay
from penpath.gui.theme import LIGHT, Palette

ZOOM_STEP = 1.25
"""Zoom factor of one wheel notch or one zoom-in/out action."""

MIN_ZOOM = 0.02
MAX_ZOOM = 64.0


@dataclass(frozen=True)
class Layer:
    """One pen layer of the shown drawing."""

    id: str
    label: str


def _qimage(path: Path) -> QImage:
    """Load a picture as ``convert`` would (EXIF orientation applied) into a QImage."""
    return pil_to_qimage(load_image(path))


def pil_to_qimage(picture: Image.Image) -> QImage:
    """Copy a PIL picture into a QImage (RGBA)."""
    image = picture.convert("RGBA")
    data = image.tobytes("raw", "RGBA")
    return QImage(
        data, image.width, image.height, image.width * 4, QImage.Format.Format_RGBA8888
    ).copy()


class PreviewCanvas(QGraphicsView):
    """Shows a photo or a drawing; wheel zooms at the cursor, dragging pans.

    A drawing (SVG, or G-code written by ``penpath gcode``) is rendered with
    :func:`penpath.core.preview.preview`, one image per pen layer, and the
    visible layers are combined by multiplying (inks over the same paper), so
    switching a layer or the travel lines on and off needs no new render once
    each layer has been drawn. Below about 75 % the picture is shown from an
    area-averaged smaller copy (:class:`~penpath.gui.mipmap.MipmapItem`), so
    dense drawings show their tones instead of moiré.

    Signals
    -------
    zoomChanged(float)
        The view's scale after a zoom or fit.
    """

    zoomChanged = Signal(float)  # ruff: ignore[mixed-case-variable-in-class-scope] (Qt signal naming)

    def __init__(
        self, parent: QWidget | None = None, *, px_per_mm: float = DEFAULT_PX_PER_MM
    ) -> None:
        super().__init__(parent)
        self.px_per_mm = px_per_mm
        self._scene = QGraphicsScene(self)
        self._item = MipmapItem()
        self._scene.addItem(self._item)
        self.setScene(self._scene)
        self.texts = TextOverlay(self._scene)
        """Texts that can be dragged, shown while the Inspector's Text tab is open."""
        self.setBackgroundBrush(QColor(LIGHT.canvas))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self._drawing: Path | None = None
        self._layers: list[Layer] = []
        self._hidden: set[str] = set()
        self._travel = False
        self._renders: dict[tuple[str | None, bool], QImage] = {}
        self._temp = tempfile.TemporaryDirectory(prefix="penpath-gui-", ignore_cleanup_errors=True)
        self.zoomChanged.connect(self._zoom_changed)

    # -- what is shown -------------------------------------------------------------

    @property
    def source(self) -> Path | None:
        """The drawing shown, or ``None`` for a photo or nothing."""
        return self._drawing

    @property
    def layers(self) -> list[Layer]:
        """Pen layers of the drawing shown (empty for a photo or a G-code file)."""
        return list(self._layers)

    @property
    def zoom(self) -> float:
        """Current scale: screen pixels per image pixel."""
        return float(self.transform().m11())

    def image_size(self) -> tuple[int, int]:
        """Size in pixels of what is shown; (0, 0) when empty."""
        size = self._item.full_size()
        return (size.width(), size.height())

    def clear(self) -> None:
        """Show nothing."""
        self._drawing = None
        self._layers = []
        self._renders.clear()
        self._item.set_image(None)

    def show_photo(self, path: str | Path) -> None:
        """Show a photo, fitted to the view.

        Raises
        ------
        penpath.core.image.load.ImageLoadError
            If the file is not a picture penpath can read.
        """
        image = _qimage(Path(path))
        self.clear()
        self._set_image(image)
        self.fit()

    def show_drawing(self, path: str | Path) -> None:
        """Show a drawing's simulated plot, all layers on, fitted to the view.

        Raises
        ------
        penpath.core.preview.PreviewError
            If the file cannot be rendered (not an SVG or penpath G-code, no strokes).
        """
        path = Path(path)
        layers: list[Layer] = []
        if path.suffix.lower() != ".gcode":
            try:
                layers = [Layer(i, label or i) for i, label in list_svg_layers(path)]
            except (ET.ParseError, OSError) as error:
                raise PreviewError(tr("Could not read SVG: {error}", error=error)) from error
        self.clear()
        self._drawing = path
        self._layers = layers
        self._hidden = set()
        self._compose()
        self.fit()

    def set_layer_visible(self, layer_id: str, visible: bool) -> None:
        """Show or hide one pen layer of the drawing."""
        if layer_id not in {layer.id for layer in self._layers}:
            raise KeyError(f"no layer {layer_id!r}")
        if visible:
            self._hidden.discard(layer_id)
        else:
            self._hidden.add(layer_id)
        self._compose()

    def is_layer_visible(self, layer_id: str) -> bool:
        """Whether a layer is shown."""
        return layer_id not in self._hidden

    @property
    def travel(self) -> bool:
        """Whether pen-up travel lines are drawn."""
        return self._travel

    def set_travel(self, on: bool) -> None:
        """Draw the pen-up travel lines (grey) or not."""
        self._travel = on
        if self._drawing is not None:
            self._compose()

    # -- zoom and pan --------------------------------------------------------------

    def set_palette(self, palette: Palette) -> None:
        """Use a theme's canvas colour behind the paper or photo."""
        self.setBackgroundBrush(QColor(palette.canvas))
        self.texts.set_palette(palette)

    def fit(self) -> None:
        """Fit the whole picture in the view."""
        rect = self._item.full_rect()
        if rect.isEmpty():
            return
        self.setSceneRect(rect)
        self.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)
        self.zoomChanged.emit(self.zoom)

    def zoom_by(self, factor: float) -> None:
        """Zoom by a factor, kept between 2 % and 6400 %."""
        target = min(MAX_ZOOM, max(MIN_ZOOM, self.zoom * factor))
        if self.zoom > 0:
            factor = target / self.zoom
            self.scale(factor, factor)
        self.zoomChanged.emit(self.zoom)

    def zoom_in(self) -> None:
        """Zoom in one step."""
        self.zoom_by(ZOOM_STEP)

    def zoom_out(self) -> None:
        """Zoom out one step."""
        self.zoom_by(1 / ZOOM_STEP)

    def actual_size(self) -> None:
        """Show the picture at 100 % (one image pixel per screen pixel)."""
        self.zoom_by(1 / self.zoom if self.zoom else 1.0)

    def wheelEvent(self, event: QWheelEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Zoom at the cursor with the wheel."""
        steps = event.angleDelta().y() / 120
        if steps:
            self.zoom_by(ZOOM_STEP**steps)
        event.accept()

    # -- rendering -----------------------------------------------------------------

    def _set_image(self, image: QImage) -> None:
        """Put an image on the canvas."""
        self._item.set_image(image, self._device_zoom())
        self.setSceneRect(self._item.full_rect())

    def _device_zoom(self) -> float:
        """Device pixels per picture pixel (HiDPI screens have more than one per point)."""
        return self.zoom * self.devicePixelRatioF()

    def _zoom_changed(self, _zoom: float) -> None:
        """Show the picture copy that fits the new zoom."""
        self._item.set_zoom(self._device_zoom())

    def _render(self, layer: str | None) -> QImage:
        """Render one layer (``None`` = the whole drawing), remembered per travel setting."""
        key = (layer, self._travel)
        if key not in self._renders:
            assert self._drawing is not None
            name = f"{len(self._renders)}.png"
            try:
                out = preview(
                    self._drawing,
                    Path(self._temp.name) / name,
                    px_per_mm=self.px_per_mm,
                    layer=layer,
                    travel=self._travel,
                    force=True,
                )
            except PreviewError:
                if layer is None:
                    raise
                # A layer with no strokes: blank paper of the drawing's size.
                blank = QImage(self._render(None).size(), QImage.Format.Format_RGB32)
                blank.fill(QColor("white"))
                self._renders[key] = blank
                return blank
            self._renders[key] = QImage(str(out)).convertToFormat(QImage.Format.Format_RGB32)
        return self._renders[key]

    def _compose(self) -> None:
        """Multiply the visible layers' renders onto white paper."""
        if not self._layers:
            self._set_image(self._render(None))
            return
        first = self._render(self._layers[0].id)
        result = QImage(first.size(), QImage.Format.Format_RGB32)
        result.fill(QColor("white"))
        painter = QPainter(result)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        for layer in self._layers:
            if layer.id not in self._hidden:
                painter.drawImage(0, 0, self._render(layer.id))
        painter.end()
        self._set_image(result)


__all__ = ["MAX_ZOOM", "MIN_ZOOM", "ZOOM_STEP", "Layer", "PreviewCanvas"]
