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

The saved configuration selects fully local generation with `qwen3.6:27b-q4_K_M`,
with one worker and a 16,384-token context. Start Ollama with
`bash scripts/serve_local.sh`, then run `ollama pull qwen3.6:27b-q4_K_M` in another
terminal before generating. The weights are about 17 GB, so a 12 GB GPU needs
CPU offloading and generation will be slower. Quality checks remain enabled;
fewer retries and lower energy use need to be measured rather than assumed.
Select Hybrid explicitly if you want Claude Code to handle writing.

Comment magnets favor deadpan social audacity and uncanny details with consequences.
A stronger wild detail is requested in 65% of stories (`wild_bait` in config.json);
it remains consistent across rewrites, non-graphic and clearly fictional.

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

1. In the Google Cloud console create a project, enable **YouTube Data API v3** and **YouTube Analytics API**, and create an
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


## YouTube full video and companion Short

Choose **YouTube · 30m + Short** in Batch settings. This targets a 30-minute
story and renders a 1920×1080 landscape full video plus a 1080×1920 companion
Short. Spoken duration varies with the story and voice settings. The Short
reuses the opening narration and footage with vertical captions; it reserves
at least five seconds for “Full story linked below” spoken aloud, with matching
text and a downward arrow. Total length is 179 seconds, within the Shorts limit.
It ends at a word boundary rather than a generated summary or a later scene.

Download both from the story viewer. Full videos stay in `videos/`; companion
Shorts and their upload metadata live in `videos/shorts/`. From the CLI:

```sh
.venv/bin/python story_engine.py --genre horror --count 1 --minutes 30
.venv/bin/python video_stage.py --id 123 --youtube-pair
```

Upload the full video first, then upload the companion Short manually. The
existing automatic publishing queue handles the full video only. In YouTube
Studio, edit the Short and set **Related video** to its matching full video;
this requires advanced feature access. That creates the clickable link below
the channel handle. The renderer cannot create that Studio link. Pairing notes
are included in the metadata and story viewer.

## Split-story folders

Splitting creates one folder per story: `videos/series/ID-genre-title/`.
All numbered parts and their metadata stay together in that folder, beginning
with `ID-genre-title-part-01.mp4`. Regular videos stay directly in `videos/`;
render runs no longer create batch folders. Existing files in older batch
folders remain accessible through the library, publishing lookup and deletion.

Enable **Split long stories into parts** and choose **Minutes per part**. The
length includes the repeated spoken headline. Vertical parts stay below three
minutes (179 seconds maximum). Parts 2 onward rewind approximately ten seconds
from the preceding part's endpoint, aligned to spoken word boundaries. The
original narration is reused, so the story continues without being rewritten.
For the final three seconds of each non-final part, ordinary captions are
replaced by `part N on profile`, using the next part's number. The final part
ends normally, with no reference to a nonexistent next part.

Part 1 is the primary video, and every subsequent part is in the same story
folder. Download each part from the library's
story viewer. Each file has its own part number in the upload title. The current
publishing queue handles the first part; upload subsequent parts manually in
order. Splitting and the YouTube full-video-plus-teaser mode are separate options.

```sh
.venv/bin/python video_stage.py --id 123 --split-minutes 2.9
```

## Live local output and video design

The **Generate** page streams the local model's answer while it works. The live
panel shows the current stage, elapsed time, character count and time since the
last chunk. Readable view extracts story text from a partial JSON draft; switch
on **Raw response** to inspect structured output. Follow output can be disabled
while reading, and the copy button copies the visible response. The activity log
keeps stage events and rejection feedback separate from the live answer.

Streaming applies to Ollama calls in local mode and the local stages of hybrid
mode. Claude CLI calls keep their existing stage logging. The stream contains
answer text only, not prompts or thinking fields. The browser reconnects
automatically and receives the latest snapshot. The display retains the latest
100,000 characters; the pipeline still receives the full answer. Stopping a
local job closes the model stream when its next chunk arrives. Restart the UI
process to load these changes; an already-running model request cannot be
converted to streaming in place.

Open **Video** for an editable title-card and caption preview. Change card
layout, channel name, font, colours, width, size and position, plus caption
colours, outline, grouping, animation and separate vertical/landscape positions.
Preview the opening, story captions or next-part ending on a plain background
or your footage. **Use open library story** supplies sample text from the story
you are reviewing. Preview text does not replace generated story titles.

**Effects** adds a colour grade (warm, cool, black and white, horror, VHS),
contrast, brightness and film grain to the footage, a soft white flash or quick
dip to black at each footage cut, and a fade in from and out to black. Defaults
leave all of these off, so existing designs render as before.

**Custom graphic** stores your own images in `assets/graphics/` (upload PNG,
WebP or JPEG; they are kept as PNG with transparency, up to 2160 px). Pick one
as an overlay (logo, sticker or full-frame border) and set its width, opacity,
position and whether it shows for the whole video, only with the title card, or
only after it. Drag it on the preview to move it. A graphic can also be the
post card's **Background image**, cropped to fill the card under the text. Use
only images you have the rights to.

**Save video design** stores the appearance in the `video` section of
`config.json`. Future renders, including paired exports and split parts, use
those settings and record them in their metadata. Preview changes do not alter
saved settings until you save, and saving is refused during a running job.

When adding your own story in the Library, choose **One full-length video**,
**Split into multiple videos**, or **Full video + opening Short**. These choices
are independent of the Generate form. Extra speed-up is off by default: your
configured narration speed still applies, but no further acceleration is added
to fit a Short. For a single vertical video you can explicitly enable **Allow
additional speed-up to fit a Short**. Splits and pairs keep the configured speed.

