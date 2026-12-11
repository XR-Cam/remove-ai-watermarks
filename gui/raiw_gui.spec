# PyInstaller recipe for the GUI. Run build.bat (Windows) or build.sh (macOS/Linux).
# Produces a one-folder app in gui/dist/RemoveAIWatermarksGUI/ (git-ignored, as is gui/build/).
import sys
from pathlib import Path

HERE = Path(SPECPATH)  # noqa: F821 - provided by PyInstaller
NAME = "RemoveAIWatermarksGUI"
ICON = str(HERE / "raiw_gui" / "data" / ("icon.ico" if sys.platform == "win32" else "icon.png"))

a = Analysis(  # noqa: F821
    [str(HERE / "raiw_gui" / "__main__.py")],
    pathex=[str(HERE)],
    datas=[(str(HERE / "raiw_gui" / "data"), "raiw_gui/data")],
    hiddenimports=["PySide6.QtMultimedia", "PySide6.QtSvg"],
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtQuick3D"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    console=False,
    icon=ICON,
)
coll = COLLECT(exe, a.binaries, a.datas, name=NAME)  # noqa: F821
if sys.platform == "darwin":
    app = BUNDLE(coll, name=f"{NAME}.app", icon=None, bundle_identifier="cc.raiw.gui")  # noqa: F821
