# Story and video generator

Start the application:

```sh
./start.sh
```

The launcher uses the project virtual environment, opens the browser, and starts
Ollama automatically when the selected backend is `local` or `hybrid` and no server is
reachable. It uses `models/ollama` for a server it starts and writes its logs to
`out/ollama.log`. It does not download models automatically. Existing Ollama
servers keep their own model storage and are left running when you quit.
Press Ctrl+C in the launch terminal to stop the app and any Ollama server it
started. Options such as `./start.sh --port 9000 --no-browser` are supported.
You can also run `.venv/bin/python webui.py` directly without starting services.

The Generate tab includes a readiness panel for the story backend, narration,
renderer, footage, and optional caption/card dependencies. It shows fixes for
missing components. Click **Check again** after installing something; saving
Settings refreshes the panel automatically. These are setup checks, not a full
generation or render test. API credentials, cloud voices, and downloaded models
are not exercised. Use the narration preview to test your selected voice.

## Setup

Create the project virtual environment and install the core dependencies:

```sh
python -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Optional: install the Kokoro narration extras and download its model files:

```sh
.venv/bin/pip install -r requirements-tts.txt
.venv/bin/python scripts/setup_kokoro.py
```

Rendering needs `ffmpeg` on your path. Install it with your system package
manager, for example `sudo apt install ffmpeg` on Debian or Ubuntu, or
`sudo pacman -S ffmpeg` on Arch.

Run the offline tests with:

```sh
.venv/bin/python -m unittest discover -s tests
```

## Permanent settings

Edit `config.json` in this project and restart the application. The web UI's
**Settings → Save settings** button also writes settings to this file, so they
survive restarts. Both the story and video command line tools read it too.

- `backend`: `api`, `cli`, `local` (Ollama), or `hybrid`.
- `local`: Ollama `url`, `model`, and `context` size.
- `minutes`, `workers`, `ask_style`: default story duration, parallel workers,
  and `multi` or `single` AskReddit answers.
- `models`: optional per-stage model names (`premises`, `beats`, `write`,
  `continuity`, `score`, `compare`). Empty means use the default model.
- `narration`: `backend` (`kokoro` or `edge`), `local_voice`, `edge_voice`, and
  `rate` such as `-5%`. Omit the backend to choose Kokoro when installed,
  otherwise Edge.
- The remaining fields control quality thresholds and story checks, matching
  the Settings screen.

Environment variables override corresponding JSON defaults; explicit command
line flags override their defaults. For example, `STORY_WORKERS=1` takes priority
over `workers` in the file. Keep API keys in the environment, outside config.json.
UI changes take effect immediately and are saved for later launches. Saving
settings preserves other entries such as `minutes`.
Settings cannot be saved while a job is running. Stop the job or wait for it to finish first.

Removing config.json restores built-in defaults. Malformed JSON reports an error
at startup rather than silently ignoring your settings.

## Hybrid generation

Select **Hybrid** in Settings (or set `STORY_BACKEND=hybrid`). Ollama handles
premises, outlines, continuity checks, scoring and sample comparisons. Claude
Code handles story writing, rewrites and targeted repairs through `claude -p`.
The local model and context come from `local` settings. Claude Code writes with
the `models.write` setting (passed as `claude -p --model`), not Claude Code's own
default model, so an Opus default in your Claude Code settings is not used here.

Hybrid requires both a downloaded Ollama model and Claude Code installed and
logged in. Readiness checks both. It runs one story at a time to limit memory
use and Claude usage. Local failures stop that stage; they never fall back to
Claude. Existing quality checks remain enabled. Calls and token usage (when
reported) are recorded by backend and stage in `out/usage.jsonl`.

The saved configuration selects hybrid with `qwen3:8b`. You can select a larger
downloaded model in Settings, including `qwen3.6:27b-q4_K_M`, but it will need
CPU offloading on a 12 GB GPU and will run more slowly.

## Repairing weak drafts

A draft that narrowly misses the scoring requirements can receive one targeted
repair instead of a full rewrite. The editor returns up to six exact passage
replacements with a 2,048-token output budget. The rest of the draft stays intact.
Repairs apply when the average is within one point of the passing mean, no
criterion is more than one point below the minimum, at most two criteria are
below the passing mean, and the content check passes.

The repaired story runs through all normal checks again, including scoring.
Repairs count toward the existing draft limit (three drafts for short stories,
two for long ones). Invalid edits fall back to a rewrite; repeatedly failing
drafts are eventually dropped. Failed attempts and feedback remain in the
database for review. Repairs still send the draft as input and require another
scoring pass, so token savings depend on the response and backend.

## Activity and logs

The Generate screen separates batch controls from live activity. Healthy setup
checks collapse automatically; expand **Setup & readiness** for details.

Activity entries show timestamps and distinguish approvals, revisions, repairs,
dropped premises, and errors. Expand **View feedback** for the full reason and
retry action. **Needs attention** filters to issues; **All details** includes token
usage. Turn off **Follow latest** to read earlier entries. **Raw console output**
and **Save log** preserve the original diagnostics.

The screen shows the latest 400 events, with up to 2,000 raw lines available to
download. Batch totals remain accurate when older lines roll out of view. Logs
are kept in memory until the next batch or app restart.
