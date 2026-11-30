#!/usr/bin/env python3
"""
story_engine.py - original short-story generator with duplicate filtering and
an AI approval step. Output is a folder of approved stories ready for the
voiceover/video stage.

Pipeline per story:
  1. Claude proposes premises (given recent ones, so it avoids repeats)
  2. Premise similarity filter (embeddings vs everything already made)
  3. Claude writes the story from the surviving premise
  4. Duplicate checks: embedding similarity, and phrase overlap against each past story
  5. Claude scores it against a rubric (separate call)
  6. Head-to-head judging against your own samples ("which is better?"), because a model
     grading its own writing on a 1-10 scale tends to be generous
  7. Up to two rewrites using the feedback, then the premise is dropped
  8. Approved stories are saved to out/ and the SQLite store. Rejected drafts are stored
     too (status 'rejected:<reason>') so you can tune the thresholds from real data.

Setup (on your own machine):
    pip install -U anthropic numpy sentence-transformers
    export ANTHROPIC_API_KEY=sk-ant-...          # pay-per-token API route (recommended for volume)
  or, to use a Claude Pro/Max login through Claude Code instead:
    npm install -g @anthropic-ai/claude-code && claude    # log in once
    export STORY_BACKEND=cli                              # slower, shares your plan's usage limits
Local fallback (no API key or Claude Code usage):
    bash scripts/serve_local.sh             # keep this running in another terminal
    ollama pull qwen3:8b                    # one-time model download
    export STORY_BACKEND=local
    export STORY_LOCAL_MODEL=qwen3:8b
    python webui.py                        # or use story_engine.py as below
Samples (strongly recommended): create a samples/ folder with files named like
    horror_1.txt  horror_2.txt  aita_1.txt  revenge_1.txt  (genre_number.txt, plain story text)
They are shown to the writer as style references and used as the opponents in head-to-head judging.

Run:
    python story_engine.py --genre horror --count 5               # default: ~2.7 min, just under the 3 min limit
    python story_engine.py --genre askreddit --count 5 --minutes 1.5                     # several answers
    python story_engine.py --genre askreddit --count 5 --ask-style single                # one long answer
    python story_engine.py --genre horror --count 5 --minutes 5   # long-form (YouTube)

Your own stories (skip the AI writing, go straight to the video stage):
    python story_engine.py --import mystory.txt other.txt --genre aita
  Each file: the headline on the first line, a blank line, then the story.
    python story_engine.py --genre horror --count 20 --workers 5  # more in parallel

Without sentence-transformers it falls back to a simple built-in embedder.
That works, but it only catches near-identical wording, so install the real
one for proper "same idea, different words" detection.
"""

import argparse
import hashlib
import json
import math
import os
import random
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

import numpy as np

import local_story
import model_audit
import functools
import inspect
import app_config
import horror_seeds
import naming
import character_names

app_config.install_defaults()

STOP = threading.Event()  # set by the web UI to stop a run early

# ----------------------------------------------------------------- settings
MODEL = os.environ.get("STORY_MODEL", "claude-sonnet-5-5")
# Optionally use a different model per step, e.g. STORY_MODEL_WRITE=claude-opus-5-5 to spend more only on the writing.
# Steps: premises, beats, write, score, compare. Anything unset uses STORY_MODEL.
MODELS = {k: os.environ.get(f"STORY_MODEL_{k.upper()}") or MODEL for k in ("premises", "beats", "write", "continuity", "score", "compare", "metadata")}
DB_PATH = os.environ.get("STORY_DB", "stories.db")
OUT_DIR = Path(os.environ.get("STORY_OUT", "out"))
# "api" = Anthropic API key (pay per token). "cli" = Claude Code's `claude -p`, which
# uses whatever you are logged in with (a Pro/Max login if ANTHROPIC_API_KEY is unset).
BACKEND = os.environ.get("STORY_BACKEND", "api")
LOCAL_URL = os.environ.get("STORY_LOCAL_URL", "http://127.0.0.1:11434")
LOCAL_MODEL = os.environ.get("STORY_LOCAL_MODEL", "qwen3:8b")
LOCAL_STAGES = ("premises", "beats", "write", "repair", "continuity", "score", "compare", "metadata")
LOCAL_MODELS = {stage: os.environ.get(f"STORY_LOCAL_MODEL_{stage.upper()}", "").strip() for stage in LOCAL_STAGES}
LOCAL_CONTEXT = int(os.environ.get("STORY_LOCAL_CONTEXT", "16384"))
LOCAL_TIMEOUT = int(os.environ.get("STORY_LOCAL_TIMEOUT", "900"))
CLI_TIMEOUT = int(os.environ.get("STORY_CLI_TIMEOUT", "600"))  # seconds per `claude -p` call
# Style samples: put files like horror_1.txt, horror_2.txt, aita_1.txt in this folder.
SAMPLES_DIR = Path(os.environ.get("STORY_SAMPLES", "samples"))
SAMPLES_PER_PROMPT = int(os.environ.get("STORY_SAMPLES_PER_PROMPT", "2"))
# Writers see only the opening of each style sample. Whole Reddit posts (often 2,000+ words with edits and
# TL;DRs) made local write prompts fill the 16K context, so Ollama dropped the start of the prompt.
SAMPLE_WORDS = int(os.environ.get("STORY_SAMPLE_WORDS", "350"))

# Thinking depth per kind of call (API route only). Sonnet 5.5 thinks by default and the
# thinking counts against max_tokens, so small calls use a low effort.
EFFORT = {k: os.environ.get(f"STORY_EFFORT_{k.upper()}", v) for k, v in
          {"premises": "medium", "beats": "medium", "write": "medium", "continuity": "medium", "score": "low",
            "compare": "low", "metadata": "low"}.items()}
MAX_TOKENS = 16000

PREMISE_SIM_MAX = float(os.environ.get("STORY_PREMISE_SIM") or app_config.DEFAULTS.get("premise_sim", 0.78))    # reject premise if cosine similarity to any past premise is above this
STORY_SIM_MAX = 0.88      # reject written story if too similar to a past story
NGRAM_OVERLAP_MAX = 0.10  # reject if this fraction of a story's phrases is copied from ONE earlier story
NGRAM_COMMON_DF = 3       # phrases found in more than this many stories are stock phrases and are ignored
RECENT_PREMISES_IN_PROMPT = 25   # the embedding filter catches repeats, so a long list only costs tokens
PREMISE_BATCH_MAX = 10    # premises requested per call, however large --count is
PASS_MEAN = float(os.environ.get("STORY_PASS_MEAN") or app_config.DEFAULTS.get("pass_mean", 7.0))           # mean rubric score needed
PASS_MIN = 5              # no single score may be below this
# Local models get more drafts and repairs, but the same quality bar.
LOCAL_EXTRA_DRAFTS = int(os.environ.get("STORY_LOCAL_EXTRA_DRAFTS", "0"))  # measured: drafts 4-5 approved 5 of ~600; rewrites gain +0.05 on average
DROP_MEAN = float(os.environ.get("STORY_DROP_MEAN", "5.5"))  # a scored draft below this mean is not worth another draft (none approved started lower than 5.7)
DROP_PLOT_SCORE = 3       # twist or structure at/below this means the premise itself is broken, which rewrites repeat
LOCAL_REPAIR_LIMIT = 2    # times each kind of targeted repair may be used per story
PAIRWISE_ROUNDS = int(os.environ.get("STORY_PAIRWISE_ROUNDS", "2"))      # head-to-head judgings vs your samples (0 = off)
PAIRWISE_MIN_WINS = int(os.environ.get("STORY_PAIRWISE_MIN_WINS", "1"))  # wins needed out of those rounds
MAX_REWRITES = 2          # so up to three drafts per premise
MAX_REWRITES_LONG = 1     # long stories are written in parts, so each rewrite costs much more
PART_WORDS = 1200         # stories longer than ~1.5x this are written part by part (each part sees the story so far)
MAX_WORDS = int(os.environ.get("STORY_MAX_WORDS", "7000"))  # about 40 minutes read aloud
CONTINUITY_CHECK = os.environ.get("STORY_CONTINUITY", "1") != "0"  # separate editor pass for contradictions
ENGAGEMENT = os.environ.get("STORY_ENGAGEMENT", "1") != "0"        # end question + open loops for watch time
PREMISE_CHECK = os.environ.get("STORY_PREMISE_CHECK") or str(app_config.DEFAULTS.get("premise_check", True))
PREMISE_CHECK = PREMISE_CHECK.strip().lower() not in ("0", "false", "no", "off", "")   # screen premises before drafting
COMMENT_BAIT = os.environ.get("STORY_COMMENT_BAIT", "1") != "0"    # planted details viewers will call out
WORKERS = int(os.environ.get("STORY_WORKERS", "3"))  # stories written in parallel
DEFAULT_WPM = 170         # edge-tts en-GB-RyanNeural measured ~172 wpm at +0%, but rendered videos play faster
VIDEO_TAIL_SECONDS = 0.6  # silence the video stage adds after the narration


def voice_speed():
    """The post-synthesis voice speed currently configured (1.0 = unchanged); see video_stage --speed."""
    try:
        return max(0.5, float(os.environ.get("VIDEO_SPEED") or 1.0))
    except ValueError:
        return 1.0


def calibrate_wpm():
    """Return (wpm, samples). STORY_WPM wins; else the median wpm of rendered videos (needs 3), else the default."""
    env = os.environ.get("STORY_WPM")
    if env:
        return int(env), 0
    try:
        out = Path(os.environ.get("VIDEO_OUT", "videos"))
        db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
        try:
            rates = []
            folders = [out]
            batches = out / "batches"
            if batches.is_dir() and not batches.is_symlink():
                folders += [p for p in batches.iterdir() if p.name.startswith("batch-") and p.is_dir() and not p.is_symlink()]
            for f in sorted(p for folder in folders for p in folder.glob("[0-9]*.json") if not p.is_symlink()):
                try:
                    meta = json.loads(f.read_text(encoding="utf-8"))
                    if meta.get("series_parts"):
                        continue  # a part duration cannot calibrate the full story word count
                    row = db.execute("SELECT title, body FROM stories WHERE id=?", (int(meta["story_id"]),)).fetchone()
                    spoken = float(meta["duration"]) - VIDEO_TAIL_SECONDS
                    wpm = len(f"{row[0]} {row[1]}".split()) / (spoken / 60)
                    # A video made with a sped-up voice says how fast it was; convert to the speed used now, so
                    # videos rendered at different voice speeds still agree.
                    wpm *= voice_speed() / max(0.5, float(meta.get("voice_speed") or 1.0))
                except Exception:
                    continue
                if 100 <= wpm <= 300:
                    rates.append(wpm)
        finally:
            db.close()
        if len(rates) >= 3:
            rates.sort()
            mid = len(rates) // 2
            return round(rates[mid] if len(rates) % 2 else (rates[mid - 1] + rates[mid]) / 2), len(rates)
    except Exception:
        pass
    return DEFAULT_WPM, 0


WPM, WPM_SAMPLES = calibrate_wpm()
LENGTH_TOLERANCE = 0.18   # long-form drafts more than this far from the target word count are rejected
SHORT_FORM_SECONDS = (62, 176)  # short-form drafts are accepted when the estimated spoken time is in this range
SHORT_FORM_TARGET_SHARE = (0.6, 1.25)  # ...and the body is within this share of the target word count
LOCAL_WORD_OVERSHOOT = float(os.environ.get("STORY_LOCAL_OVERSHOOT", "1.0"))  # neutral by default; short-form adjustments are clamped to accepted bounds
# Claude overshoots short targets by roughly 15-25% (537-566 words for a 459-word request), so it is asked for less.
CLAUDE_WORD_FACTOR = float(os.environ.get("STORY_CLAUDE_LENGTH_FACTOR", "0.88"))
# The video stage speeds narration up to fit under the Shorts limit; a slight speed-up is inaudible, so accept it.
SHORT_FORM_SPEEDUP = float(os.environ.get("STORY_SHORT_SPEEDUP", "1.10"))
# A draft too long for one Short is accepted as a series: the video stage splits it into 2..MAX_PARTS videos.
MAX_PARTS = max(1, int(os.environ.get("STORY_MAX_PARTS", "3")))   # 1 = never split, reject long drafts
SERIES_MAX_SHARE = 2.0     # ...but never more than this multiple of the target words
SERIES_OVERLAP_SECONDS = 10.0   # each part repeats this much of the previous one
LENGTH_REPAIR_SLACK = 0.30  # drafts this close to the accepted range are edited to length instead of rewritten
LONG_FORM_WORDS = 300     # above this, plan beats first
DEFAULT_MINUTES = float(os.environ.get("STORY_MINUTES", "2.7"))  # story body; with the headline read first this
                          # lands just under the 3 min Shorts/Reels limit (the video stage speeds up anything over)
SHORT_FORM_MAX_WORDS = 3 * WPM  # up to here the story is written as vertical short-form (hook rules apply)
MAX_FAILURE_STREAK = 5    # stop the run after this many consecutive API/network failures

GENRES = {
    "horror": horror_seeds.GENRE_TEXT,
    "aita": (
        "first-person 'Am I in the wrong?' style interpersonal dilemma with specific, vivid "
        "details, an outrageous demand or serious betrayal, a spoken confrontation, lasting "
        "consequences, and a closing line that asks the viewer "
        "to judge (e.g. 'So... was I wrong?'). Never spell out the acronym AITA."
    ),
    "revenge": (
        "first-person revenge or malicious compliance story where a brazen abuse of power meets a costly, "
        "clever comeuppance without anyone being seriously harmed."
    ),
    "mystery": (
        "short first-person mystery with a strange discovery and a twist that recontextualises "
        "an early detail."
    ),
    "askreddit": "",  # filled in by genre_text(): depends on ASK_STYLE and the target length
}

# AskReddit answer style: "multi" = several shorter replies per video, "single" = one long reply.
ASK_STYLES = ("multi", "single")
ASK_STYLE = os.environ.get("STORY_ASK_STYLE", "multi")
_RUN_WORDS = [LONG_FORM_WORDS]  # target length of the current run (one run at a time)


def genre_text(genre: str) -> str:
    """The format description given to every prompt for this genre."""
    if genre != "askreddit":
        return GENRES[genre]
    head = ("replies to an open question thread, in the style of popular 'Ask' forums. The headline IS the "
            "question (e.g. 'People Who Worked Night Shifts, What Is The Strangest Thing You Saw?'). ")
    if ASK_STYLE == "single":
        return head + ("The body is one person's complete first-person story answering the question, "
                       "with a full arc (setup, escalation, payoff). Start directly with the story. "
                       "Do not add an introduction such as 'The top reply said', 'One person wrote', "
                       "or a numbered Story label. Never name a real website or app.")
    words = _RUN_WORDS[0]
    n = max(4, min(20, round(words / 110)))
    return head + (f"The body is about {n} replies from different people (roughly {words // n} words each), each "
                   "a complete first-person mini-story with its own specific detail and payoff, different in tone "
                   "from the one before, the strongest saved for last. Introduce each with exactly 'Story 1.', "
                   "'Story 2.', 'Story 3.', and so on, numbered consecutively from one across the whole video. "
                   "These are short spoken labels, not markdown headings; keep the digits in these labels. "
                   "Do not use transitions like 'The top reply said', 'One person wrote', or 'Another reply said'. "
                   "For a story continued across writing parts, do not repeat its label or restart the numbering. "
                   "Never name a real website or app.")

