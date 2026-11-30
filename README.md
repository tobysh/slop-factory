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

## Admin and resets

The **Admin** tab (or `python admin.py`) deletes generated data for a fresh start: rendered
videos, approved stories, rejected drafts, premise memory, upload history and the usage log,
individually or all at once (**Select everything** also restarts numbering at 1). You must type
`DELETE`, nothing runs while a job is active, and a database backup is saved to `backups/`
first (restore by copying it over `stories.db` while the app is stopped).

Never deleted: `footage/`, `music/`, `samples/`, `models/`, `config.json`, `secrets/`, and
anything already uploaded to YouTube. Wiping upload history means a story could be uploaded a
second time. Wiping premise memory lets later batches repeat old ideas.

## Fast, higher-pitched voice (TikTok style)

Settings has **Voice speed** and **Voice pitch**, plus a **TikTok voice preset** button (1.3x, pitch +2,
normal synthesis rate). The voice is made at its normal speed and then sped up and pitched in post, as
the popular sped-up TikTok voices are, with the video itself at regular speed. From the command line:
`video_stage.py --speed 1.3 --pitch 2`; in `config.json`: `"narration": {"speed": 1.3, "pitch": 2}`.
Speed ranges from 1.0 to 2.0 and pitch from -4 to +6 semitones. It uses ffmpeg's `rubberband` filter
when available and a plain ffmpeg method otherwise.

Captions are timed from the sped-up audio (and show two words at a time when the speed is 1.25 or
more), and the story length target follows the speed: the same number of minutes needs more words, which
the measured speaking rate picks up automatically. The voice speed is the **whole** speed-up: the older
**Speaking rate** setting applies only when voice speed is Normal, and if a story would run over the 3 minute
limit, the voice speed itself is raised just enough to fit (from the same audio, not stacked on anything). The
background footage always plays at normal speed.

## File names

Files are named `ID-genre-title-words`, for example `videos/00129-horror-the-night-guard-told-me.mp4`
with a matching `.json`, and `out/00129-horror-....txt` for the story text. The zero-padded id comes
first so files sort in creation order and the id stays the key. Old files named just `00129.mp4`
keep working everywhere. To rename them: `python naming.py migrate` shows what would change and
`python naming.py migrate --apply` does it (it also updates the database and each video's `.json`).
Re-rendering a video removes the files it had under the old name.

## Titles and hashtags

Each rendered video's `videos/NNNNN.json` now also has `upload_title` (a hook of about 70
characters with the strongest words first), `hashtags` (3 to 5: one specific to the story,
evergreen genre tags, and your trending tags), `search_tags`, a rebuilt `description`, and
ready-to-paste `captions` for TikTok and Instagram. The original headline stays in `title`.
The YouTube upload uses `upload_title` and `search_tags` automatically.

The title comes from one short model call (the local model in hybrid mode); if that fails or
the title is unusable (too long, shouting, emoji, or a claim that the story is true), a safe
fallback is used and `title_source` says `fallback`. Backfill existing videos with
`python metadata.py --all` (`--force` redoes them).

Nothing here can see what is trending right now. Add tags you see rising to `config.json`:
`"metadata": {"trending_tags": ["#storytok", "#newtrend"]}`. They are mixed in automatically.
Tags are kept few and relevant on purpose, since platforms penalise misleading ones.

## Publishing

Rendered videos go through a queue: `rendered -> review -> approved -> uploaded`.
Only YouTube is automated. TikTok's posting API needs an audited app (unaudited apps can
only post privately) and Instagram Reels need a Business account and a Facebook app, so
for those use the finished `videos/NNNNN.mp4` and its `.json` (title, description, tags).

**One-time setup (about ten minutes)**

1. In the Google Cloud console create a project, enable **YouTube Data API v3**, and create an
   **OAuth client ID** of type *Desktop app*. On the consent screen add your own Google account
   as a test user.
2. Download the client JSON and save it as `secrets/youtube_client.json`.
3. Run `.venv/bin/python publisher.py auth youtube` and sign in with the account that owns the
   channel. A refresh token is saved to `secrets/youtube_token.json` (both files are gitignored).

**Everyday use**

```sh
.venv/bin/python publisher.py queue        # add newly rendered videos
.venv/bin/python publisher.py list         # see the queue
.venv/bin/python publisher.py approve 201 202   # or --all; `skip 195` to never upload one
.venv/bin/python publisher.py run          # upload approved videos that are due (--dry-run to preview)
```

`scripts/daily.sh` does the whole pass (write, render, queue, upload), and
`scripts/systemd/` has a user timer that runs it daily; see the comments in the service file.

Settings, under `publish` in `config.json`:
`require_review` (default `true`: nothing uploads until you approve it), `max_per_day`
(default 3; YouTube's default quota allows about six uploads a day),
`youtube.privacy` (`private`, `unlisted` or `public`; default `private`) and `youtube.category`.

Things to know:
- **Google forces uploads from new, unaudited API projects to private**, whatever privacy you
  ask for. Until you pass Google's API audit, open YouTube Studio and make good ones public yourself.
- Uploads are marked as **AI-generated / synthetic media** using the flag set at render time.
- Turning `require_review` off means every rendered story goes out without a check. Mass-produced
  AI content is what YouTube's inauthentic-content policy targets, so keep a human in the loop.
- A failed upload is retried up to three times; approving it again resets that. Running out of
  quota stops the run and leaves videos queued.

**Tracking performance**

`analytics.py` reads views, watch time, average percentage viewed, likes and the audience
retention curve of every uploaded video from the YouTube Analytics API and keeps the latest
numbers in `stories.db` (table `video_stats`). The Library tab's **Performance on YouTube** panel
compares them by genre, voice, hook length, hook style (statement, question, dialogue) and
whether the upload title came from the model, and lists each video with its opening line.

```sh
.venv/bin/python analytics.py refresh      # fetch stats (at most every 6 hours; --force to override)
.venv/bin/python analytics.py report       # the same comparison in the terminal
```

One-time setup, if you signed in before this existed: enable **YouTube Analytics API** in the
same Google Cloud project, then run `publisher.py auth youtube` again so the sign-in includes
read-only analytics access. YouTube's numbers lag about two days and private videos have no views.
Voices are recorded in each video's `.json` from now on; older videos show "not recorded".
`scripts/daily.sh` refreshes stats at the end of its pass.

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
