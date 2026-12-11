"""Files in the queue and what Inspect found in them."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif"})
VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".flv"})

# Source choices offered to the user. Keys are the CLI's vendor cohort names where one exists.
SOURCE_LABELS: dict[str, str] = {
    "auto": "Use what Inspect detects",
    "google": "Google (Gemini, Imagen, Veo)",
    "openai": "OpenAI (ChatGPT, DALL-E, Sora)",
    "microsoft": "Microsoft (Copilot, Designer, Bing)",
    "meta": "Meta AI",
    "amazon": "Amazon (Nova, Titan)",
    "bfl": "Black Forest Labs (FLUX)",
    "bytedance": "ByteDance (Seedance, Doubao, Jimeng, CapCut)",
    "other": "Another AI generator (I know which)",
    "unknown": "I don't know",
}

# Words in the CLI's "platform" text -> vendor key.
_PLATFORM_HINTS: tuple[tuple[str, str], ...] = (
    ("google", "google"),
    ("gemini", "google"),
    ("imagen", "google"),
    ("veo", "google"),
    ("openai", "openai"),
    ("chatgpt", "openai"),
    ("dall", "openai"),
    ("sora", "openai"),
    ("microsoft", "microsoft"),
    ("bing", "microsoft"),
    ("copilot", "microsoft"),
    ("designer", "microsoft"),
    ("meta", "meta"),
    ("amazon", "amazon"),
    ("nova", "amazon"),
    ("titan", "amazon"),
    ("black forest", "bfl"),
    ("flux", "bfl"),
    ("bytedance", "bytedance"),
    ("seedance", "bytedance"),
    ("doubao", "bytedance"),
    ("jimeng", "bytedance"),
    ("dreamina", "bytedance"),
    ("capcut", "bytedance"),
)

STATUS_TEXT: dict[str, str] = {
    "new": "Not inspected",
    "inspecting": "Inspecting...",
    "inspected": "Inspected",
    "queued": "Waiting",
    "running": "Processing...",
    "done": "Cleaned",
    "nothing": "Nothing to remove",
    "partial": "Partly done",
    "skipped": "Skipped",
    "failed": "Failed",
    "cancelled": "Cancelled",
}

_ids = itertools.count(1)


def media_kind(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    return None


def collect_paths(paths: list[Path], *, recursive: bool = True) -> list[Path]:
    """Expand folders into supported media files, keeping the given order."""
    found: list[Path] = []
    for p in paths:
        if p.is_dir():
            pattern = p.rglob("*") if recursive else p.glob("*")
            found.extend(sorted(q for q in pattern if q.is_file() and media_kind(q)))
        elif p.is_file() and media_kind(p):
            found.append(p)
    return found


def vendor_from_platform(platform: str | None) -> str | None:
    if not platform:
        return None
    text = platform.lower()
    if "unknown" in text:
        return None
    for hint, vendor in _PLATFORM_HINTS:
        if hint in text:
            return vendor
    return "other"


@dataclass
class MediaItem:
    path: Path
    kind: str
    id: int = field(default_factory=lambda: next(_ids))
    status: str = "new"
    report: dict[str, Any] | None = None
    source: str = "auto"  # key of SOURCE_LABELS; per-file override
    regions: list[tuple[int, int, int, int]] = field(default_factory=list)
    frames: str = ""  # video erase frame range "START:END"
    output: Path | None = None
    message: str = ""
    log: str = ""
    command: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.path.name

    # ---- what Inspect found -------------------------------------------------
    @property
    def detected_platform(self) -> str | None:
        if not self.report:
            return None
        return self.report.get("platform")

    @property
    def detected_vendor(self) -> str | None:
        if not self.report:
            return None
        vendor = vendor_from_platform(self.detected_platform)
        if vendor:
            return vendor
        if self.report.get("visible_mark") or self.report.get("visible_marks"):
            return "other"
        return None

    @property
    def is_ai(self) -> bool | None:
        return None if not self.report else self.report.get("is_ai_generated")

    @property
    def effective_source(self) -> str:
        """The vendor key the job should use; ``unknown`` when nobody knows."""
        if self.source not in ("auto",):
            return self.source
        return self.detected_vendor or "unknown"

    @property
    def source_known(self) -> bool:
        return self.effective_source != "unknown"

    def findings(self) -> list[str]:
        """Human-readable list of what was found."""
        if not self.report:
            return []
        r = self.report
        items: list[str] = []
        items += [str(w) for w in r.get("watermarks", []) or []]
        if self.kind == "video":
            for mark in r.get("visible_marks") or ([r["visible_mark"]] if r.get("visible_mark") else []):
                frames = r.get("visible_detected_frames")
                total = r.get("total_frames")
                where = f" in {frames} of {total} frames" if frames and total else ""
                items.append(f"Visible mark: {mark}{where}")
            for key, value in (r.get("metadata_markers") or {}).items():
                items.append(f"Metadata: {key} = {value}")
            items += [f"Invisible watermark hint: {h}" for h in r.get("invisible_watermark_hints", []) or []]
            for d in r.get("invisible_detections", []) or []:
                items.append(f"Invisible watermark: {d}")
            for a in r.get("audio_streams", []) or []:
                items.append(f"Audio: {a}")
        return items