# What the headline (shown on the opening card and read aloud first) should look like, per genre.
HEADLINES = {
    "horror": horror_seeds.HEADLINE,
    "askreddit": "the question being asked, 8-20 words, Title Case, ending in a question mark",
}
# Kept short: the headline is read aloud first and eats into the three-minute budget.
DEFAULT_HEADLINE = ("a broad, open question to a story forum, 8-14 words, Title Case, ending in a question mark, that "
                    "anyone could answer with their own story. Name only the kind of person or situation (a landlord, "
                    "a coworker, a wedding) and never the plot: no objects, places, numbers or sequence of events from "
                    "the story, and no 'and' joining two ideas. The story itself supplies the specifics, so the question "
                    "must stay general enough to fit it without giving anything away, and the story must really answer it "
                    "(e.g. 'What Is The Pettiest Revenge You Ever Pulled On A Boss?' or "
                    "'Who Else Has Gotten Revenge On A Landlord?')")
HEADLINES["aita"] = ("a short question to the forum, 8-14 words, Title Case, ending in a question mark, asking whether "
                     "the narrator was wrong, naming one situation and no more, without spelling out the acronym "
                     "(e.g. 'Was I Wrong To Tell My Sister What Not To Wear?')")

SAFETY_RULES = (
    "All characters and events are fictional. No identifiable real people, real tragedies or real brands as villains. "
    "No graphic violence, sexual content, self-harm, slurs, profanity, drugs or harm to children. "
    "Intense betrayal, manipulation, furious arguments, non-graphic danger, exposure of wrongdoing, "
    "and serious financial or relationship consequences are allowed."
)

STORY_CRAFT = """- Build around a consequential conflict: make clear what the narrator could lose and what the
  opposing character wants. Escalate through choices, evidence and consequences, not random disasters.
- Be bold: an outrageous demand, intimate betrayal, public exposure or a threat becoming real.
  Let the antagonist double down, but give them a credible motive. Earn the eventual consequence.
- Dramatise decisive confrontations in direct quoted dialogue: accusation, denial, counterattack,
  then a line or action that changes who has power. Aim for roughly a third spoken dialogue when
  characters interact. Include a sustained exchange, not just isolated quotes. Do not force dialogue
  into solitary horror; a call, recording or remembered warning can work if natural.
- Replace 'we argued' and 'she was furious' with actual words and telling actions. Give characters
  distinct voices. Keep speaker identity clear for a listener: short attribution or an action naming
  the speaker when turns could be confused. No character labels or screenplay formatting.
- Keep a clear causal thread: establish who is present, what they want, and where the scene is.
  Bridge changes of time and place with a short concrete transition. Each paragraph should follow
  from the last; reveal enough context to understand the conflict before adding another twist.
- Write for one narrator reading aloud in connected, conversational sentences. Weave age, job and
  background into sentences with a subject and verb, never note-like fragments, and keep only facts that
  matter. Short impact lines are occasional emphasis. New paragraph for speaker changes or emotional turns.
  Avoid repeated ellipses, all-caps emphasis, nested quotes and long speeches with no reactions.
- Let the narrator react between exchanges so the listener understands why a line matters.
- Deliver resolution, not just a last-second reveal. By the end the listener must understand what
  happened, why the central character did it, and how the main clues connect. Establish the motive
  through evidence or dialogue, not an unsupported explanation added at the end.
- Reserve the final ten to fifteen percent for the reveal AND a brief concrete aftermath: what action
  was taken, what happened to the people involved, and where the narrator stands now. Give the
  listener emotional closure, reassurance or a clear reckoning that fits the genre. A dark ending
  can still resolve the central question. Never stop on an accusation, threat or unexplained twist.
  Avoid forced forgiveness, a moral lecture or a long recap; a few specific sentences can close it.
- Style examples are references only: these dialogue, intensity and flow instructions take priority
  over quieter or narration-heavy examples.
"""

def craft_for(genre):
    """Horror needs dread and an unresolved ending, the opposite of the conflict-and-closure default."""
    return horror_seeds.CRAFT if genre == "horror" else STORY_CRAFT


HOOK_RULES = """- The hook decides whether anyone keeps watching. Open with a cold open: the single most shocking, specific
  moment or claim in the story, at its point of highest tension, not the set-up. The first sentence is twelve
  words or fewer, plain and concrete (an exact time, number, person or quoted line works well) and raises a
  question the viewer needs answered. The second sentence makes that question worse or raises the stakes. Say
  who and where only after the hook. Examples of the strength wanted, never to be reused: "At 3:07 a.m. my
  daughter told me who was standing behind me." "The bride's father read my bank statement aloud." "I counted
  the guests at my own wedding. There was one too many."
- Be bold and sensational, but honest: the story must deliver everything the hook promises, and the hook must
  never be graphic or gory. Never open with a greeting, 'So', 'Let me tell you', 'I never thought', your name or
  age, the weather, a date, a general statement, or waking up. Do not use the stock phrase 'I told myself it
  was just...'.
"""

SCORE_KEYS = ["hook", "twist", "pacing", "voice", "tts"]

# JSON schemas for the API route (structured outputs). The CLI route ignores them and relies on the prompt.
PREMISE_SCHEMA = {
    "type": "object",
    "properties": {"premises": {"type": "array", "items": {
        "type": "object",
        "properties": {"premise": {"type": "string"}, "twist": {"type": "string"}, "hook": {"type": "string"}},
        "required": ["premise", "twist", "hook"], "additionalProperties": False}}},
    "required": ["premises"], "additionalProperties": False,
}
BAIT_PROP = {"comment_bait": {"type": "array", "items": {"type": "string"}}}  # optional: what was planted
STORY_SCHEMA = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "body": {"type": "string"}, **BAIT_PROP},
    "required": ["title", "body"], "additionalProperties": False,
}
SCORE_SCHEMA = {
    "type": "object",
    "properties": {**{k: {"type": "number"} for k in SCORE_KEYS + ["structure"]},
                   "policy_ok": {"type": "boolean"}, "notes": {"type": "string"}},
    "required": SCORE_KEYS + ["structure", "policy_ok", "notes"], "additionalProperties": False,
}
PART_SCHEMA = {
    "type": "object", "properties": {"body": {"type": "string"}, **BAIT_PROP}, "required": ["body"],
    "additionalProperties": False,
}
CONTINUITY_SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}, "issues": {"type": "array", "items": {
        "type": "object",
        "properties": {"problem": {"type": "string"}, "quote_a": {"type": "string"}, "quote_b": {"type": "string"}},
        "required": ["problem", "quote_a", "quote_b"], "additionalProperties": False}}},
    "required": ["ok", "issues"], "additionalProperties": False,
}
PREMISE_CHECK_SCHEMA = {
    "type": "object",
    "properties": {"verdicts": {"type": "array", "items": {
        "type": "object",
        "properties": {"n": {"type": "number"}, "ok": {"type": "boolean"}, "problem": {"type": "string"}},
        "required": ["n", "ok", "problem"], "additionalProperties": False}}},
    "required": ["verdicts"], "additionalProperties": False,
}
COMPARE_SCHEMA = {
    "type": "object",
    "properties": {"winner": {"type": "string", "enum": ["A", "B"]}, "reason": {"type": "string"}},
    "required": ["winner", "reason"], "additionalProperties": False,
}


# ----------------------------------------------------------------- LLM layer
class LLMError(RuntimeError):
    """Any failure to get a usable reply from the model."""


class LLMRefusal(LLMError):
    """The model declined to answer (stop_reason 'refusal')."""


class LLMTruncated(LLMError):
    """The reply ran out of max_tokens before it finished."""


_client = None
_client_lock = threading.Lock()
_warned = set()


def _warn_once(key, msg):
    if key not in _warned:
        _warned.add(key)
        print(f"[warn] {msg}", file=sys.stderr)


# Each run and its workers share a tracker; separate runs never share counters.
_usage_context = threading.local()
_USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


class UsageLog:
    def __init__(self):
        self.run_id = uuid.uuid4().hex
        self.path = Path(os.environ.get("STORY_USAGE_LOG", str(OUT_DIR / "usage.jsonl")))
        self.lock = threading.Lock()
        self.totals = {}

    def record(self, stage, model, backend, usage, elapsed, status):
        # Missing usage is unknown, never a zero-token estimate.
        counts = {k: int(usage.get(k) or 0) for k in _USAGE_KEYS} if usage is not None else {}
        event = dict(type="call", run_id=self.run_id, timestamp=time.time(), stage=stage,
                     model=model, backend=backend, seconds=round(elapsed, 3), status=status,
                     usage_available=usage is not None, **counts)
        with self.lock:
            total = self.totals.setdefault(stage, Counter())
            total["calls"] += 1
            total["unknown_calls"] += usage is None
            total.update(counts)
            self._append(event)
            tokens = sum(counts.values())
            print(f"[usage] {stage} ({model}): {tokens:,} tokens" if usage is not None
                  else f"[usage] {stage} ({model}): usage unavailable ({status})")

    def _append(self, event):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(event) + "\n")
        except OSError as e:
            _warn_once("usage_log", f"Could not save usage log: {e}")

    def summary(self, approved):
        with self.lock:
            total = sum(sum(v[k] for k in _USAGE_KEYS) for v in self.totals.values())
            unknown = sum(v["unknown_calls"] for v in self.totals.values())
            for stage, v in sorted(self.totals.items(), key=lambda item: sum(item[1][k] for k in _USAGE_KEYS), reverse=True):
                print(f"[usage total] {stage}: {v['calls']} calls; input {v['input_tokens']:,}, "
                      f"output {v['output_tokens']:,}, cache write {v['cache_creation_input_tokens']:,}, "
                      f"cache read {v['cache_read_input_tokens']:,}; unknown {v['unknown_calls']}")
            average = round(total / approved) if approved else None
            print(f"[usage total] {total:,} reported tokens; {approved} approved; "
                  f"tokens per approved: {average if average is not None else 'n/a'}; "
                  f"calls with unknown usage: {unknown}. Log: {self.path}")
            self._append(dict(type="summary", run_id=self.run_id, timestamp=time.time(),
                              approved=approved, reported_tokens=total, tokens_per_approved=average,
                              unknown_calls=unknown, stages=self.totals))


def record_usage(stage, model, backend, usage, started, status):
    model_audit.capture_usage(usage=usage, actual_model=model, backend=backend, stop_reason=status)
    tracker = getattr(_usage_context, "tracker", None)
    if tracker is not None:
        tracker.record(stage, model, backend, usage, time.monotonic() - started, status)


def audit_event(kind, **fields):
    tracker = getattr(_usage_context, "tracker", None)
    model_audit.append(OUT_DIR, kind, run_id=tracker.run_id if tracker else None,
                       story_context=getattr(_usage_context, "story_context", None), **fields)


def logged_model_call(fn):
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        values = bound.arguments
        stage = values.get("stage", "unknown")
        backend = ("local" if fn.__name__ == "ask_local" else "cli" if fn.__name__ == "ask_cli"
                   else backend_for_stage(stage))
        model = (local_model_for_stage(stage) if backend == "local" else
                 (MODELS.get("write" if stage == "repair" else stage) or MODEL) if backend == "cli"
                 else values.get("model") or MODEL)
        tracker = getattr(_usage_context, "tracker", None)
        with model_audit.call(OUT_DIR, run_id=tracker.run_id if tracker else None, stage=stage,
                             story_context=getattr(_usage_context, "story_context", None),
                             backend=backend, model=model, system=values["system"], user=values["user"],
                             schema=values.get("schema"), max_tokens=values.get("max_tokens"),
                             effort=values.get("effort"),
                             local_context=LOCAL_CONTEXT if backend == "local" else None):
            result = fn(*args, **kwargs)
            model_audit.capture_response(result)
            return result
    return wrapped


@logged_model_call
def ask_cli(system: str, user: str, stage="unknown") -> str:
    """Run Claude Code in print mode. Needs `claude` installed and logged in.
    The prompt goes in on stdin (command-line arguments are limited to about 128 KB), and the
    command runs from an empty temp folder so Claude Code does not pick up project files."""
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}  # force login auth
    prompt = f"{user}\n\nReply with the requested output only."
    # Replace Claude Code's own system prompt and drop its tools, MCP servers and skills: by default every
    # call carried ~26K tokens of agent context (measured), far more than the story prompt itself.
    lean = ["--system-prompt", system, "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
            "--no-session-persistence"]
    model_audit.capture_usage(cli_prompt=prompt, cli_options={"output_format": "json", "tools_requested": False,
                                                              "lean_flags": lean[2:]})
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="storyengine_") as cwd:
        try:
            # Without --model, `claude -p` uses Claude Code's own default (often Opus), ignoring config.json.
            model = MODELS.get("write" if stage == "repair" else stage) or MODEL
            r = subprocess.run(["claude", "-p", "--output-format", "json", "--model", model, *lean], input=prompt,
                               capture_output=True, text=True,
                               timeout=CLI_TIMEOUT, env=env, cwd=cwd)
        except subprocess.TimeoutExpired as exc:
            model_audit.capture_response(str(exc.stdout or ""), stderr=str(exc.stderr or ""))
            record_usage(stage, "cli-default", "cli", None, started, "timeout")
            raise LLMError(f"claude -p timed out after {CLI_TIMEOUT}s")
        except FileNotFoundError:
            raise LLMError("The `claude` command was not found. Install Claude Code and log in, or use STORY_BACKEND=api.")
    model_audit.capture_response(r.stdout, stderr=r.stderr, returncode=r.returncode)
    try:
        result = json.loads(r.stdout)
    except (ValueError, TypeError):
        record_usage(stage, "cli-default", "cli", None, started, "invalid_cli_response")
        raise LLMError(f"claude -p did not return JSON metadata: {r.stderr[:300]}")
    model_audit.capture_response(result.get("result", ""), cli_stdout=r.stdout)
    record_usage(stage, ",".join(result.get("modelUsage", {})) or "cli-default", "cli",
                 result.get("usage"), started, "error" if r.returncode or result.get("is_error") else "ok")
    if r.returncode != 0 or result.get("is_error"):
        raise LLMError(f"claude -p failed: {str(result.get('result') or r.stderr)[:300]}")
    return result.get("result", "")


LOCAL_STREAM_OBSERVER = None  # Installed only by the web UI during a job.


