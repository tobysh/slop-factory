# CLAUDE.md

Automated generator for narrated short-form story videos (YouTube Shorts, Instagram
Reels, TikTok). It is a side-hustle project, so the goal is as much automation as
possible **without losing monetisation eligibility**. Read `agents.md` too.

## Commits

- Never add yourself, Claude, Codex, or any other AI assistant as a commit author
  or co-author. Do not add AI attribution or `Co-Authored-By` trailers to commit messages.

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
| `webui.py` | Stdlib HTTP server. Runs jobs (batches, renders, YouTube uploads) in a thread and captures stdout into `LogBuf`; `/api/job?after=N` sends only new activity events. Serves the single-page UI from `ui/` (`index.html` with `app.css` and `app.js` inlined into `PAGE`, re-read per request). |
| `ui/` | The web UI: hash routes (`#/library/123`), sidebar job status, Library review keys (j/k, 1–0), Publish queue for `publisher.py`. All colours are CSS tokens in `app.css`; build DOM with `h()` and `textContent`, never `innerHTML` with data. |
| `log_events.py` | Parses printed `[tag] a \| b \| c` lines into UI activity events. **Changing a print format in the pipeline can break the activity feed**, so update both together. |
| `app_config.py` | Loads `config.json` and installs its values as env-var defaults. |
| `local_story.py` | Loopback-only Ollama client (refuses remote and cloud models). |
| `local_narration.py` | Kokoro ONNX TTS wrapper. |
| `readiness.py` | Read-only setup checks shown in the UI. |
| `publisher.py` | Review queue (`uploads` table) and stdlib YouTube resumable upload with OAuth. Default is private uploads with review required; `SetupError` never uses up a video's attempts. |
| `analytics.py` | YouTube Analytics stats for uploaded videos (`video_stats` table, latest snapshot) and the genre / voice / hook comparison shown in the Library. Uses `publisher`'s sign-in, whose scope now includes `yt-analytics.readonly`. Tests fake `request`; never call it unpatched. |
| `admin.py` | Inventory and wipe of generated data (CLI and the Admin tab). Always backs up `stories.db` to `backups/` first, requires the typed word `DELETE`, only deletes `NNNNN.*` files in the video and out folders, never follows symlinks. |
| `metadata.py` | Upload title, hashtags, search tags and captions, added to `videos/NNNNN.json` by the render step (`enrich`). One cheap `metadata` stage model call with a safe fallback; `trending_tags` come from config.json. Tests must stub `metadata.enrich` or `ask_json`: it reaches a real backend otherwise. |
| `launcher.py` | Starts and stops a project-owned Ollama, then the web UI. |

## Configuration

Precedence: CLI flags > environment variables > `config.json` > built-in defaults.
The web UI
changes settings by assigning `story_engine` / `video_stage` module globals and saves
them through `app_config.save()`. Settings changes are refused while a job runs
(`ensure_idle()`). Keep API keys in the environment, never in
`config.json`.

Backends: `api` (Anthropic SDK), `cli` (`claude -p`), `local` (Ollama), `hybrid`
(Ollama for planning and checks, Claude Code for `write` only; local failures must never
fall back to Claude). Default Claude model: `claude-sonnet-5-5`.

## Product constraints

- Output is 9:16, 1080x1920, 30 fps, loudness -14 LUFS. Vertical videos must stay
  under 180 s (Shorts/Reels) and should be over 61 s (TikTok Creator Rewards).
- Words per minute come from `calibrate_wpm()`: the median of rendered videos, or
  `STORY_WPM`, or 170 as a fallback. Short-form drafts pass `length_ok()` when they fit
  62–176 s spoken and are 60–125% of the target; long-form uses ±18% of the target
  words. The top bound allows a 10% narration speed-up (`STORY_SHORT_SPEEDUP`). Local
  models target 1.0× the words by default (`STORY_LOCAL_OVERSHOOT`), Claude 0.88×
  (`STORY_CLAUDE_LENGTH_FACTOR`). Short-form targets are clamped below accepted bounds
  with headline space, so an overshoot setting cannot demand an impossible length.
- Near-miss lengths and continuity reports go to `repair_story` (small edits), not full
  rewrites. A score failure where only the hook is weak (`hook_only_failure()`: every other score clears
  `PASS_MEAN`) gets one opening-only repair (`score_hook`) and is rescored without a continuity recheck. A continuity repair may decline (`allow_none`), and the checker isn't rerun.
  `verified_issues()` drops continuity issues whose quotes don't appear in the story:
  qwen3:8b invents contradictions.
