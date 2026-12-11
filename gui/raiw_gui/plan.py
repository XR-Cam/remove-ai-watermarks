"""Turn the choices made in the GUI into exact CLI command lines, and read the results back.

Every value is checked against the CLI's own option list (``schema``), so the
GUI can only ever emit flags the installed command accepts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from raiw_gui.media import MediaItem
    from raiw_gui.schema import CliSchema, Command, Param


@dataclass(frozen=True)
class Task:
    key: str
    title: str
    description: str
    image_cmd: tuple[str, ...]
    video_cmd: tuple[str, ...]
    needs_invisible: bool = False


TASKS: tuple[Task, ...] = (
    Task(
        "clean",
        "Clean everything (recommended)",
        "Removes visible AI marks, strips AI metadata, and removes invisible watermarks when that is "
        "possible on this computer and the source is known.",
        ("all",),
        ("video", "all"),
    ),
    Task(
        "visible",
        "Remove visible watermark only",
        "Finds known AI logos and labels (Gemini sparkle, Sora, Veo, Kling, Doubao...) and fills them in.",
        ("visible",),
        ("video", "visible"),
    ),
    Task(
        "metadata",
        "Strip AI metadata only",
        "Removes C2PA Content Credentials and AI tags without touching a single pixel.",
        ("metadata",),
        ("video", "metadata"),
    ),
    Task(
        "erase",
        "Erase an area I select",
        "Draw boxes on the preview over anything you want filled in.",
        ("erase",),
        ("video", "erase"),
    ),
    Task(
        "invisible",
        "Remove invisible watermark only",
        "Regenerates pixels to disrupt watermarks such as SynthID. Needs an NVIDIA GPU for photos; slow.",
        ("invisible",),
        ("video", "invisible"),
        needs_invisible=True,
    ),
)
TASK_BY_KEY = {t.key: t for t in TASKS}

IMAGE_VENDORS = ("openai", "google", "microsoft", "meta", "amazon", "bfl")

CLEAN_LEVELS: dict[str, tuple[str, str]] = {
    "lossless-fast": ("Quick", "Metadata and visible marks only. No pixel regeneration."),
    "balanced": ("Balanced", "Learned fills; regenerates pixels only when a watermark signal is detected."),
    "deep-clean": ("Deep clean", "Always regenerates pixels. Needs an NVIDIA GPU; changes the image the most."),
}

FILL_BACKENDS: dict[str, str] = {
    "auto": "Automatic (best installed)",
    "cv2": "Fast (OpenCV)",
    "migan": "Better (MI-GAN)",
    "lama": "Best (LaMa)",
}

IMAGE_FORMATS: dict[str, str] = {"same": "Same as original", ".png": "PNG", ".jpg": "JPEG", ".webp": "WebP"}


@dataclass
class Settings:
    task: str = "clean"
    clean_level: str = "lossless-fast"
    video_invisible: bool = False
    fill_backend: str = "auto"
    keep_metadata: bool = False
    output_mode: str = "beside"  # beside | folder
    output_folder: str = ""
    suffix: str = "_clean"
    image_format: str = "same"
    overwrite: bool = False
    inspect_first: bool = True
    track: bool = False  # video erase: follow moving boxes
    # {"all": {"strength": 0.3}, "video all": {...}} - values from the "All options" panel
    overrides: dict[str, dict[str, Any]] = field(default_factory=dict)


class PlanError(ValueError):
    """The job cannot run as configured; the message tells the user what to change."""


def wants_invisible(item: MediaItem, s: Settings) -> bool:
    """Would this job remove invisible watermarks if the source were known?"""
    if s.task == "invisible":
        return True
    if s.task != "clean":
        return False
    if item.kind == "image":
        return s.clean_level != "lossless-fast"
    return s.video_invisible


def command_path(item: MediaItem, task_key: str) -> tuple[str, ...]:
    task = TASK_BY_KEY[task_key]
    return task.image_cmd if item.kind == "image" else task.video_cmd


def inspect_args(item: MediaItem) -> list[str]:
    if item.kind == "video":
        return ["video", "identify", str(item.path), "--json"]
    return ["identify", str(item.path), "--json"]


def output_path(item: MediaItem, s: Settings) -> Path:
    ext = item.path.suffix
    if item.kind == "image" and s.image_format != "same" and s.task != "metadata":
        ext = s.image_format
    folder = Path(s.output_folder) if s.output_mode == "folder" and s.output_folder else item.path.parent
    candidate = folder / f"{item.path.stem}{s.suffix}{ext}"
    if s.overwrite or not candidate.exists():
        return candidate
    n = 2
    while True:
        alt = folder / f"{item.path.stem}{s.suffix}_{n}{ext}"
        if not alt.exists():
            return alt
        n += 1


def _set(values: dict[str, Any], cmd: Command, name: str, value: Any) -> None:
    if cmd.param(name) is not None:
        values[name] = value


def curated_values(item: MediaItem, s: Settings, cmd: Command) -> tuple[dict[str, Any], list[str]]:
    """Values chosen through the simple controls, plus notes explaining any limit applied."""
    v: dict[str, Any] = {}
    notes: list[str] = []
    source = item.effective_source
    known = source != "unknown"
    task = s.task

    if task in ("visible", "erase", "clean"):
        _set(v, cmd, "backend", s.fill_backend)
    if task in ("visible", "erase") or (task == "clean" and item.kind == "video"):
        _set(v, cmd, "strip_metadata", not s.keep_metadata)
    if task == "metadata":
        v["remove"] = True
        _set(v, cmd, "keep_standard", True)

    if task == "erase":
        if not item.regions:
            raise PlanError("Draw at least one box on the preview to choose what to erase.")
        v["regions"] = [f"{x},{y},{w},{h}" for (x, y, w, h) in item.regions]
        if item.kind == "video" and item.frames.strip():
            _set(v, cmd, "frames", item.frames.strip())
        if item.kind == "video" and s.track:
            _set(v, cmd, "track", True)

    if task == "clean" and item.kind == "image":
        level = s.clean_level
        if not known and level != "lossless-fast":
            level = "lossless-fast"
            notes.append("Source unknown: only metadata and visible marks were removed (no invisible step).")
        _set(v, cmd, "preset", level)
        if level != "lossless-fast" and source in IMAGE_VENDORS and item.source != "auto":
            _set(v, cmd, "vendor", source)

    if task == "clean" and item.kind == "video":
        invisible = s.video_invisible
        if invisible and not known:
            invisible = False
            notes.append("Source unknown: invisible watermark removal was not run.")
        _set(v, cmd, "invisible", invisible)
        if invisible:
            _video_source_values(v, cmd, item, source)

    if task == "invisible":
        if not known:
            raise PlanError(
                "The source of this file is unknown. Invisible-watermark removal only runs when you know which "
                "AI generator made it. Choose the source, or use another task.",
            )
        if item.kind == "image":
            if source in IMAGE_VENDORS and item.source != "auto":
                _set(v, cmd, "vendor", source)
            elif item.source != "auto":
                _set(v, cmd, "force", True)
        else:
            _video_source_values(v, cmd, item, source)
    return v, notes


def _video_source_values(v: dict[str, Any], cmd: Command, item: MediaItem, source: str) -> None:
    if item.source == "auto":
        return  # the CLI routes from the file's own provenance
    profile = {"google": "synthid", "bytedance": "seedance"}.get(source)
    if profile and profile in cmd.choices("profile"):
        v["profile"] = profile
    if source in cmd.choices("audio_vendor"):
        v["audio_vendor"] = source


def serialize(cmd: Command, values: dict[str, Any]) -> list[str]:
    """Render ``{param_name: value}`` as CLI arguments using the command's own option spellings."""
    out: list[str] = []
    for p in cmd.params:
        if not p.is_option or p.name not in values:
            continue
        out += _render(p, values[p.name])
    return out


