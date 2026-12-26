#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null; then
  if command -v brew >/dev/null; then brew install uv
  else echo "Install uv from https://docs.astral.sh/uv/getting-started/installation/ and rerun."; exit 1; fi
fi
export HF_HUB_DISABLE_TELEMETRY=1
exec uv run --no-project --python 3.11 --with 'mlx-audio>=0.4.7' --with soundfile --with imageio-ffmpeg python app.py "$@"
