"""Video playback, synchronized before/after playback, and frame capture for drawing erase boxes."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPaintEvent
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QStyle,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from pathlib import Path


def _fmt(ms: int) -> str:
    s = max(ms, 0) // 1000
    return f"{s // 60}:{s % 60:02d}"


class _Surface(QWidget):
    """Paints the latest decoded frame, letterboxed. Works on every graphics driver."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.image: QImage | None = None
        self.setMinimumSize(160, 90)

    def set_frame(self, frame: QVideoFrame) -> None:
        if frame.isValid():
            image = frame.toImage()
            if not image.isNull():
                self.image = image
                self.update()

    def clear(self) -> None:
        self.image = None
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#000000"))
        if self.image is None:
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        iw, ih = self.image.width(), self.image.height()
        scale = min(self.width() / iw, self.height() / ih)
        w, h = iw * scale, ih * scale
        painter.drawImage(QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h), self.image)


class _Screen(QWidget):
    """One player: a video surface with a caption."""

    def __init__(self, caption: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.8)
        self.player.setAudioOutput(self.audio)
        self.surface = _Surface(self)
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self.surface.set_frame)
        self.player.setVideoOutput(self.sink)
        self.caption = QLabel(caption)
        self.caption.setObjectName("hint")
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.surface, 1)
        lay.addWidget(self.caption)

    def load(self, path: Path | None) -> None:
        self.player.stop()
        self.surface.clear()
        self.player.setSource(QUrl.fromLocalFile(str(path)) if path else QUrl())

    def frame(self) -> QImage | None:
        image = self.surface.image
        return None if image is None or image.isNull() else image.copy()


class VideoPanel(QWidget):
    """Plays one clip, or two clips side by side in lockstep (compare mode)."""

    frame_captured = Signal(QImage, int)  # image, approximate frame number

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.left = _Screen("Original")
        self.right = _Screen("Result")
        self.right.audio.setMuted(True)
        self._fps = 30.0
        screens = QHBoxLayout()
        screens.addWidget(self.left, 1)
        screens.addWidget(self.right, 1)

        style = self.style()
        self.play_btn = QPushButton()
        self.play_btn.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        self.play_btn.setToolTip("Play / pause (Space)")
        self.play_btn.setShortcut(Qt.Key.Key_Space)
        self.play_btn.clicked.connect(self.toggle)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.sliderMoved.connect(self._seek)
        self.time = QLabel("0:00 / 0:00")
        self.mute = QPushButton()
        self.mute.setCheckable(True)
        self.mute.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_MediaVolume))
        self.mute.setToolTip("Mute")
        self.mute.toggled.connect(self._mute)
        self.grab_btn = QPushButton("Use this frame to draw boxes")
        self.grab_btn.setToolTip("Pause on a frame that shows the mark, then draw the boxes to erase on it.")
        self.grab_btn.clicked.connect(self._grab)
        self.grab_btn.setVisible(False)

        controls = QHBoxLayout()
        controls.addWidget(self.play_btn)
        controls.addWidget(self.slider, 1)
        controls.addWidget(self.time)
        controls.addWidget(self.mute)
        controls.addWidget(self.grab_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(screens, 1)
        lay.addLayout(controls)

        p = self.left.player
        p.durationChanged.connect(self._duration)
        p.positionChanged.connect(self._position)
        p.playbackStateChanged.connect(self._state)
        p.metaDataChanged.connect(self._read_fps)
        self.set_compare(False)

    # ---- public ----------------------------------------------------------------
    def load(self, original: Path | None, result: Path | None = None) -> None:
        self.left.load(original)
        self.right.load(result)
        self.set_compare(result is not None)
        if original:
            self.left.player.pause()  # shows the first frame
            if result:
                self.right.player.pause()

    def set_compare(self, on: bool) -> None:
        self.right.setVisible(on)
        self.left.caption.setVisible(on)

    def set_grab_enabled(self, on: bool) -> None:
        self.grab_btn.setVisible(on)

    def stop(self) -> None:
        self.left.player.stop()
        self.right.player.stop()

    def release(self) -> None:
        """Let go of the files (so Windows can overwrite or delete them)."""
        self.left.load(None)
        self.right.load(None)

    def toggle(self) -> None:
        playing = self.left.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        for screen in (self.left, self.right):
            if screen.isVisible() or screen is self.left:
                if playing:
                    screen.player.pause()
                else:
                    screen.player.play()
        if not playing and self.right.isVisible():
            self.right.player.setPosition(self.left.player.position())

    # ---- internals -------------------------------------------------------------
    def _seek(self, ms: int) -> None:
        self.left.player.setPosition(ms)
        if self.right.isVisible():
            self.right.player.setPosition(ms)

    def _duration(self, ms: int) -> None:
        self.slider.setRange(0, ms)
        self.time.setText(f"{_fmt(self.left.player.position())} / {_fmt(ms)}")

    def _position(self, ms: int) -> None:
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        self.time.setText(f"{_fmt(ms)} / {_fmt(self.left.player.duration())}")
        if self.right.isVisible() and abs(self.right.player.position() - ms) > 250:
            self.right.player.setPosition(ms)

    def _state(self, state: QMediaPlayer.PlaybackState) -> None:
        icon = (
            QStyle.StandardPixmap.SP_MediaPause
            if state == QMediaPlayer.PlaybackState.PlayingState
            else QStyle.StandardPixmap.SP_MediaPlay
        )
        self.play_btn.setIcon(self.style().standardIcon(icon))

    def _mute(self, on: bool) -> None:
        self.left.audio.setMuted(on)
        icon = QStyle.StandardPixmap.SP_MediaVolumeMuted if on else QStyle.StandardPixmap.SP_MediaVolume
        self.mute.setIcon(self.style().standardIcon(icon))

    def _read_fps(self) -> None:
        from PySide6.QtMultimedia import QMediaMetaData

        rate = self.left.player.metaData().value(QMediaMetaData.Key.VideoFrameRate)
        try:
            self._fps = float(rate) if rate else 30.0
        except (TypeError, ValueError):
            self._fps = 30.0

    def _grab(self) -> None:
        self.left.player.pause()
        image = self.left.frame()
        if image is not None:
            frame_no = round(self.left.player.position() / 1000 * self._fps)
            self.frame_captured.emit(image, frame_no)