def _render(p: Param, value: Any) -> list[str]:
    if value is None or value == "" or value == []:
        return []
    if p.is_toggle:
        if value is True:
            return [p.opts[-1]]
        if value is False:
            return [p.secondary[0]]
        return []
    if p.flag:
        return [p.opts[-1]] if value else []
    if p.multiple:
        items = value if isinstance(value, list | tuple) else [value]
        args: list[str] = []
        for one in items:
            args += [p.long_opt, str(one)]
        return args
    if isinstance(value, float):
        value = f"{value:g}"
    return [p.long_opt, str(value)]


@dataclass
class Job:
    args: list[str]
    output: Path | None
    notes: list[str]


def build_job(item: MediaItem, s: Settings, schema: CliSchema) -> Job:
    path = command_path(item, s.task)
    cmd = schema.get(*path)
    if cmd is None:
        raise PlanError(f"This version of the tool has no '{' '.join(path)}' command.")
    values, notes = curated_values(item, s, cmd)
    overrides = s.overrides.get(" ".join(path), {})
    values.update(overrides)
    invisible_requested = (
        TASK_BY_KEY[s.task].needs_invisible or values.get("invisible") or values.get("preset") == "deep-clean"
    )
    # The safety rule wins over any manual override: no invisible step on an unknown source.
    if invisible_requested and not item.source_known:
        values.pop("force", None)
        values.pop("vendor", None)
        if "invisible" in values:
            values["invisible"] = False
        if values.get("preset") == "deep-clean":
            values["preset"] = "lossless-fast"
    out = output_path(item, s)
    if out.resolve() == item.path.resolve():
        raise PlanError("The output would replace the original. Set a file-name suffix or another output folder.")
    args = [*path, str(item.path)]
    if cmd.param("output") is not None:
        args += ["-o", str(out)]
    args += serialize(cmd, values)
    return Job(args=args, output=out if cmd.param("output") is not None else None, notes=notes)


def interpret(exit_code: int, output: Path | None, log: str) -> tuple[str, str]:
    """(status, one-line message) for a finished job."""
    lines = [ln.strip() for ln in log.splitlines() if ln.strip() and not ln.strip().startswith("remove_ai_watermarks.")]
    wrote = output is not None and output.exists()

    def last(words: tuple[str, ...]) -> str | None:
        """The latest line containing the earliest-listed word (words are in priority order)."""
        for word in words:
            for ln in reversed(lines):
                if word in ln.lower():
                    return ln
        return None

    problem = last(("error", "warning", "partial", "could not", "failed", "unavailable", "not installed"))
    success = last(("removed and validated", "removed", "erased", "stripped", "regenerated", "done:", "cleaned"))
    nothing = last(("no ", "nothing", "skipp", "not detected", "unchanged"))
    fallback = lines[-1] if lines else ""
    if exit_code == 0:
        if wrote or output is None:
            return "done", success or fallback or "Finished."
        return "nothing", nothing or fallback or "Nothing needed changing; no file was written."
    if exit_code == 2:
        return "nothing", nothing or fallback or "Nothing to remove was found; no file was written."
    if wrote:
        return "partial", problem or fallback or "Finished with warnings; a result was written. See the log."
    return "failed", problem or fallback or f"The tool stopped with exit code {exit_code}. See the log."
