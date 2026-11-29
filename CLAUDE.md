# CLAUDE.md

Automated generator for narrated short-form story videos (YouTube Shorts, Instagram
Reels, TikTok). It is a side-hustle project, so the goal is as much automation as
possible **without losing monetisation eligibility**. Read `agents.md` too.

## Commits

- Always commit as `Toby <tobysh08@gmail.com>`. The local git config has a different
  address, so pass it per command:
  `git -c user.name=Toby -c user.email=tobysh08@gmail.com commit ...`
- Never commit `.env`, `stories.db*`, `out/`, `videos/`, `footage/`, `samples/` or
  `models/` (all gitignored).

## Commands

```sh
./start.sh                                   # web UI on 127.0.0.1:8000 (+ Ollama if needed)
.venv/bin/python -m unittest discover -s tests   # offline tests; no pytest installed
.venv/bin/python story_engine.py --genre horror --count 5
.venv/bin/python video_stage.py --all        # render every approved story without a video
.venv/bin/python scripts/check_hybrid.py     # offline routing/readiness checks
.venv/bin/python scripts/check_local_story.py [--pipeline]   # needs Ollama running
```

Always use `.venv/bin/python`. Tests must stay offline: mock model calls, never hit
Claude, Ollama or Edge TTS, and never write to the real `stories.db`.

## Layout

| File | Role |
|---|---|
| `story_engine.py` | Story pipeline: premises → similarity filter → beats → write → length/duplicate checks → continuity → rubric score → head-to-head vs `samples/` → save. Repairs and rewrites on rejection. LLM routing lives in `ask()` / `backend_for_stage()`. |
| `video_stage.py` | Narration (Kokoro, Edge, Piper, silent), word timing (engine marks → Whisper → estimate), ASS captions, Pillow post card, audio-aware footage cuts, ffmpeg render, `videos/NNNNN.json` upload metadata. |
| `webui.py` | Stdlib HTTP server + embedded single-page UI (`PAGE`). Runs jobs in a thread and captures stdout into `LogBuf`. |
| `log_events.py` | Parses printed `[tag] a \| b \| c` lines into UI activity events. **Changing a print format in the pipeline can break the activity feed**, so update both together. |
| `app_config.py` | Loads `config.json` and installs its values as env-var defaults. |
| `local_story.py` | Loopback-only Ollama client (refuses remote and cloud models). |
| `local_narration.py` | Kokoro ONNX TTS wrapper. |
| `readiness.py` | Read-only setup checks shown in the UI. |
| `launcher.py` | Starts and stops a project-owned Ollama, then the web UI. |

## Configuration

Precedence: CLI flags > environment variables > `config.json` > built-in defaults.
Exceptions: `pass_mean` and `premise_sim` are read from `config.json` only. The web UI
changes settings by assigning `story_engine` / `video_stage` module globals and saves
them through `app_config.save()`. Keep API keys in the environment, never in
`config.json`.

Backends: `api` (Anthropic SDK), `cli` (`claude -p`), `local` (Ollama), `hybrid`
(Ollama for planning and checks, Claude Code for `write` only; local failures must never
fall back to Claude). Default Claude model: `claude-sonnet-5-5`.

## Product constraints

- Output is 9:16, 1080x1920, 30 fps, loudness -14 LUFS. Vertical videos must stay
  under 180 s (Shorts/Reels) and should be over 61 s (TikTok Creator Rewards).
- Story length is set in words via `STORY_WPM` (170). Real renders run at about
  184–200 wpm with Kokoro at +10%, so minute-based targets come out short.
- Wrong length is by far the most common rejection reason. Check `stories.db`
  rejection counts before tuning thresholds.
- Monetisation: avoid anything that looks mass-produced or misleading. Keep content
  fiction, disclose AI and synthetic voices (already in the metadata), never ask
  viewers for likes or follows (engagement-bait), and use only footage and music the
  user has rights to. Prefer Kokoro (Apache-2.0) over Edge TTS (unofficial endpoint).
- Content safety rules live in `SAFETY_RULES` and the rubric's `policy_ok`. Don't
  weaken them.

## Conventions

- Plain stdlib + numpy. Optional packages (sentence-transformers, faster-whisper,
  pillow, kokoro-onnx, edge-tts) are imported lazily and must degrade gracefully.
- One bad story or video must never stop a batch: catch the error, log it, carry on.
- User-facing messages are plain sentences that say how to fix the problem.
- The web UI binds to 127.0.0.1 only and checks the Host header. Keep it that way.
