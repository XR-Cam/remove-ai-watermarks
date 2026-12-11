"""The "All options" form: one control per CLI option, generated from the command's definition.

Only options the user actually changes are recorded; everything left at
"Default" is not passed, so the CLI's own defaults apply.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Signal
from PySide6.QtGui import QDoubleValidator, QIntValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from raiw_gui.schema import Command, Param

# Options the GUI sets itself, from the preview, the file list, or the Output box.
MANAGED = frozenset({"output", "as_json", "json", "regions", "frames", "source", "directory"})
SECRET = frozenset({"hf_token"})


def _default_text(p: Param) -> str:
    if p.default is None:
        return "not set"
    if isinstance(p.default, bool):
        return "on" if p.default else "off"
    if isinstance(p.default, list | tuple):
        return ", ".join(map(str, p.default)) or "not set"
    return str(p.default)


def _help(p: Param) -> str:
    spell = " / ".join([*p.opts, *p.secondary])
    text = (p.help or "").strip()
    return f"<b>{spell}</b><br>{text}<br><i>Default: {_default_text(p)}</i>"


class _Field(QWidget):
    changed = Signal()

    def __init__(self, p: Param) -> None:
        super().__init__()
        self.p = p
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.widget: QWidget
        if p.is_toggle or (p.kind == "bool" and not p.flag):
            box = QComboBox()
            box.addItems([f"Default ({_default_text(p)})", "On", "Off"])
            box.currentIndexChanged.connect(self.changed)
            self.widget = box
        elif p.flag:
            check = QCheckBox("Enable")
            check.toggled.connect(self.changed)
            self.widget = check
        elif p.kind == "choice":
            box = QComboBox()
            box.addItem(f"Default ({_default_text(p)})", None)
            for c in p.choices:
                box.addItem(c, c)
            box.currentIndexChanged.connect(self.changed)
            self.widget = box
        else:
            edit = QLineEdit()
            if p.multiple:
                edit.setPlaceholderText(f"comma-separated  (default: {_default_text(p)})")
            else:
                edit.setPlaceholderText(f"default: {_default_text(p)}")
            if p.kind == "int" and not p.multiple:
                lo = int(p.min) if p.min is not None else -(2**31)
                hi = int(p.max) if p.max is not None else 2**31 - 1
                edit.setValidator(QIntValidator(lo, hi, edit))
            elif p.kind == "float":
                lo = float(p.min) if p.min is not None else -1e12
                hi = float(p.max) if p.max is not None else 1e12
                v = QDoubleValidator(lo, hi, 6, edit)
                v.setNotation(QDoubleValidator.Notation.StandardNotation)
                edit.setValidator(v)
            if p.name in SECRET:
                edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.textChanged.connect(self.changed)
            self.widget = edit
        lay.addWidget(self.widget, 1)
        if p.kind == "path" and isinstance(self.widget, QLineEdit):
            browse = QToolButton()
            browse.setText("...")
            browse.clicked.connect(self._browse)
            lay.addWidget(browse)
        self.setToolTip(_help(p))
        self.widget.setToolTip(_help(p))

    def _browse(self) -> None:
        if not isinstance(self.widget, QLineEdit):
            return
        if self.p.is_dir:
            chosen = QFileDialog.getExistingDirectory(self, self.p.label)
        else:
            chosen, _ = QFileDialog.getOpenFileName(self, self.p.label)
        if chosen:
            self.widget.setText(chosen)

    def value(self) -> tuple[bool, Any]:
        """(is_set, value)."""
        w = self.widget
        if isinstance(w, QComboBox):
            if self.p.is_toggle or (self.p.kind == "bool" and not self.p.flag):
                idx = w.currentIndex()
                return (idx != 0, idx == 1)
            data = w.currentData()
            return (data is not None, data)
        if isinstance(w, QCheckBox):
            return (w.isChecked(), True)
        if not isinstance(w, QLineEdit):
            return (False, None)
        text = w.text().strip()
        if not text:
            return (False, None)
        if self.p.multiple:
            parts = [t.strip() for t in text.split(",") if t.strip()]
            return (True, [self._convert(t) for t in parts])
        return (True, self._convert(text))

    def _convert(self, text: str) -> Any:
        try:
            if self.p.kind == "int":
                return int(text)
            if self.p.kind == "float":
                return float(text)
        except ValueError:
            return text
        return text

    def set_value(self, value: Any) -> None:
        w = self.widget
        w.blockSignals(True)
        if isinstance(w, QComboBox):
            if self.p.is_toggle or (self.p.kind == "bool" and not self.p.flag):
                w.setCurrentIndex(0 if value is None else (1 if value else 2))
            else:
                idx = w.findData(value)
                w.setCurrentIndex(max(idx, 0))
        elif isinstance(w, QCheckBox):
            w.setChecked(bool(value))
        elif isinstance(w, QLineEdit):
            if value is None:
                w.setText("")
            elif isinstance(value, list | tuple):
                w.setText(", ".join(map(str, value)))
            else:
                w.setText(str(value))
        w.blockSignals(False)


class AllOptionsForm(QWidget):
    """Every option of one command. Emits ``changed`` with the dict of options the user set."""

    changed = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._fields: list[_Field] = []
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(0, 0, 0, 0)
        self._title = QLabel()
        self._title.setWordWrap(True)
        self._title.setObjectName("hint")
        self._outer.addWidget(self._title)
        self._form_host = QWidget()
        self._form = QFormLayout(self._form_host)
        self._form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._outer.addWidget(self._form_host)
        reset = QPushButton("Reset all to defaults")
        reset.clicked.connect(self.reset)
        self._outer.addWidget(reset)

    def set_command(self, cmd: Command | None, values: dict[str, Any]) -> None:
        while self._form.rowCount():
            self._form.removeRow(0)
        self._fields.clear()
        if cmd is None:
            self._title.setText("This command is not available in the installed version.")
            return
        self._title.setText(
            f"<b>remove-ai-watermarks {' '.join(cmd.path)}</b> - {cmd.short}<br>"
            "Hover any option for its full description. Anything set here overrides the simple choices above.",
        )
        for p in cmd.options:
            if p.name in MANAGED:
                continue
            field = _Field(p)
            for combo in field.findChildren(QComboBox):
                combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
                combo.setMinimumContentsLength(8)
            if p.name in values:
                field.set_value(values[p.name])
            field.changed.connect(self._emit)
            label = QLabel(p.label)
            label.setToolTip(_help(p))
            self._form.addRow(label, field)
            self._fields.append(field)

    def values(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for f in self._fields:
            is_set, value = f.value()
            if is_set:
                out[f.p.name] = value
        return out

    def reset(self) -> None:
        for f in self._fields:
            f.set_value(None)
        self._emit()

    def _emit(self) -> None:
        self.changed.emit(self.values())
