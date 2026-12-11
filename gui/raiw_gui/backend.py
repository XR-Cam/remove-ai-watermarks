"""Find and run the ``remove-ai-watermarks`` command-line tool.

The GUI is a separate, light program: it never imports the watermark library
(which pulls in OpenCV, Torch, diffusion models...). Every operation runs the
real CLI in a child process, so the GUI does exactly what the CLI does and the
heavy optional extras stay in the CLI's own environment.

Three ways to reach the CLI, chosen in Settings:

* ``uv``     - ``uv run --project <repo> [--extra ...] remove-ai-watermarks``. The default
               when the GUI sits inside a clone of the repository.
* ``path``   - a ``remove-ai-watermarks`` executable on PATH (``uv tool install``, pipx, pip).
* ``custom`` - any command line the user types.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from raiw_gui.schema import DUMP_SCRIPT, CliSchema, parse_schema

PACKAGE_NAME = "remove-ai-watermarks"

# Extras the GUI knows how to explain. Key = extra name in the repo's pyproject.
EXTRAS: dict[str, str] = {
    "visible": "Visible-mark removal and region erase for photos (OpenCV). Needed for almost everything.",
    "video": "Video support: decoding, visible-mark removal, metadata, bundled FFmpeg.",
    "migan": "Better fills (MI-GAN, ~1 GB RAM). Recommended on a CPU.",
    "lama": "Best fills (big-LaMa, ~4.7 GB RAM). Slower.",
    "heif": "Open HEIC / HEIF / AVIF photos.",
    "detect": "Detect open DWT-DCT invisible watermarks during Inspect.",
    "trustmark": "Detect Adobe TrustMark during Inspect.",
    "qwen-zimage": "Invisible-watermark removal for photos. NVIDIA GPU with CUDA only; large download.",
    "diffusion": "Invisible-watermark removal for video (VAE / Wan profiles). GPU strongly recommended.",
    "audio-detect": "Inspect and clean watermarks in a video's audio track.",
    "video-detect": "Inspect video frames for public-model invisible watermarks (VideoSeal and others).",
}
DEFAULT_EXTRAS: tuple[str, ...] = ("visible", "video", "migan")

# What a GPU tool install includes: the GUI's usual features plus photo invisible removal.
GPU_EXTRAS: tuple[str, ...] = ("visible", "video", "migan", "heif", "qwen-zimage")
GPU_PYTHON = "3.12"  # the repository's .python-version; the tool supports 3.11-3.14
MIN_TOOL_VERSION = "0.88"


def gpu_install_command(uv: str, extras: list[str]) -> list[str]:
    """``uv tool install`` with uv picking the PyTorch build that matches the NVIDIA driver."""
    chosen = sorted(set(extras) | set(GPU_EXTRAS))
    # Pin Python and a minimum version: on a Python the tool doesn't support (e.g. 3.15), uv would
    # otherwise quietly fall back to an ancient release that has none of these features.
    return [
        uv,
        "tool",
        "install",
        "--force",
        "--python",
        GPU_PYTHON,
        "--torch-backend",
        "auto",
        f"{PACKAGE_NAME}[{','.join(chosen)}]>={MIN_TOOL_VERSION}",
    ]


PROBE_SCRIPT = r"""
import json, platform, sys, importlib, importlib.util
out = {"python": sys.version.split()[0], "platform": platform.platform(), "modules": {}}
try:
    from importlib.metadata import version
    out["version"] = version("remove-ai-watermarks")
except Exception:
    out["version"] = None
for name in ("cv2", "numpy", "onnxruntime", "huggingface_hub", "av", "pillow_heif", "pywt", "trustmark",
             "torch", "diffusers", "diffsynth", "scipy", "audioseal", "portable_ffmpeg"):
    try:
        spec = importlib.util.find_spec(name)
        out["modules"][name] = bool(spec is not None and spec.loader is not None)
    except Exception:
        out["modules"][name] = False
out["cuda"] = None
if out["modules"].get("torch"):
    try:
        import torch
        ok = bool(torch.cuda.is_available())
        out["cuda"] = {"available": ok, "name": torch.cuda.get_device_name(0) if ok else None,
                       "torch": torch.__version__, "torch_cuda": torch.version.cuda,
                       "count": torch.cuda.device_count() if ok else 0}
    except Exception as exc:
        out["cuda"] = {"available": False, "name": None, "error": str(exc)}