- Voice speed/pitch are applied after synthesis by `video_stage.voiced()` / `style_voice()` (`--speed`,
  `--pitch`, `narration.speed/pitch`). Word timings are always rescaled or re-measured on the final audio so
  captions stay in sync; `voice_speed` is stored in each video's json and `calibrate_wpm()` normalises by it.
  Call `voiced()`, not `synth()`, anywhere that produces narration for a video.
  Voice speed is the total speed-up: the `rate` setting is ignored when speed > 1, and the fit-to-length step
  raises the speed (re-styling the raw audio) instead of the rate. Footage is never time-scaled (a test guards it).
- Check the rejection counts in `stories.db` before tuning thresholds. Wrong length
  has historically been the most common reason.
- Every on-screen graphic setting (footage look, title card, captions, watermark, progress bar, next-part
  text) is a key in `video_appearance.DEFAULTS`, validated there and edited on the web UI's Video design
  page (`DESIGN` schema in `ui/app.js`). A new key must default to the current look so saved designs render
  unchanged, and the preview (`video_preview.py`) must use the same builders as the render. The preview is
  clickable: `render_preview_layout()` measures each element's box from the real render (ASS layers drawn
  alone on a key colour; `make_card(regions=...)` for card parts) and names the setting a drag changes. A new
  on-screen element needs a box there and an entry in `PREVIEW_PARTS` in `ui/app.js`.
  User graphics (overlay `graphic`, post-card `card_image`) live in `assets/graphics/` and are only ever read
  through `video_stage.graphic_file()` (name checked against `GRAPHIC_RE`, symlinks refused). Whole-video
  effects (`cut_effect`, `video_fade_in/out`, `graphic_timing`) are built in `video_appearance` and are off
  by default.
- File names come only from `naming.py` (`ID-genre-title-slug`). Never build paths like
  `f"{sid:05d}.mp4"`: use `naming.stem()`, `find()` and `files_for()`, which also accept legacy bare-id names.
- Videos render to `<stem>.part.mp4` and are renamed when finished. Never write
  straight to the final path.
- Monetisation: avoid anything that looks mass-produced or misleading. Keep content
  fiction, disclose AI and synthetic voices (already in the metadata), never ask
  viewers for likes or follows (engagement-bait), and use only footage and music the
  user has rights to. Prefer Kokoro (Apache-2.0) over Edge TTS (unofficial endpoint).
- Horror is psychological/body horror, defined in `horror_seeds.py`: its own craft rules
  (dread, no explained entity, lingering ending), random per-premise seeds chosen in code
  (a local 8B model copies its own recent premises otherwise), a horror rubric and judge
  note, and a continuity check that does not demand the mystery be explained. Other
  genres still use `STORY_CRAFT`. Body horror must stay non-graphic. Horror must culminate: an in-scene
  climax with an irreversible cost, then a 1-3 sentence sting; unresolved is fine, but no
  waking-up reset, epilogue or passive realisation.
- A closing viewer question is spoken as its own block after a longer pause
  (`local_narration.speech_plan`, `VIDEO_QUESTION_PAUSE`, default 1.1 s).
- Hooks: `HOOK_RULES` asks every writer for a cold open (the most shocking specific moment, first sentence
  12 words or fewer, honest and never graphic). Headlines, premise hooks, beat 1, the rubric and the upload
  title use the same idea. `hook_problem()` mechanically rejects blatant weak openers (over 20 words or filler
  like "So" / "My name is") as `weak_hook` and routes them to a one-sentence repair. Sensational must stay
  truthful: platforms demonetise deceptive hooks and graphic content.
- Comment bait: every story can plant small petty details (`bait_rules`), and with probability
  `STORY_WILD_BAIT` (default 0.35, also `wild_bait` in config.json) one "wild detail" that viewers will
  argue is made up (`WILD_BAIT`, per genre). Rolled once per story in `process()` and kept across
  rewrites. It must be deadpan, harmless, never claim the story is true, and never ask viewers to comment.
- Content safety rules live in `SAFETY_RULES` and the rubric's `policy_ok`. Don't
  weaken them.

## Conventions

- Plain stdlib + numpy. Optional packages (sentence-transformers, faster-whisper,
  pillow, kokoro-onnx, edge-tts) are imported lazily and must degrade gracefully.
- One bad story or video must never stop a batch: catch the error, log it, carry on.
- User-facing messages are plain sentences that say how to fix the problem.
- The web UI binds to 127.0.0.1 only and checks the Host header. Keep it that way.