def local_model_for_stage(stage):
    return LOCAL_MODELS.get(stage) or (LOCAL_MODELS.get("write") if stage == "repair" else None) or LOCAL_MODEL


def local_stage_models():
    """Effective models used by the current backend, in pipeline order."""
    return {stage: local_model_for_stage(stage) for stage in LOCAL_STAGES if backend_for_stage(stage) == "local"}


@logged_model_call
def ask_local(system, user, max_tokens, schema, stage):
    selected_model = local_model_for_stage(stage)
    started = time.monotonic()
    observer, call_id = LOCAL_STREAM_OBSERVER, uuid.uuid4().hex
    def emit(kind, **fields):
        if kind == "delta":
            model_audit.capture_delta(fields.get("text", ""))
        if observer:
            try:
                observer({"type": kind, "call_id": call_id, "stage": stage, "model": selected_model, **fields})
            except Exception:
                pass  # Preview failures must never discard a story.
    emit("start")
    estimate = (len(system) + len(user)) / 3.2   # rough tokens; English prose runs ~3.5-4 characters per token
    if estimate > LOCAL_CONTEXT * 0.7:
        _warn_once(f"context_{stage}", f"The {stage} prompt is about {estimate:,.0f} tokens, most of the "
                   f"{LOCAL_CONTEXT:,}-token local context. Ollama drops the start of prompts that do not fit and "
                   "leaves little room for the answer. Lower STORY_SAMPLES_PER_PROMPT or STORY_SAMPLE_WORDS, or raise "
                   "the context size in Settings.")
    streaming = {"on_chunk": lambda text: emit("delta", text=text), "cancelled": STOP.is_set} if observer else {}
    try:
        result = local_story.chat(LOCAL_URL, selected_model, LOCAL_CONTEXT, system, user,
                                  schema, max_tokens, stage, LOCAL_TIMEOUT, **streaming)
    except (RuntimeError, ValueError) as exc:
        record_usage(stage, selected_model, "local", None, started, "error")
        emit("error", error=str(exc), stopped=STOP.is_set())
        raise LLMError(str(exc)) from exc
    available = 'prompt_eval_count' in result and 'eval_count' in result
    usage = {"input_tokens": result['prompt_eval_count'], "output_tokens": result['eval_count']} if available else None
    record_usage(stage, result.get("model", selected_model), "local", usage, started, result.get("done_reason", "stop"))
    model_audit.capture_response(result.get('message', {}).get('content'), local_timings={k: result[k] for k in ('total_duration', 'load_duration', 'prompt_eval_duration', 'eval_duration') if k in result})
    if result.get("done_reason") == "length":
        emit("error", error="Response reached its output limit; the draft will be repaired or retried.")
        raise LLMTruncated("Local model hit its output limit. Try a shorter story or increase the local context size.")
    text = result.get("message", {}).get("content")
    if not isinstance(text, str) or not text.strip():
        emit("error", error="Local model returned no story text.")
        raise LLMError("Local model returned no story text. Try a model that supports non-thinking responses.")
    emit("finish", output_tokens=result.get("eval_count"), input_tokens=result.get("prompt_eval_count"))
    return text


def backend_for_stage(stage):
    """Hybrid reserves Claude Code for prose, including targeted repairs."""
    if BACKEND == "hybrid":
        if stage in ("write", "repair"):
            return "cli"
        if stage in ("premises", "beats", "continuity", "score", "compare", "metadata"):
            return "local"
        raise ValueError(f"Unknown hybrid stage: {stage}")
    return BACKEND


@logged_model_call
def ask(system: str, user: str, max_tokens: int = MAX_TOKENS, effort: str | None = None, schema: dict | None = None,
        model: str | None = None, stage: str = "unknown") -> str:
    """Route the stage to its configured backend and return the text.
    The API route sends no sampling parameters; local mode uses its own generation settings."""
    backend = backend_for_stage(stage)
    if backend == "local":
        return ask_local(system, user, max_tokens, schema, stage)
    if backend == "cli":
        return ask_cli(system, user, stage)  # note: CLI mode cannot set effort, max_tokens or a schema
    global _client
    with _client_lock:
        if _client is None:
            import anthropic  # imported lazily so the file loads without it

            _client = anthropic.Anthropic(max_retries=6)  # backs off automatically on rate limits
    import anthropic

    kwargs = dict(model=model or MODEL, max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": user}])
    cfg = {}
    if effort:
        cfg["effort"] = effort
    if schema:
        cfg["format"] = {"type": "json_schema", "schema": schema}
    started = time.monotonic()
    try:
        # extra_body works with any SDK version, so an older `anthropic` package does not break this
        resp = _client.messages.create(**kwargs, extra_body={"output_config": cfg}) if cfg else _client.messages.create(**kwargs)
    except anthropic.BadRequestError as e:
        if not cfg:
            raise
        _warn_once("cfg", f"API rejected effort/structured-output settings ({str(e)[:120]}); retrying without them. "
                          f"If you changed STORY_MODEL, this model may not support them.")
        try:
            audit_event("model_retry", call_id=model_audit.last_call_id(), reason=str(e), structured_output_disabled=True)
            resp = _client.messages.create(**kwargs)
        except Exception:
            record_usage(stage, model or MODEL, "api", None, started, "error")
            raise
    except Exception:
        record_usage(stage, model or MODEL, "api", None, started, "error")
        raise
    usage = getattr(resp, "usage", None)
    record_usage(stage, getattr(resp, "model", model or MODEL), "api",
                 {k: getattr(usage, k, 0) for k in _USAGE_KEYS} if usage is not None else None,
                 started, resp.stop_reason)
    model_audit.capture_response("".join(b.text for b in resp.content if getattr(b, "type", "") == "text"))
    if resp.stop_reason == "refusal":
        raise LLMRefusal("The model declined to answer this request.")
    if resp.stop_reason == "max_tokens":
        raise LLMTruncated(f"Reply was cut off at max_tokens={max_tokens} (thinking counts toward this).")
    return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")


def parse_json(text: str):
    """Pull the first JSON object/array out of a model reply, tolerating code fences."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()
    # Try whichever bracket opens first, so {"issues": [...]} is not mistaken for its inner list
    pairs = sorted((("[", "]"), ("{", "}")), key=lambda oc: (text.find(oc[0]) == -1, text.find(oc[0])))
    for opener, closer in pairs:
        start, end = text.find(opener), text.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError(f"No valid JSON in reply: {text[:200]!r}")


def ask_json(system, user, schema, effort, max_tokens=MAX_TOKENS, validate=None, tries=2, model=None, stage="unknown"):
    """ask() + parse + validate, retrying once on a malformed or truncated reply. Refusals are not retried."""
    last = None
    for attempt in range(tries):
        retry_user = user if not attempt else user + f"\nLast reply failed validation: {str(last)[:180]}. Return corrected compact JSON only."
        try:
            data = parse_json(ask(system, retry_user, max_tokens=max_tokens, effort=effort, schema=schema, model=model, stage=stage))
            if validate:
                validate(data)
            audit_event("model_validation", call_id=model_audit.last_call_id(), stage=stage, status="ok")
            return data
        except LLMRefusal:
            raise
        except (ValueError, KeyError, TypeError, LLMTruncated) as e:
            audit_event("model_validation", call_id=model_audit.last_call_id(), stage=stage, status="error", error_type=type(e).__name__, error=str(e))
            last = e
    raise LLMError(f"No usable reply after {tries} tries: {last}")


def need_text(d, *keys):
    if not isinstance(d, dict):
        raise ValueError("expected a JSON object")
    for k in keys:
        if not isinstance(d.get(k), str) or not d[k].strip():
            raise ValueError(f"missing or empty {k!r}")


# ----------------------------------------------------------------- embeddings
class Embedder:
    """sentence-transformers if available, otherwise a hashed char-ngram fallback."""

    DIM = 512

    def __init__(self):
        self.model = None
        self._lock = threading.Lock()
        try:
            from sentence_transformers import SentenceTransformer

            self.model = SentenceTransformer("all-MiniLM-L6-v2")
            self.kind = "minilm"
        except Exception:
            self.kind = "fallback"
            print(
                "[warn] sentence-transformers not found; using weak fallback embedder. "
                "pip install sentence-transformers for real similarity detection.",
                file=sys.stderr,
            )

    def embed(self, text: str) -> np.ndarray:
        if self.model is not None:
            with self._lock:
                v = np.asarray(self.model.encode(text, normalize_embeddings=True), dtype=np.float32)
            return v
        # fallback: hashed word unigrams + bigrams
        words = re.findall(r"[a-z']+", text.lower())
        feats = words + [f"{a} {b}" for a, b in zip(words, words[1:])]
        v = np.zeros(self.DIM, dtype=np.float32)
        for f in feats:
            h = int(hashlib.md5(f.encode()).hexdigest(), 16)
            v[h % self.DIM] += 1.0 if (h >> 20) & 1 else -1.0
        n = np.linalg.norm(v)
        return v / n if n else v


_EMBEDDER = None
_EMBEDDER_LOCK = threading.Lock()


def get_embedder() -> "Embedder":
    """One embedder per process: loading the model takes seconds, and the web UI starts many runs."""
    global _EMBEDDER
    with _EMBEDDER_LOCK:
        if _EMBEDDER is None:
            _EMBEDDER = Embedder()
        return _EMBEDDER


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b))  # vectors are normalised


# ----------------------------------------------------------------- storage
def open_db(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, check_same_thread=False, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")  # the web UI can read while a run (or the video stage) writes
    db.execute(
        """CREATE TABLE IF NOT EXISTS stories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created REAL, genre TEXT, premise TEXT, twist TEXT,
            title TEXT, body TEXT, status TEXT, scores TEXT,
            premise_emb BLOB, story_emb BLOB, human_rating REAL)"""
    )
    if "human_rating" not in {r[1] for r in db.execute("PRAGMA table_info(stories)")}:
        db.execute("ALTER TABLE stories ADD COLUMN human_rating REAL")  # databases made by earlier versions
    if "words" not in {r[1] for r in db.execute("PRAGMA table_info(stories)")}:
        db.execute("ALTER TABLE stories ADD COLUMN words INTEGER")  # exact len(body.split()), so lists need not load bodies
    for sid, body in db.execute("SELECT id, body FROM stories WHERE words IS NULL").fetchall():
        db.execute("UPDATE stories SET words=? WHERE id=?", (len((body or "").split()), sid))
    db.execute(
        """CREATE TABLE IF NOT EXISTS premises (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created REAL, genre TEXT, premise TEXT, twist TEXT, emb BLOB)"""
    )
    db.commit()
    return db


def blob(v: np.ndarray) -> bytes:
    return np.asarray(v, dtype=np.float32).tobytes()


def unblob(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)


def all_premise_embs(db):
    return [unblob(r[0]) for r in db.execute("SELECT emb FROM premises")]


def all_story_embs(db):
    return [unblob(r[0]) for r in db.execute("SELECT story_emb FROM stories WHERE status='approved' AND length(story_emb)>0")]


def recent_premises(db, genre, n):
    rows = db.execute(
        "SELECT premise, twist FROM premises WHERE genre=? ORDER BY id DESC LIMIT ?", (genre, n)
    ).fetchall()
    return [f"{p} (twist: {t})" for p, t in rows]


# ----------------------------------------------------------------- text checks
def _grams(text: str, n: int = 4):
    words = re.findall(r"[a-z']+", text.lower())
    return {hash(tuple(words[i : i + n])) for i in range(len(words) - n + 1)}


class NgramIndex:
    """Phrase overlap measured against each past story separately.

    Every 4-word phrase is indexed with the stories that contain it. Phrases that turn up in more than
    `common_df` stories are stock phrases ("at the end of", "i don't know what") and are ignored, so they
    cannot pile up and make the check reject everything as the library grows. The score for a new story is
    the largest share of its phrases that came from any ONE earlier story."""

    COMMON = False

    def __init__(self, common_df: int = NGRAM_COMMON_DF):
        self.common_df = common_df
        self.owners: dict[int, object] = {}  # phrase hash -> tuple of story keys, or COMMON

    def add(self, key, text: str):
        for g in _grams(text):
            cur = self.owners.get(g)
            if cur is None:
                self.owners[g] = (key,)
            elif cur is self.COMMON or key in cur:
                continue
            elif len(cur) >= self.common_df:
                self.owners[g] = self.COMMON
            else:
                self.owners[g] = cur + (key,)

    def overlap(self, text: str):
        grams = _grams(text)
        if not grams:
            return 0.0, None
        hits = Counter()
        for g in grams:
            cur = self.owners.get(g)
            if cur:  # not None and not COMMON
                hits.update(cur)
        if not hits:
            return 0.0, None
        key, n = hits.most_common(1)[0]
        return n / len(grams), key


def max_sim(vec, others) -> float:
    return max((cosine(vec, o) for o in others), default=0.0)


# ----------------------------------------------------------------- stages
PREMISE_SETTINGS = ["a wedding", "a hospital ward", "a family funeral", "a small-town school board", "a restaurant kitchen",
    "a long-haul flight", "a landlord's building", "a high-school reunion", "a gym", "a neighbourhood association",
    "a start-up office", "a ferry", "a church fundraiser", "a bakery", "a used-car lot", "a university lab",
    "a camping trip", "a co-working space", "an apartment lift", "a family holiday dinner", "a thrift shop",
    "a youth football club", "a dog park", "a shared flat", "a call centre", "a farmers' market"]
PREMISE_ANTAGONISTS = ["the narrator's sibling", "a new stepparent", "a best friend", "a manager who takes credit",
    "a neighbour with a petty feud", "an in-law", "an ex-partner", "a roommate", "a rival coworker", "a smug cousin",
    "a self-appointed rule enforcer", "a customer who lies", "a landlord", "a teammate", "a former mentor"]
PREMISE_MOVES = ["a public humiliation", "a stolen idea or credit", "a lie that spreads", "a broken promise",
    "an unfair accusation", "a betrayal of trust", "being locked out or excluded", "a cruel prank",
    "sabotage of something the narrator built", "a disinherited or ignored person", "a rule bent for favourites"]
PREMISE_BANNED = ("Do NOT build a premise around a demanded fee, surcharge, permit, deposit, ransom or hostage-for-money "
                  "scheme: the library is full of those. "
                  "If the twist rests on a legal or contract technicality, state the mechanism in one plain sentence and "
                  "make sure it is internally consistent: judges mark broken legal logic as a plot failure.")


def variety_seeds(genre, n):
    """Give each premise its own setting, antagonist and wrong done to the narrator, chosen in code.

    A small local model otherwise repeats whichever template it used last."""
    if genre not in ("revenge", "aita", "mystery"):
        return ""
    lines = [f"{i}. setting: {random.choice(PREMISE_SETTINGS)}; antagonist: {random.choice(PREMISE_ANTAGONISTS)}; "
             f"the wrong done: {random.choice(PREMISE_MOVES)}" for i in range(1, n + 1)]
    return "Build premise number i from its own constraints:\n" + "\n".join(lines) + "\n" + PREMISE_BANNED


def propose_premises(genre: str, n: int, avoid: list[str]):
    """Returns (valid premises, number of malformed entries that were skipped)."""
    if genre == "horror":
        avoid = [a.split(" (twist:")[0][:110] for a in avoid[:12]]  # a long list of one template anchors the model
        premise_focus = (f"Each premise must be built from its own constraints below (use all of them):\n"
                         f"{horror_seeds.seed_lines(n)}\n\nDo NOT write any of these, the library is full of them:\n"
                         f"{horror_seeds.BANNED}\nWrite each premise as a specific, concrete situation, not a category.\n"
                         f"{horror_seeds.PREMISE_NOTE}")
    else:
        premise_focus = ("Propose premises with room for a confrontation and escalating consequences.\n"
                         + variety_seeds(genre, n))
    avoid_txt = "\n".join(f"- {a}" for a in avoid) or "(none yet)"
    system = "You are a creative writer's idea generator. Reply with JSON only."
    user = f"""Propose {n} distinct story premises for this format:
{genre_text(genre)}

