#!/usr/bin/env bash
# One-shot setup for a fresh Linux container (Codex cloud): bash scripts/codex_setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi
uv --version
uv sync --all-groups
bash scripts/fetch_data.sh
# fast subset: config, params, physics, schemas and the hidden-truth wall
uv run pytest -q -m "not integration" \
  tests/test_config.py tests/test_params.py tests/test_physics.py tests/test_schemas.py \
  tests/test_hidden_truth.py
echo "codex_setup: environment ready"