Import choices are saved with the story, including when using **Add only** or
when another job prevents immediate rendering. Open that story and click
**Render saved choices**, or use **Render missing videos**, to use those saved
choices later. **Add and render** renders only the newly added story.

## Production workspace

The workflow strip opens Create, stories needing your review, stories missing a
video, or videos ready to export. Counts refer to saved stories: a story needs
review until you give it a rating; “Video ready” means rendered, not approved
for publishing or uploaded.

The Library supports title, genre and ID searches with review/video filters.
Use **Add a story** to open the import form. Open a story to review its text,
rate it, preview the video and download exports. **Render missing videos**
starts the existing render job and opens Create to show its progress.

To recover a rejected draft, select **Show → Rejected drafts**, open the story,
read its rejection feedback, then click **Override rejection**. This approves that
saved draft in place, preserving its original scores and rejection reason. Wait
for the current batch to finish (or stop it) before overriding. Then use **Render
video** in the story viewer; approval alone does not start rendering or upload it.
The viewer also offers individual rendering for other approved stories.

Advanced batch options, live model output and scoring calibration expand when
needed. Batch progress shows rendered videos alongside approved stories and
revision counts. Restart the UI process and refresh the browser to load changes.

## Different local models for different tasks

In **Settings → Assign local models by task**, choose separate Ollama models for
story ideas, outlines, writing, corrections, continuity checks, quality scoring,
sample comparisons, and titles/upload details. The model dropdowns load
installed models automatically from Ollama when Settings opens or a picker is
focused. **Refresh model list** reloads them after a download; saved models that
are unavailable stay selected and are marked “not installed”. **Check local
models** checks every assignment for the selected backend. Save
settings while no job is running. Blank assignments use the default local model;
blank corrections use the writing model first, then the default.

For example, you can select your installed Gemma model for titles or outlines
and your installed Qwen model for corrections or continuity checks. These are
manual assignments; compare output quality and runtime before deciding which
model suits a task. Switching large models can add loading time and memory use.
The application does not download models automatically.

Assignments persist under `local_models` in `config.json`, using keys `premises`,
`beats`, `write`, `repair`, `continuity`, `score`, `compare`, and `metadata`.
Environment variables such as `STORY_LOCAL_MODEL_REPAIR` override saved defaults.
The existing `models` group remains for Claude models. Local mode uses local
models throughout; Hybrid keeps writing and corrections on Claude Code and uses
the local assignments for other stages. Corrections select the targeted copy
editor; complete rewrites and draft expansion still use the writing model.
Readiness checks include all active task models. Usage logs and live output show
the selected model for each call. Failed local calls do not fall back to Claude.


## Persistent model logs and token efficiency

Every new text-model call is saved locally under `out/model_logs/` as JSONL,
including calls from the CLI, UI, metadata generation and hybrid backends.
The activity toolbar's **Download model logs** button exports the archive as a
ZIP for inspection by another model. Set `STORY_MODEL_LOG_DIR` to choose another
archive folder. The default folder is gitignored with `out/`.

Records include full system/user prompts and schemas, model/backend settings,
raw answer text, elapsed time, available token counts, errors, validation failures,
retries, and approved/rejected drafts with scores and feedback. Join request,
response and validation records by `call_id`; group runs with `run_id` and app
sessions with `session_id`. UI activity lines and manual rejection overrides are
saved too. Logs survive UI resets and restarts, have no automatic retention cap,
and exclude environment variables and credential files. They contain the story
and sample text sent to models. Logging begins with new calls; old unsaved
transcripts cannot be reconstructed. A request without a response marks an
interrupted call. Model thinking is not included.

Length reduction now asks for sentence IDs to delete, for example
`{"drop":[3,7,8]}`, rather than repeating whole passages as `old` and `new`.
The hook and final sentence are protected, word limits are checked locally, and
normal quality checks still follow. Other repairs return replacement text for
numbered sentence ranges and get one attempt before the existing rewrite fallback.
Comparison rounds stop once the configured pass/fail result is decided, and small
batches request fewer unused premise ideas. JSON retries include validation
feedback. Actual savings depend on the story and backend; use recorded token
counts to compare runs rather than treating character counts as token estimates.

Intentional hypocrisy, double standards and self-serving narrator logic are preferred
comment bait. Writers should deliver them deadpan and record them in `comment_bait`;
reviewers and repairs preserve that irony while still checking events and cause and effect.

## Reducing rejected drafts and rotating names

Local writing now targets the requested word count by default instead of multiplying
it by 1.35. Short-story word targets are clamped below the actual acceptance ceiling
with space for the spoken headline, including when an explicit overshoot setting is
used. Writer examples longer than 125% of the target (minimum cutoff 250 words) are
excluded; local writing uses at most one eligible example. Full samples remain
available for comparison. Outcome-first cold opens are explicitly allowed by the
scoring rubric. Each repair category can be attempted once within the existing draft
budget, so fixing length need not force a full rewrite of a later continuity issue.

Character first names come from `data/first-names.txt`. The loader accepts ordinary
newlines and literal escaped `\r\n` separators. Each story receives six shuffled
names, used consistently by its plan, parts, rewrites and repairs. Named characters
are prompted to use that selection; extra characters can use roles. The selection
is saved in the draft scores. Names found in the last 100 drafts are avoided when
possible, and the in-process pool draws without replacement before cycling. Imported
stories retain their original names. Only the six selected names go into prompts.
Restart the app to load these changes; an already-running batch uses its loaded code.