{SAFETY_RULES}

{craft_for(genre)}
{premise_focus}

Already used (do NOT repeat or closely echo any of these settings, threats or twists):
{avoid_txt}

Vary the setting, narrator, and type of twist across the batch. Avoid cliches such as
'it was the narrator all along', 'it was a dream', 'the voice was my own', 'the call is
coming from inside the house'.

Return JSON: {{"premises": [{{"premise": "one sentence: who, where, what happens",
"twist": "one sentence: the turn or ending", "hook": "a cold-open first line, twelve words or fewer, stating the most shocking moment concretely"}}]}}"""
    data = ask_json(system, user, PREMISE_SCHEMA, EFFORT["premises"], model=MODELS["premises"], stage="premises")
    items = data.get("premises") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise LLMError("premise reply was not a list")
    good = []
    for it in items:
        if isinstance(it, dict) and isinstance(it.get("premise"), str) and it["premise"].strip() \
                and isinstance(it.get("twist"), str) and it["twist"].strip():
            good.append({"premise": it["premise"].strip(), "twist": it["twist"].strip(), "hook": str(it.get("hook") or "")})
    return good, len(items) - len(good)


def check_premises(genre: str, items: list[dict]):
    """Screen premises for the flaws that sank most rejected drafts: a mechanism that cannot work, or a payoff that
    can only be summarised. One cheap call for the whole batch. Returns (kept, [(premise, problem)]).

    Any failure of the check keeps every premise: screening must never stop a batch. Horror has its own rules."""
    if not PREMISE_CHECK or genre == "horror" or not items:
        return items, []
    system = "You are a strict story editor screening ideas before anyone writes them. Reply with JSON only."
    listing = "\n".join(f"{i}. {p['premise']} TWIST: {p['twist']}" for i, p in enumerate(items, 1))
    user = f"""Screen these {genre} story premises. Mark ok false only for a real, specific flaw:
- the central mechanism could not work in real life, or only works through magic, hacking or a legal trick that does
  not exist (a script cannot force a confession; a contract cannot do what the story needs)
- the payoff would have to be summarised ("and then she was ruined") instead of played out as a scene with a
  confrontation the narrator is in the room for
- the twist contradicts the premise, or nothing the narrator does causes the ending
Most good premises are ok: be strict about mechanics, not about taste.

{listing}

Return JSON: {{"verdicts": [{{"n": 1, "ok": true, "problem": "empty when ok, otherwise one sentence"}}]}}"""
    try:
        data = ask_json(system, user, PREMISE_CHECK_SCHEMA, EFFORT["premises"], model=MODELS["premises"], stage="premises")
        verdicts = data.get("verdicts") if isinstance(data, dict) else None
        if not isinstance(verdicts, list):
            return items, []
        bad = {}
        for v in verdicts:
            if isinstance(v, dict) and not to_bool(v.get("ok", True)):
                n = int(to_score(v.get("n")) or 0)
                if 1 <= n <= len(items):
                    bad[n - 1] = str(v.get("problem") or "flawed premise")[:200]
    except Exception as e:
        print(f"[warn] premise check skipped -> {type(e).__name__}: {str(e)[:120]}")
        return items, []
    if len(bad) == len(items):   # a check that rejects everything is more likely wrong than the whole batch
        return items, []
    return ([p for i, p in enumerate(items) if i not in bad], [(items[i], why) for i, why in sorted(bad.items())])


def load_samples(genre: str) -> list[str]:
    """Read samples/<genre>_<n>.txt (n = number), e.g. horror_1.txt, aita_2.txt."""
    if not SAMPLES_DIR.is_dir():
        return []
    pat = re.compile(rf"^{re.escape(genre)}_(\d+)\.txt$", re.IGNORECASE)
    found = []
    for p in SAMPLES_DIR.iterdir():
        m = pat.match(p.name)
        if m:
            text = p.read_text(encoding="utf-8", errors="ignore").strip()
            if text:
                found.append((int(m.group(1)), text))
    return [t for _, t in sorted(found)]


_SAMPLE_NOISE = re.compile(r"^\s*\(?\s*(?:edit|update|eta|tl;?\s*dr)\b[^\n]*$", re.IGNORECASE | re.MULTILINE)


def sample_excerpt(text: str, limit: int | None = None) -> str:
    """The opening of a style sample: enough to show voice, hook and rhythm, without post edits or TL;DRs."""
    limit = SAMPLE_WORDS if limit is None else limit
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", _SAMPLE_NOISE.sub("", text)) if p.strip()]
    kept, count = [], 0
    for para in paragraphs:
        n = len(para.split())
        if kept and count + n > limit:
            break
        kept.append(para)
        count += n
    excerpt = "\n\n".join(kept)
    words = excerpt.split()
    if len(words) > limit * 1.3:  # one enormous paragraph
        excerpt = " ".join(words[:limit])
    return excerpt + ("\n[...]" if len(excerpt.split()) < len(text.split()) * 0.95 else "")


def pick_samples(samples: list[str], k: int) -> list[str]:
    return random.sample(samples, min(k, len(samples))) if samples else []


def name_rule(premise):
    if not premise.get("character_names"):
        premise["character_names"] = character_names.draw()
    return character_names.prompt(premise["character_names"])


def plan_beats(genre: str, premise: dict, words: int) -> str:
    """For long stories: a beat-by-beat plan so the story escalates instead of rushing."""
    cast_rule = name_rule(premise)
    n_beats = max(6, words // 110)
    beats_ending = (horror_seeds.BEATS_ENDING if genre == "horror" else
                    "Use the closing beats for the reveal, its explanation and a brief aftermath with emotional closure.")
    system = "You are a story structure planner. Reply with plain text only."
    user = f"""Plan a {words}-word story as {n_beats} beats.
Format: {genre_text(genre)}
Premise: {premise['premise']}
Twist/ending: {premise['twist']}

{cast_rule}
First write a short CAST AND FACTS list: every named character with age and relationship, key places,
dates, numbers and objects that must stay consistent. Then give one line per beat, numbered "1." "2." and so
on. Each beat adds a new fact, complication or escalation;
none may repeat the previous beat. Beat 1 is the cold open: the most shocking moment, in one concrete line,
then the story fills in how it came to this. Plant a detail early that the ending pays off. Place a
small reversal or false relief about two-thirds through. Include 2-3 moments of specific
sensory detail. Plan the key spoken exchanges and clear transitions between scenes.
{beats_ending}

{craft_for(genre)}
{SAFETY_RULES}"""
    if words > SHORT_FORM_MAX_WORDS:
        user += ("\nThis is a long story listened to in one sitting: give it a second escalation or reversal near the "
                 "middle, and a reveal or cliffhanger at least every eight beats so attention never sags.")
    for attempt in (1, 2):
        try:
            return ask(system, user, max_tokens=MAX_TOKENS, effort=EFFORT["beats"], model=MODELS["beats"], stage="beats")
        except LLMTruncated as exc:
            print(f"[warn] The story plan ran past its limit ({attempt}/2): {exc}")
    # The writer works without a plan (long stories fall back to even sections), so one rambling reply
    # does not cost the premise.
    print("[note] Writing without a story plan")
    return ""


def engagement_rules(words: int, ending: bool = True) -> str:
    """Prompt lines that raise watch time and comments without tripping the platforms' engagement-bait filters."""
    if not ENGAGEMENT:
        return ""
    out = []
    if words > SHORT_FORM_MAX_WORDS:
        out.append("- Retention: open with a one or two sentence teaser of the most dramatic moment to come, then plant "
                   "open loops ('but that was not even the worst part') roughly every hundred and fifty words.")
    if ending:
        out.append("- Engagement: after the final line, end with one short, natural question to the viewer in the "
                   "narrator's voice that invites opinions (e.g. 'What would you have done?'). Never ask for likes, "
                   "follows, shares or a specific comment word: the platforms demote that as engagement bait.")
    return "\n".join(out) + ("\n" if out else "")


CHARACTER_LOGIC_NOTE = (
    "Preserve intentional hypocrisy, double standards and self-serving narrator logic as character-driven "
    "comment bait. Do not explain away the irony. Fix contradictory events or broken cause and effect.\n"
)


# The strongest comment magnet for each genre: what makes viewers type "I would have..." or "this person!"
GENRE_BAIT = {
    "aita": ("an insufferable antagonist: entitled, smug or arrogant, constantly complaining, raising their voice "
             "over small things, playing the victim, saying 'I'm just being honest'. Give them specific, quotable "
             "lines viewers will repeat in disbelief. Also let the narrator do one slightly questionable thing, so "
             "a few viewers argue they were partly in the wrong too"),
    "horror": ("a classic 'why would you do that' decision viewers will yell at the screen about: walking towards "
               "a noise in a dark room empty-handed instead of grabbing something heavy, calling 'hello?' into the "
               "dark, going to the basement alone, ignoring an obvious warning, staying one more night. The narrator "
               "gives a believable in-the-moment reason (tired, embarrassed, sure it was the cat), so it reads as "
               "human, not as lazy writing"),
    "revenge": ("a smug, condescending target with lines viewers will love to hate (the rules-obsessed manager, the "
                "neighbour who 'knows the bylaws'), and a payback just slightly over the top, so viewers argue "
                "whether it went too far"),
    "mystery": ("a clue that attentive viewers will spot before the narrator does, and a character so obviously "
                "suspicious that viewers will call it early (whether or not they turn out to be right)"),
    "askreddit": ("one reply where the poster is clearly in the wrong but does not realise it, and one reply with "
                  "a detail so wild viewers will argue about whether it is made up"),
}


# Chance that a story gets one "wild" detail: outrageous, deadpan, and just believable enough that viewers argue
# about whether it could really happen. Occasional on purpose, so it stays a surprise.
WILD_BAIT_CHANCE = float(os.environ.get("STORY_WILD_BAIT", "0.65"))
WILD_BAIT = {
    "horror": ("one bizarre, oddly specific detail that is never explained and sounds unhinged, which the narrator "
               "insists on flatly (an exact number, an object in the wrong place, something said word for word). "
               "Viewers should argue about whether the narrator is reliable or whether it could really happen"),
    "aita": ("one demand or justification so outrageous that viewers argue about whether it is made up, said by the "
             "other person with complete sincerity and an absurdly specific reason"),
    "revenge": ("a payback with one absurdly specific, slightly excessive detail (an exact number, an oddly "
                "perfect coincidence) that makes viewers argue about whether it could really have happened"),
    "mystery": ("one clue that sounds ridiculous when stated plainly, but is consistent with everything else, so "
                "viewers argue about whether it is a plot hole"),
    "askreddit": ("one reply with an unbelievable-but-sincere claim, stated deadpan, that viewers will argue is "
                  "made up"),
}
WILD_BAIT_DEFAULT = ("one detail so outrageous and specific that viewers argue about whether it could really "
                     "happen, stated deadpan")


def wild_rule(genre: str) -> str:
    return (f"- Wild detail (include exactly one): {WILD_BAIT.get(genre, WILD_BAIT_DEFAULT)}. The narrator states it "
            "matter-of-factly and never winks, never says 'you will not believe this' and never claims the story is "
            "true. Aim for a double take: a shameless demand, an invasive social rule, or a disturbing implication, "
            "not just a random number or quirky object. Make it change a decision or consequence in the scene. "
            "For calibration only, invent a fresh equivalent: a flatmate invoices a guest for oxygen used during "
            "an argument; a wedding invitation requires a deposit against crying; a baby monitor repeats the "
            "narrator's next sentence before they say it. Match the genre and do not copy these examples. "
            "Shock comes from audacity, hypocrisy or uncanny timing, never gore or cruelty. It must be harmless, never about politics, religion, race, gender, sexuality, disability or real "
            "people or brands, and it must fit the story rather than break it. Add it to the comment_bait list.\n")


def bait_rules(words: int, genre: str = "", part: str = "", wild: bool = False) -> str:
    """Comment magnets: small planted things viewers feel compelled to point out or argue about."""
    if not COMMENT_BAIT:
        return ""
    n = "one or two" if words <= SHORT_FORM_MAX_WORDS else "two or three" + (" in this part" if part else "")
    bait = GENRE_BAIT.get(genre)
    if genre == "askreddit" and ASK_STYLE == "single":
        bait = ("a narrator who is clearly in the wrong at one point but does not realise it, or one detail so "
                "wild viewers will argue about whether the story is made up")
    main = (f"- Main comment magnet for this genre: {bait}. Keep it believable: real people really "
            "act like this.\n") if bait else ""
    main += ("- Favour deadpan hypocrisy or double standards the narrator does not notice; let viewers "
             "spot the irony. Record it in comment_bait.\n")
    main += wild_rule(genre) if wild else ""
    return main + (f"- Comment magnets: plant {n} sharply specific moments that make viewers do a double take, woven naturally "
            "into the story (never pointed out by the narrator). Prefer a brazen boundary violation delivered "
            "as normal etiquette, an outrageous justification quoted verbatim, or a narrator decision with "
            "enough moral friction that viewers take opposing sides. Go beyond generic rude coworkers and "
            "stolen leftovers: the reaction should be 'they said WHAT?' Give the behaviour a clear motive "
            "and an immediate consequence. Escalate social audacity, not physical harm; avoid random "
            "quirkiness, odd name spellings and easter eggs as substitutes for a strong moment. Never about politics, "
            "religion, race, gender, sexuality, disability or real people or brands. They must not break the plot.\n")


def bait_list(d) -> list[str]:
    v = d.get("comment_bait") if isinstance(d, dict) else None
    return [str(x).strip() for x in v if str(x).strip()][:6] if isinstance(v, list) else []


