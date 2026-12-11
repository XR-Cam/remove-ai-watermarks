"""Image preview with zoom and pan, box drawing for Erase, and a before/after comparison slider."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QImage,
    QImageReader,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QMenu,
    QWidget,
)

from raiw_gui.theme import ACCENT

if TYPE_CHECKING:
    from pathlib import Path


def load_image(path: Path) -> QImage | None:
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    image = reader.read()
    return None if image.isNull() else image


class _Box(QGraphicsRectItem):
    def __init__(self, rect: QRectF) -> None:
        super().__init__(rect)
        pen = QPen(QColor(ACCENT), 0)
        pen.setCosmetic(True)
        pen.setWidth(2)
        self.setPen(pen)
        self.setBrush(QBrush(QColor(79, 124, 255, 60)))
        self.setFlag(QGraphicsRectItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsRectItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setZValue(10)


class ImageView(QGraphicsView):
    """Zoomable image. In drawing mode, drag to add boxes; drag a box to move it; Delete removes it."""

    regions_changed = Signal(list)
    zoom_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self._pix: QGraphicsPixmapItem | None = None
        self._image_size = (0, 0)
        self._fit = True
        self._drawing = False
        self._draw_start: QPointF | None = None
        self._rubber: _Box | None = None
        self._placeholder = ""
        self.show_message("")

    # ---- content -------------------------------------------------------------
    def show_message(self, text: str) -> None:
        self.scene().clear()
        self._pix = None
        self._image_size = (0, 0)
        self._placeholder = text
        if text:
            item = QGraphicsSimpleTextItem(text)
            item.setBrush(QBrush(QColor("#8a8f98")))
            self.scene().addItem(item)
            self.scene().setSceneRect(item.boundingRect())
        self.resetTransform()

    def set_image(self, image: QImage | None, message: str = "Preview not available") -> None:
        if image is None or image.isNull():
            self.show_message(message)
            return
        self.scene().clear()
        self._pix = self.scene().addPixmap(QPixmap.fromImage(image))
        self._pix.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._image_size = (image.width(), image.height())
        self.scene().setSceneRect(QRectF(0, 0, image.width(), image.height()))
        self._fit = True
        self.fit()

    @property
    def has_image(self) -> bool:
        return self._pix is not None

    # ---- zoom ------------------------------------------------------------------
    def fit(self) -> None:
        if self._pix is not None:
            self.fitInView(self._pix, Qt.AspectRatioMode.KeepAspectRatio)
            self._fit = True
            self.zoom_changed.emit(self.transform().m11())

    def actual_size(self) -> None:
        self.resetTransform()
        self._fit = False
        self.zoom_changed.emit(1.0)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._pix is None:
            return
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        scale = self.transform().m11() * factor
        if 0.02 < scale < 40:
            self.scale(factor, factor)
            self._fit = False
            self.zoom_changed.emit(scale)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._fit:
            self.fit()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if not self._drawing:
            self.fit()
        super().mouseDoubleClickEvent(event)

    # ---- region drawing --------------------------------------------------------
    def set_drawing(self, on: bool) -> None:
        self._drawing = on
        self.setDragMode(QGraphicsView.DragMode.NoDrag if on else QGraphicsView.DragMode.ScrollHandDrag)
        self.viewport().setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.OpenHandCursor)
        for box in self._boxes():
            box.setVisible(True)

    def _boxes(self) -> list[_Box]:
        return [i for i in self.scene().items() if isinstance(i, _Box)]

    def _clamp(self, p: QPointF) -> QPointF:
        w, h = self._image_size
        return QPointF(min(max(p.x(), 0), w), min(max(p.y(), 0), h))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._drawing and self._pix is not None and event.button() == Qt.MouseButton.LeftButton:
            item = self.itemAt(event.position().toPoint())
            if isinstance(item, _Box):
                super().mousePressEvent(event)
                return
            self.scene().clearSelection()
            self._draw_start = self._clamp(self.mapToScene(event.position().toPoint()))
            self._rubber = _Box(QRectF(self._draw_start, self._draw_start))
            self.scene().addItem(self._rubber)
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._rubber is not None and self._draw_start is not None:
            end = self._clamp(self.mapToScene(event.position().toPoint()))
            self._rubber.setRect(QRectF(self._draw_start, end).normalized())
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._rubber is not None:
            r = self._rubber.rect()
            if r.width() < 3 or r.height() < 3:
                self.scene().removeItem(self._rubber)
            self._rubber = None
            self._draw_start = None
            self.regions_changed.emit(self.regions())
            return
        super().mouseReleaseEvent(event)
        if self._drawing:
            self.regions_changed.emit(self.regions())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self._drawing:
            for box in self.scene().selectedItems():
                self.scene().removeItem(box)
            self.regions_changed.emit(self.regions())
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: ANN001
        item = self.itemAt(event.pos())
        if self._drawing and isinstance(item, _Box):
            menu = QMenu(self)
            act = QAction("Delete box", menu)
            act.triggered.connect(lambda: (self.scene().removeItem(item), self.regions_changed.emit(self.regions())))
            menu.addAction(act)
            menu.exec(event.globalPos())

    def regions(self) -> list[tuple[int, int, int, int]]:
        out: list[tuple[int, int, int, int]] = []
        w, h = self._image_size
        for box in sorted(self._boxes(), key=lambda b: (b.sceneBoundingRect().y(), b.sceneBoundingRect().x())):
            r = box.mapRectToScene(box.rect())
            x0, y0 = max(0, round(r.left())), max(0, round(r.top()))
            x1, y1 = min(w, round(r.right())), min(h, round(r.bottom()))
            if x1 - x0 >= 2 and y1 - y0 >= 2:
                out.append((x0, y0, x1 - x0, y1 - y0))
        return out

    def set_regions(self, regions: list[tuple[int, int, int, int]]) -> None:
        for box in self._boxes():
            self.scene().removeItem(box)
        if self._pix is None:
            return
        for x, y, w, h in regions:
            self.scene().addItem(_Box(QRectF(x, y, w, h)))

    def clear_regions(self) -> None:
        self.set_regions([])
        self.regions_changed.emit([])


class CompareView(QWidget):
    """Original on the left of the divider, result on the right. Drag the divider; wheel zooms; drag pans."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(200, 150)
        self._before: QImage | None = None
        self._after: QImage | None = None
        self._split = 0.5
        self._scale = 1.0
        self._offset = QPointF(0, 0)
        self._fit = True
        self._drag: str | None = None
        self._last = QPointF()
        self._message = "Process a file to compare the original with the result."

    def set_images(self, before: QImage | None, after: QImage | None, message: str = "") -> None:
        self._before, self._after = before, after
        if message:
            self._message = message
        self._fit = True
        self.update()

    def _fit_now(self) -> None:
        if not self._before:
            return
        bw, bh = self._before.width(), self._before.height()
        self._scale = min(self.width() / bw, self.height() / bh)
        self._offset = QPointF((self.width() - bw * self._scale) / 2, (self.height() - bh * self._scale) / 2)

    def _image_rect(self) -> QRectF:
        if self._before is None:
            return QRectF()
        w, h = self._before.width() * self._scale, self._before.height() * self._scale
        return QRectF(self._offset.x(), self._offset.y(), w, h)

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._before is None or self._after is None:
            painter.setPen(QColor("#8a8f98"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._message)
            return
        if self._fit:
            self._fit_now()
        target = self._image_rect()
        split_x = self.width() * self._split
        painter.save()
        painter.setClipRect(QRectF(0, 0, split_x, self.height()))
        painter.drawImage(target, self._before)
        painter.restore()
        painter.save()
        painter.setClipRect(QRectF(split_x, 0, self.width() - split_x, self.height()))
        painter.drawImage(target, self._after)
        painter.restore()
        pen = QPen(QColor("white"), 2)
        painter.setPen(pen)
        painter.drawLine(QPointF(split_x, 0), QPointF(split_x, self.height()))
        painter.setBrush(QColor(ACCENT))
        painter.setPen(QPen(QColor("white"), 2))
        painter.drawEllipse(QPointF(split_x, self.height() / 2), 12, 12)
        painter.setPen(QColor("white"))
        painter.drawText(QPointF(split_x - 7, self.height() / 2 + 5), "<>")
        for text, x, align_right in (("Original", 10, False), ("Result", self.width() - 10, True)):
            metrics = painter.fontMetrics()
            w = metrics.horizontalAdvance(text) + 16
            rect = QRectF(x - w if align_right else x, 10, w, 24)
            painter.setBrush(QColor(0, 0, 0, 150))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, 6, 6)
            painter.setPen(QColor("white"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        x = event.position().x()
        self._drag = "split" if abs(x - self.width() * self._split) < 16 else "pan"
        self._last = event.position()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        x = event.position().x()
        near = abs(x - self.width() * self._split) < 16
        self.setCursor(Qt.CursorShape.SplitHCursor if near or self._drag == "split" else Qt.CursorShape.OpenHandCursor)
        if self._drag == "split":
            self._split = min(max(x / max(self.width(), 1), 0.0), 1.0)
            self.update()
        elif self._drag == "pan":
            delta = event.position() - self._last
            self._last = event.position()
            self._offset += delta
            self._fit = False
            self.update()

    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:
        self._drag = None

    def mouseDoubleClickEvent(self, _event: QMouseEvent) -> None:
        self._fit = True
        self.update()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._before is None:
            return
        if self._fit:
            self._fit_now()
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        new_scale = min(max(self._scale * factor, 0.02), 40)
        pos = event.position()
        self._offset = pos - (pos - self._offset) * (new_scale / self._scale)
        self._scale = new_scale
        self._fit = False
        self.update()
