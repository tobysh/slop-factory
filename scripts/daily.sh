#!/usr/bin/env bash
# One unattended pass: write stories -> render videos -> queue -> upload what is approved -> refresh stats.
#   GENRE=horror COUNT=3 ./scripts/daily.sh
# Needs Ollama running when the backend is local or hybrid (scripts/serve_local.sh, or the ollama service).
# With publish.require_review=true (the default) nothing is uploaded until you run: publisher.py approve ...
set -euo pipefail
cd "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
py=.venv/bin/python
genres=(${GENRES:-${GENRE:-horror}})
for genre in "${genres[@]}"; do
  "$py" story_engine.py --genre "$genre" --count "${COUNT:-2}" --workers 1
done
"$py" video_stage.py --all
"$py" publisher.py run
"$py" analytics.py refresh || echo "Stats were not refreshed; see the message above."
