# Remove AI Watermarks GUI

A desktop app for the `remove-ai-watermarks` command-line tool. Drop in photos and
videos, see what AI marks they carry, choose a task, and compare the result with the
original.

The GUI does not reimplement anything. Every action runs the real CLI in the
background, and the exact command is shown under **Command** so you can copy it.
The **All options** panel is generated from the CLI's own option definitions, so it
always matches the version you have installed.

## Start

You need [uv](https://docs.astral.sh/uv/getting-started/installation/).

**Windows:** double-click `gui\run_gui.bat`.

**macOS / Linux:** run `gui/run_gui.sh`.

Or from the `gui` folder: `uv run raiw-gui`.

The first start creates `gui/.venv` with PySide6. The watermark tool itself runs from
the repository folder (`uv run --project .. remove-ai-watermarks`), and the features
ticked in **Settings** are installed the first time a job needs them, or right away
with **Settings > Install now**. The first start can take a few minutes.

## Use

1. **Add** photos or videos: drag them onto the window, or use Add files / Add folder.
2. **Inspect** shows what each file carries (C2PA Content Credentials, AI metadata,
   visible logos, invisible-watermark hints) in the **Findings** tab. Nothing is changed.
3. **Choose a task** on the right:
   - *Clean everything*: visible marks, AI metadata, and (when possible) invisible watermarks.
   - *Remove visible watermark only*.
   - *Strip AI metadata only*: no pixels change.
   - *Erase an area I select*: draw boxes on the Original tab. For a video, pause on a frame,
     press **Use this frame to draw boxes**, then draw. Optional frame range and tracking.
   - *Remove invisible watermark only*.
4. Press **Clean selected** or **Clean all**. Results are saved as new files
   (`photo.png` -> `photo_clean.png`), next to the original or in a folder you choose.
   Originals are never changed.
5. Open the **Compare** tab: drag the slider for photos; videos play side by side in sync.

Statuses in the file list: **Cleaned**, **Nothing to remove** (no supported mark found,
no file written), **Partly done** (a result was written but a step could not run, see
the log), **Failed**.

## Invisible watermarks and the source rule

Invisible watermarks such as SynthID are removed by regenerating pixels:

- Photos (Balanced / Deep clean, and the invisible-only task) need the `qwen-zimage`
  feature and an NVIDIA GPU with a CUDA build of PyTorch.
- Videos need the `diffusion` feature; a GPU is strongly recommended.

**Setting up the GPU (Windows):** plain `uv` installs the CPU-only PyTorch on Windows, so
the GPU can't be used even when you have one. Open **Settings** and press
**Install with NVIDIA GPU support**. This runs

```
uv tool install --force --python 3.12 --torch-backend auto "remove-ai-watermarks[heif,migan,qwen-zimage,video,visible]>=0.88"
```

uv detects your NVIDIA driver and installs the matching CUDA PyTorch. Python is pinned to
3.12 because the tool supports 3.11-3.14; on a newer Python uv would quietly install an
ancient release without these features. It downloads several
GB. Afterwards the GUI switches to **Installed command on PATH**; press **Save**.
**Test connection** then shows your GPU as ready, or says exactly what is missing.
Laptops with two GPUs are fine: CUDA sees the NVIDIA card whichever GPU drives the screen.
Cards with little memory can still work; the tool offloads parts of the model to RAM (slower).

Following the project's rules, invisible removal only runs when the file's source is
known, from Inspect or from you (**1. Source > Made with**). If Inspect can't tell, the
app asks. If you choose *I don't know*, only metadata and visible marks are removed.

### Where models are stored

The first GPU run downloads model weights (tens of GB). The GUI keeps them outside the
repository, in `%LOCALAPPDATA%\raiw-gui\models` on Windows (`~/.cache/raiw-gui/models`
elsewhere), by setting `DIFFSYNTH_MODEL_BASE_PATH`. A download that already exists in
`gui/models` (from earlier GUI versions) keeps being used. Both are git-ignored: never
commit model files, GitHub rejects files over 100 MB. Some models also go to the Hugging
Face cache (`~/.cache/huggingface`).

## Settings

**Settings** chooses how the GUI reaches the tool:

- **Automatic**: the repository through uv when the GUI is inside it, otherwise a
  `remove-ai-watermarks` command on PATH.
- **uv project**: a specific repository folder.
- **Installed command on PATH**: for `uv tool install remove-ai-watermarks[...]` or pipx.
- **Custom command**: any command line.

**Test connection** shows the tool version, GPU, FFmpeg, and which features are available.

## Build a standalone app

**Windows:** double-click `gui\build.bat`. The app appears in
`gui\dist\RemoveAIWatermarksGUI\RemoveAIWatermarksGUI.exe`.

**macOS / Linux:** `gui/build.sh`.

The build only packages the GUI. It still runs the tool from the repository (it looks
upward from its own folder) or from PATH, as set in Settings. `gui/build/` and
`gui/dist/` are git-ignored.

## Intended use

The same boundary as the CLI applies (see `docs/legal-and-safety.md`): provenance
marks on content you generated or edited yourself, or correcting a false AI label.
It does not remove stock-agency, marketplace, or other marks that protect someone
else's paid or copyrighted work. Some places restrict removing AI labels from content
you publish; check the rules that apply to you.

## Layout

| File | Purpose |
| --- | --- |
| `raiw_gui/backend.py` | Finds and runs the CLI, reads its options, checks installed features |
| `raiw_gui/schema.py` | Reads the CLI's click definitions; `data/cli_schema.json` is a bundled fallback |
| `raiw_gui/plan.py` | Turns GUI choices into CLI arguments and reads results back |
| `raiw_gui/main_window.py` | Main window, job queue |
| `raiw_gui/viewer.py`, `video.py` | Photo viewer with box drawing and compare slider; video player |
| `raiw_gui/options.py` | The generated All options form |
| `raiw_gui/dialogs.py` | Settings, welcome notice, source question |

To refresh the bundled option list after a CLI update (optional; the app reads the
live list at startup when it can), run from the repository root:

```bash
# macOS / Linux
PYTHONPATH=gui uv run python -m raiw_gui.schema
# Windows (PowerShell)
$env:PYTHONPATH="gui"; uv run python -m raiw_gui.schema
```
