"""Main window: file queue, previews, task panel, job runner and log."""

from __future__ import annotations

import dataclasses
import html
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QImage,
    QKeySequence,
    QPixmap,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTabWidget,
    QTextBrowser,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from raiw_gui import __version__
from raiw_gui.backend import (
    BackendConfig,
    BackendError,
    Launcher,
    extract_json,
    load_live_schema,
    photo_gpu_problem,
    probe,
    resolve_launcher,
    work_dir,
)
from raiw_gui.dialogs import SettingsDialog, SourceDialog, WelcomeDialog
from raiw_gui.filelist import FileList
from raiw_gui.media import (
    IMAGE_EXTENSIONS,
    SOURCE_LABELS,
    STATUS_TEXT,
    VIDEO_EXTENSIONS,
    MediaItem,
    collect_paths,
    media_kind,
)
from raiw_gui.options import AllOptionsForm
from raiw_gui.plan import (
    CLEAN_LEVELS,
    FILL_BACKENDS,
    IMAGE_FORMATS,
    TASK_BY_KEY,
    TASKS,
    PlanError,
    Settings,
    build_job,
    command_path,
    inspect_args,
    interpret,
    wants_invisible,
)
from raiw_gui.schema import CliSchema, bundled_schema
from raiw_gui.video import VideoPanel
from raiw_gui.viewer import CompareView, ImageView, load_image
from raiw_gui.workers import ProcessRunner, run_async

TAB_ORIGINAL, TAB_RESULT, TAB_COMPARE, TAB_FINDINGS = range(4)
ERASE_HINT = (
    "Drag on the picture to mark areas to erase. Drag a box to move it; select it and press Delete to remove it."
)
MEDIA_FILTER = " ".join(f"*{e}" for e in (*sorted(IMAGE_EXTENSIONS), *sorted(VIDEO_EXTENSIONS)))


def _quote(args: list[str]) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline(args)
    return shlex.join(args)


