"""Settings (how to reach the CLI, which extras), the first-run notice, and the source question."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from raiw_gui.backend import (
    EXTRAS,
    BackendConfig,
    BackendError,
    find_project_root,
    find_uv,
    gpu_install_command,
    is_outdated,
    photo_gpu_problem,
    probe,
    resolve_launcher,
)
from raiw_gui.media import SOURCE_LABELS, MediaItem
from raiw_gui.workers import ProcessRunner, run_async

FEATURES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("Inspect files (metadata, C2PA)", "always", ()),
    ("Visible marks and Erase (photos)", "visible", ("cv2",)),
    ("Better fills (MI-GAN / LaMa)", "migan or lama", ("onnxruntime", "huggingface_hub")),
    ("Video", "video", ("av",)),
    ("HEIC / HEIF / AVIF photos", "heif", ("pillow_heif",)),
    ("Invisible watermark removal - photos", "qwen-zimage + NVIDIA CUDA", ("diffsynth", "torch")),
    ("Invisible watermark removal - video", "diffusion", ("diffusers", "torch")),
    ("Video audio watermark check", "audio-detect", ("audioseal",)),
)


def feature_status(info: dict[str, Any]) -> list[tuple[str, bool | None, str]]:
    mods = info.get("modules", {})
    cuda = (info.get("cuda") or {}).get("available")
    rows: list[tuple[str, bool | None, str]] = []
    for label, extra, needed in FEATURES:
        if info.get("limited") and needed:
            rows.append((label, None, extra))
            continue
        ok = all(mods.get(m) for m in needed)
        if "CUDA" in extra:
            ok = ok and bool(cuda)
        rows.append((label, ok, extra))
    return rows


class SettingsDialog(QDialog):
    def __init__(self, cfg: BackendConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings - connect to remove-ai-watermarks")
        self.resize(760, 720)
        self.cfg = BackendConfig(cfg.mode, cfg.project_root, list(cfg.extras), cfg.custom_command)
        self.runner = ProcessRunner(self)
        self.runner.output.connect(self._log_text)
        self.runner.finished.connect(self._install_done)

        body = QWidget()
        lay = QVBoxLayout(body)

        # ---- where is the CLI -----------------------------------------------------
        where = QGroupBox("How the GUI runs the tool")
        wl = QVBoxLayout(where)
        self.modes = QButtonGroup(self)
        found = find_project_root()
        texts = {
            "auto": "Automatic (recommended)",
            "uv": "uv project - run the repository with uv",
            "path": "Installed command on PATH (uv tool install / pipx / pip)",
            "custom": "Custom command",
        }
        for i, (key, text) in enumerate(texts.items()):
            rb = QRadioButton(text)
            rb.setProperty("key", key)
            self.modes.addButton(rb, i)
            wl.addWidget(rb)
            if key == self.cfg.mode:
                rb.setChecked(True)
        self.modes.buttonToggled.connect(self._mode_changed)

        form = QFormLayout()
        root_row = QHBoxLayout()
        self.root_edit = QLineEdit(self.cfg.project_root)
        self.root_edit.setPlaceholderText(str(found) if found else "Folder that contains pyproject.toml")
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse_root)
        root_row.addWidget(self.root_edit, 1)
        root_row.addWidget(browse)
        form.addRow("Repository folder", root_row)
        self.custom_edit = QLineEdit(self.cfg.custom_command)
        self.custom_edit.setPlaceholderText('e.g. "C:\\tools\\raiw\\.venv\\Scripts\\remove-ai-watermarks.exe"')
        form.addRow("Custom command", self.custom_edit)
        wl.addLayout(form)
        uv = find_uv()
        status = QLabel(
            f"uv: {uv or 'not found - install from https://docs.astral.sh/uv/'}<br>"
            f"Repository detected: {found or 'no'}",
        )
        status.setObjectName("hint")
        status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        wl.addWidget(status)
        lay.addWidget(where)

        # ---- check ------------------------------------------------------------------------
        check = QGroupBox("Check")
        cl = QVBoxLayout(check)
        buttons = QHBoxLayout()
        self.test_btn = QPushButton("Test connection")
        self.test_btn.clicked.connect(self._test)
        self.install_btn = QPushButton("Install now")
        self.install_btn.clicked.connect(self._install)
        self.gpu_btn = QPushButton("Install with NVIDIA GPU support")
        self.gpu_btn.setToolTip(
            "Installs the tool as a command with uv, letting uv pick the PyTorch build that matches your NVIDIA "
            "driver, and adds the qwen-zimage feature (Balanced / Deep clean for photos). Large download (several GB).",
        )
        self.gpu_btn.clicked.connect(self._install_gpu)
        buttons.addWidget(self.test_btn)
        buttons.addWidget(self.install_btn)
        buttons.addWidget(self.gpu_btn)
        buttons.addStretch(1)
        cl.addLayout(buttons)
        self.summary = QLabel("Press Test connection to see what is installed.")
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        cl.addWidget(self.summary)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Feature", "Available", "Install"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(220)
        cl.addWidget(self.table)
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setVisible(False)
        self.log.setMinimumHeight(140)
        cl.addWidget(self.log)
        lay.addWidget(check)

        # ---- extras ---------------------------------------------------------------------
        extras = QGroupBox("Features to install (uv project only)")
        grid = QGridLayout(extras)
        self.extra_boxes: dict[str, QCheckBox] = {}
        for row, (name, desc) in enumerate(EXTRAS.items()):
            box = QCheckBox(name)
            box.setChecked(name in self.cfg.extras)
            d = QLabel(desc)
            d.setWordWrap(True)
            d.setObjectName("hint")
            grid.addWidget(box, row, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(d, row, 1)
            self.extra_boxes[name] = box
        grid.setColumnStretch(1, 1)
        note = QLabel(
            "Checked features are installed automatically the first time a job runs, or right away with "
            "<b>Install now</b>. GPU features need an NVIDIA card and a CUDA build of PyTorch "
            "(see docs/installation.md).",
        )
        note.setWordWrap(True)
        grid.addWidget(note, len(EXTRAS), 0, 1, 2)
        lay.addWidget(extras)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        outer = QVBoxLayout(self)
        outer.addWidget(scroll, 1)
        outer.addWidget(bb)
        self._mode_changed()
        QTimer.singleShot(0, self._test)

    def _mode(self) -> str:
        btn = self.modes.checkedButton()
        return str(btn.property("key")) if btn else "auto"

    def _mode_changed(self, *_args: object) -> None:
        mode = self._mode()
        self.custom_edit.setEnabled(mode == "custom")
        self.root_edit.setEnabled(mode in ("auto", "uv"))
        self.install_btn.setEnabled(mode in ("auto", "uv"))

    def _browse_root(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Repository folder (contains pyproject.toml)")
        if chosen:
            self.root_edit.setText(chosen)

    def result_config(self) -> BackendConfig:
        return BackendConfig(
            mode=self._mode(),
            project_root=self.root_edit.text().strip(),
            extras=[n for n, b in self.extra_boxes.items() if b.isChecked()],
            custom_command=self.custom_edit.text().strip(),
        )

    def _test(self) -> None:
        try:
            launcher = resolve_launcher(self.result_config())
        except BackendError as exc:
            self.summary.setText(f"<span style='color:#e5484d'>{exc}</span>")
            return
        self.summary.setText(f"Checking {launcher.description} ... (the first run can take a few minutes)")
        self.test_btn.setEnabled(False)
        run_async(lambda: probe(launcher), self._show_probe, self._probe_failed)

    def _probe_failed(self, err: str) -> None:
        self.test_btn.setEnabled(True)
        self.summary.setText(f"<span style='color:#e5484d'>Could not run the tool: {err}</span>")

    def _show_probe(self, info: dict[str, Any]) -> None:
        self.test_btn.setEnabled(True)
        cuda = info.get("cuda") or {}
        driver = ", ".join(info.get("nvidia_driver") or []) or "no NVIDIA GPU found"
        if cuda.get("available"):
            gpu = f"{cuda.get('name')} - ready (PyTorch {cuda.get('torch')})"
        elif info.get("cuda"):
            gpu = f"{driver} - PyTorch {cuda.get('torch')} can't use it"
        else:
            gpu = f"{driver} - PyTorch not installed"
        problem = photo_gpu_problem(info)
        if is_outdated(info.get("version")):
            problem = (
                f"This install is an old version ({info.get('version')}) without the GUI's features. "
                "Press 'Install with NVIDIA GPU support' to replace it."
            )
        if problem:
            gpu += f"<br><span style='color:#d9822b'>{problem}</span>"
        self.summary.setText(
            f"<b>remove-ai-watermarks {info.get('version') or '?'}</b> &nbsp; Python {info.get('python', '?')}<br>"
            f"GPU: {gpu}<br>FFmpeg: {info.get('ffmpeg') or 'not found (install the video feature)'}",
        )
        rows = feature_status(info)
        self.table.setRowCount(len(rows))
        for r, (label, ok, extra) in enumerate(rows):
            self.table.setItem(r, 0, QTableWidgetItem(label))
            mark = "?" if ok is None else ("Yes" if ok else "No")
            item = QTableWidgetItem(mark)
            item.setForeground(
                Qt.GlobalColor.darkGreen if ok else (Qt.GlobalColor.gray if ok is None else Qt.GlobalColor.red)
            )
            self.table.setItem(r, 1, item)
            self.table.setItem(r, 2, QTableWidgetItem(extra))
        self.table.resizeColumnsToContents()

    def _install(self) -> None:
        cfg = self.result_config()
        root = Path(cfg.project_root) if cfg.project_root else find_project_root()
        uv = find_uv()
        if not uv or root is None:
            self.summary.setText("<span style='color:#e5484d'>Installing needs uv and the repository folder.</span>")
            return
        args = [uv, "sync", "--project", str(root), "--inexact"]
        for e in cfg.extras:
            args += ["--extra", e]
        self.log.clear()
        self.log.setVisible(True)
        self.log.appendPlainText("$ " + " ".join(args) + "\n")
        self.install_btn.setEnabled(False)
        self.runner.start(args, cwd=str(root))

    def _install_gpu(self) -> None:
        uv = find_uv()
        if not uv:
            self.summary.setText("<span style='color:#e5484d'>Installing needs uv.</span>")
            return
        answer = QMessageBox.question(
            self,
            "Install with NVIDIA GPU support",
            "This installs remove-ai-watermarks as a command (uv tool install) with the PyTorch build that matches "
            "your NVIDIA driver, plus the qwen-zimage feature for Balanced and Deep clean.<br><br>"
            "It downloads several GB and can take a while. The GUI then uses this install "
            "('Installed command on PATH'). The repository folder is not changed.<br><br>Continue?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        args = gpu_install_command(uv, self.result_config().extras)
        self._gpu_install = True
        self.log.clear()
        self.log.setVisible(True)
        self.log.appendPlainText("$ " + " ".join(args) + "\n")
        self.install_btn.setEnabled(False)
        self.gpu_btn.setEnabled(False)
        self.runner.start(args)

    def _log_text(self, text: str) -> None:
        self.log.insertPlainText(text)
        self.log.ensureCursorVisible()

    def _install_done(self, code: int, _out: str, _log: str) -> None:
        self.install_btn.setEnabled(True)
        self.gpu_btn.setEnabled(True)
        self.log.appendPlainText("\nDone." if code == 0 else f"\nInstall failed (exit {code}).")
        if code == 0 and getattr(self, "_gpu_install", False):
            for btn in self.modes.buttons():
                if btn.property("key") == "path":
                    btn.setChecked(True)
            self.log.appendPlainText("Switched to 'Installed command on PATH'. Press Save to use it.")
        self._gpu_install = False
        if code == 0:
            self._test()


class WelcomeDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Welcome")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        title = QLabel("Remove AI Watermarks")
        title.setObjectName("title")
        lay.addWidget(title)
        text = QLabel(
            "This app is a front end for the <b>remove-ai-watermarks</b> command-line tool.<br><br>"
            "<b>Intended use:</b> provenance marks on images and videos <i>you</i> generated or edited with AI tools, "
            "or correcting a false AI label. It does not remove stock-agency, marketplace or other marks that protect "
            "someone else's paid or copyrighted work.<br><br>"
            "Some places restrict removing AI labels from content you publish. You are responsible for checking the "
            "rules where you live and where you post (see docs/legal-and-safety.md).<br><br>"
            "<b>How it works:</b> drop files in, press <b>Inspect</b> to see what they carry, pick a task, and press "
            "<b>Clean</b>. Originals are never changed; results are saved as new files.",
        )
        text.setWordWrap(True)
        text.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(text)
        self.dont_show = QCheckBox("Don't show this again")
        lay.addWidget(self.dont_show)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Got it")
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)


class SourceDialog(QDialog):
    """Ask where files came from when Inspect could not tell and the job would remove invisible watermarks."""

    def __init__(self, items: list[MediaItem], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Where did these files come from?")
        self.setMinimumWidth(620)
        self.items = items
        lay = QVBoxLayout(self)
        intro = QLabel(
            "Inspect could not tell which AI generator made these files. Invisible-watermark removal only runs when "
            "the source is known. Choose the generator if you know it; with <b>I don't know</b>, only metadata and "
            "visible marks are removed.",
        )
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.boxes: list[QComboBox] = []
        for item in items:
            box = QComboBox()
            for key, label in SOURCE_LABELS.items():
                if key != "auto":
                    box.addItem(label, key)
            box.setCurrentIndex(box.findData("unknown"))
            form.addRow(item.name, box)
            self.boxes.append(box)
        lay.addLayout(form)
        if len(items) > 1:
            all_row = QHBoxLayout()
            all_box = QComboBox()
            for key, label in SOURCE_LABELS.items():
                if key != "auto":
                    all_box.addItem(label, key)
            all_box.setCurrentIndex(all_box.findData("unknown"))
            apply_all = QPushButton("Set for all")
            apply_all.clicked.connect(
                lambda: [b.setCurrentIndex(b.findData(all_box.currentData())) for b in self.boxes],
            )
            all_row.addWidget(QLabel("All files:"))
            all_row.addWidget(all_box, 1)
            all_row.addWidget(apply_all)
            lay.addLayout(all_row)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Continue")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def apply(self) -> None:
        for item, box in zip(self.items, self.boxes, strict=True):
            item.source = str(box.currentData())
