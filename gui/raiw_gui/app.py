"""Entry point: ``raiw-gui`` or ``python -m raiw_gui``."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from raiw_gui import theme
from raiw_gui.main_window import MainWindow


def main() -> int:
    QApplication.setApplicationName("Remove AI Watermarks")
    QApplication.setOrganizationName("raiw-gui")
    app = QApplication(sys.argv)
    theme.apply(app)
    icon = Path(__file__).parent / "data" / "icon.png"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    window = MainWindow()
    window.show()
    files = [Path(a) for a in sys.argv[1:] if Path(a).exists()]
    if files:
        window.add_paths(files)
    if os.environ.get("RAIW_GUI_SMOKE"):
        _smoke(app, window)
    return app.exec()


def _smoke(app: QApplication, window: MainWindow) -> None:
    """RAIW_GUI_SMOKE=1: report whether the tool was reached, then quit (used to check builds)."""
    from PySide6.QtCore import QTimer

    window.qs.setValue("welcome_done", True)

    def check(tries: int = 0) -> None:
        if window.info is None and tries < 600:
            QTimer.singleShot(500, lambda: check(tries + 1))
            return
        report = Path(os.environ.get("RAIW_GUI_SMOKE_FILE", "raiw_gui_smoke.txt"))
        report.write_text(f"{window.backend_label.text()}\n{window.launcher}\n", encoding="utf-8")
        app.quit()

    check()


if __name__ == "__main__":
    raise SystemExit(main())