def _section(title: str) -> tuple[QGroupBox, QVBoxLayout]:
    box = QGroupBox(title)
    lay = QVBoxLayout(box)
    lay.setSpacing(6)
    return box, lay


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setObjectName("hint")
    return label


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Remove AI Watermarks")
        self.setAcceptDrops(True)
        self.qs = QSettings("raiw-gui", "Remove AI Watermarks GUI")
        self.cfg = self._load_cfg()
        self.settings = self._load_settings()
        self.schema: CliSchema = bundled_schema()
        self.launcher: Launcher | None = None
        self.info: dict[str, Any] | None = None
        self.runner = ProcessRunner(self)
        self.runner.output.connect(self._append_log)
        self.runner.progress.connect(self._show_progress)
        self._download_noted = False
        self.runner.finished.connect(self._job_finished)
        self.queue: list[tuple[MediaItem, str]] = []
        self.current: tuple[MediaItem, str, Any] | None = None
        self.pending_process: list[MediaItem] = []
        self.batch_total = 0
        self.batch_done = 0
        self._stop_requested = False
        self._frames: dict[int, QImage] = {}  # video frame used for drawing erase boxes
        self._orig_cache: tuple[int, QImage | None] | None = None
        self._updating_ui = False

        self._build_toolbar()
        self._build_center()
        self._build_panel()
        self._build_log()
        self._build_status()

        splitter = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(6, 6, 0, 6)
        head = QLabel("Files")
        head.setObjectName("title")
        ll.addWidget(head)
        ll.addWidget(self.files, 1)
        splitter.addWidget(left)
        splitter.addWidget(self.center)
        splitter.addWidget(self.panel_scroll)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([290, 800, 400])
        self.setCentralWidget(splitter)
        self.splitter = splitter

        geo = self.qs.value("geometry")
        if isinstance(geo, QByteArray):
            self.restoreGeometry(geo)
        else:
            self.resize(1500, 900)
        state = self.qs.value("windowState")
        if isinstance(state, QByteArray):
            self.restoreState(state)

        self._apply_settings_to_ui()
        self._selection_changed()
        QTimer.singleShot(0, self._startup)

    # =========================================================================
    # Building the UI
    # =========================================================================
    def _build_toolbar(self) -> None:
        tb = QToolBar("Main")
        tb.setObjectName("main_toolbar")
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        tb.setMovable(False)
        self.addToolBar(tb)
        st = self.style()

        def act(
            text: str, icon: QStyle.StandardPixmap, slot: Any, shortcut: str | None = None, tip: str = ""
        ) -> QAction:
            a = QAction(st.standardIcon(icon), text, self)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.setToolTip(tip or text)
            tb.addAction(a)
            return a

        act("Add files", QStyle.StandardPixmap.SP_FileIcon, self._add_files, "Ctrl+O", "Add photos or videos (Ctrl+O)")
        act(
            "Add folder",
            QStyle.StandardPixmap.SP_DirIcon,
            self._add_folder,
            None,
            "Add every photo and video in a folder",
        )
        self.remove_act = act(
            "Remove",
            QStyle.StandardPixmap.SP_DialogDiscardButton,
            self._remove_selected,
            "Delete",
            "Remove the selected files from the list (files on disk are not touched)",
        )
        act("Clear", QStyle.StandardPixmap.SP_DialogResetButton, self._clear, None, "Clear the list")
        tb.addSeparator()
        self.inspect_act = act(
            "Inspect",
            QStyle.StandardPixmap.SP_FileDialogContentsView,
            self._inspect_clicked,
            "Ctrl+I",
            "See what AI marks the selected files carry (Ctrl+I)",
        )
        self.clean_act = act(
            "Clean selected",
            QStyle.StandardPixmap.SP_MediaPlay,
            lambda: self._process(selected=True),
            "Ctrl+Return",
            "Run the chosen task on the selected files (Ctrl+Enter)",
        )
        self.clean_all_act = act(
            "Clean all",
            QStyle.StandardPixmap.SP_MediaSeekForward,
            lambda: self._process(selected=False),
            "Ctrl+Shift+Return",
            "Run the chosen task on every file",
        )
        self.stop_act = act(
            "Stop", QStyle.StandardPixmap.SP_MediaStop, self._stop, "Esc", "Stop after cancelling the current file"
        )
        self.stop_act.setEnabled(False)
        tb.addSeparator()
        act(
            "Open result",
            QStyle.StandardPixmap.SP_DirOpenIcon,
            self._open_result_folder,
            None,
            "Show the selected file's result in its folder",
        )
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)
        act(
            "Settings",
            QStyle.StandardPixmap.SP_ComputerIcon,
            self._open_settings,
            "Ctrl+,",
            "Connection to the tool and installed features",
        )
        act("Help", QStyle.StandardPixmap.SP_DialogHelpButton, self._help, "F1")

    def _build_center(self) -> None:
        self.files = FileList()
        self.files.files_dropped.connect(lambda paths: self.add_paths([Path(p) for p in paths]))
        self.files.itemSelectionChanged.connect(self._selection_changed)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)

        # Original
        orig = QWidget()
        ol = QVBoxLayout(orig)
        ol.setContentsMargins(0, 0, 0, 0)
        self.erase_bar = QFrame()
        self.erase_bar.setObjectName("card")
        eb = QHBoxLayout(self.erase_bar)
        eb.setContentsMargins(10, 6, 10, 6)
        self.erase_hint = QLabel(ERASE_HINT)
        self.erase_hint.setWordWrap(True)
        self.erase_count = QLabel("0 boxes")
        self.erase_count.setObjectName("hint")
        clear = QPushButton("Clear boxes")
        clear.clicked.connect(lambda: self.orig_view.clear_regions())
        self.back_to_video = QPushButton("Back to video")
        self.back_to_video.clicked.connect(self._back_to_video)
        eb.addWidget(self.erase_hint, 1)
        eb.addWidget(self.erase_count)
        eb.addWidget(clear)
        eb.addWidget(self.back_to_video)
        ol.addWidget(self.erase_bar)
        self.orig_stack = QStackedWidget()
        self.orig_view = ImageView()
        self.orig_view.regions_changed.connect(self._regions_changed)
        self.orig_video = VideoPanel()
        self.orig_video.frame_captured.connect(self._frame_captured)
        self.orig_stack.addWidget(self.orig_view)
        self.orig_stack.addWidget(self.orig_video)
        ol.addWidget(self.orig_stack, 1)
        self.tabs.addTab(orig, "Original")

        # Result
        self.res_stack = QStackedWidget()
        self.res_view = ImageView()
        self.res_video = VideoPanel()
        self.res_stack.addWidget(self.res_view)
        self.res_stack.addWidget(self.res_video)
        self.tabs.addTab(self.res_stack, "Result")

        # Compare
        self.cmp_stack = QStackedWidget()
        self.cmp_view = CompareView()
        self.cmp_video = VideoPanel()
        self.cmp_stack.addWidget(self.cmp_view)
        self.cmp_stack.addWidget(self.cmp_video)
        self.tabs.addTab(self.cmp_stack, "Compare")

        # Findings
        self.findings = QTextBrowser()
        self.findings.setOpenExternalLinks(True)
        self.tabs.addTab(self.findings, "Findings")
        self.tabs.currentChanged.connect(lambda _i: self._load_tab_media())

        self.center = QWidget()
        cl = QVBoxLayout(self.center)
        cl.setContentsMargins(0, 6, 0, 0)
        self.item_title = QLabel("")
        self.item_title.setObjectName("title")
        self.item_sub = _hint("")
        cl.addWidget(self.item_title)
        cl.addWidget(self.item_sub)
        cl.addWidget(self.tabs, 1)

    def _build_panel(self) -> None:
        panel = QWidget()
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(4, 6, 10, 10)

        # ---- 1. source --------------------------------------------------------------
        box, lay = _section("1. Source")
        self.source_info = _hint("Select a file to see what was detected.")
        lay.addWidget(self.source_info)
        row = QHBoxLayout()
        row.addWidget(QLabel("Made with:"))
        self.source_combo = QComboBox()
        for key, label in SOURCE_LABELS.items():
            self.source_combo.addItem(label, key)
        self.source_combo.setToolTip(
            "Which AI generator made the selected file(s). Invisible-watermark removal only runs when this is known.",
        )
        self.source_combo.currentIndexChanged.connect(self._source_changed)
        row.addWidget(self.source_combo, 1)
        lay.addLayout(row)
        pl.addWidget(box)

        # ---- 2. task ------------------------------------------------------------------
        box, lay = _section("2. What do you want to do?")
        self.task_group = QButtonGroup(self)
        self.task_buttons: dict[str, QRadioButton] = {}
        for i, task in enumerate(TASKS):
            rb = QRadioButton(task.title)
            self.task_group.addButton(rb, i)
            self.task_buttons[task.key] = rb
            lay.addWidget(rb)
            d = _hint(task.description)
            d.setContentsMargins(22, 0, 0, 4)
            lay.addWidget(d)
        self.task_group.idToggled.connect(self._task_changed)
        pl.addWidget(box)

        # ---- 3. options -----------------------------------------------------------------
        box, lay = _section("3. Options")
        self.opt_box = box
        # thoroughness (photos, clean)
        self.level_label = QLabel("<b>Photos - how thorough</b>")
        lay.addWidget(self.level_label)
        self.level_group = QButtonGroup(self)
        self.level_buttons: dict[str, QRadioButton] = {}
        self.level_hints: dict[str, QLabel] = {}
        for i, (key, (title, desc)) in enumerate(CLEAN_LEVELS.items()):
            rb = QRadioButton(title)
            rb.setStyleSheet("font-weight: normal")
            self.level_group.addButton(rb, i)
            self.level_buttons[key] = rb
            lay.addWidget(rb)
            h = _hint(desc)
            h.setContentsMargins(22, 0, 0, 2)
            self.level_hints[key] = h
            lay.addWidget(h)
        self.level_group.idToggled.connect(self._options_changed)
        self.level_warn = QLabel()
        self.level_warn.setObjectName("warn")
        self.level_warn.setWordWrap(True)
        lay.addWidget(self.level_warn)
        # video invisible
        self.video_inv = QCheckBox("Videos: also remove invisible watermarks")
        self.video_inv.setToolTip(
            "Regenerates every frame (and scrubs the audio) to disrupt SynthID / Seedance watermarks. "
            "Slow; an NVIDIA GPU is strongly recommended. Only runs when the source is known.",
        )
        self.video_inv.toggled.connect(self._options_changed)
        lay.addWidget(self.video_inv)
        self.video_inv_hint = _hint("Regenerates every frame. Slow; GPU strongly recommended.")
        self.video_inv_hint.setContentsMargins(22, 0, 0, 2)
        lay.addWidget(self.video_inv_hint)
        # fill quality
        self.fill_row = QWidget()
        fr = QHBoxLayout(self.fill_row)
        fr.setContentsMargins(0, 4, 0, 0)
        fr.addWidget(QLabel("Fill quality:"))
        self.fill_combo = QComboBox()
        for key, label in FILL_BACKENDS.items():
            self.fill_combo.addItem(label, key)
        self.fill_combo.setToolTip(
            "How removed areas are filled in. Better fills need the migan or lama feature (see Settings).",
        )
        self.fill_combo.currentIndexChanged.connect(self._options_changed)
        fr.addWidget(self.fill_combo, 1)
        lay.addWidget(self.fill_row)
        self.keep_meta = QCheckBox("Keep AI metadata (remove only the mark)")
        self.keep_meta.toggled.connect(self._options_changed)
        lay.addWidget(self.keep_meta)
        # erase extras
        self.erase_opts = QWidget()
        el = QFormLayout(self.erase_opts)
        el.setContentsMargins(0, 4, 0, 0)
        self.regions_label = _hint("Draw boxes on the Original tab.")
        el.addRow(self.regions_label)
        self.frames_edit = QLineEdit()
        self.frames_edit.setPlaceholderText("all frames  (e.g. 0:120)")
        self.frames_edit.setToolTip("Videos only: erase only between these frame numbers (inclusive, START:END).")
        self.frames_edit.textChanged.connect(self._frames_changed)
        el.addRow("Video frames:", self.frames_edit)
        self.track_box = QCheckBox("Follow moving boxes in video")
        self.track_box.setToolTip("Track the boxes across frames when the thing you erase moves.")
        self.track_box.toggled.connect(self._options_changed)
        el.addRow(self.track_box)
        lay.addWidget(self.erase_opts)
        self.inspect_first = QCheckBox("Inspect each file before processing")
        self.inspect_first.setToolTip("Recommended: lets the tool choose the right settings for each file's source.")
        self.inspect_first.toggled.connect(self._options_changed)
        lay.addWidget(self.inspect_first)
        pl.addWidget(box)

        # ---- advanced -------------------------------------------------------------------------
        adv = QGroupBox()
        al = QVBoxLayout(adv)
        self.adv_toggle = QToolButton()
        self.adv_toggle.setText("All options (advanced)")
        self.adv_toggle.setCheckable(True)
        self.adv_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.adv_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.adv_toggle.setStyleSheet("QToolButton { border: none; font-weight: 600; }")
        self.adv_toggle.toggled.connect(self._toggle_adv)
        al.addWidget(self.adv_toggle)
        self.adv_body = QWidget()
        ab = QVBoxLayout(self.adv_body)
        ab.setContentsMargins(0, 0, 0, 0)
        kr = QHBoxLayout()
        kr.addWidget(QLabel("Options for:"))
        self.adv_kind = QComboBox()
        self.adv_kind.addItem("Photos", "image")
        self.adv_kind.addItem("Videos", "video")
        self.adv_kind.currentIndexChanged.connect(self._refresh_adv)
        kr.addWidget(self.adv_kind, 1)
        ab.addLayout(kr)
        self.adv_form = AllOptionsForm()
        self.adv_form.changed.connect(self._adv_changed)
        ab.addWidget(self.adv_form)
        self.adv_body.setVisible(False)
        al.addWidget(self.adv_body)
        pl.addWidget(adv)

        # ---- output -------------------------------------------------------------------------
        box, lay = _section("4. Save results")
        self.out_beside = QRadioButton("Next to the original")
        self.out_folder_rb = QRadioButton("In this folder:")
        for rb in (self.out_beside, self.out_folder_rb):
            rb.setStyleSheet("font-weight: normal")
            rb.toggled.connect(self._options_changed)
        lay.addWidget(self.out_beside)
        fr2 = QHBoxLayout()
        fr2.addWidget(self.out_folder_rb)
        self.out_folder = QLineEdit()
        self.out_folder.setPlaceholderText("choose a folder")
        self.out_folder.textChanged.connect(self._options_changed)
        browse = QToolButton()
        browse.setText("...")
        browse.clicked.connect(self._browse_out)
        fr2.addWidget(self.out_folder, 1)
        fr2.addWidget(browse)
        lay.addLayout(fr2)
        form = QFormLayout()
        self.suffix_edit = QLineEdit()
        self.suffix_edit.setToolTip("Added to the file name: photo.png -> photo_clean.png")
        self.suffix_edit.textChanged.connect(self._options_changed)
        form.addRow("Name suffix:", self.suffix_edit)
        self.format_combo = QComboBox()
        for key, label in IMAGE_FORMATS.items():
            self.format_combo.addItem(label, key)
        self.format_combo.setToolTip("Photo output format. Videos always keep their container.")
        self.format_combo.currentIndexChanged.connect(self._options_changed)
        form.addRow("Photo format:", self.format_combo)
        lay.addLayout(form)
        self.overwrite = QCheckBox("Replace earlier results with the same name")
        self.overwrite.setToolTip("Off: a number is added instead (photo_clean_2.png). Originals are never replaced.")
        self.overwrite.toggled.connect(self._options_changed)
        lay.addWidget(self.overwrite)
        pl.addWidget(box)

        # ---- command + go ---------------------------------------------------------------------------
        box, lay = _section("Command")
        cr = QHBoxLayout()
        self.cmd_preview = QLineEdit()
        self.cmd_preview.setObjectName("command")
        self.cmd_preview.setReadOnly(True)
        copy = QToolButton()
        copy.setText("Copy")
        copy.clicked.connect(
            lambda: (self.cmd_preview.selectAll(), self.cmd_preview.copy(), self.cmd_preview.deselect())
        )
        cr.addWidget(self.cmd_preview, 1)
        cr.addWidget(copy)
        lay.addLayout(cr)
        self.cmd_note = _hint("")
        lay.addWidget(self.cmd_note)
        pl.addWidget(box)

        go = QHBoxLayout()
        self.go_btn = QPushButton("Clean selected")
        self.go_btn.setObjectName("primary")
        self.go_btn.clicked.connect(lambda: self._process(selected=True))
        self.go_all_btn = QPushButton("Clean all")
        self.go_all_btn.clicked.connect(lambda: self._process(selected=False))
        go.addWidget(self.go_btn, 2)
        go.addWidget(self.go_all_btn, 1)
        pl.addLayout(go)
        pl.addStretch(1)

        self.panel_scroll = QScrollArea()
        self.panel_scroll.setWidgetResizable(True)
        self.panel_scroll.setWidget(panel)
        self.panel_scroll.setMinimumWidth(380)
        self.panel_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for combo in panel.findChildren(QComboBox):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(10)
        self.panel_scroll.setFrameShape(QFrame.Shape.NoFrame)

    def _build_log(self) -> None:
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(20000)
        dock = QDockWidget("Log", self)
        dock.setObjectName("log_dock")
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 0, 4, 4)
        lay.addWidget(self.log)
        row = QHBoxLayout()
        clear = QPushButton("Clear log")
        clear.clicked.connect(self.log.clear)
        row.addStretch(1)
        row.addWidget(clear)
        lay.addLayout(row)
        dock.setWidget(w)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
        self.log_dock = dock
        self.resizeDocks([dock], [180], Qt.Orientation.Vertical)

    def _build_status(self) -> None:
        sb = self.statusBar()
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(260)
        self.progress.setVisible(False)
        self.backend_label = QLabel("Connecting to the tool...")
        self.backend_label.setObjectName("hint")
        sb.addPermanentWidget(self.progress)
        sb.addPermanentWidget(self.backend_label)

    # =========================================================================
    # Settings persistence
    # =========================================================================
    def _load_cfg(self) -> BackendConfig:
        raw = self.qs.value("backend")
        cfg = BackendConfig()
        if isinstance(raw, str):
            try:
                data = json.loads(raw)
                cfg = BackendConfig(**{k: v for k, v in data.items() if k in BackendConfig.__dataclass_fields__})
            except (ValueError, TypeError):
                pass
        return cfg

    def _save_cfg(self) -> None:
        self.qs.setValue("backend", json.dumps(dataclasses.asdict(self.cfg)))

    def _load_settings(self) -> Settings:
        raw = self.qs.value("settings")
        s = Settings()
        if isinstance(raw, str):
            try:
                data = json.loads(raw)
                s = Settings(**{k: v for k, v in data.items() if k in Settings.__dataclass_fields__})
            except (ValueError, TypeError):
                pass
        if s.task not in TASK_BY_KEY:
            s.task = "clean"
        return s

    def _save_settings(self) -> None:
        self.qs.setValue("settings", json.dumps(dataclasses.asdict(self.settings)))

    def _apply_settings_to_ui(self) -> None:
        s = self.settings
        self._updating_ui = True
        self.task_buttons[s.task].setChecked(True)
        self.level_buttons.get(s.clean_level, self.level_buttons["lossless-fast"]).setChecked(True)
        self.video_inv.setChecked(s.video_invisible)
        self.fill_combo.setCurrentIndex(max(self.fill_combo.findData(s.fill_backend), 0))
        self.keep_meta.setChecked(s.keep_metadata)
        self.track_box.setChecked(s.track)
        self.inspect_first.setChecked(s.inspect_first)
        (self.out_folder_rb if s.output_mode == "folder" else self.out_beside).setChecked(True)
        self.out_folder.setText(s.output_folder)
        self.suffix_edit.setText(s.suffix)
        self.format_combo.setCurrentIndex(max(self.format_combo.findData(s.image_format), 0))
        self.overwrite.setChecked(s.overwrite)
        self._updating_ui = False
        self._update_panel()

    def _read_settings_from_ui(self) -> None:
        s = self.settings
        for key, rb in self.task_buttons.items():
            if rb.isChecked():
                s.task = key
        for key, rb in self.level_buttons.items():
            if rb.isChecked():
                s.clean_level = key
        s.video_invisible = self.video_inv.isChecked()
        s.fill_backend = str(self.fill_combo.currentData())
        s.keep_metadata = self.keep_meta.isChecked()
        s.track = self.track_box.isChecked()
        s.inspect_first = self.inspect_first.isChecked()
        s.output_mode = "folder" if self.out_folder_rb.isChecked() else "beside"
        s.output_folder = self.out_folder.text().strip()
        s.suffix = self.suffix_edit.text()
        s.image_format = str(self.format_combo.currentData())
        s.overwrite = self.overwrite.isChecked()

    # =========================================================================
    # Backend connection
    # =========================================================================
    def _startup(self) -> None:
        if not self.qs.value("welcome_done", False, type=bool):
            dlg = WelcomeDialog(self)
            dlg.exec()
            if dlg.dont_show.isChecked():
                self.qs.setValue("welcome_done", True)
        self._connect_backend()

    def _connect_backend(self) -> None:
        try:
            self.launcher = resolve_launcher(self.cfg)
        except BackendError as exc:
            self.launcher = None
            self.backend_label.setText("Tool not found - open Settings")
            self._append_log(f"[setup] {exc}\n")
            self._update_buttons()
            return
        self.backend_label.setText("Preparing the tool (the first start can install packages)...")
        self._append_log(f"[setup] Using {self.launcher.description}\n")
        launcher = self.launcher
        self._update_buttons()
        run_async(lambda: probe(launcher), self._probe_done, self._probe_failed)

    def _probe_done(self, info: dict[str, Any]) -> None:
        self.info = info
        cuda = info.get("cuda") or {}
        gpu = f" | GPU: {cuda['name']}" if cuda.get("available") else ""
        self.backend_label.setText(f"remove-ai-watermarks {info.get('version') or '?'}{gpu}")
        self._update_panel()
        launcher = self.launcher
        if launcher is not None and launcher.python is not None:
            run_async(lambda: load_live_schema(launcher), self._schema_done, self._schema_failed)
        self._make_missing_thumbs()

    def _probe_failed(self, err: str) -> None:
        self.info = None
        self.backend_label.setText("Tool could not start - open Settings")
        self._append_log(f"[setup] Could not run the tool: {err}\n")

    def _schema_done(self, schema: CliSchema) -> None:
        self.schema = schema
        self._append_log(f"[setup] Read {len(schema.commands)} commands from remove-ai-watermarks {schema.version}.\n")
        self._refresh_adv()
        self._update_preview()

    def _schema_failed(self, err: str) -> None:
        self._append_log(f"[setup] Using the bundled option list ({err}).\n")

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.cfg, self)
        if dlg.exec():
            self.cfg = dlg.result_config()
            self._save_cfg()
            self._connect_backend()

    def _feature(self, *modules: str, cuda: bool = False) -> bool | None:
        """True/False when known, None when the tool could not be probed."""
        if not self.info or self.info.get("limited"):
            return None
        mods = self.info.get("modules", {})
        ok = all(mods.get(m) for m in modules)
        if cuda:
            ok = ok and bool((self.info.get("cuda") or {}).get("available"))
        return ok

    # =========================================================================
    # Files
    # =========================================================================
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        self.add_paths(paths)

    def _add_files(self) -> None:
        exts = MEDIA_FILTER
        start = str(self.qs.value("last_dir", str(Path.home())))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add photos or videos", start, f"Photos and videos ({exts});;All files (*)"
        )
        if paths:
            self.qs.setValue("last_dir", str(Path(paths[0]).parent))
            self.add_paths([Path(p) for p in paths])

    def _add_folder(self) -> None:
        start = str(self.qs.value("last_dir", str(Path.home())))
        folder = QFileDialog.getExistingDirectory(self, "Add a folder", start)
        if folder:
            self.qs.setValue("last_dir", folder)
            self.add_paths([Path(folder)])

    def add_paths(self, paths: list[Path]) -> None:
        existing = {i.path.resolve() for i in self.files.items()}
        files = collect_paths(paths)
        suffix = self.settings.suffix
        added = 0
        first = None
        for path in files:
            if path.resolve() in existing:
                continue
            if suffix and path.stem.endswith(suffix) and len(paths) > 1:
                continue  # skip earlier results when adding a whole folder
            kind = media_kind(path)
            if kind is None:
                continue
            item = MediaItem(path=path, kind=kind)
            row = self.files.add(item)
            existing.add(path.resolve())
            first = first or row
            added += 1
            self._make_thumb(item)
        skipped = len([p for p in paths if p.is_file() and not media_kind(p)])
        msg = f"Added {added} file(s)."
        if skipped:
            msg += f" {skipped} unsupported file(s) ignored."
        self.statusBar().showMessage(msg, 5000)
        if first is not None and not self.files.selectedItems():
            self.files.setCurrentItem(first)
        self._update_buttons()

    def _remove_selected(self) -> None:
        if self.runner.running:
            return
        for row in self.files.selectedItems():
            self.files.takeItem(self.files.row(row))
        self._selection_changed()

    def _clear(self) -> None:
        if self.runner.running:
            return
        self.files.clear()
        self._frames.clear()
        self._selection_changed()

    def _make_thumb(self, item: MediaItem) -> None:
        if item.kind == "image":
            path = item.path

            def load() -> QImage:
                from PySide6.QtGui import QImageReader

                reader = QImageReader(str(path))
                reader.setAutoTransform(True)
                size = reader.size()
                if size.isValid():
                    size.scale(112, 112, Qt.AspectRatioMode.KeepAspectRatio)
                    reader.setScaledSize(size)
                return reader.read()

            run_async(load, lambda img, it=item: self._thumb_ready(it, img), lambda _e: None)
        else:
            ffmpeg = (self.info or {}).get("ffmpeg")
            if not ffmpeg:
                return
            path = item.path

            def grab() -> QImage:
                proc = subprocess.run(
                    [
                        ffmpeg,
                        "-v",
                        "error",
                        "-ss",
                        "0.5",
                        "-i",
                        str(path),
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale=112:-2",
                        "-f",
                        "image2pipe",
                        "-vcodec",
                        "png",
                        "-",
                    ],
                    capture_output=True,
                    timeout=60,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    check=False,
                )
                img = QImage()
                img.loadFromData(proc.stdout)
                return img

            run_async(grab, lambda img, it=item: self._thumb_ready(it, img), lambda _e: None)

    def _make_missing_thumbs(self) -> None:
        for item in self.files.items():
            row = self.files.row_for(item)
            if item.kind == "video" and row is not None and row.icon().isNull():
                self._make_thumb(item)

    def _thumb_ready(self, item: MediaItem, img: QImage) -> None:
        if not img.isNull():
            self.files.set_thumb(item, QPixmap.fromImage(img))

    # =========================================================================
    # Selection and previews
    # =========================================================================
    def _current(self) -> MediaItem | None:
        row = self.files.currentItem()
        sel = self.files.selected()
        if row is not None and row.isSelected():
            return row.data(Qt.ItemDataRole.UserRole + 1)
        return sel[0] if sel else None

    def _selection_changed(self) -> None:
        item = self._current()
        self._release_videos()
        self._orig_cache = None
        if item is None:
            self.item_title.setText("No file selected")
            self.item_sub.setText("Add photos or videos to get started.")
            self.orig_stack.setCurrentIndex(0)
            self.orig_view.show_message("Drop photos or videos anywhere in this window")
            self.res_stack.setCurrentIndex(0)
            self.res_view.show_message("")
            self.cmp_stack.setCurrentIndex(0)
            self.cmp_view.set_images(None, None, "Process a file to compare the original with the result.")
            self.findings.setHtml("")
        else:
            self.item_title.setText(item.name)
            sub = f"{'Video' if item.kind == 'video' else 'Photo'} - {item.path.parent}"
            if item.message:
                sub += f"<br><b>{STATUS_TEXT.get(item.status, item.status)}:</b> {html.escape(item.message)}"
            self.item_sub.setText(sub)
            self._load_tab_media()
            self._show_findings(item)
            if self.adv_kind.currentData() != item.kind:
                self.adv_kind.blockSignals(True)
                self.adv_kind.setCurrentIndex(self.adv_kind.findData(item.kind))
                self.adv_kind.blockSignals(False)
        self._update_source_box()
        self._update_panel()
        self._update_buttons()

    def _release_videos(self) -> None:
        for panel in (self.orig_video, self.res_video, self.cmp_video):
            panel.release()

    def _original_image(self, item: MediaItem) -> QImage | None:
        if self._orig_cache and self._orig_cache[0] == item.id:
            return self._orig_cache[1]
        img = load_image(item.path) if item.kind == "image" else None
        self._orig_cache = (item.id, img)
        return img

    def _load_tab_media(self) -> None:
        item = self._current()
        if item is None:
            return
        tab = self.tabs.currentIndex()
        erase = self.settings.task == "erase"
        self._release_videos()
        result = item.output if item.output and item.output.exists() else None
        # Original
        if tab == TAB_ORIGINAL:
            if item.kind == "image":
                self.orig_stack.setCurrentWidget(self.orig_view)
                img = self._original_image(item)
                self.orig_view.set_image(img, "This format can't be previewed here, but it can still be processed.")
                self.orig_view.set_regions(item.regions)
                self.orig_view.set_drawing(erase)
            elif erase and item.id in self._frames:
                self.orig_stack.setCurrentWidget(self.orig_view)
                self.orig_view.set_image(self._frames[item.id])
                self.orig_view.set_regions(item.regions)
                self.orig_view.set_drawing(True)
            else:
                self.orig_stack.setCurrentWidget(self.orig_video)
                self.orig_video.set_grab_enabled(erase)
                self.orig_video.load(item.path)
                self.orig_view.set_drawing(False)
        self.erase_bar.setVisible(erase and tab == TAB_ORIGINAL)
        showing_frame = item.kind == "video" and self.orig_stack.currentWidget() is self.orig_view
        self.back_to_video.setVisible(showing_frame)
        self.erase_hint.setText(
            "Pause on a frame that shows the mark and press 'Use this frame to draw boxes'."
            if item.kind == "video" and not showing_frame
            else ERASE_HINT,
        )
        self.erase_count.setText(f"{len(item.regions)} box(es)")
        # Result
        if tab == TAB_RESULT:
            if item.kind == "image":
                self.res_stack.setCurrentWidget(self.res_view)
                if result:
                    self.res_view.set_image(load_image(result), "The result can't be previewed here.")
                else:
                    self.res_view.show_message("No result yet. Press Clean.")
            else:
                self.res_stack.setCurrentWidget(self.res_video)
                self.res_video.load(result)
        # Compare
        if tab == TAB_COMPARE:
            if item.kind == "image":
                self.cmp_stack.setCurrentWidget(self.cmp_view)
                before = self._original_image(item)
                after = load_image(result) if result else None
                msg = "No result yet. Press Clean." if not result else "Preview not available for this format."
                self.cmp_view.set_images(before, after, msg)
            else:
                self.cmp_stack.setCurrentWidget(self.cmp_video)
                self.cmp_video.load(item.path, result)

    def _show_findings(self, item: MediaItem) -> None:
        if item.report is None:
            self.findings.setHtml(
                "<h3>Not inspected yet</h3><p>Press <b>Inspect</b> to see which AI marks this file carries. "
                "Nothing is changed.</p>",
            )
            return
        r = item.report
        verdict = r.get("is_ai_generated")
        color = "#e5484d" if verdict else ("#2fa86b" if verdict is False else "#8a8f98")
        verdict_text = "AI-generated" if verdict else ("No AI signal found" if verdict is False else "Unknown")
        kind = str(r.get("ai_source_kind") or "")
        if verdict and kind and kind != "generated":
            verdict_text += f" ({html.escape(kind)})"
        parts = [
            f"<h3 style='color:{color}'>{verdict_text}</h3>",
            f"<p><b>Source:</b> {html.escape(str(r.get('platform') or 'unknown'))}"
            f" &nbsp; <b>Confidence:</b> {html.escape(str(r.get('confidence') or '-'))}</p>",
        ]
        found = item.findings()
        if found:
            parts.append("<h4>Found</h4><ul>" + "".join(f"<li>{html.escape(f)}</li>" for f in found) + "</ul>")
        else:
            parts.append("<p>No watermark or provenance marker was found.</p>")
        c2pa = r.get("c2pa_validation")
        if isinstance(c2pa, dict):
            parts.append(
                "<p><b>C2PA check:</b> "
                + ", ".join(
                    f"{k.replace('_', ' ')}: {html.escape(str(c2pa.get(k)))}"
                    for k in ("integrity", "signature", "signer_trust", "signer_validity")
                    if c2pa.get(k)
                )
                + "</p>",
            )
        if r.get("recommended_recipe"):
            parts.append(f"<p><b>Tool's suggestion:</b> <code>{html.escape(str(r['recommended_recipe']))}</code></p>")
        caveats = r.get("caveats") or []
        if caveats:
            parts.append(
                "<h4>Good to know</h4><ul>" + "".join(f"<li>{html.escape(str(c))}</li>" for c in caveats) + "</ul>"
            )
        parts.append(
            "<p style='color:#8a8f98'>A file with no signal is reported as unknown, not clean: some watermarks "
            "(such as SynthID) have no local decoder.</p>",
        )
        parts.append("<h4>Full report</h4><pre>" + html.escape(json.dumps(r, indent=2)) + "</pre>")
        self.findings.setHtml("".join(parts))

    def _update_source_box(self) -> None:
        items = self.files.selected()
        self._updating_ui = True
        self.source_combo.setEnabled(bool(items))
        if not items:
            self.source_info.setText("Select a file to see what was detected.")
            self.source_combo.setCurrentIndex(0)
        else:
            sources = {i.source for i in items}
            key = sources.pop() if len(sources) == 1 else "auto"
            self.source_combo.setCurrentIndex(max(self.source_combo.findData(key), 0))
            if len(items) == 1:
                it = items[0]
                if it.report is None:
                    txt = "Not inspected yet. Press <b>Inspect</b>, or choose the source below if you know it."
                elif it.detected_vendor and it.detected_vendor != "other":
                    txt = f"Detected: <b>{html.escape(it.detected_platform or SOURCE_LABELS[it.detected_vendor])}</b>"
                elif it.detected_vendor == "other":
                    txt = f"Detected an AI mark: <b>{html.escape(it.detected_platform or 'generator unclear')}</b>"
                else:
                    txt = (
                        "<span style='color:#d9822b'>No source detected.</span> "
                        "If you know which AI made it, choose it below."
                    )
            else:
                txt = f"{len(items)} files selected. A choice here applies to all of them."
            self.source_info.setText(txt)
        self._updating_ui = False

    def _source_changed(self) -> None:
        if self._updating_ui:
            return
        key = str(self.source_combo.currentData())
        for item in self.files.selected():
            item.source = key
            self.files.refresh(item)
        self._update_preview()

    # =========================================================================
    # Panel state
    # =========================================================================
    def _task_changed(self, _id: int, checked: bool) -> None:
        if checked and not self._updating_ui:
            self._options_changed()
            self._load_tab_media()

    def _options_changed(self, *_args: object) -> None:
        if self._updating_ui:
            return
        self._read_settings_from_ui()
        self._save_settings()
        self._update_panel()

    def _update_panel(self) -> None:
        s = self.settings
        task = s.task
        clean = task == "clean"
        for w in (self.level_label, *self.level_buttons.values(), *self.level_hints.values(), self.level_warn):
            w.setVisible(clean)
        self.video_inv.setVisible(clean)
        self.video_inv_hint.setVisible(clean)
        self.fill_row.setVisible(task in ("clean", "visible", "erase"))
        self.keep_meta.setVisible(task in ("visible", "erase"))
        self.erase_opts.setVisible(task == "erase")
        self.opt_box.setVisible(True)

        problem = photo_gpu_problem(self.info)
        photo_inv = False if problem else self._feature("diffsynth", "torch", cuda=True)
        video_inv = self._feature("diffusers", "torch")
        warn = ""
        for key in ("balanced", "deep-clean"):
            self.level_buttons[key].setEnabled(photo_inv is not False)
            self.level_buttons[key].setToolTip(problem or "")
        if photo_inv is False:
            warn = (
                problem or "Balanced and Deep clean need an NVIDIA GPU."
            ) + " Quick still removes visible marks and AI metadata."
            if s.clean_level != "lossless-fast":
                self._updating_ui = True
                self.level_buttons["lossless-fast"].setChecked(True)
                self._updating_ui = False
                s.clean_level = "lossless-fast"
        self.level_warn.setText(warn)
        self.level_warn.setVisible(clean and bool(warn))
        self.video_inv.setEnabled(video_inv is not False)
        if video_inv is False:
            self.video_inv_hint.setText("Needs the 'diffusion' feature (Settings). Slow; GPU strongly recommended.")
            if self.video_inv.isChecked():
                self._updating_ui = True
                self.video_inv.setChecked(False)
                self._updating_ui = False
                s.video_invisible = False
        else:
            self.video_inv_hint.setText("Regenerates every frame. Slow; GPU strongly recommended.")
        fills = {"migan": self._feature("onnxruntime"), "lama": self._feature("onnxruntime")}
        for key, ok in fills.items():
            idx = self.fill_combo.findData(key)
            label = FILL_BACKENDS[key] + ("  - not installed" if ok is False else "")
            self.fill_combo.setItemText(idx, label)
        item = self._current()
        if item is not None:
            self.regions_label.setText(
                f"{len(item.regions)} box(es) drawn on {item.name}. Each file has its own boxes."
                if item.regions
                else "Draw boxes on the Original tab. Each file has its own boxes.",
            )
            self.frames_edit.blockSignals(True)
            self.frames_edit.setText(item.frames)
            self.frames_edit.setEnabled(item.kind == "video")
            self.frames_edit.blockSignals(False)
        self._refresh_adv()
        self._update_preview()

    def _update_buttons(self) -> None:
        busy = self.runner.running or bool(self.queue)
        has = self.files.count() > 0
        sel = bool(self.files.selectedItems())
        ready = self.launcher is not None
        self.inspect_act.setEnabled(has and not busy and ready)
        self.clean_act.setEnabled(sel and not busy and ready)
        self.clean_all_act.setEnabled(has and not busy and ready)
        self.go_btn.setEnabled(sel and not busy and ready)
        self.go_all_btn.setEnabled(has and not busy and ready)
        self.stop_act.setEnabled(busy)
        self.remove_act.setEnabled(not busy)
        title = TASK_BY_KEY[self.settings.task].title.split(" (")[0]
        self.go_btn.setText("Run on selected" if self.settings.task != "clean" else "Clean selected")
        self.go_btn.setToolTip(f"{title} - selected files")

    def _toggle_adv(self, on: bool) -> None:
        self.adv_toggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.adv_body.setVisible(on)
        self._refresh_adv()

    def _adv_kind(self) -> str:
        return str(self.adv_kind.currentData())

    def _refresh_adv(self) -> None:
        if not self.adv_body.isVisible():
            return
        dummy = MediaItem(path=Path("x.png" if self._adv_kind() == "image" else "x.mp4"), kind=self._adv_kind())
        path = command_path(dummy, self.settings.task)
        cmd = self.schema.get(*path)
        self.adv_form.set_command(cmd, self.settings.overrides.get(" ".join(path), {}))

    def _adv_changed(self, values: dict[str, Any]) -> None:
        dummy = MediaItem(path=Path("x.png" if self._adv_kind() == "image" else "x.mp4"), kind=self._adv_kind())
        key = " ".join(command_path(dummy, self.settings.task))
        if values:
            self.settings.overrides[key] = values
        else:
            self.settings.overrides.pop(key, None)
        self._save_settings()
        self._update_preview()

    def _update_preview(self) -> None:
        item = self._current()
        if item is None:
            item = MediaItem(path=Path("photo.png"), kind="image")
        try:
            job = build_job(item, self.settings, self.schema)
        except PlanError as exc:
            self.cmd_preview.setText("")
            self.cmd_note.setText(f"<span style='color:#d9822b'>{html.escape(str(exc))}</span>")
            self._update_buttons()
            return
        self.cmd_preview.setText(_quote(["remove-ai-watermarks", *job.args]))
        self.cmd_preview.setCursorPosition(0)
        notes = list(job.notes)
        if wants_invisible(item, self.settings) and item.report is None and item.source == "auto":
            notes.append("The source is checked by Inspect first; if it can't be found you'll be asked.")
        if item.kind == "image" and wants_invisible(item, self.settings):
            gpu_problem = photo_gpu_problem(self.info)
            if gpu_problem:
                notes.append(gpu_problem)
        if self.settings.overrides:
            n = sum(len(v) for v in self.settings.overrides.values())
            notes.append(f"{n} advanced option(s) set.")
        self.cmd_note.setText(html.escape(" ".join(notes)))
        self._update_buttons()

    def _browse_out(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Save results in")
        if folder:
            self.out_folder.setText(folder)
            self.out_folder_rb.setChecked(True)

    # ---- erase boxes ----------------------------------------------------------------
    def _regions_changed(self, regions: list[tuple[int, int, int, int]]) -> None:
        item = self._current()
        if item is None:
            return
        item.regions = list(regions)
        self.erase_count.setText(f"{len(regions)} box(es)")
        self._update_panel()

    def _frame_captured(self, image: QImage, frame_no: int) -> None:
        item = self._current()
        if item is None:
            return
        self._frames[item.id] = image
        self.orig_video.release()
        self.orig_stack.setCurrentWidget(self.orig_view)
        self.orig_view.set_image(image)
        self.orig_view.set_regions(item.regions)
        self.orig_view.set_drawing(True)
        self.back_to_video.setVisible(True)
        self.erase_hint.setText(
            f"Frame {frame_no}: drag on the picture to mark areas to erase. Boxes apply to the whole clip "
            "(or the frame range in Options).",
        )

    def _back_to_video(self) -> None:
        item = self._current()
        if item is not None:
            self._frames.pop(item.id, None)
        self._load_tab_media()

    def _frames_changed(self, text: str) -> None:
        item = self._current()
        if item is not None:
            item.frames = text
            self._update_preview()

    # =========================================================================
    # Jobs
    # =========================================================================
    def _targets(self, *, selected: bool) -> list[MediaItem]:
        return self.files.selected() if selected else self.files.items()

    def _inspect_clicked(self) -> None:
        items = self.files.selected() or self.files.items()
        if not items or self.launcher is None:
            return
        self._begin([(i, "inspect") for i in items], [])

    def _process(self, *, selected: bool) -> None:
        if self.launcher is None:
            self._open_settings()
            return
        items = self._targets(selected=selected)
        if not items:
            return
        s = self.settings
        if s.output_mode == "folder" and not s.output_folder:
            QMessageBox.warning(self, "Choose a folder", "Choose the folder where results should be saved.")
            return
        if s.task == "erase":
            missing = [i.name for i in items if not i.regions]
            if missing:
                QMessageBox.information(
                    self,
                    "Draw what to erase",
                    "Draw at least one box on the Original tab for:\n\n" + "\n".join(missing[:12]),
                )
                return
        inspect = [(i, "inspect") for i in items if s.inspect_first and i.report is None]
        self._begin(inspect, items)

    def _begin(self, queue: list[tuple[MediaItem, str]], then_process: list[MediaItem]) -> None:
        self.queue = list(queue)
        self.pending_process = list(then_process)
        self.batch_total = len(queue) + len(then_process)
        self.batch_done = 0
        self._stop_requested = False
        self.progress.setVisible(True)
        self.progress.setRange(0, max(self.batch_total, 1))
        self.progress.setValue(0)
        for item, _phase in queue:
            item.status = "queued"
            self.files.refresh(item)
        for item in then_process:
            item.status = "queued"
            self.files.refresh(item)
        self._release_videos()
        self._update_buttons()
        self._next()

    def _next(self) -> None:
        if self._stop_requested:
            self._finish_batch("Stopped.")
            return
        if not self.queue and self.pending_process:
            items = self.pending_process
            self.pending_process = []
            if not self._ask_sources(items):
                for item in items:
                    item.status = "inspected" if item.report else "new"
                    self.files.refresh(item)
                self._finish_batch("Cancelled.")
                return
            self.queue = [(i, "process") for i in items]
        if not self.queue:
            self._finish_batch("Finished.")
            return
        item, phase = self.queue.pop(0)
        if self.launcher is None:
            self._finish_batch("The tool is not connected.")
            return
        if phase == "inspect":
            args = inspect_args(item)
            item.status = "inspecting"
            output = None
        else:
            try:
                job = build_job(item, self.settings, self.schema)
            except PlanError as exc:
                item.status = "skipped"
                item.message = str(exc)
                self._append_log(f"\n=== {item.name}: skipped - {exc}\n")
                self.files.refresh(item)
                self._step_done(item)
                return
            args = job.args
            output = job
            item.status = "running"
            item.command = ["remove-ai-watermarks", *args]
            if job.output is not None:
                job.output.parent.mkdir(parents=True, exist_ok=True)
        self.files.refresh(item)
        self.current = (item, phase, output)
        verb = "Inspecting" if phase == "inspect" else "Processing"
        self.statusBar().showMessage(f"{verb} {item.name} ({self.batch_done + 1} of {self.batch_total})...")
        self._append_log(f"\n=== {verb} {item.name}\n$ {_quote(['remove-ai-watermarks', *args])}\n")
        # uv mode must run in the repository; otherwise use a scratch folder outside it.
        self.runner.start(self.launcher.command(args), cwd=self.launcher.cwd or work_dir())
        self._update_buttons()

    def _show_progress(self, text: str) -> None:
        """Live progress (model downloads, frames) in the status bar; a one-time note in the log."""
        name = self.current[0].name if self.current else ""
        self.statusBar().showMessage(f"{name}: {text}" if name else text)
        low = text.lower()
        if not self._download_noted and ("fetching" in low or "download" in low or ".safetensors" in low):
            self._download_noted = True
            self._append_log(
                "\n[gui] Downloading AI model files. This happens once per model and can be tens of GB, so it can "
                "take a long time. Live progress is shown in the status bar at the bottom of the window.\n",
            )

    def _ask_sources(self, items: list[MediaItem]) -> bool:
        need = [
            i for i in items if i.source == "auto" and i.detected_vendor is None and wants_invisible(i, self.settings)
        ]
        if not need:
            return True
        dlg = SourceDialog(need, self)
        if not dlg.exec():
            return False
        dlg.apply()
        for item in need:
            self.files.refresh(item)
        self._update_source_box()
        return True

    def _job_finished(self, code: int, stdout: str, log: str) -> None:
        if self.current is None:
            return
        item, phase, job = self.current
        self.current = None
        if code == -2:
            item.status = "cancelled"
            item.message = "Stopped by you."
        elif phase == "inspect":
            report = extract_json(stdout)
            if report is not None:
                item.report = report
                item.status = "inspected"
                item.message = ""
            else:
                item.status = "failed"
                item.message = "Inspect failed - see the log."
        else:
            out = job.output if job is not None else None
            status, message = interpret(code, out, log)
            item.status = status
            notes = " ".join(job.notes) if job is not None else ""
            item.message = f"{message} {notes}".strip()
            item.log = log
            if out is not None and out.exists():
                item.output = out
            self._append_log(f"--> {STATUS_TEXT.get(status, status)}: {item.message}\n")
        self.files.refresh(item)
        self._step_done(item)

    def _step_done(self, item: MediaItem) -> None:
        self.batch_done += 1
        self.progress.setValue(self.batch_done)
        if item is self._current():
            self._show_findings(item)
            self._update_source_box()
            if item.status in ("done", "partial") and self.tabs.currentIndex() != TAB_COMPARE:
                self.tabs.setCurrentIndex(TAB_COMPARE)
            self._selection_changed()
        QTimer.singleShot(0, self._next)

    def _finish_batch(self, text: str) -> None:
        self.queue = []
        self.pending_process = []
        self.current = None
        self.progress.setVisible(False)
        counts: dict[str, int] = {}
        for item in self.files.items():
            if item.status in ("queued", "running", "inspecting"):
                item.status = "inspected" if item.report else "new"
                self.files.refresh(item)
            counts[item.status] = counts.get(item.status, 0) + 1
        summary = ", ".join(f"{n} {STATUS_TEXT.get(k, k).lower()}" for k, n in counts.items())
        self.statusBar().showMessage(f"{text} {summary}", 15000)
        self._update_buttons()
        self._selection_changed()

    def _stop(self) -> None:
        self._stop_requested = True
        self.queue = []
        self.pending_process = []
        if self.runner.running:
            self.runner.cancel()
        else:
            self._finish_batch("Stopped.")

    # =========================================================================
    # Misc
    # =========================================================================
    def _append_log(self, text: str) -> None:
        if not text:
            return
        cursor = self.log.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.log.setTextCursor(cursor)
        self.log.insertPlainText(text)
        self.log.ensureCursorVisible()

    def _open_result_folder(self) -> None:
        item = self._current()
        if item is None:
            return
        target = item.output if item.output and item.output.exists() else item.path
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(target)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.parent)))

    def _help(self) -> None:
        QMessageBox.about(
            self,
            "Help",
            f"<h3>Remove AI Watermarks GUI {__version__}</h3>"
            "<ol>"
            "<li><b>Add</b> photos or videos (drag them in, or use Add files / Add folder).</li>"
            "<li><b>Inspect</b> shows what each file carries: C2PA credentials, AI metadata, visible logos, "
            "invisible-watermark hints. Nothing is changed.</li>"
            "<li>Pick a <b>task</b> on the right. <i>Clean everything</i> is the usual choice.</li>"
            "<li>Press <b>Clean</b>. Results are saved as new files (originals are never changed). "
            "Use the <b>Compare</b> tab to drag the slider between before and after.</li>"
            "</ol>"
            "<p><b>Statuses:</b> Cleaned = done. Nothing to remove = no supported mark was found, no file was "
            "written. Partly done = a result was written but a step could not run (see the log).</p>"
            "<p><b>Invisible watermarks</b> (SynthID and similar) are removed by regenerating pixels. For photos this "
            "needs an NVIDIA GPU and the qwen-zimage feature; it only runs when the file's source is known.</p>"
            "<p>Every action runs the <code>remove-ai-watermarks</code> command shown under <b>Command</b>; "
            "<b>All options</b> exposes every flag of that command. Full reference: docs/cli.md in the repository.</p>"
            "<p>Shortcuts: Ctrl+O add, Ctrl+I inspect, Ctrl+Enter clean selected, Esc stop, Del remove from list.</p>",
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.runner.running:
            answer = QMessageBox.question(self, "Stop processing?", "A file is still being processed. Stop and quit?")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self._stop_requested = True
            self.queue = []
            self.runner.cancel()
        self._read_settings_from_ui()
        self._save_settings()
        self.qs.setValue("geometry", self.saveGeometry())
        self.qs.setValue("windowState", self.saveState())
        self._release_videos()
        event.accept()
