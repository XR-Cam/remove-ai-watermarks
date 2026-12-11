#!/usr/bin/env bash
# Start the Remove AI Watermarks GUI on macOS or Linux.
set -euo pipefail
cd "$(dirname "$0")"
exec uv run raiw-gui "$@"
