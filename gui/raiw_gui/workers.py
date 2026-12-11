"""Run blocking helpers off the UI thread, and stream long CLI jobs through QProcess."""

from __future__ import annotations

import os
import re
import subprocess
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QRunnable, QThreadPool, Signal

from raiw_gui.backend import child_env

if TYPE_CHECKING:
    from collections.abc import Callable

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self.fn = fn
        self.signals = _Signals()

    def run(self) -> None:
        try:
            result = self.fn()
        except Exception as exc:
            self.signals.failed.emit(str(exc) or exc.__class__.__name__)
        else:
            self.signals.done.emit(result)


_keep: set[_Task] = set()


def run_async(fn: Callable[[], Any], on_done: Callable[[Any], None], on_fail: Callable[[str], None]) -> None:
    task = _Task(fn)
    _keep.add(task)
    task.signals.done.connect(on_done)
    task.signals.failed.connect(on_fail)
    task.signals.done.connect(lambda _r: _keep.discard(task))
    task.signals.failed.connect(lambda _e: _keep.discard(task))
    task.setAutoDelete(False)
    QThreadPool.globalInstance().start(task)


class ProcessRunner(QObject):
    """One CLI run with live output. ``finished`` gives (exit_code, stdout_text, full_log)."""

    output = Signal(str)  # cleaned text chunk for the log
    progress = Signal(str)  # latest state of a redrawn progress bar (downloads, frames...)
    finished = Signal(int, str, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.proc: QProcess | None = None
        self._stdout = ""
        self._log = ""
        self._cancelled = False
        self._last_blank = False
        self._last_done = ""
        self._mid_line = False

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning

    def start(self, argv: list[str], cwd: str | None = None) -> None:
        self._stdout = ""
        self._log = ""
        self._cancelled = False
        self._last_blank = False
        self._last_done = ""
        self._mid_line = False
        proc = QProcess(self)
        env = QProcessEnvironment()
        for k, v in child_env().items():
            env.insert(k, v)
        proc.setProcessEnvironment(env)
        if cwd:
            proc.setWorkingDirectory(cwd)
        proc.readyReadStandardOutput.connect(self._read_out)
        proc.readyReadStandardError.connect(self._read_err)
        proc.finished.connect(self._done)
        proc.errorOccurred.connect(self._error)
        self.proc = proc
        proc.start(argv[0], argv[1:])

    def cancel(self) -> None:
        if not self.running or self.proc is None:
            return
        self._cancelled = True
        pid = self.proc.processId()
        if os.name == "nt" and pid:
            # uv starts a child python; end the whole tree.
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        else:
            self.proc.terminate()
            if not self.proc.waitForFinished(3000):
                self.proc.kill()

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def _split(self, raw: bytes) -> str:
        """Log text from a raw chunk. Progress bars (redrawn with \\r) go to ``progress`` instead.

        tqdm redraws a bar with ``\\r`` and clears it with ``\\r<spaces>\\r``; taking the last
        non-blank state keeps "model.safetensors: 45% 4.2G/9.3G" instead of an empty line.
        """
        text = _ANSI.sub("", bytes(raw).decode("utf-8", errors="replace"))
        out: list[str] = []
        latest: str | None = None
        pieces = text.split("\n")
        for i, piece in enumerate(pieces):
            end = "\n" if i < len(pieces) - 1 else ""
            if "\r" in piece:
                states = [seg.strip() for seg in piece.split("\r") if seg.strip()]
                if states:
                    latest = states[-1]
                    # Keep each finished bar once, on its own line.
                    if "100%" in latest and latest != self._last_done:
                        self._last_done = latest
                        out.append(("\n" if self._mid_line else "") + latest + "\n")
                        self._mid_line = False
                        self._last_blank = False
                continue
            blank = not piece.strip()
            if blank and self._last_blank and end:
                continue
            self._last_blank = blank
            out.append(piece + end)
            self._mid_line = not end and bool(piece)
        if latest:
            self.progress.emit(latest)
        return "".join(out)

    def _read_out(self) -> None:
        if self.proc is None:
            return
        text = self._split(self.proc.readAllStandardOutput().data())
        self._stdout += text
        self._log += text
        self.output.emit(text)

    def _read_err(self) -> None:
        if self.proc is None:
            return
        text = self._split(self.proc.readAllStandardError().data())
        # uv's own housekeeping chatter is noise for the user.
        text = "\n".join(
            ln for ln in text.split("\n") if "UV_NATIVE_TLS" not in ln and not ln.startswith(("Resolved ", "Audited "))
        )
        self._log += text
        self.output.emit(text)

    def _done(self, code: int, _status: QProcess.ExitStatus) -> None:
        if self.proc is not None:
            self._read_out()
            self._read_err()
        self.finished.emit(code if not self._cancelled else -2, self._stdout, self._log)
        self.proc = None

    def _error(self, err: QProcess.ProcessError) -> None:
        if err == QProcess.ProcessError.FailedToStart:
            self._log += "\nCould not start the remove-ai-watermarks tool. Check Settings.\n"
            self.output.emit("Could not start the remove-ai-watermarks tool. Check Settings.\n")
            self.finished.emit(-1, "", self._log)
            self.proc = None