out["nvidia_driver"] = None
try:
    import shutil, subprocess
    smi = shutil.which("nvidia-smi")
    if smi:
        r = subprocess.run([smi, "--query-gpu=name", "--format=csv,noheader"], capture_output=True, text=True,
                           timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        names = [n.strip() for n in r.stdout.splitlines() if n.strip()]
        out["nvidia_driver"] = names or None
except Exception:
    pass
out["ffmpeg"] = out["ffprobe"] = None
try:
    from remove_ai_watermarks.video_tools import find_video_tool
    out["ffmpeg"] = find_video_tool("ffmpeg")
    out["ffprobe"] = find_video_tool("ffprobe")
except Exception as exc:
    out["ffmpeg_error"] = str(exc)
print(json.dumps(out))
"""


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


GUI_DIR = Path(__file__).resolve().parent.parent  # the gui/ folder when run from source


def data_dir() -> Path:
    """Per-user folder for the GUI's working files (outside the repository)."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "raiw-gui"


def model_dir() -> Path:
    """Where DiffSynth downloads its models (it defaults to ./models in the current folder).

    Earlier GUI versions let that land in gui/models; keep using a download that already exists
    there so nothing is fetched twice. That folder is git-ignored.
    """
    legacy = GUI_DIR / "models"
    if legacy.is_dir() and any(legacy.iterdir()):
        return legacy
    return data_dir() / "models"


def work_dir() -> str:
    """Working folder for jobs, so no tool ever writes stray files into the repository."""
    path = data_dir() / "work"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def child_env() -> dict[str, str]:
    """Environment for every child: UTF-8, unbuffered, no colour codes, wide lines."""
    env = dict(os.environ)
    if not env.get("DIFFSYNTH_MODEL_BASE_PATH"):
        env["DIFFSYNTH_MODEL_BASE_PATH"] = str(model_dir())
    env.update(
        {
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "PYTHONUNBUFFERED": "1",
            "NO_COLOR": "1",
            "TERM": "dumb",
            "COLUMNS": "160",
            "UV_NO_PROGRESS": "1",
        },
    )
    return env


def find_uv() -> str | None:
    """uv on PATH, or in the installer's default folders (PATH may not be refreshed yet)."""
    found = shutil.which("uv")
    if found:
        return found
    exe = "uv.exe" if os.name == "nt" else "uv"
    for folder in (Path.home() / ".local" / "bin", Path.home() / ".cargo" / "bin"):
        if (folder / exe).is_file():
            return str(folder / exe)
    return None


def find_tool() -> str | None:
    """The ``remove-ai-watermarks`` command on PATH, or in uv's tool folder (PATH may be stale)."""
    found = shutil.which(PACKAGE_NAME)
    if found:
        return found
    exe = f"{PACKAGE_NAME}.exe" if os.name == "nt" else PACKAGE_NAME
    candidate = Path.home() / ".local" / "bin" / exe
    return str(candidate) if candidate.is_file() else None


def tool_python(exe: str) -> str | None:
    """The Python interpreter of a ``uv tool`` / pipx install, so the GUI can fully check it."""
    exe_path = Path(exe).resolve()
    names = ("python.exe",) if os.name == "nt" else ("python3", "python")
    # A venv-style install keeps python next to the script (Scripts\ or bin/).
    for name in names:
        if (exe_path.parent / name).is_file():
            return str(exe_path.parent / name)
    uv = find_uv()
    if uv:
        try:
            code, out, _err = run_capture([uv, "tool", "dir"], timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
        if code == 0 and out.strip():
            env = Path(out.strip().splitlines()[-1]) / PACKAGE_NAME
            sub = "Scripts" if os.name == "nt" else "bin"
            for name in names:
                if (env / sub / name).is_file():
                    return str(env / sub / name)
    return None


def _is_project_root(path: Path) -> bool:
    pyproject = path / "pyproject.toml"
    if not pyproject.is_file():
        return False
    try:
        text = pyproject.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return f'name = "{PACKAGE_NAME}"' in text


def find_project_root() -> Path | None:
    """Search upward from the GUI (or the frozen executable, or the cwd) for the repo."""
    starts = [Path(__file__).resolve()]
    if getattr(sys, "frozen", False):
        starts.insert(0, Path(sys.executable).resolve())
    starts.append(Path.cwd())
    for start in starts:
        for candidate in (start, *start.parents):
            if _is_project_root(candidate):
                return candidate
    return None


@dataclass
class BackendConfig:
    mode: str = "auto"  # auto | uv | path | custom
    project_root: str = ""
    extras: list[str] = field(default_factory=lambda: list(DEFAULT_EXTRAS))
    custom_command: str = ""


@dataclass(frozen=True)
class Launcher:
    """How to start the CLI (``cli``) and, when known, its Python interpreter (``python``)."""

    cli: tuple[str, ...]
    python: tuple[str, ...] | None
    description: str
    cwd: str | None = None

    def command(self, args: list[str]) -> list[str]:
        return [*self.cli, *args]


class BackendError(RuntimeError):
    pass


def resolve_launcher(cfg: BackendConfig) -> Launcher:
    mode = cfg.mode
    root = Path(cfg.project_root) if cfg.project_root else find_project_root()
    uv = find_uv()
    if mode == "auto":
        if root is not None and uv:
            mode = "uv"
        elif find_tool():
            mode = "path"
        else:
            raise BackendError(
                "Could not find the remove-ai-watermarks tool. Install uv (https://docs.astral.sh/uv/) "
                "and keep the GUI inside the repository folder, or install the tool and put it on PATH. "
                "You can also set the command in Settings.",
            )
    if mode == "uv":
        if not uv:
            raise BackendError("uv is not installed or not on PATH. Install it from https://docs.astral.sh/uv/.")
        if root is None or not _is_project_root(root):
            raise BackendError("Set the repository folder in Settings (the folder that contains pyproject.toml).")
        extra_args: list[str] = []
        for extra in cfg.extras:
            extra_args += ["--extra", extra]
        base = (uv, "run", "--project", str(root), *extra_args)
        return Launcher(
            cli=(*base, PACKAGE_NAME),
            python=(*base, "python"),
            description=f"uv project {root}" + (f" (extras: {', '.join(cfg.extras)})" if cfg.extras else ""),
            cwd=str(root),
        )
    if mode == "path":
        exe = find_tool()
        if not exe:
            raise BackendError(
                f"'{PACKAGE_NAME}' is not installed as a command. Use Settings > Install with NVIDIA GPU support, "
                "or choose another way to run the tool.",
            )
        py = tool_python(exe)
        return Launcher(cli=(exe,), python=(py,) if py else None, description=exe)
    if mode == "custom":
        parts = shlex.split(cfg.custom_command, posix=os.name != "nt")
        parts = [p.strip('"') for p in parts]
        if not parts:
            raise BackendError("The custom command is empty.")
        return Launcher(cli=tuple(parts), python=None, description=" ".join(parts))
    raise BackendError(f"Unknown backend mode: {mode}")


def run_capture(
    cmd: list[str], *, stdin: str | None = None, cwd: str | None = None, timeout: float = 900
) -> tuple[int, str, str]:
    """Run a short helper command and capture its output (call from a worker thread)."""
    proc = subprocess.run(
        cmd,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        env=child_env(),
        timeout=timeout,
        creationflags=_no_window(),
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _last_json_line(text: str) -> dict:
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    raise BackendError("No JSON output")


def load_live_schema(launcher: Launcher) -> CliSchema:
    """Ask the installed CLI to describe its commands (needs its Python interpreter)."""
    if launcher.python is None:
        raise BackendError("The CLI's Python interpreter is unknown in this mode; using the bundled option list.")
    code, out, err = run_capture([*launcher.python, "-"], stdin=DUMP_SCRIPT, cwd=launcher.cwd)
    if code != 0:
        raise BackendError(err.strip().splitlines()[-1] if err.strip() else f"exit {code}")
    return parse_schema(json.loads(out), live=True)


def probe(launcher: Launcher) -> dict:
    """Report installed optional modules, CUDA and FFmpeg as seen by the CLI's interpreter."""
    if launcher.python is None:
        code, out, err = run_capture(launcher.command(["--version"]), cwd=launcher.cwd, timeout=300)
        if code != 0:
            raise BackendError(err.strip() or f"exit {code}")
        return {"version": out.strip().split()[-1] if out.strip() else None, "modules": {}, "limited": True}
    code, out, err = run_capture([*launcher.python, "-"], stdin=PROBE_SCRIPT, cwd=launcher.cwd)
    if code != 0:
        raise BackendError(err.strip().splitlines()[-1] if err.strip() else f"exit {code}")
    return _last_json_line(out)


def extract_json(text: str) -> dict | None:
    """Pull the JSON object out of a ``--json`` run's stdout (ignoring any stray lines)."""
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def photo_gpu_problem(info: dict | None) -> str | None:
    """Plain-language reason photo invisible removal can't run, or None when it can (or is unknown)."""
    if not info or info.get("limited"):
        return None
    mods = info.get("modules", {})
    cuda = info.get("cuda") or {}
    gpus = info.get("nvidia_driver")
    gpu_text = f"Your NVIDIA GPU ({', '.join(gpus)}) is installed" if gpus else "An NVIDIA GPU"
    if not mods.get("diffsynth"):
        return (
            "Balanced and Deep clean need the qwen-zimage feature, which isn't installed. "
            "Open Settings and press 'Install with NVIDIA GPU support'."
        )
    if not mods.get("torch"):
        return "PyTorch isn't installed. Open Settings and press 'Install with NVIDIA GPU support'."
    if cuda.get("available"):
        return None
    version = str(cuda.get("torch") or "")
    if not cuda.get("torch_cuda") or "+cpu" in version:
        return (
            f"{gpu_text}, but the installed PyTorch ({version or 'unknown'}) is the CPU-only build, so it can't use "
            "the GPU. Open Settings and press 'Install with NVIDIA GPU support'."
        )
    if gpus:
        return (
            f"{gpu_text}, but PyTorch (CUDA {cuda.get('torch_cuda')}) can't use it. Update the NVIDIA driver, then "
            "press 'Install with NVIDIA GPU support' in Settings again."
        )
    return "No NVIDIA GPU was found. Balanced and Deep clean only run on an NVIDIA GPU with CUDA."


def is_outdated(version: str | None) -> bool:
    """True for a tool release older than the GUI supports (e.g. 0.5.6 picked on an unsupported Python)."""
    if not version:
        return False
    try:
        have = tuple(int(x) for x in version.split(".")[:2])
        need = tuple(int(x) for x in MIN_TOOL_VERSION.split(".")[:2])
    except ValueError:
        return False
    return have < need
