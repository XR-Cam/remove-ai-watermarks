"""Look and feel: Fusion style with a light or dark palette that follows the system."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

ACCENT = "#4f7cff"
STATUS_COLORS = {
    "new": "#8a8f98",
    "inspecting": "#4f7cff",
    "inspected": "#4f7cff",
    "queued": "#8a8f98",
    "running": "#4f7cff",
    "done": "#2fa86b",
    "nothing": "#c79a2b",
    "partial": "#d9822b",
    "skipped": "#8a8f98",
    "failed": "#e5484d",
    "cancelled": "#8a8f98",
}


def is_dark() -> bool:
    hints = QGuiApplication.styleHints()
    try:
        return hints.colorScheme() == Qt.ColorScheme.Dark
    except AttributeError:  # Qt < 6.5
        return QGuiApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128


def apply(app: QApplication) -> None:
    app.setStyle("Fusion")
    dark = is_dark()
    p = QPalette()
    if dark:
        base, alt, window, text, mid = "#1e2026", "#252830", "#17191e", "#e6e8ec", "#3a3e48"
    else:
        base, alt, window, text, mid = "#ffffff", "#f4f5f7", "#eceef2", "#1d2026", "#c9cdd6"
    p.setColor(QPalette.ColorRole.Window, QColor(window))
    p.setColor(QPalette.ColorRole.WindowText, QColor(text))
    p.setColor(QPalette.ColorRole.Base, QColor(base))
    p.setColor(QPalette.ColorRole.AlternateBase, QColor(alt))
    p.setColor(QPalette.ColorRole.Text, QColor(text))
    p.setColor(QPalette.ColorRole.Button, QColor(alt))
    p.setColor(QPalette.ColorRole.ButtonText, QColor(text))
    p.setColor(QPalette.ColorRole.ToolTipBase, QColor(base))
    p.setColor(QPalette.ColorRole.ToolTipText, QColor(text))
    p.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    p.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    p.setColor(QPalette.ColorRole.Link, QColor(ACCENT))
    p.setColor(QPalette.ColorRole.Mid, QColor(mid))
    p.setColor(QPalette.ColorRole.PlaceholderText, QColor("#8a8f98"))
    disabled = "#5d626c" if dark else "#a8adb6"
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(disabled))
    app.setPalette(p)
    app.setStyleSheet(
        f"""
        QToolTip {{ padding: 6px; border: 1px solid {mid}; }}
        QGroupBox {{ border: 1px solid {mid}; border-radius: 8px; margin-top: 14px; padding: 10px 8px 8px 8px; }}
        QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; font-weight: 600; }}
        QPushButton {{ padding: 6px 12px; border-radius: 6px; border: 1px solid {mid}; background: {alt}; }}
        QPushButton:hover {{ border-color: {ACCENT}; }}
        QPushButton:disabled {{ color: {disabled}; }}
        QRadioButton:disabled, QCheckBox:disabled {{ color: {disabled}; }}
        QPushButton#primary {{ background: {ACCENT}; color: white; border: none; font-weight: 600; padding: 9px 16px; }}
        QPushButton#primary:disabled {{ background: {mid}; color: #9aa0aa; }}
        QPushButton#danger {{ color: #e5484d; }}
        QLabel#hint {{ color: #8a8f98; }}
        QLabel#warn {{ color: #d9822b; }}
        QLabel#title {{ font-size: 15px; font-weight: 600; }}
        QFrame#card {{ border: 1px solid {mid}; border-radius: 8px; background: {base}; }}
        QFrame#dropzone {{ border: 2px dashed {mid}; border-radius: 12px; }}
        QPlainTextEdit#log {{ font-family: Consolas, 'Cascadia Mono', Menlo, monospace; font-size: 12px; }}
        QLineEdit#command {{ font-family: Consolas, 'Cascadia Mono', Menlo, monospace; }}
        QRadioButton {{ font-weight: 600; }}
        QTabBar::tab {{ padding: 6px 14px; }}
        """,
    )
