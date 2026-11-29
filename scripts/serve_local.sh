#!/usr/bin/env bash
# Start a local-only Ollama server with models kept in this project.
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export OLLAMA_MODELS="${project_root}/models/ollama"
export OLLAMA_NO_CLOUD=1
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_HOST=127.0.0.1:11434
exec ollama serve
