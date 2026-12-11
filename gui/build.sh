#!/usr/bin/env bash
# Build a standalone app with PyInstaller. Output goes to gui/dist (git-ignored).
set -euo pipefail
cd "$(dirname "$0")"
uv sync --group build --quiet
uv run --group build pyinstaller --noconfirm --clean raiw_gui.spec
echo "Built: $(pwd)/dist/RemoveAIWatermarksGUI/"