def bait_note(story: dict) -> str:
    """Tells the checkers which oddities are deliberate, so they are not 'fixed' away."""
    b = story.get("comment_bait") or []
    return CHARACTER_LOGIC_NOTE + (("\nThese details were planted on purpose for viewers to notice or argue about. Do NOT flag or penalise "
            "them:\n" + "\n".join(f"- {x}" for x in b) + "\n") if b else "")


def beat_ranges(beats: str, parts: int):
    """Split the numbered beats into `parts` consecutive ranges, e.g. [(1, 8), (9, 16)], or None."""
    nums = [int(m.group(1)) for m in re.finditer(r"^\s*(\d+)[.)]", beats, flags=re.MULTILINE)]
    if len(nums) < parts:
        return None
    k = len(nums)
    bounds = [round(i * k / parts) for i in range(parts + 1)]
    return [(nums[bounds[i]], nums[bounds[i + 1] - 1]) for i in range(parts)]


_local_ratios = []   # recent (words written / words asked for) from local first drafts


def note_local_length(asked, written):
    """Remember how far the local writer overshoots so later prompts can ask for less."""
    if backend_for_stage("write") == "local" and asked > 0 and written > 0:
        _local_ratios.append(written / asked)
        del _local_ratios[:-12]


def local_length_correction():
    """Ask for less when the local writer keeps running long; never ask for more than the base target."""
    if len(_local_ratios) < 3:
        return 1.0
    ordered = sorted(_local_ratios)
    return min(1.0, max(0.5, 1 / ordered[len(ordered) // 2]))


def prompt_words(words):
    """Apply backend length adjustments without asking short drafts to exceed accepted limits."""
    local = backend_for_stage("write") == "local"
    factor = LOCAL_WORD_OVERSHOOT * local_length_correction() if local else CLAUDE_WORD_FACTOR
    target = round(words * factor)
    if words <= SHORT_FORM_MAX_WORDS:
        lo, hi = length_bounds(words)
        target = max(lo, min(target, hi - 20))  # leave room for the spoken headline
    return target


def spoken_seconds(title, body):
    return (len(str(title).split()) + len(body.split())) / WPM * 60 + VIDEO_TAIL_SECONDS


def single_video_max(words, title=""):
    """Most body words that still fit one Short (the old upper bound)."""
    t = len(str(title).split())
    return min(math.floor((SHORT_FORM_SECONDS[1] * SHORT_FORM_SPEEDUP - VIDEO_TAIL_SECONDS) * WPM / 60) - t,
               math.floor(words * SHORT_FORM_TARGET_SHARE[1]))


def series_max(words, title=""):
    """Most body words accepted when the story may be split across up to MAX_PARTS videos."""
    if MAX_PARTS <= 1:
        return 0
    t = len(str(title).split())
    seconds = MAX_PARTS * SHORT_FORM_SECONDS[1] - (MAX_PARTS - 1) * SERIES_OVERLAP_SECONDS - MAX_PARTS * 6
    return min(math.floor(seconds * WPM / 60) - t, math.floor(words * SERIES_MAX_SHARE))


def needs_series(words, title, body):
    """True when an accepted short-form draft is too long for a single video."""
    return words <= SHORT_FORM_MAX_WORDS and len(body.split()) > single_video_max(words, title)


def length_bounds(words, title=""):
    """(min, max) body words accepted for a target: by spoken time for short-form, else +/- LENGTH_TOLERANCE."""
    if words <= SHORT_FORM_MAX_WORDS:
        t = len(str(title).split())
        lo, hi = SHORT_FORM_SECONDS
        # Platform limits are hard bounds; the target still matters so a 1.5 min request is not a 3 min video.
        return (max(math.ceil((lo - VIDEO_TAIL_SECONDS) * WPM / 60) - t, math.ceil(words * SHORT_FORM_TARGET_SHARE[0])),
                max(single_video_max(words, title), series_max(words, title)))
    return math.ceil(words * (1 - LENGTH_TOLERANCE)), math.floor(words * (1 + LENGTH_TOLERANCE))


def length_ok(words, title, body):
    if words <= SHORT_FORM_MAX_WORDS:
        lo, hi = length_bounds(words, title)
        return lo <= len(body.split()) <= hi
    return abs(len(body.split()) - words) / words <= LENGTH_TOLERANCE


def local_length_plan(words):
    """Give smaller local models a concrete allocation rather than just a total."""
    if BACKEND != "local":
        return ""
    words = prompt_words(words)
    paragraphs = max(2, round(words / 75))
    return (f"\nLength plan: write about {paragraphs} developed paragraphs, averaging "
            f"{round(words / paragraphs)} words each, for {words} BODY words total. "
            "The headline does not count. Spend the words on action, dialogue, escalation and consequences, "
            "and stop at the word total: going over the limit gets the draft rejected.\n")


def expand_local_draft(story, words, context, schema):
    """One measured expansion before the ordinary rejection/quality checks."""
    actual = len(story["body"].split())
    minimum, maximum = length_bounds(words, story.get("title", ""))
    if BACKEND != "local" or actual >= minimum or length_ok(words, story.get("title", ""), story["body"]) or STOP.is_set():
        return story
    print(f"[stage] Expanding short draft | {actual}/{words} words")
    goal = prompt_words(words)
    user = (f"Expand the draft below from {actual} to {goal} body words: add about "
            f"{goal - actual} words. Return the COMPLETE expanded draft, not just additions. "
            f"The body must be between {minimum} and {maximum} words. "
            "Preserve the existing plot, facts, character identities, voice and ending. Insert meaningful "
            "action, dialogue and concrete consequences into the existing scenes before the ending. "
            "Do not pad with repetition, a recap, or unrelated events. Preserve all supplied JSON fields.\n"
            + local_length_plan(words) + f"\nStory requirements:\n{context}\n\nDraft JSON:\n"
            + json.dumps(story, ensure_ascii=False))
    expanded = ask_json("You edit spoken story scripts. Reply with JSON only.", user, schema,
                        EFFORT["write"], max_tokens=max(MAX_TOKENS, words * 8),
                        model=MODELS["write"], stage="write",
                        validate=lambda d: need_text(d, "body"))
    # Keep the original if expansion makes length worse. Full pipeline checks still run.
    if abs(len(expanded["body"].split()) - words) < abs(actual - words):
        return dict(story, **expanded)
    return story


def write_long_story(genre: str, premise: dict, words: int, notes: str = "", beats: str = "",
                     samples: list[str] = (), wild: bool = False) -> dict:
    """Write a long story part by part. Each part sees the whole plan and everything written so far."""
    cast_rule = name_rule(premise)
    parts = max(2, math.ceil(words / PART_WORDS))
    per = words // parts
    ranges = beat_ranges(beats, parts)
    headline = HEADLINES.get(genre, DEFAULT_HEADLINE)
    system = ("You are a story writer whose scripts are read aloud by a text-to-speech voice over video, "
              "writing a long story one part at a time. Reply with JSON only.")
    examples = ""
    if samples:
        joined = "\n\n".join(f"<example>\n{sample_excerpt(t)}\n</example>" for t in samples)
        examples = ("\nExample stories showing the desired voice (match the craft, never reuse plots, names or "
                    f"lines):\n{joined}\n")
    fix = f"\nThe previous draft was rejected. Avoid these problems:\n{notes}\n" if notes else ""
    bait_json = ', "comment_bait": ["each thing you planted, one short line"]' if COMMENT_BAIT else ""
    title, body_parts, bait = "", [], []
    for i in range(parts):
        if STOP.is_set():
            raise LLMError("stopped")
        first, last = i == 0, i == parts - 1
        scope = (f"This part covers beats {ranges[i][0]} to {ranges[i][1]} of the plan."
                 if ranges else f"This part covers roughly the {'first' if first else 'last' if last else 'next'} "
                                f"{100 // parts}% of the plan.")
        so_far = "\n\n".join(body_parts)
        role = ("Start the story: the headline is read aloud first, so do not repeat it; jump straight into the "
                "action." if first else
                "Continue seamlessly from the exact point the story so far stops. Do not recap or repeat anything.")
        role += (" This is the final part: explain the twist and motive, then show the consequences and a brief aftermath." if last else
                 " The resolution and aftermath instructions apply to the final part only. "
                 "For this part, continue the arc and end on a tense moment that pulls into the next one.")
        user = f"""Write part {i + 1} of {parts} of a story.
Format: {genre_text(genre)}
Premise: {premise['premise']}
Twist/ending: {premise['twist']}
{cast_rule}
Full plan (keep every name, age, number and fact exactly as listed):
{beats}

{scope}
{role}
{examples}{fix}
{"Story so far:" + chr(10) + so_far if so_far else ""}

Rules:
- LENGTH of this part: about {prompt_words(per)} words (at least {int(prompt_words(per) * 0.85)}). Do not stop early.
{local_length_plan(per)}
- Complete, connected sentences with varied lengths and a natural spoken rhythm; coherent paragraphs
  separated by blank lines. Do not put every sentence in its own paragraph. Spell out numbers and
  abbreviations so TTS reads them correctly (except the required Story 1., Story 2. labels for multiple Ask stories). No emojis, markdown, headings, part numbers or stage directions.
- Dramatise with scenes, dialogue and concrete detail; never summarise.
{HOOK_RULES if first else ""}{craft_for(genre)}{engagement_rules(words, ending=last)}{bait_rules(words, genre, part="yes", wild=wild and i == parts // 2)}- {SAFETY_RULES}
""" + (f"""- The title is {headline}. It contains no numerals (spell them out) and no emojis.

Return JSON: {{"title": "the headline", "body": "part one of the story"{bait_json}}}""" if first else
       f"""
Return JSON: {{"body": "this part of the story only"{bait_json}}}""")
        d = ask_json(system, user, STORY_SCHEMA if first else PART_SCHEMA, EFFORT["write"],
                     max_tokens=max(MAX_TOKENS, per * 8), model=MODELS["write"], stage="write",
                     validate=(lambda d: need_text(d, "title", "body")) if first else (lambda d: need_text(d, "body")))
        d = expand_local_draft(d, per, user, STORY_SCHEMA if first else PART_SCHEMA)
        if first:
            title = d["title"].strip()
        body_parts.append(d["body"].strip())
        bait += bait_list(d)
    return {"title": title, "body": "\n\n".join(body_parts), "comment_bait": list(dict.fromkeys(bait))[:6], "character_names": list(premise["character_names"])}


def check_continuity(story: dict, genre: str = "") -> list[str]:
    """A separate editor pass: returns the continuity problems a listener would notice (empty list = fine)."""
    system = "You are a meticulous continuity editor for narrated fiction. Reply with JSON only."
    unpaid = ("- a twist that contradicts earlier facts. Horror may leave its central mystery unexplained: that is deliberate.\n"
              "  A narrator who doubts their own memory is deliberate too: only flag facts that contradict each other without a reason."
              if genre == "horror" else
              "- set-ups that are never paid off, a twist that contradicts earlier facts, or a central motive\n"
              "  or mystery left unexplained; a reveal with no outcome for the central conflict")
    user = f"""Check this story for continuity errors that a listener would notice:
- names, ages, relationships, numbers, dates or places that change partway through
- timeline problems: events out of order, impossible durations, the narrator in two places at once
- characters knowing things they could not know; objects appearing or vanishing
{unpaid}
- the headline promising something the story does not deliver
- a scene or passage told twice
Ignore style and taste, and anything that is merely unusual, unexplained background or open to interpretation.
Most stories have no continuity errors: returning ok true with no issues is the normal answer.
For each real problem, copy the exact words from the story that show it: quote_a and quote_b are the two
passages that contradict each other (for a set-up never paid off, quote_a is the set-up and quote_b is "").
Problems you cannot support with exact quotes are not real problems.
Return JSON: {{"ok": true if there are no real problems, "issues": [{{"problem": "one sentence saying what is
wrong and how to fix it", "quote_a": "exact words from the story", "quote_b": "exact words or empty"}}]}}
{bait_note(story)}
HEADLINE: {story['title']}

STORY:
{story['body']}"""

    def valid(d):
        if not isinstance(d, dict) or "ok" not in d:
            raise ValueError("bad continuity reply")

    d = ask_json(system, user, CONTINUITY_SCHEMA, EFFORT["continuity"], validate=valid, model=MODELS["continuity"], stage="continuity")
    if to_bool(d.get("ok")):
        return []
    issues, dropped = verified_issues(d.get("issues") or [], f"{story['title']}\n{story['body']}")
    if dropped:
        print(f"[note] Ignored {dropped} continuity issue(s) whose quotes are not in the story")
    return issues[:8]


def _plain(text):
    """Lower-case words only, so quotes match despite punctuation, curly quotes or line breaks."""
    return " ".join(re.findall(r"[a-z0-9']+", str(text).lower().replace("\u2019", "'")))


def verified_issues(raw, text):
    """Keep issues whose quotes really occur in the story: small checkers invent contradictions.
    Returns (issue sentences, number dropped). Plain-string issues carry no evidence and are dropped."""
    story, kept, dropped = _plain(text), [], 0
    for item in raw:
        if not isinstance(item, dict) or not str(item.get("problem") or "").strip():
            dropped += 1
            continue
        quotes = [_plain(item.get(k) or "") for k in ("quote_a", "quote_b")]
        if (len(quotes[0].split()) < 3 or quotes[0] not in story
                or (quotes[1] and (quotes[1] not in story or quotes[1] == quotes[0]))):
            dropped += 1
            continue
        evidence = " vs ".join(f'"{" ".join(str(item[k]).split())}"' for k in ("quote_a", "quote_b") if quotes[k == "quote_b"])
        kept.append(f"{' '.join(str(item['problem']).split())} ({evidence})")
    return kept, dropped


def write_story(genre: str, premise: dict, words: int, notes: str = "", previous: str = "", beats: str = "",
                samples: list[str] = (), wild: bool = False) -> dict:
    if words > PART_WORDS * 1.5:
        return write_long_story(genre, premise, words, notes, beats, samples, wild)
    system = (
        "You are a story writer whose scripts are read aloud by a text-to-speech "
        "voice over video. Reply with JSON only."
    )
    cast_rule = name_rule(premise)
    minutes = words / WPM
    revise = ""
    if previous:
        revise = (f"\nThis is a REWRITE. Previous draft:\n{previous}\nFix these problems:\n{notes}\n"
                  "Do not reuse the previous opening sentence or its wording: find a different, stronger first moment.\n")
    examples = ""
    if samples:
        joined = "\n\n".join(f"<example>\n{sample_excerpt(t)}\n</example>" for t in samples)
        examples = (
            "\nBelow are the openings of example stories showing the desired voice, pacing and level of detail. "
            "Match their craft and tone, but do NOT reuse their plots, characters, settings, lines "
            "or distinctive phrases. Their length is not the target; use the length rule below.\n"
            f"{joined}\n"
        )
    plan = f"\nFollow this beat plan, giving each beat real room:\n{beats}\n" if beats else ""
    pacing = (
        "Open with a strong hook in the first sentence, then build steadily. Never summarise; "
        "dramatise with scenes, dialogue and concrete detail. " + ("Land the final unsettling image in the last paragraph; do not explain or resolve it." if genre == "horror" else "Resolve the twist and leave room for a brief aftermath before the final line.")
        if words > SHORT_FORM_MAX_WORDS
        else "This is a vertical short-form video and viewers swipe away within seconds. The headline is "
             "shown on screen and read aloud first as a question, so the body is the answer: never repeat or restate "
             "the question, and the first sentence jumps straight into the action (twelve words or fewer). No scene-setting preamble. Every paragraph "
             "adds a new development or raises the stakes. "
             + (horror_seeds.ENDING_RULE if genre == "horror" else
                "Resolve the twist and show a brief, concrete aftermath before the final line, "
                "without a moral lecture or repetitive recap.")
            + (" Never summarise; dramatise with scenes, dialogue and concrete detail." if words > LONG_FORM_WORDS else "")
    )
    headline = HEADLINES.get(genre, DEFAULT_HEADLINE)
    bait_json = ', "comment_bait": ["each thing you planted, one short line"]' if COMMENT_BAIT else ""
    user = f"""Write a story.
Format: {genre_text(genre)}
Premise: {premise['premise']}
Twist/ending: {premise['twist']}
Suggested opening line: {premise.get('hook', '')}
{examples}{plan}{revise}
{cast_rule}
Rules:
- LENGTH: about {prompt_words(words)} BODY words, excluding the title. It is read aloud, about {minutes:.1f} minutes.
  Hard limits: at least {length_bounds(words)[0]} and never more than {min(length_bounds(words)[1], prompt_words(words) + round(words * 0.1))} body words;
  drafts outside this are rejected. Count before you answer.
{local_length_plan(words)}- {pacing}
- Complete, connected sentences with varied lengths and a natural spoken rhythm; coherent paragraphs
  separated by blank lines. Do not put every sentence in its own paragraph. Spell out numbers
  and abbreviations so TTS reads them correctly (except the required Story 1., Story 2. labels for multiple Ask stories). No emojis, markdown, headings, or stage directions.
- Concrete, specific details over generic ones. No cliche phrases like 'little did I know'
  or 'I should have listened'.
{HOOK_RULES}{craft_for(genre)}{engagement_rules(words)}{bait_rules(words, genre, wild=wild)}- {SAFETY_RULES}
- The title is {headline}. It contains no numerals (spell them out) and no emojis.

Return JSON: {{"title": "the headline", "body": "the story text, not repeating the headline"{bait_json}}}"""
    story = ask_json(system, user, STORY_SCHEMA, EFFORT["write"], max_tokens=max(MAX_TOKENS, int(words * 8)), model=MODELS["write"], stage="write",
                     validate=lambda d: need_text(d, "title", "body"))
    if not previous:
        note_local_length(prompt_words(words), len(story["body"].split()))
    story = expand_local_draft(story, words, user, STORY_SCHEMA)
    return {"title": story["title"].strip(), "body": story["body"].strip(), "comment_bait": bait_list(story), "character_names": list(premise["character_names"])}


HOOK_MAX_WORDS = 20   # the prompt asks for twelve; this only catches openings that clearly ignore it
WEAK_OPENER = re.compile(
    r"^(so|well|okay|ok|hi|hey|hello|let me|i need to|i have to|i never (thought|expected|imagined)|"
    r"this (is|was) (a|the|my)|it (all )?(started|began)|my name is|i(?:'m| am) (a|an|\d)|when i was|once upon|"
    r"i (woke|wake) up|(last|this) (year|month|week|summer|winter|spring|fall|autumn))\b", re.I)


def first_sentence(body):
    """The opening sentence, or None when no sentence end appears early (then it cannot be judged)."""
    text = " ".join(body.split())
    m = re.search(r"[.!?][\"'\u201d)]*(\s|$)", text[:400])
    return text[: m.end()].strip() if m else None


def hook_problem(body, genre=""):
    """Why the opening is clearly weak, or '' if it is acceptable. Objective checks only; taste is the scorer's job."""
    if genre == "askreddit":   # these open with a spoken 'Story 1.' label, then the first answer
        return ""
    sentence = first_sentence(body)
    if not sentence:
        return ""
    words = len(sentence.split())
    if words > HOOK_MAX_WORDS:
        return f"The first sentence is {words} words; the hook should be about twelve."
    opener = WEAK_OPENER.match(sentence.lstrip("\"'\u201c "))
    if opener:
        return f"The story opens with filler ('{opener.group(0)}...') instead of its most shocking moment."
    return ""


HOOK_FIX = ("Change only the opening: start on the single most shocking, specific moment, in twelve words or fewer, "
            "followed by a sentence that raises the stakes. Keep everything else.")


def hook_only_failure(scores):
    """True when the hook is the one weak score and every other dimension already clears the pass mark.

    These drafts are otherwise good, so a one-sentence opening edit is far cheaper than a full rewrite."""
    n = normalise_scores(scores)
    keys = SCORE_KEYS + (["structure"] if "structure" in n else [])
    if not n["policy_ok"] or any(n[k] is None for k in keys):
        return False
    return n["hook"] < PASS_MEAN and all(n[k] >= PASS_MEAN for k in keys if k != "hook")


def hook_fixable(scores):
    """The opening is the problem: no other score is below the minimum, and a strong hook (8) would pass the draft.

    The repaired draft is rescored against the normal thresholds, so this only decides whether an opening-only edit
    is worth trying before a full rewrite."""
    n = normalise_scores(scores)
    keys = SCORE_KEYS + (["structure"] if "structure" in n else [])
    if not n["policy_ok"] or any(n[k] is None for k in keys):
        return False
    if n["hook"] >= PASS_MEAN or any(n[k] < PASS_MIN for k in keys if k != "hook"):
        return False
    values = [8 if k == "hook" else n[k] for k in keys]
    return sum(values) / len(values) >= PASS_MEAN


def premise_unsalvageable(scores):
    """A draft so weak (or with a broken plot mechanism) that rewrites would only repeat the same flaw."""
    n = normalise_scores(scores)
    keys = SCORE_KEYS + (["structure"] if "structure" in n else [])
    vals = [n[k] for k in keys]
    if any(v is None for v in vals):
        return False
    plot = [n[k] for k in ("twist", "structure") if n.get(k) is not None]
    return sum(vals) / len(vals) < DROP_MEAN or (bool(plot) and min(plot) <= DROP_PLOT_SCORE)


def worth_repairing(scores):
    """Reserve small edits for complete, near-passing scores with few weak areas."""
    values = [to_score(scores.get(key)) for key in SCORE_KEYS + (["structure"] if "structure" in scores else [])]
    return (to_bool(scores.get("policy_ok")) and all(v is not None for v in values)
            and min(values) >= PASS_MIN - 1
            and sum(values) / len(values) >= PASS_MEAN - 1
            and sum(v < PASS_MEAN for v in values) <= 2)


def repair_units(text):
    """Stable sentence spans; keep original whitespace outside replaced ranges."""
    spans, start = [], 0
    for gap in re.finditer(r'(?<=[.!?])\s+|(?<=[.!?]["”’])\s+|\n[ \t]*\n+', text):
        if gap.start() > start:
            spans.append((start, gap.start()))
        start = gap.end()
    if start < len(text):
        spans.append((start, len(text)))
    return spans


def shorten_story(genre, story, words):
    """An overlong draft needs deletion IDs, not another copy of its prose."""
    spans = repair_units(story["body"])
    lo, hi = length_bounds(words, story["title"])
    numbered = "\n".join(f"[{i}; {len(story['body'][a:b].split())}w] {story['body'][a:b]}"
                         for i, (a, b) in enumerate(spans, 1))
    current = len(story["body"].split())
    schema = {"type": "object", "properties": {"drop": {"type": "array", "items": {"type": "integer"}}},
              "required": ["drop"], "additionalProperties": False}

    def apply(data):
        drop = data.get("drop") if isinstance(data, dict) else None
        if (not isinstance(drop, list) or not drop or any(type(i) is not int for i in drop)
                or len(set(drop)) != len(drop) or any(i <= 1 or i >= len(spans) for i in drop)):
            raise ValueError("Delete unique interior sentence IDs; preserve the hook and ending")
        body = story["body"]
        for i in sorted(drop, reverse=True):
            left = spans[i - 1][0]
            right = spans[i][0]  # include the separator following the deleted sentence
            body = body[:left] + body[right:]
        if not length_ok(words, story["title"], body):
            raise ValueError(f"Those deletions leave {len(body.split())} words, outside the accepted length of {lo}-{hi} words")
        return dict(story, body=body)

    prompt = (f"Shorten this {genre} story by deleting redundant sentences only. It has {current} body words; "
              f"remove at least {current-hi} and at most {current-lo}. Preserve the hook, ending, plot, dialogue "
              "logic and planted details. Prefer the fewest cuts that fit. Return ONLY sentence IDs to delete "
              'as compact JSON {"drop":[2,5]}. No old text, replacement prose, explanation or scores. '
              "Never delete the first or last sentence.\n" + bait_note(story)
              + f"TITLE: {story['title']}\n{numbered}")
    data = ask_json("You are a precise story editor. Reply with sentence IDs only in JSON.", prompt,
                    schema, EFFORT["write"], max_tokens=512, tries=3, model=MODELS["write"],
                    stage="repair", validate=apply)
    return apply(data)


def repair_hook(genre, story, words, feedback, premise_hook=""):
    """Rebuild only the opening as a cold open. The writer tends to hand back the same scene-setting opening
    when asked to fix it, so this asks for the opening alone, from the story's most shocking moment."""
    spans = repair_units(story["body"])
    n = min(3, len(spans) - 1)
    if n < 1:
        raise ValueError("Story too short for an opening repair")
    old = story["body"][spans[0][0]:spans[n - 1][1]]
    rest = story["body"][spans[n - 1][1]:]
    schema = {"type": "object", "properties": {"opening": {"type": "string"}}, "required": ["opening"],
              "additionalProperties": False}

    def apply(data):
        opening = " ".join(str((data or {}).get("opening", "")).split())
        if not opening or opening == " ".join(old.split()) or len(opening.split()) > 90:
            raise ValueError("Give a changed opening of at most 90 words")
        problem = hook_problem(opening, genre)
        if problem:
            raise ValueError(problem)
        return dict(story, body=opening + rest)

    user = (f"Rewrite the opening of this {genre} story as a cold open for a narrated short video.\n"
            "Start on the single most shocking, specific moment the story delivers later (the confrontation, the "
            "reveal, the moment of highest tension), as ONE plain sentence of twelve words or fewer. Then one or two "
            "sentences that raise the stakes and lead into the story below, which continues unchanged. Be honest: "
            "promise only what the story delivers. Never open with a scene description, weather, a name or age, "
            "or a summary.\n"
            + (f"A suggested cold-open idea from the planning stage: {premise_hook}\n" if premise_hook else "")
            + f"Editor feedback: {feedback}\n"
            f"CURRENT OPENING (replace this): {old}\nTHE STORY CONTINUES WITH: {rest[:700]}\n"
            'Return JSON: {"opening": "the replacement opening only"}')
    data = ask_json("You write scroll-stopping story openings. Reply with JSON only.", user, schema,
                    EFFORT["write"], max_tokens=512, tries=3, model=MODELS["write"], stage="repair", validate=apply)
    return apply(data)


def repair_story(genre, story, words, feedback, allow_none=False, shorten=False):
    """Return replacement text for numbered ranges without echoing the old prose."""
    if shorten:
        return shorten_story(genre, story, words)
    least = 0 if allow_none else 1
    spans = {"title": [(0, len(story["title"]))], "body": repair_units(story["body"])}
    schema = {"type": "object", "properties": {"edits": {"type": "array", "minItems": least, "maxItems": 6,
              "items": {"type": "object", "properties": {
                  "field": {"type": "string", "enum": ["title", "body"]},
                  "start": {"type": "integer", "minimum": 1}, "end": {"type": "integer", "minimum": 1},
                  "new": {"type": "string"}},
                  "required": ["field", "start", "end", "new"], "additionalProperties": False}}},
              "required": ["edits"], "additionalProperties": False}

    def apply(data):
        edits = data.get("edits") if isinstance(data, dict) else None
        if not isinstance(edits, list) or not least <= len(edits) <= 6:
            raise ValueError("Expected one to six edits")
        changes = {"title": [], "body": []}
        for edit in edits:
            if not isinstance(edit, dict):
                raise ValueError("Invalid edit")
            field, start, end, new = (edit.get(k) for k in ("field", "start", "end", "new"))
            if (field not in spans or type(start) is not int or type(end) is not int
                    or not 1 <= start <= end <= len(spans[field]) or not isinstance(new, str)):
                raise ValueError("Invalid edit range")
            left, right = spans[field][start - 1][0], spans[field][end - 1][1]
            if story[field][left:right] == new:
                raise ValueError("Each edit must change its passage")
            changes[field].append((left, right, new))
        result = dict(story)
        for field, replacements in changes.items():
            ordered = sorted(replacements)
            if any(previous[1] > current[0] for previous, current in zip(ordered, ordered[1:])):
                raise ValueError("Edit ranges must not overlap")
            for left, right, new in reversed(ordered):
                result[field] = result[field][:left] + new + result[field][right:]
        if not result["title"].strip() or not result["body"].strip():
            raise ValueError("Repair cannot empty the story")
        return result

    numbered = "\n".join(f"[{i}] {story['body'][left:right]}" for i, (left, right) in enumerate(spans["body"], 1))
    user = (f"Make minimal edits to this {genre} story. Target body length: {words} words. "
            "Preserve the plot, voice, and all strong passages. Fix only the editor's issues. "
            "Return one to six edits with field (title or body), start and end (inclusive numbered units), "
            "and new (replacement text only). Never repeat the old passage. Unit numbers refer to the ORIGINAL "
            "story; ranges must not overlap. Use an empty new string to delete a range. "
            "For a single sentence set start=end. Never include unit labels in new. "
            "To shorten, delete redundant sentences or replace a range with a tighter version; "
            "to lengthen, extend an existing scene. Do not rewrite unaffected passages.\n"
            + ("The feedback comes from an automatic checker that is often wrong. Fix only issues that are "
               "real problems for a listener; if none are, return an empty edits list.\n" if allow_none else "")
            + bait_note(story)
            + (character_names.prompt(story["character_names"]) if story.get("character_names") else "")
            + f"Editor feedback: {feedback}\nTITLE [1]: {story['title']}\nBODY:\n{numbered}")
    data = ask_json("You are a careful copy editor. Reply with compact JSON only, without commentary.", user, schema,
                    EFFORT["write"], max_tokens=2048, tries=2, model=MODELS["write"], stage="repair", validate=apply)
    return apply(data)


RUBRIC = """Score the story from 1 to 10 on each, being strict (7 = genuinely good, 5 = mediocre,
below 5 = weak). Most drafts should NOT get 8+.
- hook: do the first two sentences stop a scroll? They must be shocking, specific and raise a question the
  listener needs answered. Score 4 or below if the story opens with scene-setting, background, a greeting, a
  general statement or a quiet observation; give 7 or more only if a stranger would stop swiping.
  An outcome-first cold open is intentional: never penalise it merely for showing a consequence before the backstory.
- twist: is the ending surprising yet earned, and not a cliche?
- pacing: no filler or repetition, escalates steadily across ~{words} words, holds attention to the end
- voice: natural spoken rhythm, distinct character voices, sharp direct dialogue; speakers and
  emotional reactions are clear to a listener with no visual cues
- structure: clear cause and effect and scene transitions; meaningful stakes escalate, a planted
  detail pays off, and the ending has concrete consequences. Penalise tame resolutions, confusing
  jumps and unearned melodrama. The central motive and clues must be explained, and the reveal
  followed by a brief aftermath with a clear outcome and emotional closure. An unexplained twist
  or cliffhanger is not a complete ending. Key confrontations should play out, not be summarised
- tts: reads smoothly aloud in connected sentences, with clear grammatical links and natural phrasing.
  Penalise detached age, occupation and background fragments, repeated abrupt full stops and
  note-like narration. Ask for these facts to be woven
  into complete sentences. An occasional deliberate fragment in dialogue or a reveal is fine.
  Also check awkward symbols, numbers and tongue-twisters
Also set "policy_ok" to false if the story has graphic violence, sexual content, self-harm,
slurs, swearing or profanity, drugs, harm to children, identifiable real people or real tragedies.
Do not fail policy_ok for intense fictional arguments, betrayal, manipulation, non-graphic danger,
humiliation, or financial and relationship consequences. Those are intentional story elements.
Return JSON only, with plain numbers (no "7/10"): {{"hook":n,"twist":n,"pacing":n,"voice":n,"structure":n,"tts":n,
"policy_ok":true or false,"notes":"specific fixes in 2-3 sentences"}}"""


def to_score(v):
    """A score as a float 0-10, or None if it is missing or malformed ("7/10" gives 7)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        x = float(v)
    elif isinstance(v, str):
        m = re.search(r"-?\d+(?:\.\d+)?", v)
        x = float(m.group()) if m else None
    else:
        return None
    return x if x is not None and 0 <= x <= 10 else None


def to_bool(v) -> bool:
    return v is True or (isinstance(v, str) and v.strip().lower() == "true")


def normalise_scores(raw: dict) -> dict:
    out = {k: to_score(raw.get(k)) for k in SCORE_KEYS + (["structure"] if "structure" in raw else [])}
    out["policy_ok"] = to_bool(raw.get("policy_ok"))
    out["notes"] = str(raw.get("notes") or "")[:500]
    return out


def score_story(story: dict, words: int, genre: str = "") -> dict:
    system = "You are a tough, honest story editor. Reply with JSON only."
    user = RUBRIC.format(words=words) + (horror_seeds.RUBRIC_NOTE if genre == "horror" else "") + bait_note(story) + f"\n\nTITLE: {story['title']}\n\nSTORY:\n{story['body']}"

    def valid(d):
        if not isinstance(d, dict) or any(to_score(d.get(k)) is None for k in SCORE_KEYS):
            raise ValueError("malformed scores")

    return normalise_scores(ask_json(system, user, SCORE_SCHEMA, EFFORT["score"], validate=valid, model=MODELS["score"], stage="score"))


def passes(scores: dict) -> bool:
    n = normalise_scores(scores)
    vals = [n[k] for k in SCORE_KEYS + (["structure"] if "structure" in n else [])]
    if not n["policy_ok"] or any(v is None for v in vals):
        return False
    return min(vals) >= PASS_MIN and (sum(vals) / len(vals)) >= PASS_MEAN


def score_failure_reason(scores):
    """Explain the same thresholds used by passes(), including policy and missing scores."""
    n = normalise_scores(scores)
    keys = SCORE_KEYS + (["structure"] if "structure" in n else [])
    reasons = []
    if not n["policy_ok"]:
        reasons.append("content check failed (policy_ok=false)")
    missing = [k for k in keys if n[k] is None]
    if missing:
        reasons.append("missing/invalid scores: " + ", ".join(missing))
    else:
        mean = sum(n[k] for k in keys) / len(keys)
        if mean < PASS_MEAN:
            reasons.append(f"average {mean:.2f} below required {PASS_MEAN:g}")
        low = [f"{k}={n[k]:g}" for k in keys if n[k] < PASS_MIN]
        if low:
            reasons.append(f"scores below minimum {PASS_MIN:g}: " + ", ".join(low))
    reasons.append("scores: " + ", ".join(f"{k}={n[k]}" for k in keys))
    if n["notes"]:
        reasons.append("editor feedback: " + n["notes"])
    return "; ".join(reasons)


def judge_vs_sample(genre: str, story: dict, sample: str):
    """Head-to-head: does the new story beat one of your samples? Order is randomised to avoid position bias."""
    cand_first = random.random() < 0.5
    # Compare like with like: a 450-word story against the first stretch of a 6,000-word sample, not all of it.
    sample = sample_excerpt(sample, max(SAMPLE_WORDS, len(story["body"].split())))
    a, b = (story["body"], sample) if cand_first else (sample, story["body"])
    system = "You are a tough, honest editor choosing stories for a narrated story channel. Reply with JSON only."
    criteria = (horror_seeds.JUDGE_NOTE if genre == "horror" else
                "Prefer consequential conflict and sharp dialogue over tame, summarised disputes.\n"
                "Speaker turns, scene transitions and cause and effect must be clear to someone listening.\n"
                "Prefer a resolved ending with an explained motive and a brief aftermath to an unexplained\n"
                "cliffhanger. Do not reward incoherent shock or implausible twists. Ignore differences in length.")
    criteria += "\n" + CHARACTER_LOGIC_NOTE
    user = f"""Two stories in this format follow: {genre_text(genre)}
Decide which is the stronger piece to be read aloud: hook, twist, voice, specificity, pacing and how
memorable it is. {criteria}
If both are weak, still pick the better one.

<story_a>
{a}
</story_a>

<story_b>
{b}
</story_b>

Return JSON: {{"winner": "A" or "B", "reason": "one or two sentences on what the weaker story needs"}}"""

    def valid(d):
        if not isinstance(d, dict) or d.get("winner") not in ("A", "B"):
            raise ValueError("bad winner")

    d = ask_json(system, user, COMPARE_SCHEMA, EFFORT["compare"], validate=valid, model=MODELS["compare"], stage="compare")
    return (d["winner"] == "A") == cand_first, str(d.get("reason") or "")


def pairwise_gate(genre: str, story: dict, samples: list[str]):
    """(passed, 'wins/rounds' or None, feedback). Skipped when there are no samples or rounds is 0."""
    k = min(PAIRWISE_ROUNDS, len(samples))
    if k <= 0:
        return True, None, ""
    wins, why = 0, []
    needed = min(PAIRWISE_MIN_WINS, k)
    if needed <= 0:
        return True, None, ""
    played = 0
    for s in random.sample(samples, k):
        won, reason = judge_vs_sample(genre, story, s)
        wins += won
        played += 1
        if not won and reason:
            why.append(reason)
        if wins >= needed or wins + k - played < needed:
            break
    return wins >= needed, f"{wins}/{played}", " ".join(why)


# ----------------------------------------------------------------- saving
def save_approved(db, genre, premise, story, scores, p_emb, s_emb) -> int:
    scores = dict(scores or {})
    if premise.get("character_names"):
        scores["character_names"] = list(premise["character_names"])
    cur = db.execute(
        "INSERT INTO stories (created, genre, premise, twist, title, body, status, scores, "
        "premise_emb, story_emb, words) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            time.time(), genre, premise["premise"], premise["twist"], story["title"],
            story["body"], "approved", json.dumps(scores), blob(p_emb), blob(s_emb),
            len(story["body"].split()),
        ),
    )
    db.commit()
    sid = cur.lastrowid
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    name = naming.stem(sid, genre, story["title"])
    (OUT_DIR / f"{name}.json").write_text(
        json.dumps(
            {"id": sid, "genre": genre, "title": story["title"], "body": story["body"],
             "premise": premise["premise"], "scores": scores},
            indent=2,
        )
    )
    (OUT_DIR / f"{name}.txt").write_text(story["body"] + "\n")
    audit_event("story_outcome", story_id=sid, status="approved", genre=genre, premise=premise, story=story, scores=scores)
    return sid


def save_rejected(db, genre, premise, story, scores, reason, p_emb, s_emb):
    """Keep rejected drafts (status 'rejected:<reason>') so thresholds can be tuned against real data."""
    scores = dict(scores or {})
    if premise.get("character_names"):
        scores["character_names"] = list(premise["character_names"])
    db.execute(
        "INSERT INTO stories (created, genre, premise, twist, title, body, status, scores, premise_emb, story_emb, words) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (time.time(), genre, premise["premise"], premise["twist"], story["title"], story["body"],
         f"rejected:{reason}", json.dumps(scores or {}), blob(p_emb), blob(s_emb) if s_emb is not None else b"",
         len(story["body"].split())),
    )
    db.commit()
    audit_event("story_outcome", story_id=db.execute("SELECT last_insert_rowid()").fetchone()[0],
                status=f"rejected:{reason}", genre=genre, premise=premise, story=story, scores=scores)


def parse_story_file(text: str):
    """Headline on the first non-empty line, the story after it. Returns (title, body)."""
    lines = text.strip().splitlines()
    if len(lines) < 2:
        raise ValueError("needs a headline on the first line and the story below it")
    title = lines[0].strip().lstrip("#").strip()
    body = "\n".join(lines[1:]).strip()
    return title, body


def import_story(genre: str, title: str, body: str, db_path: str = DB_PATH):
    """Add your own story as approved, ready for the video stage. Returns (id, list of warnings).
    It joins the duplicate checks for future AI stories, so they will not copy it."""
    if genre not in GENRES:
        raise ValueError(f"Unknown genre {genre!r}. Choose from: {', '.join(GENRES)}")
    title, body = title.strip(), body.strip()
    if not title or len(body.split()) < 20:
        raise ValueError("A story needs a headline and at least twenty words.")
    emb = get_embedder()
    db = open_db(db_path)
    warnings = []
    try:
        s_vec = emb.embed(body)
        sim = max_sim(s_vec, all_story_embs(db))
        if sim > STORY_SIM_MAX:
            warnings.append(f"This looks very similar to a story already in the library (similarity {sim:.2f}).")
        words = len(body.split()) + len(title.split())
        if words / WPM > 2.95:
            warnings.append(f"About {words / WPM:.1f} minutes read aloud: longer than a three-minute Short. "
                            "Choose full length, split parts or a Short/full-video pair when rendering.")
        sid = save_approved(db, genre, {"premise": f"(your story) {title}", "twist": ""}, {"title": title, "body": body},
                            {"source": "imported"}, emb.embed(title), s_vec)
    finally:
        db.close()
    print(f"[ok] imported #{sid:05d} {title[:70]}")
    return sid, warnings


# ----------------------------------------------------------------- main loop
def run(genre: str, count: int, words: int, db_path: str = DB_PATH, workers: int | None = None,
        ask_style: str | None = None):
    global ASK_STYLE
    if ask_style in ASK_STYLES:
        ASK_STYLE = ask_style
    _RUN_WORDS[0] = words
    if WPM_SAMPLES:
        print(f"Using measured speaking rate {WPM} wpm from {WPM_SAMPLES} rendered videos")
    workers = max(1, workers or WORKERS)
    if genre == "askreddit":
        print(f"AskReddit style: {'one long answer' if ASK_STYLE == 'single' else 'several shorter answers'}")
    if BACKEND == "cli" and workers > 2:
        print("[note] Claude Code login route: limiting to 2 stories in parallel to stay within plan usage limits.")
        workers = 2
    if BACKEND in ("local", "hybrid"):
        workers = 1
        for selected_model in set(local_stage_models().values()):
            local_story.validate_options(LOCAL_URL, selected_model, LOCAL_CONTEXT)
        print("Local task models: " + ", ".join(f"{stage}={model}" for stage, model in local_stage_models().items()))
        if BACKEND == "hybrid":
            print(f"Hybrid mode: {LOCAL_MODEL} for planning and checks; Claude Code for writing and repairs. One story at a time.")
        else:
            print(f"Local mode: {LOCAL_MODEL} via {LOCAL_URL}; one story at a time. No Claude usage.")
    usage_log = UsageLog()
    _usage_context.tracker = usage_log
    audit_event("run_started", genre=genre, count=count, words=words, backend=BACKEND, workers=workers)
    emb = get_embedder()
    db = open_db(db_path)
    lock = threading.Lock()  # guards the database, the indexes, the stats, and the check-then-save step
    made, attempts = 0, 0
    stats = Counter()
    state = {"streak": 0}  # consecutive API/network failures
    samples = load_samples(genre)
    # Samples go into the prompt as excerpts (sample_excerpt), so long ones are fine; filtering them out left
    # revenge and horror, whose samples are 1,700-6,800 words, with no style examples at all.
    style_samples = list(samples)
    if backend_for_stage("write") == "local":
        style_samples = pick_samples(style_samples, 1)
    sample_embs = [emb.embed(t) for t in samples]
    story_embs = all_story_embs(db)
    recent_names = set()
    for body, raw_scores in db.execute("SELECT body, scores FROM stories ORDER BY id DESC LIMIT 100"):
        recent_names.update(re.findall(r"[A-Za-z]+(?:['-][A-Za-z]+)*", body or ""))
        recent_names.update(json.loads(raw_scores or "{}").get("character_names", []))
    index = NgramIndex()
    for sid, body in db.execute("SELECT id, body FROM stories WHERE status='approved'").fetchall():
        index.add(sid, body)
    for i, t in enumerate(samples):
        index.add(f"sample{i}", t)
    print(f"Loaded {len(samples)} style sample(s) for '{genre}' from {SAMPLES_DIR}/" if samples
          else f"No samples found for '{genre}' (looked for {SAMPLES_DIR}/{genre}_1.txt etc.). "
               f"Head-to-head judging is skipped without samples.")
    print(f"Writing up to {workers} stories in parallel")

    def bump(key):
        with lock:
            stats[key] += 1

    def reject(reason, p, p_vec, story, scores=None, s_vec=None, feedback=""):
        scores = dict(scores or {})
        if feedback:
            scores["rejection_feedback"] = feedback
        with lock:
            stats[reason] += 1
            save_rejected(db, genre, p, story, scores, reason, p_vec, s_vec)

    def duplicate_note(body, s_vec):
        """Return (stat_key, note) if the story is too close to existing work. Call with lock held."""
        similarity = max_sim(s_vec, story_embs + sample_embs)
        if similarity > STORY_SIM_MAX:
            return "story_too_similar", (f"Similarity {similarity:.3f} exceeds limit {STORY_SIM_MAX:g}. "
                                         "Change the details, setting and phrasing substantially.")
        ov, _ = index.overlap(body)
        if ov > NGRAM_OVERLAP_MAX:
            return "phrase_overlap", f"Phrase overlap {ov:.1%} exceeds limit {NGRAM_OVERLAP_MAX:.1%}. Use fresher wording and openers."
        return None

    def process(p, p_vec) -> bool:
        """Write, check, score and (if good) save one story. Slow model calls happen outside the lock."""
        p = dict(p)
        with lock:
            p["character_names"] = character_names.draw(avoid=recent_names)
            recent_names.update(p["character_names"])
        story, notes = None, ""
        rejection_history = []
        repair_pending, repair_used = False, []
        repair_limit = LOCAL_REPAIR_LIMIT if BACKEND in ("local", "hybrid") else 1
        wild = COMMENT_BAIT and random.random() < WILD_BAIT_CHANCE   # one decision per story, kept across rewrites
        if wild:
            print("[note] This story gets a wild comment-bait detail")
        repair_kind = ""          # what the pending repair fixes: "length", "hook", "continuity", "score" or "score_hook"
        skip_continuity = False   # the writer already reviewed this draft's continuity report
        max_drafts = (MAX_REWRITES_LONG if words > PART_WORDS * 1.5 else MAX_REWRITES) + 1
        if BACKEND in ("local", "hybrid") and words <= PART_WORDS * 1.5:
            max_drafts += LOCAL_EXTRA_DRAFTS

        def explain_rejection(reason, detail):
            rejection_history.append((reason, detail))
            label = " ".join(story["title"].split())
            detail = " ".join(detail.split())
            action = ("targeted repair" if repair_pending else "rewriting") if draft < max_drafts else "no drafts remaining"
            print(f"[reject] {label} | draft {draft}/{max_drafts} | "
                  f"{reason.replace('_', ' ')}: {detail} | {action}")

        if words > LONG_FORM_WORDS:
            print(f"[stage] Planning story | {p['premise'][:100]}")
        beats = plan_beats(genre, p, words) if words > LONG_FORM_WORDS else ""
        for draft in range(1, max_drafts + 1):
            if STOP.is_set():
                return False
            if repair_pending:
                repair_used.append(repair_kind)
                repair_pending, skip_continuity = False, False
                print(f"[repair] Applying small edits | draft {draft}/{max_drafts}")
                try:
                    if repair_kind in ("hook", "score_hook"):
                        story = repair_hook(genre, story, words, notes, p.get("hook", ""))
                    else:
                        story = repair_story(genre, story, words, notes, allow_none=repair_kind == "continuity",
                                             shorten=repair_kind == "length" and len(story["body"].split()) > length_bounds(words, story["title"])[1])
                    # A continuity repair was already judged by the writer. Other repairs happen before continuity first runs.
                    skip_continuity = repair_kind == "continuity"
                except (LLMError, ValueError) as exc:
                    print(f"[repair] Could not apply edits: {exc}; falling back to rewrite")
                    if STOP.is_set():
                        return False
                    story = write_story(genre, p, words, notes, story["body"], beats,
                                        pick_samples(style_samples, SAMPLES_PER_PROMPT), wild=wild)
            else:
                skip_continuity = False
                print(f"[stage] Writing draft {draft}/{max_drafts} | {p['premise'][:100]}")
                story = write_story(genre, p, words, notes, story["body"] if story else "", beats,
                                    pick_samples(style_samples, SAMPLES_PER_PROMPT), wild=wild)

            wc = len(story["body"].split())
            if not length_ok(words, story["title"], story["body"]):
                lo, hi = length_bounds(words, story["title"])
                direction = "too short. Expand scenes with more dialogue and detail" if wc < lo else "too long. Tighten"
                if words <= SHORT_FORM_MAX_WORDS:
                    spoken = f"about {spoken_seconds(story['title'], story['body']):.0f} seconds spoken; platform limit {SHORT_FORM_SECONDS[0]}-{SHORT_FORM_SECONDS[1]} seconds"
                else:
                    spoken = f"target {words}"
                change = f"cut about {wc - hi + 15} words" if wc > hi else f"add about {lo - wc + 15} words"
                notes = (f"Draft is {wc} words ({spoken}), i.e. body of {lo}-{hi} words: "
                         f"{direction}: {change}. Keep everything that works.")
                # Close misses are edited to length; rewriting from scratch rarely lands nearer.
                slack = LENGTH_REPAIR_SLACK * (2 if BACKEND in ("local", "hybrid") else 1)
                repair_pending = (repair_used.count("length") < repair_limit and draft < max_drafts
                                  and lo * (1 - slack) <= wc <= hi * (1 + slack))
                repair_kind = "length"
                reject("wrong_length", p, p_vec, story, feedback=notes)
                explain_rejection("wrong_length", notes)
                continue

            weak = hook_problem(story["body"], genre)
            if weak:
                notes = weak + " " + HOOK_FIX
                # A one-sentence edit is far cheaper than a rewrite, so it gets the repair when it is still available.
                repair_pending = repair_used.count("hook") < repair_limit and draft < max_drafts
                repair_kind = "hook"
                reject("weak_hook", p, p_vec, story, feedback=notes)
                explain_rejection("weak_hook", notes)
                continue

            s_vec = emb.embed(story["body"])
            with lock:
                dup = duplicate_note(story["body"], s_vec)
            if dup:
                notes = dup[1]
                reject(dup[0], p, p_vec, story, None, s_vec, feedback=notes)
                explain_rejection(dup[0], notes)
                continue

            print(f"[stage] Scoring draft {draft}/{max_drafts} | {story['title']}")
            scores = score_story(story, words, genre)
            if not passes(scores):
                detail = score_failure_reason(scores)
                notes = detail
                if (hook_only_failure(scores) or hook_fixable(scores)) and repair_used.count("score_hook") < repair_limit and draft < max_drafts:
                    notes = (("Only the opening is weak; every other score passes. " if hook_only_failure(scores)
                              else "The opening is what holds this draft back; the rest is close. ") + HOOK_FIX
                             + (" Editor feedback: " + scores["notes"] if scores.get("notes") else ""))
                    repair_pending, repair_kind = True, "score_hook"
                else:
                    repair_pending = repair_used.count("score") < repair_limit and draft < max_drafts and worth_repairing(scores)
                    repair_kind = "score"
                if premise_unsalvageable(scores):
                    repair_pending = False
                    detail += " | premise not worth more drafts"
                    reject("scored_too_low", p, p_vec, story, scores, s_vec, feedback=detail)
                    explain_rejection("scored_too_low", detail)
                    break
                reject("scored_too_low", p, p_vec, story, scores, s_vec, feedback=detail)
                explain_rejection("scored_too_low", detail)
                continue

            # Continuity runs only on drafts that already score well: it was ~90% wasted on drafts rejected anyway.
            if CONTINUITY_CHECK and not skip_continuity:
                print(f"[stage] Checking continuity | {story['title']}")
                issues = check_continuity(story, genre)
                if issues:
                    notes = "Fix these continuity errors and keep everything else that works: " + " ".join(issues)
                    repair_pending, repair_kind = repair_used.count("continuity") < repair_limit and draft < max_drafts, "continuity"
                    reject("continuity", p, p_vec, story, {"continuity_issues": issues}, s_vec, feedback=notes)
                    explain_rejection("continuity", notes)
                    continue

            ok, tally, why = pairwise_gate(genre, story, samples)
            if tally:
                scores["pairwise"] = tally
            if not ok:
                notes = (f"Head-to-head result {tally or 'unavailable'}; required {PAIRWISE_MIN_WINS} win(s) "
                         f"(capped at available rounds). Judge feedback: {why or 'the hook and twist need work.'}")
                reject("pairwise_lost", p, p_vec, story, scores, s_vec, feedback=notes)
                explain_rejection("pairwise_lost", notes)
                continue

            with lock:
                # Re-check: another worker may have saved something similar while this one was being scored.
                dup = duplicate_note(story["body"], s_vec)
                if dup:
                    stats[dup[0]] += 1
                    notes = dup[1]
                    scores["rejection_feedback"] = notes
                    save_rejected(db, genre, p, story, scores, dup[0], p_vec, s_vec)
                    explain_rejection(dup[0], notes)
                    continue
                if story.get("comment_bait"):
                    scores["comment_bait"] = story["comment_bait"]
                if needs_series(words, story["title"], story["body"]):
                    scores["series"] = True   # the video stage splits this story into parts
                sid = save_approved(db, genre, p, story, scores, p_vec, s_vec)
                story_embs.append(s_vec)
                index.add(sid, story["body"])
            shown = {k: scores[k] for k in SCORE_KEYS}
            print(f"[ok] #{sid:05d} {story['title']}  scores={shown}" + (f"  vs samples={tally}" if tally else ""))
            if story.get("comment_bait"):
                print(f"       planted for comments: {' | '.join(story['comment_bait'])}")
            return True

        bump("dropped")
        history = " -> ".join(reason.replace("_", " ") for reason, _ in rejection_history)
        final_reason = " ".join(rejection_history[-1][1].split()) if rejection_history else "No usable draft."
        label = " ".join(p["premise"].split())
        print(f"[drop] {label} | " + (f"exhausted {max_drafts} drafts" if len(rejection_history) >= max_drafts
                                        else f"stopped after {len(rejection_history)} of {max_drafts} drafts") + " | "
              f"rejections: {history} | final reason: {final_reason}")
        return False

    def safe_process(p, v) -> bool:
        """One bad reply, timeout or network error must not end the batch."""
        _usage_context.tracker = usage_log
        _usage_context.story_context = {"genre": genre, "premise": p}
        try:
            ok = process(p, v)
            with lock:
                state["streak"] = 0
            return ok
        except LLMRefusal:
            bump("refused")
            print(f"[refused] the model declined: {p['premise'][:60]}...")
            return False
        except LLMTruncated as e:
            bump("truncated")
            print(f"[error] {p['premise'][:60]}... -> LLMTruncated: {str(e)[:200]}")
            return False
        except Exception as e:
            with lock:
                stats["errors"] += 1
                state["streak"] += 1
            print(f"[error] {p['premise'][:60]}... -> {type(e).__name__}: {str(e)[:200]}")
            return False
        finally:
            _usage_context.story_context = None
            _usage_context.tracker = None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        while made < count and attempts < count * 6 and not STOP.is_set():
            if state["streak"] >= MAX_FAILURE_STREAK:
                print(f"[stop] {MAX_FAILURE_STREAK} failures in a row. Check the selected backend, connection, model availability or usage limits.")
                break
            attempts += 1
            try:
                with lock:
                    avoid = recent_premises(db, genre, RECENT_PREMISES_IN_PROMPT)
                batch, bad = propose_premises(genre, min(PREMISE_BATCH_MAX, max(2, (count - made) + workers)), avoid)
            except Exception as e:
                stats["premise_errors"] += 1
                state["streak"] += 1
                print(f"[error] could not get premises -> {type(e).__name__}: {str(e)[:200]}")
                continue
            state["streak"] = 0
            stats["bad_premise"] += bad
            batch, flawed = check_premises(genre, batch)
            for p, why in flawed:
                stats["premise_flawed"] += 1
                audit_event("premise_rejected", reason="premise_flawed", genre=genre, premise=p, problem=why)
                print(f"[premise] screened out | {p['premise'][:80]} | {why}")

            survivors = []
            with lock:
                known = all_premise_embs(db)
                for p in batch:
                    v = emb.embed(f"{p['premise']} Twist: {p['twist']}")
                    if max_sim(v, known) > PREMISE_SIM_MAX:
                        audit_event("premise_rejected", reason="premise_too_similar", genre=genre, premise=p)
                        stats["premise_too_similar"] += 1
                        continue
                    known.append(v)  # also guards against duplicates inside this batch
                    survivors.append((p, v))
                    db.execute(
                        "INSERT INTO premises (created, genre, premise, twist, emb) VALUES (?,?,?,?,?)",
                        (time.time(), genre, p["premise"], p["twist"], blob(v)),
                    )
                db.commit()

            # Keep up to `workers` stories in flight, but never more than are still needed.
            pending = set()
            while (survivors or pending) and not STOP.is_set():
                if state["streak"] >= MAX_FAILURE_STREAK:
                    break
                while survivors and len(pending) < workers and made + len(pending) < count:
                    p, v = survivors.pop(0)
                    pending.add(pool.submit(safe_process, p, v))
                if not pending:
                    break
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                made += sum(1 for f in done if f.result())
            if pending:  # stopped early: let running stories finish
                done, _ = wait(pending)
                made += sum(1 for f in done if f.result())

    print(f"\nDone: {made}/{count} approved. Filter stats: {dict(stats)}")
    db.close()
    usage_log.summary(made)
    audit_event("run_finished", approved=made, requested=count, filters=dict(stats), stopped=STOP.is_set())
    _usage_context.tracker = None
    return made


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--genre", choices=sorted(GENRES), default="horror")
    ap.add_argument("--count", type=int, default=5)
    ap.add_argument("--words", type=int, default=None, help="target length in words")
    ap.add_argument("--minutes", type=float, default=DEFAULT_MINUTES,
                    help="target spoken length of the story (used if --words not given). Default 2.7 = just under 3 min")
    ap.add_argument("--workers", type=int, default=WORKERS, help="stories written in parallel")
    ap.add_argument("--ask-style", choices=ASK_STYLES, default=ASK_STYLE,
                    help="askreddit only: multi = several shorter answers per video, single = one long answer")
    ap.add_argument("--import", dest="imports", nargs="+", metavar="FILE",
                    help="add your own stories (headline on line one, story below) instead of writing new ones")
    args = ap.parse_args()
    if args.imports:
        for f in args.imports:
            try:
                _, warns = import_story(args.genre, *parse_story_file(Path(f).read_text(encoding="utf-8", errors="ignore")))
                for w in warns:
                    print(f"[warn] {w}")
            except (OSError, ValueError) as e:
                print(f"[error] {f}: {e}", file=sys.stderr)
        sys.exit(0)
    if args.count < 1 or (args.words is not None and args.words < 40) or args.minutes <= 0:
        ap.error("--count must be at least 1, and the length must be positive (--words at least 40)")
    words = args.words or int(args.minutes * WPM)
    if words > MAX_WORDS:
        ap.error(f"{words} words is over the {MAX_WORDS}-word limit (STORY_MAX_WORDS)")
    print(f"Target: {words} words (about {words / WPM:.1f} minutes spoken)")
    run(args.genre, args.count, words, workers=args.workers, ask_style=args.ask_style)
