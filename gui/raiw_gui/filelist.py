"""The file queue on the left: thumbnails, names, status and detected source."""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from raiw_gui.media import SOURCE_LABELS, STATUS_TEXT, MediaItem
from raiw_gui.theme import STATUS_COLORS

ROLE_ITEM = Qt.ItemDataRole.UserRole + 1
THUMB = 56


class _Delegate(QStyledItemDelegate):
    def sizeHint(self, _option: QStyleOptionViewItem, _index: QModelIndex | QPersistentModelIndex) -> QSize:
        return QSize(260, THUMB + 14)

    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        item: MediaItem = index.data(ROLE_ITEM)
        icon: QIcon = index.data(Qt.ItemDataRole.DecorationRole)
        painter.save()
        palette = option.palette  # type: ignore[attr-defined]
        rect: QRect = option.rect  # type: ignore[attr-defined]
        selected = bool(option.state & QStyle.StateFlag.State_Selected)  # type: ignore[attr-defined]
        if selected:
            painter.fillRect(
                rect,
                palette.highlight().color().lighter(165)
                if not _dark(palette)
                else palette.highlight().color().darker(160),
            )
        thumb_rect = QRect(rect.x() + 8, rect.y() + 7, THUMB, THUMB)
        if icon and not icon.isNull():
            pm = icon.pixmap(QSize(THUMB, THUMB))
            target = pm.rect()
            target.moveCenter(thumb_rect.center())
            painter.drawPixmap(target, pm)
        else:
            painter.fillRect(thumb_rect, QColor(127, 127, 127, 40))
        if item.kind == "video":
            badge = QRect(thumb_rect.left() + 2, thumb_rect.bottom() - 16, 30, 14)
            painter.fillRect(badge, QColor(0, 0, 0, 170))
            painter.setPen(QColor("white"))
            f = painter.font()
            f.setPointSizeF(max(f.pointSizeF() - 2.5, 6))
            painter.setFont(f)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, "VIDEO")
        x = thumb_rect.right() + 10
        w = rect.right() - x - 6
        painter.setPen(palette.text().color())
        f = QFont(option.font)  # type: ignore[attr-defined]
        f.setBold(True)
        painter.setFont(f)
        fm = painter.fontMetrics()
        painter.drawText(
            QRect(x, rect.y() + 7, w, fm.height()),
            Qt.AlignmentFlag.AlignLeft,
            fm.elidedText(item.name, Qt.TextElideMode.ElideMiddle, w),
        )
        f.setBold(False)
        painter.setFont(f)
        y = rect.y() + 9 + fm.height()
        color = QColor(STATUS_COLORS.get(item.status, "#8a8f98"))
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRect(x, y + fm.height() // 2 - 4, 8, 8))
        painter.setPen(color)
        painter.drawText(
            QRect(x + 14, y, w - 14, fm.height()), Qt.AlignmentFlag.AlignLeft, STATUS_TEXT.get(item.status, item.status)
        )
        y += fm.height() + 1
        painter.setPen(QColor("#8a8f98"))
        painter.drawText(
            QRect(x, y, w, fm.height()),
            Qt.AlignmentFlag.AlignLeft,
            fm.elidedText(_source_line(item), Qt.TextElideMode.ElideRight, w),
        )
        painter.restore()


def _dark(palette) -> bool:  # noqa: ANN001
    return palette.window().color().lightness() < 128


def _source_line(item: MediaItem) -> str:
    if item.source != "auto":
        return f"Source: {SOURCE_LABELS[item.source]} (you chose)"
    if item.report is None:
        return "Source: not inspected yet"
    platform = item.detected_platform
    if item.is_ai and platform:
        return f"Detected: {platform}"
    if item.detected_vendor:
        return "Detected: AI mark (generator unclear)"
    return "No AI signal found"


class FileList(QListWidget):
    files_dropped = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setItemDelegate(_Delegate(self))
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setUniformItemSizes(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMinimumWidth(250)

    def add(self, item: MediaItem) -> QListWidgetItem:
        row = QListWidgetItem()
        row.setData(ROLE_ITEM, item)
        row.setToolTip(str(item.path))
        self.addItem(row)
        return row

    def row_for(self, item: MediaItem) -> QListWidgetItem | None:
        for i in range(self.count()):
            row = self.item(i)
            if row.data(ROLE_ITEM) is item:
                return row
        return None

    def set_thumb(self, item: MediaItem, pixmap: QPixmap) -> None:
        row = self.row_for(item)
        if row is not None:
            row.setIcon(QIcon(pixmap))

    def refresh(self, item: MediaItem) -> None:
        row = self.row_for(item)
        if row is not None:
            row.setData(ROLE_ITEM, item)
            self.update(self.indexFromItem(row))

    def items(self) -> list[MediaItem]:
        return [self.item(i).data(ROLE_ITEM) for i in range(self.count())]

    def selected(self) -> list[MediaItem]:
        rows = sorted(self.selectedItems(), key=self.row)
        return [r.data(ROLE_ITEM) for r in rows]

    # ---- drag and drop -----------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: ANN001
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        urls = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if urls:
            self.files_dropped.emit(urls)
            event.acceptProposedAction()

    def paintEvent(self, event) -> None:  # noqa: ANN001
        super().paintEvent(event)
        if self.count() == 0:
            painter = QPainter(self.viewport())
            painter.setPen(QColor("#8a8f98"))
            r = self.viewport().rect().adjusted(16, 16, -16, -16)
            painter.drawText(
                r,
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                "Drop photos, videos or folders here\n\nor use Add files / Add folder above\n\n"
                "PNG, JPG, WebP, HEIC, AVIF, TIFF\nMP4, MOV, M4V, MKV, WebM, AVI, FLV",
            )
