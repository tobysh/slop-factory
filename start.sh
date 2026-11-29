#!/usr/bin/env bash
# Launch from any working directory using the project's Python environment.
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$project_root"
if [[ ! -x .venv/bin/python ]]; then
  echo 'Project environment missing. Create .venv and install the project dependencies first.' >&2
  exit 1
fi
exec .venv/bin/python launcher.py "$@"
