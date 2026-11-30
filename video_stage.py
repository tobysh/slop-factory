#!/usr/bin/env python3
"""
video_stage.py - turns approved stories into finished videos: voiceover, word-by-word
captions, and your own gameplay footage, cut and encoded with ffmpeg.

Runs on the laptop (CPU, Intel Quick Sync if it works) or the desktop (NVIDIA NVENC,
Whisper on the GPU). It picks the fastest working option by itself.

Setup (in the same virtualenv as story_engine.py):
    sudo pacman -S ffmpeg
    pip install edge-tts faster-whisper pillow
    (edge-tts = free online voices, faster-whisper = caption timing, pillow = the opening post card.
     All optional, see the notes below.)

Folders (next to the script):
    footage/   your gameplay recordings (.mp4 .mkv .mov .webm)
    music/     optional background tracks (.mp3 .wav ...). Use music you have rights to.
    assets/avatar.png   optional: your channel picture for the opening card (square image)
    videos/    output: 00003.mp4 plus 00003.json (title, description, tags for upload)

Usage:
    python video_stage.py --id 3                     # one story
    python video_stage.py --all                      # every approved story without a video (9:16 vertical)
    python video_stage.py --all --format horizontal  # 16:9 for regular YouTube uploads
    python video_stage.py --id 3 --voice en-US-AndrewNeural --music-volume 0.06

Cuts (how the footage is edited):
    --cuts smart        (default) a cut falls due every 18-40s, then waits for a sustained quiet moment in the
                        footage audio. Steady audio (like parkour) cuts straight away; spiky action audio holds
                        the cut back; nothing suitable within --max-wait (15s) cuts anyway.
    --cuts random       fixed-length random clips
    --cuts continuous   one unbroken stretch of footage for the whole video
    --clip-min / --clip-max   range for how long until a cut falls due, e.g. --clip-min 60 --clip-max 90
The footage's own audio is analysed only to choose cut points. It is never used: the video is
always silent apart from the voiceover and your optional music.

Voices:  --tts edge   (default) free Microsoft voices, needs internet
         --tts piper  fully offline; set PIPER_MODEL=/path/to/voice.onnx
         --tts silent no voice (testing the layout only)
Opening card (--card): the headline is read aloud first while it is shown on screen.
    post   (default) a social-post style card in the middle: your channel picture and name
           (--card-name, or VIDEO_CARD_NAME), award icons, the headline in heavy type, like/comment/share row.
           Needs pillow; falls back to "text" without it.
    text   the headline in a box at the top of the screen
    off    no card
    Captions start once the headline has been read. With --no-read-title the card shows for --title-secs.
Length: vertical videos are kept under --max-seconds (178): if the narration runs long, it is re-voiced
        slightly faster (edge-tts, up to +35%) so the video still counts as a Short/Reel.
Audio: the final mix is loudness-normalised to -14 LUFS (what TikTok/YouTube/Instagram play back at),
       so every video is equally loud and nothing gets turned down or clips.
Captions: timing comes from faster-whisper when installed. If it is missing the captions
are timed by estimate, which drifts a little on long stories. Install it for real sync.
"""

import argparse
import asyncio
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import wave
from pathlib import Path

import numpy as np

import story_engine as se
import local_narration as local_tts
import metadata
import naming

NARRATION = {
    "backend": os.environ.get("VIDEO_TTS", "kokoro" if local_tts.ready() else "edge"),
    "local_voice": os.environ.get("KOKORO_VOICE", "bm_george"),
    "edge_voice": os.environ.get("VIDEO_VOICE", "en-GB-RyanNeural"),
    "rate": os.environ.get("VIDEO_RATE", "-5%"),
    # Applied after synthesis (the "sped-up TikTok voice"): 1.3 is 30% faster; pitch is in semitones.
    "speed": float(os.environ.get("VIDEO_SPEED", "1.0")),
    "pitch": float(os.environ.get("VIDEO_PITCH", "0")),
}


def narration_options(data):
    result = dict(NARRATION)
    result.update({k: v for k, v in data.items() if k in result})
    if result["backend"] not in ("edge", "kokoro"):
        raise ValueError("Choose Edge or Kokoro narration.")
    if result["local_voice"] not in local_tts.VOICES:
        raise ValueError("Unknown Kokoro voice.")
    if not isinstance(result["edge_voice"], str) or not re.fullmatch(r"[a-z]{2}-[A-Z]{2}-[A-Za-z]+Neural", result["edge_voice"]):
        raise ValueError("Invalid Edge voice name.")
    rate = result["rate"]
    if not isinstance(rate, str) or not re.fullmatch(r"[+-]\d+%", rate) or not -50 <= int(rate[:-1]) <= 50:
        raise ValueError("Speaking rate must be between -50% and +50%.")
    try:
        result["speed"], result["pitch"] = float(result["speed"]), float(result["pitch"])
    except (TypeError, ValueError):
        raise ValueError("Voice speed and pitch must be numbers.") from None
    if not 1.0 <= result["speed"] <= 2.0:
        raise ValueError("Voice speed must be between 1.0 and 2.0.")
    if not -4.0 <= result["pitch"] <= 6.0:
        raise ValueError("Voice pitch must be between -4 and +6 semitones.")
    return result


FOOTAGE_DIR = Path(os.environ.get("VIDEO_FOOTAGE", "footage"))
MUSIC_DIR = Path(os.environ.get("VIDEO_MUSIC", "music"))
VIDEO_DIR = Path(os.environ.get("VIDEO_OUT", "videos"))
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}
FORMATS = {"horizontal": (1920, 1080), "vertical": (1080, 1920)}
FPS = 30
TAIL_SECONDS = 0.6  # a beat of picture after the voice stops
ENV_STEP = 0.25     # seconds per loudness sample when analysing footage audio
LOUDNESS = "loudnorm=I=-14:TP=-1.5:LRA=11"  # platform playback loudness; avoids quiet uploads and clipping
SHORTS_MAX = 180.0  # YouTube Shorts and Instagram Reels limit (seconds)
TIKTOK_REWARDS_MIN = 61.0  # TikTok Creator Rewards only pays for videos over one minute
MAX_SPEEDUP_PCT = 35       # most the voice is sped up to fit under --max-seconds
MAX_CLIPS = 24             # long videos use longer clips rather than more of them
ASSETS_DIR = Path(os.environ.get("VIDEO_ASSETS", "assets"))
CARD_NAME = os.environ.get("VIDEO_CARD_NAME", "Story Time")
AWARD_EMOJI = ["\U0001F3C6", "\U0001F947", "\U0001F48E", "\u2764\uFE0F", "\U0001F602", "\U0001F631",
               "\U0001F525", "\U0001F44F", "\U0001F381"]  # trophy, medal, gem, heart, laugh, scream, fire, clap, gift
CUT_MODES = ("smart", "random", "continuous")

ENCODERS = {
    "nvenc": ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-b:v", "0"],
    "qsv": ["-c:v", "h264_qsv", "-global_quality", "23", "-preset", "veryfast"],
    "cpu": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21"],
}

TAGS = {
    "horror": ["horror", "scary stories", "creepypasta", "storytime"],
    "aita": ["aita", "storytime", "drama", "relationships"],
    "revenge": ["revenge", "malicious compliance", "storytime"],
    "mystery": ["mystery", "storytime", "short story"],
    "askreddit": ["askreddit", "reddit stories", "storytime", "stories"],
}


# ----------------------------------------------------------------- helpers
def sh(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode:
        raise RuntimeError(f"{cmd[0]} failed:\n{r.stderr[-1500:]}")
    return r.stdout


def duration(path) -> float:
    return float(sh(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)]).strip())


def has_video(path) -> bool:
    try:
        return "video" in sh(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_type",
                              "-of", "csv=p=0", str(path)])
    except Exception:
        return False


def probe_encoder(args) -> bool:
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=640x360:d=0.3:r=30", "-frames:v", "3"] + args + ["-f", "null", "-"]
    return subprocess.run(cmd, capture_output=True).returncode == 0


def pick_encoder(prefer: str):
    order = ["nvenc", "qsv", "cpu"] if prefer == "auto" else [prefer, "cpu"]
    for name in order:
        if name == "cpu" or probe_encoder(ENCODERS[name]):
            return name, ENCODERS[name]
    return "cpu", ENCODERS["cpu"]


def list_files(folder: Path, exts) -> list[Path]:
    if not folder.is_dir():
        return []
    # resolved: ffmpeg runs from a temporary folder, so relative paths would not be found
    return sorted(p.resolve() for p in folder.iterdir() if p.suffix.lower() in exts and p.is_file())


# ----------------------------------------------------------------- voice
def _core(tok: str) -> str:
    return re.sub(r"[^\w']", "", tok).lower()


def align_marks(text: str, marks):
    """Give the word timings reported by the voice engine back their original punctuation, so captions keep
    their commas and full stops (and chunking can break at sentence ends). Returns [(word, start, end)], or None
    if the two do not line up cleanly."""
    tokens = re.findall(r"\S+", text)
    spoken = sum(1 for t in tokens if _core(t))
    out, j, misses = [], 0, 0
    for tok in tokens:
        c = _core(tok)
        if not c:  # a lone dash or ellipsis: attach it to the previous word
            if out:
                w, st, en = out[-1]
                out[-1] = (w + " " + tok, st, en)
            continue
        for look in range(0, 4):  # tolerate a few words the engine skipped or merged
            if j + look < len(marks) and _core(marks[j + look][0]) == c:
                _, st, en = marks[j + look]
                out.append((tok, st, en))
                j += look + 1
                break
        else:
            misses += 1
            if misses > max(3, len(tokens) // 50):
                return None
    return out if out and len(out) >= 0.9 * spoken else None


def _edge_synth_chunk(text: str, out: Path, voice: str, rate: str):
    """Synthesise with edge-tts and also collect its word-boundary events (exact timing, no Whisper needed).
    Returns [(word, start_s, end_s)], or [] if this edge-tts version produced no word events."""
    try:
        import edge_tts
    except ImportError:
        raise SystemExit("edge-tts is not installed. Run: pip install edge-tts   (or use --tts piper)")

    async def go():
        try:  # newer versions default to sentence timing: ask for words explicitly
            comm = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
        except TypeError:  # older versions have no such option and emit word events anyway
            comm = edge_tts.Communicate(text, voice, rate=rate)
        marks = []
        with open(out, "wb") as f:
            async for chunk in comm.stream():
                kind = chunk.get("type")
                if kind == "audio":
                    f.write(chunk["data"])
                elif kind == "WordBoundary":  # offsets are in 100-nanosecond units
                    marks.append((chunk["text"], chunk["offset"] / 1e7, (chunk["offset"] + chunk["duration"]) / 1e7))
        return marks

    return asyncio.run(go())


def edge_synth(text: str, out: Path, voice: str, rate: str):
    """Voice paragraphs separately, with a brief breath between speaker/scene turns.

    Assemble PCM audio so added pauses and caption offsets use the same exact clock.
    VIDEO_PARAGRAPH_PAUSE controls the extra gap in seconds (default 0.18; 0 disables).
    """
    pause = float(os.environ.get("VIDEO_PARAGRAPH_PAUSE", "0.18"))
    if not math.isfinite(pause) or not 0 <= pause <= 2:
        raise ValueError("VIDEO_PARAGRAPH_PAUSE must be between 0 and 2 seconds")
    plan = local_tts.speech_plan(text, pause, merge=False) if pause else [(text, 0.0)]
    marks, frames_so_far = [], 0
    sample_rate = 24000
    with tempfile.TemporaryDirectory(prefix="story_voice_") as tmp:
        with wave.open(str(out), "wb") as assembled:
            assembled.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
            for i, (paragraph, gap) in enumerate(plan):
                mp3 = Path(tmp) / "part.mp3"
                pcm = Path(tmp) / "part.wav"
                part_marks = _edge_synth_chunk(paragraph, mp3, voice, rate)
                sh(["ffmpeg", "-y", "-v", "error", "-i", str(mp3), "-ac", "1",
                    "-ar", str(sample_rate), "-c:a", "pcm_s16le", str(pcm)])
                if i and gap:
                    silence = b"\0\0" * round(sample_rate * gap)
                    assembled.writeframes(silence)
                    frames_so_far += len(silence) // 2
                offset = frames_so_far / sample_rate
                marks.extend((word, start + offset, end + offset) for word, start, end in part_marks)
                with wave.open(str(pcm), "rb") as part:
                    assembled.writeframes(part.readframes(part.getnframes()))
                    frames_so_far += part.getnframes()
    return marks


_RUBBERBAND = []


def has_rubberband() -> bool:
    """ffmpeg's rubberband filter changes speed and pitch independently and sounds better than the fallback."""
    if not _RUBBERBAND:
        try:
            _RUBBERBAND.append(" rubberband " in sh(["ffmpeg", "-hide_banner", "-filters"]))
        except Exception:
            _RUBBERBAND.append(False)
    return _RUBBERBAND[0]


def pitch_factor(semitones: float) -> float:
    return 2 ** (semitones / 12)


def atempo_chain(factor: float) -> str:
    """atempo only accepts 0.5-2.0 per stage, so larger changes are chained."""
    stages = []
    while factor > 2.0:
        stages.append(2.0)
        factor /= 2.0
    while factor < 0.5:
        stages.append(0.5)
        factor /= 0.5
    stages.append(factor)
    return ",".join(f"atempo={s:.5f}" for s in stages)


def voice_filter(speed: float, pitch: float, sample_rate: int, rubberband: bool) -> str:
    """ffmpeg filter that speeds the voice up by `speed` and raises its pitch by `pitch` semitones."""
    p = pitch_factor(pitch)
    if rubberband:
        return f"rubberband=tempo={speed:.5f}:pitch={p:.5f}"
    # Fallback: reading the samples faster raises pitch and speed together; tempo then removes the extra speed.
    return f"asetrate={sample_rate * p:.2f},aresample={sample_rate},{atempo_chain(speed / p)}"


def sample_rate(path) -> int:
    return int(sh(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate",
                   "-of", "csv=p=0", str(path)]).strip())


def style_voice(audio: Path, words, speed: float, pitch: float):
    """Speed up / raise the pitch of finished narration. Word timings from the voice engine are rescaled by the
    measured change in length, so captions stay locked to the new audio. Returns (audio_path, words)."""
    if abs(speed - 1.0) < 1e-6 and abs(pitch) < 1e-6:
        return audio, words
    rate = sample_rate(audio)
    out = audio.with_name(audio.stem + "_styled.wav")
    sh(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(audio), "-af",
        voice_filter(speed, pitch, rate, has_rubberband()), "-ar", str(rate), "-ac", "1", "-c:a", "pcm_s16le", str(out)])
    ratio = duration(out) / duration(audio)
    if words:
        words = [(w, s * ratio, e * ratio) for w, s, e in words]
    return out, words


def voiced(text: str, out_base: Path, backend: str, voice: str, rate: str, speed: float = 1.0, pitch: float = 0.0):
    """synth() followed by the speed and pitch effect. Everything downstream (length limit, captions) sees the final audio."""
    if speed > 1.0:
        rate = "+0%"   # the voice speed is the whole speed-up; the older speaking rate would multiply with it
    audio, words = synth(text, out_base, backend, voice, rate)
    return style_voice(audio, words, speed, pitch)


def synth(text: str, out_base: Path, backend: str, voice: str, rate: str):
    """Returns (audio_path, words) where words is exact word timing from the engine, or None if not available."""
    if backend == "edge":
        out = out_base.with_suffix(".wav")
        marks = edge_synth(text, out, voice, rate)
        if not out.exists() or out.stat().st_size == 0:
            raise RuntimeError("edge-tts returned no audio")
        words = None
        if marks:
            dur = duration(out)
            aligned = align_marks(text, marks)
            # sanity check: the timings must roughly span the audio, or they are not trustworthy
            if aligned and 0.6 * dur <= aligned[-1][2] <= dur + 1.0 and all(a[1] <= b[1] + 1e-6 for a, b in zip(aligned, aligned[1:])):
                words = aligned
        return out, words
    if backend == "kokoro":
        out = local_tts.synthesize(text, out_base.with_suffix(".wav"), voice=voice, rate=rate)
        return out, None  # Word timing is supplied by the existing Whisper alignment pass.
    if backend == "piper":
        model = os.environ.get("PIPER_MODEL")
        if not model or not shutil.which("piper"):
            raise SystemExit("Piper needs the `piper` command on PATH and PIPER_MODEL=/path/to/voice.onnx")
        out = out_base.with_suffix(".wav")
        subprocess.run(["piper", "--model", model, "--output_file", str(out)], input=text, text=True, check=True,
                       capture_output=True)
        return out, None
    if backend == "silent":
        out = out_base.with_suffix(".wav")
        secs = max(2.0, len(text.split()) / 2.45)  # about 147 words per minute
        sh(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", f"{secs:.2f}", str(out)])
        return out, None
    raise SystemExit(f"Unknown TTS backend {backend!r}")


# ----------------------------------------------------------------- caption timing
_WHISPER = {}          # (model, device) -> loaded model, so it is loaded once per run, not once per story
_WHISPER_FAILED = set()  # (model, device) combinations that did not work, not retried for every story


_CUDA_PREPARED = []


def prepare_cuda() -> None:
    """Make the CUDA 12 cuBLAS library from the nvidia-cublas-cu12 pip package (requirements-gpu.txt) loadable.
    CTranslate2, the engine behind faster-whisper, is built for CUDA 12; a machine with only CUDA 13 lacks
    libcublas.so.12. The library is loaded from inside the virtual environment, so nothing system-wide is needed.
    Does nothing, quietly, if the package is not installed."""
    if _CUDA_PREPARED:
        return
    _CUDA_PREPARED.append(True)
    import ctypes
    for name in ("libcublasLt.so.12", "libcublas.so.12"):    # Lt first: cublas depends on it
        for base in map(Path, sys.path):
            lib = base / "nvidia" / "cublas" / "lib" / name
            if lib.is_file():
                try:
                    ctypes.CDLL(str(lib), mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass
                break


def gpu_status():
    """(ok, detail) for Whisper on the GPU. ok is None when there is no CUDA GPU to use, so there is nothing to fix."""
    try:
        import ctranslate2
        devices = ctranslate2.get_cuda_device_count()
    except Exception:
        return None, "No CUDA GPU found: captions are timed on the CPU."
    if not devices:
        return None, "No CUDA GPU found: captions are timed on the CPU."
    prepare_cuda()
    import ctypes
    try:
        ctypes.CDLL("libcublas.so.12")
    except OSError:
        return False, "A GPU is available but CUDA 12 cuBLAS is missing, so Whisper uses the CPU."
    return True, "Whisper runs on the GPU."


def load_audio_16k(path):
    """Mono 16 kHz float samples decoded with ffmpeg. faster-whisper's own decoder calls PyAV options that
    newer PyAV releases removed (open() got an unexpected keyword argument 'metadata_errors')."""
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000",
                          "-f", "f32le", "-"], capture_output=True)
    if raw.returncode or not raw.stdout:
        raise RuntimeError(f"ffmpeg could not decode {path}: {raw.stderr.decode(errors='replace')[-300:]}")
    return np.frombuffer(raw.stdout, dtype=np.float32)


def whisper_words(audio: Path, model_name: str, device: str):
    """[(word, start, end)] from faster-whisper, or None if it is not installed or fails."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None
    attempts = ([("cuda", "float16")] if device in ("auto", "cuda") else []) + [("cpu", "int8")]
    for dev, ctype in attempts:
        key = (model_name, dev)
        if key in _WHISPER_FAILED:
            continue
        try:
            if key not in _WHISPER:
                if dev == "cuda":
                    prepare_cuda()
                _WHISPER[key] = WhisperModel(model_name, device=dev, compute_type=ctype)
            segments, _ = _WHISPER[key].transcribe(load_audio_16k(audio), word_timestamps=True, language="en")
            words = [(w.word.strip(), w.start, w.end) for seg in segments for w in (seg.words or []) if w.word.strip()]
            print(f"  captions timed with Whisper ({model_name}) on {dev}")
            return words
        except Exception as e:
            _WHISPER_FAILED.add(key)
            _WHISPER.pop(key, None)
            hint = " Run: .venv/bin/python -m pip install -r requirements-gpu.txt" if "cublas" in str(e).lower() else ""
            print(f"  Whisper on {dev} failed ({str(e)[:120]}), trying next option.{hint}")
    return None


def estimate_words(text: str, total: float):
    """Fallback timing: spread words over the audio by length, with extra weight for pauses."""
    tokens = re.findall(r"\S+", text)
    weights = [len(t) + 2 + (7 if re.search(r"[.!?][\"')]*$", t) else 3 if re.search(r"[,;:]$", t) else 0) for t in tokens]
    scale, t, out = total / sum(weights), 0.0, []
    for tok, w in zip(tokens, weights):
        d = w * scale
        out.append((tok, t, t + d * 0.9))
        t += d
    return out


def ass_time(t: float) -> str:
    cs = max(0, int(round(t * 100)))
    return f"{cs // 360000}:{(cs // 6000) % 60:02d}:{(cs // 100) % 60:02d}.{cs % 100:02d}"


def chunk_words(words, max_words, max_chars):
    chunks, cur = [], []
    for w in words:
        if cur:
            too_long = len(" ".join(x[0] for x in cur + [w])) > max_chars
            gap = w[1] - cur[-1][2] > 0.7
            ended = re.search(r"[.!?][\"')]*$", cur[-1][0])
            if len(cur) >= max_words or too_long or gap or ended:
                chunks.append(cur)
                cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def make_ass(words, W: int, H: int, vertical: bool, font: str, title: str = "", title_secs: float = 0.0,
             speed: float = 1.0) -> str:
    size = int(W * 0.095) if vertical else int(H * 0.069)  # big, short-form style captions
    tsize = int(W * 0.055) if vertical else int(H * 0.055)
    align, margin_v = (5, 0) if vertical else (2, int(H * 0.08))
    max_words, max_chars = (3, 18) if vertical else (6, 36)
    if speed >= 1.25:   # a fast voice needs shorter caption chunks to stay readable
        max_words, max_chars = (2, 14) if vertical else (4, 28)
    head = (
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 2\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font},{size},&H0000E5FF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,"
        f"{max(3, size // 14)},2,{align},60,60,{margin_v},1\n"
        # Title card: white on a translucent box, top centre, clear of the platforms' top bar
        f"Style: Title,{font},{tsize},&H00FFFFFF,&H00FFFFFF,&H50000000,&H50000000,-1,0,0,0,100,100,0,0,3,"
        f"{max(8, tsize // 4)},0,8,80,80,{int(H * (0.13 if vertical else 0.06))},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    clean = lambda w: re.sub(r"[{}\\]", "", w)
    chunks = chunk_words(words, max_words, max_chars)
    lines = []
    for i, ch in enumerate(chunks):
        start = ch[0][1]
        end = ch[-1][2] + 0.08
        if i + 1 < len(chunks):
            end = min(end, chunks[i + 1][0][1])
        end = max(end, start + 0.1)
        parts = []
        for j, (w, s, e) in enumerate(ch):
            nxt = ch[j + 1][1] if j + 1 < len(ch) else end
            k = max(1, int(round((nxt - s) * 100)))
            parts.append(f"{{\\k{k}}}{clean(w)}")
        # A small scale overshoot makes each caption arrive gently; word highlighting
        # retains its existing timing. Fit the animation inside even short captions.
        duration_ms = max(1, int((end - start) * 1000))
        peak_ms = min(80, max(1, duration_ms // 3))
        settle_ms = min(160, max(peak_ms + 1, duration_ms * 2 // 3))
        pop = (f"{{\\fscx96\\fscy96\\fad({min(45, peak_ms)},0)"
               f"\\t(0,{peak_ms},\\fscx102\\fscy102)"
               f"\\t({peak_ms},{settle_ms},\\fscx100\\fscy100)}}")
        lines.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Default,,0,0,0,,{pop}{' '.join(parts)}")
    if title and title_secs > 0:
        # WrapStyle 2 disables automatic wrapping, so break the title by hand
        tl = textwrap.wrap(clean(title), 22 if vertical else 40)
        if len(tl) > 4:
            tl = tl[:4]
            tl[-1] += "..."
        wrapped = "\\N".join(tl)
        lines.append(f"Dialogue: 1,{ass_time(0)},{ass_time(title_secs)},Title,,0,0,0,,{{\\fad(120,350)}}{wrapped}")
    return head + "\n".join(lines) + "\n"


# ----------------------------------------------------------------- opening card
def find_font(pattern: str):
    """Path of an installed font matching a fontconfig pattern, or None."""
    try:
        path = sh(["fc-match", "-f", "%{file}", pattern]).strip()
        return path if path and Path(path).is_file() else None
    except Exception:
        return None


def make_card(title: str, W: int, name: str, out: Path):
    """Draw the social-post style headline card as a transparent PNG. Returns the path, or None without pillow."""
    try:
        from PIL import Image, ImageDraw, ImageFilter, ImageFont
    except ImportError:
        return None
    u = W / 1080  # every size below is for a 1080 px wide video
    cw, pad = int(W * 0.86), int(34 * u)
    heavy, bold = find_font("Noto Sans:black") or find_font("sans:bold"), find_font("sans:bold")

    def font(path, size):
        try:
            return ImageFont.truetype(path, size) if path else ImageFont.load_default(size)
        except OSError:
            return ImageFont.load_default(size)

    # headline: heavy type, shrunk until it fits in seven lines
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    for size in range(int(56 * u), int(36 * u) - 1, -2):
        f_title = font(heavy, size)
        lines, cur = [], ""
        for word in title.split():
            trial = f"{cur} {word}".strip()
            if cur and probe.textlength(trial, font=f_title) > cw - 2 * pad:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        lines.append(cur)
        if len(lines) <= 7:
            break
    line_h = int(size * 1.2)
    av = int(104 * u)
    head_h = av + int(22 * u)
    foot_h = int(64 * u)
    ch = pad + head_h + len(lines) * line_h + int(14 * u) + foot_h
    sh_pad = int(30 * u)
    img = Image.new("RGBA", (cw + 2 * sh_pad, ch + 2 * sh_pad), (0, 0, 0, 0))

    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((sh_pad, sh_pad + int(6 * u), sh_pad + cw, sh_pad + ch + int(6 * u)),
                                             int(28 * u), fill=(0, 0, 0, 110))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(int(14 * u))))
    d = ImageDraw.Draw(img)
    x0, y0 = sh_pad, sh_pad
    d.rounded_rectangle((x0, y0, x0 + cw, y0 + ch), int(28 * u), fill=(255, 255, 255, 255))

    # avatar: assets/avatar.png, or a coloured circle with the first letter of the name
    ax, ay = x0 + pad, y0 + pad
    mask = Image.new("L", (av, av), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, av - 1, av - 1), fill=255)
    pic = next((p for p in (Path(os.environ.get("VIDEO_AVATAR", "")), ASSETS_DIR / "avatar.png", ASSETS_DIR / "avatar.jpg")
                if str(p) and p.is_file()), None)
    if pic:
        a = Image.open(pic).convert("RGBA")
        side = min(a.size)
        a = a.crop(((a.width - side) // 2, (a.height - side) // 2, (a.width + side) // 2, (a.height + side) // 2))
        img.paste(a.resize((av, av), Image.LANCZOS), (ax, ay), mask)
    else:
        disc = Image.new("RGBA", (av, av), (37, 99, 235, 255))
        dd = ImageDraw.Draw(disc)
        f_init = font(heavy, int(av * 0.5))
        dd.text((av / 2, av / 2), (name[:1] or "S").upper(), font=f_init, fill="white", anchor="mm")
        img.paste(disc, (ax, ay), mask)

    # name
    nx = ax + av + int(22 * u)
    f_name = font(bold, int(38 * u))
    d.text((nx, ay + int(6 * u)), name, font=f_name, fill=(17, 17, 17), anchor="lt")

    # award row (colour emoji font only renders at size 109, so draw large and shrink)
    emoji_font = find_font("Noto Color Emoji")
    if emoji_font:
        try:
            ef = ImageFont.truetype(emoji_font, 109)
            es, ex = int(40 * u), nx
            for e in AWARD_EMOJI:
                tile = Image.new("RGBA", (136, 128), (0, 0, 0, 0))
                ImageDraw.Draw(tile).text((0, 0), e, font=ef, embedded_color=True)
                tile = tile.crop(tile.getbbox() or (0, 0, 136, 128)).resize((es, es), Image.LANCZOS)
                img.alpha_composite(tile, (int(ex), ay + int(58 * u)))
                ex += es + int(6 * u)
        except Exception:
            pass

    # headline
    ty = y0 + pad + head_h
    for i, line in enumerate(lines):
        d.text((x0 + pad, ty + i * line_h), line, font=f_title, fill=(10, 10, 10))

    # footer: heart, comment, share (no counts: they would be invented)
    grey, lw = (110, 114, 125), max(2, int(3 * u))
    fy = y0 + ch - foot_h // 2 - int(6 * u)
    f_foot = font(bold, int(28 * u))
    hx, r = x0 + pad + int(18 * u), 17 * u
    heart = [(hx + r * (16 * math.sin(t) ** 3) / 16,
              fy - r * (13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)) / 16)
             for t in [i * 2 * math.pi / 60 for i in range(61)]]
    d.line(heart, fill=grey, width=lw, joint="curve")
    cx = hx + int(90 * u)
    d.ellipse((cx - r, fy - r, cx + r, fy + r), outline=grey, width=lw)
    d.line([(cx - r * 0.6, fy + r * 0.75), (cx - r * 1.05, fy + r * 1.15), (cx - r * 0.95, fy + r * 0.45)], fill=grey, width=lw)
    sx = x0 + cw - pad - d.textlength("Share", font=f_foot)
    d.text((sx, fy), "Share", font=f_foot, fill=grey, anchor="lm")
    ix = sx - int(26 * u)
    d.line([(ix, fy - r), (ix, fy + r * 0.3)], fill=grey, width=lw)
    d.line([(ix - r * 0.5, fy - r * 0.5), (ix, fy - r), (ix + r * 0.5, fy - r * 0.5)], fill=grey, width=lw)
    d.line([(ix - r * 0.75, fy), (ix - r * 0.75, fy + r), (ix + r * 0.75, fy + r), (ix + r * 0.75, fy)], fill=grey, width=lw)

    img.save(out)
    return out


def spoken_title(title: str) -> str:
    title = title.strip()
    return title if re.search(r"[.!?]$", title) else title + "."


def short_title(title: str, limit: int = 100) -> str:
    """Platform title limit (YouTube: 100 characters), cut at a word boundary."""
    if len(title) <= limit:
        return title
    cut = title[: limit - 3].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + "..."


# ----------------------------------------------------------------- footage
def audio_envelope(path: Path, cache_dir: Path | None = None):
    """Loudness in dB for every ENV_STEP seconds of the footage's audio, or None if it has no audio.
    Only used to decide WHERE to cut. The footage audio itself never goes into the video."""
    cache = None
    if cache_dir is not None:
        st = path.stat()
        cache = cache_dir / f"{path.name}.{st.st_size}.{int(st.st_mtime)}.npy"
        if cache.exists():
            try:
                return np.load(cache)
            except Exception:
                pass
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                         capture_output=True).stdout
    n = int(8000 * ENV_STEP)
    if len(raw) < n * 2 * 8:
        return None
    x = np.frombuffer(raw[: len(raw) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768
    m = len(x) // n
    env = (20 * np.log10(np.sqrt((x[: m * n].reshape(m, n) ** 2).mean(axis=1)) + 1e-6)).astype(np.float32)
    if cache is not None:
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            np.save(cache, env)
        except OSError:
            pass
    return env


def choose_cut(env, start: float, target: float, max_wait: float, dur: float, spike_db: float = 10.0):
    """Decide where a clip that began at `start` should end.
    The cut falls due at start+target. From then on, up to `max_wait` seconds, it waits for:
      - a sustained quiet moment (about one second below the footage's quiet level) -> cut there
      - or audio that is steady (no big swings for ~3s) and not spiking -> cut straight away
    Spiky, action-heavy audio holds the cut back. If nothing suitable turns up, it cuts at the deadline.
    Returns (end_time, reason)."""
    due = start + target
    if due >= dur:
        return dur, "end of file"
    if env is None or len(env) < 16:
        return due, "no audio"
    quiet_thr = float(np.percentile(env, 30)) + 1.0
    lo, hi = int(np.ceil(due / ENV_STEP - 1e-9)), min(int((due + max_wait) / ENV_STEP), len(env) - 1)
    for i in range(lo, hi + 1):
        back = env[max(0, i - 12) : i + 1]
        around = env[max(0, i - 4) : i + 5]
        steady = len(back) >= 12 and back.std() < 2.5 and (back.max() - back.min()) < 8
        spiking = (around.max() - around.min()) > spike_db
        if steady and not spiking:
            return i * ENV_STEP, "steady"
        ahead = env[i : i + 4]
        if len(ahead) == 4 and ahead.max() <= quiet_thr:
            return i * ENV_STEP, "quiet"
    return min(due + max_wait, dur), "max wait"


def weighted_file(files, durs, rng, avoid=None):
    pool = [f for f in files if f != avoid] or files
    return rng.choices(pool, weights=[durs[x] for x in pool])[0]


def plan_segments(files, durs, total, rng, mode="smart", clip_min=18.0, clip_max=40.0, max_wait=15.0,
                  envs=None, stats=None):
    """Plan clips [(file, start, length)] that add up to `total` seconds.
    random:     fixed-length random clips
    smart:      random clips whose cuts wait for a good moment in the footage audio (see choose_cut)
    continuous: one unbroken stretch of footage (chains files only if none is long enough)"""
    envs = envs or {}

    def note(key):
        if stats is not None:
            stats[key] = stats.get(key, 0) + 1

    if mode == "continuous":
        eligible = [f for f in files if durs[f] >= total + 0.3]
        if eligible:
            f = weighted_file(eligible, durs, rng)
            return [(f, rng.uniform(0, durs[f] - total - 0.2), total + 0.2)]
        segs, remaining, last = [], total, None
        while remaining > 0.05:
            f = weighted_file(files, durs, rng, avoid=last)
            seg = min(durs[f], remaining + 0.2)
            start = rng.uniform(0, max(0.0, durs[f] - seg))
            segs.append((f, start, seg))
            remaining -= seg
            last = f
        return segs

    used = {f: [] for f in files}
    segs, remaining = [], total
    while remaining > 0.05:
        f = weighted_file(files, durs, rng)
        target = rng.uniform(clip_min, clip_max)
        final = remaining <= target
        if final:
            target = remaining + 0.2
        target = min(target, durs[f])
        reserve = 0.0 if (final or mode != "smart") else max_wait  # room for the cut to wait
        start = None
        for _ in range(30):
            s0 = rng.uniform(0, max(0.0, durs[f] - target - reserve))
            if all(s0 + target + reserve <= a0 or s0 >= b0 for a0, b0 in used[f]):
                start = s0
                break
        if start is None:  # footage is smaller than the video: reuse, different offset
            start = rng.uniform(0, max(0.0, durs[f] - target - reserve))
        if mode == "smart" and not final:
            end, why = choose_cut(envs.get(f), start, target, max_wait, durs[f])
            note(why)
            length = max(0.5, end - start)
        else:
            length = target
        used[f].append((start, start + length))
        segs.append((f, start, length))
        remaining -= length
    return segs


def render(segs, audio, music, ass_name, W, H, crop_x, enc_args, out, total, workdir, music_volume, music_start=0.0,
           card=None, card_end=0.0):
    n = len(segs)
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "warning", "-stats"]
    for f, s, l in segs:
        cmd += ["-ss", f"{s:.3f}", "-t", f"{l:.3f}", "-an", "-i", str(f)]  # -an: footage audio is never used
    cmd += ["-i", str(audio)]
    if music:
        cmd += ["-stream_loop", "-1", "-ss", f"{music_start:.2f}", "-i", str(music)]
    if card:
        cmd += ["-loop", "1", "-framerate", str(FPS), "-t", f"{card_end:.2f}", "-i", str(card)]
    fc = [
        f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
        f"crop={W}:{H}:(in_w-{W})*{crop_x}:(in_h-{H})/2,setsar=1,fps={FPS},format=yuv420p[v{i}]"
        for i in range(n)
    ]
    fc.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[vc]")
    if card:
        ci = n + (2 if music else 1)
        fc.append(f"[{ci}:v]format=rgba,fade=t=in:st=0:d=0.2:alpha=1,"
                  f"fade=t=out:st={max(0.0, card_end - 0.25):.2f}:d=0.25:alpha=1[card]")
        fc.append("[vc][card]overlay=(W-w)/2:(H-h)/2:eof_action=pass[vc2]")
        fc.append(f"[vc2]ass={ass_name}[vout]")
    else:
        fc.append(f"[vc]ass={ass_name}[vout]")
    # loudnorm upsamples internally, so resample back to 48 kHz after it
    if music:
        fade_at = max(0.0, total - 1.5)
        fc.append(f"[{n}:a]aresample=48000,apad[na]")
        fc.append(f"[{n + 1}:a]aresample=48000,volume={music_volume},afade=t=in:d=0.5,afade=t=out:st={fade_at:.2f}:d=1.5[mu]")
        fc.append(f"[na][mu]amix=inputs=2:duration=first:dropout_transition=0,volume=2,atrim=0:{total:.2f},"
                  f"{LOUDNESS},aresample=48000[aout]")
    else:
        fc.append(f"[{n}:a]aresample=48000,apad,atrim=0:{total:.2f},{LOUDNESS},aresample=48000[aout]")
    cmd += ["-filter_complex", ";".join(fc), "-map", "[vout]", "-map", "[aout]", "-t", f"{total:.2f}"]
    cmd += enc_args + ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("ffmpeg failed:\n" + r.stderr[-2000:])


# ----------------------------------------------------------------- per-story job
def open_video_db():
    con = se.open_db(se.DB_PATH)
    con.execute("CREATE TABLE IF NOT EXISTS videos (story_id INTEGER PRIMARY KEY, path TEXT, fmt TEXT, created REAL)")
    con.commit()
    return con


def make_video(sid: int, args, enc_name: str, enc_args, footage, durs, music_files, rng, envs=None) -> Path:
    con = open_video_db()
    row = con.execute("SELECT id, genre, title, body, scores FROM stories WHERE id=? AND status='approved'", (sid,)).fetchone()
    if not row:
        con.close()
        raise LookupError(f"No approved story with id {sid}")  # not SystemExit: the rest of the batch carries on
    _, genre, title, body, scores = row
    try:
        meta_scores = json.loads(scores or "")
    except (TypeError, ValueError):
        meta_scores = None
    imported = isinstance(meta_scores, dict) and meta_scores.get("source") == "imported"
    W, H = FORMATS[args.format]
    name = naming.stem(sid, genre, title)
    out = VIDEO_DIR / f"{name}.mp4"
    part = VIDEO_DIR / f"{name}.part.mp4"  # render target; renamed onto `out` only after ffmpeg succeeds
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="vid_"))
    t0 = time.time()
    try:
        head = spoken_title(title) if args.read_title else ""
        text = (head + "\n\n" if head else "") + body
        print(f"[{sid:05d}] {title[:80]}  ({len(body.split())} words, {args.format}, encoder: {enc_name})")
        speed, pitch = getattr(args, "speed", 1.0), getattr(args, "pitch", 0.0)
        # With a voice speed set, that speed is the whole speed-up: the speaking rate applies only at 1.0x.
        raw, raw_words = synth(text, work / "narration", args.tts, args.voice, args.rate if speed <= 1.0 else "+0%")
        audio, words = style_voice(raw, raw_words, speed, pitch)
        dur = duration(audio)
        limit = args.max_seconds if args.format == "vertical" else 0
        long_vertical = False
        if limit and dur + TAIL_SECONDS > limit * (1 + MAX_SPEEDUP_PCT / 100):
            print(f"  long-form ({dur / 60:.1f} min): posts as a regular video, not a Short/Reel. TikTok takes long "
                  f"uploads; on YouTube it goes on the main feed.")
            limit = 0
            long_vertical = args.format == "vertical"
        if limit and dur + TAIL_SECONDS > limit and speed > 1.0:
            # Too long for a Short even at this speed: raise the voice speed itself, from the same raw audio, so
            # nothing stacks and the voice is not synthesised again.
            fit = round(speed * (dur + TAIL_SECONDS) / (limit - 0.5) + 0.005, 2)
            if fit > min(2.0, speed * (1 + MAX_SPEEDUP_PCT / 100)):
                print(f"  [warn] {dur:.0f}s needs a voice speed of {fit:g}x to fit; left at {speed:g}x")
            else:
                print(f"  {dur:.0f}s is over the {limit:.0f}s limit: raising the voice speed from {speed:g}x to {fit:g}x")
                speed = fit
                audio, words = style_voice(raw, raw_words, speed, pitch)
                dur = duration(audio)
        elif limit and dur + TAIL_SECONDS > limit:
            if args.tts in ("edge", "kokoro"):
                base = int(re.sub(r"[^\d-]", "", args.rate) or 0)
                for _ in range(2):  # the rate is not exactly proportional, so check and nudge once more
                    pct = math.ceil((100 + base) * (dur + TAIL_SECONDS) / (limit - 0.5) - 100) + 1
                    if pct > MAX_SPEEDUP_PCT:
                        print(f"  [warn] {dur:.0f}s needs more than +{MAX_SPEEDUP_PCT}% speed to fit; left as is")
                        break
                    print(f"  {dur:.0f}s is over the {limit:.0f}s limit: re-voicing at {pct:+d}% speed")
                    audio, words = voiced(text, work / "narration", args.tts, args.voice, f"{pct:+d}%")
                    dur, base = duration(audio), pct
                    if dur + TAIL_SECONDS <= limit:
                        break
            else:
                print(f"  [warn] {dur:.0f}s is over the {limit:.0f}s limit; only Edge and Kokoro can be sped up automatically")
        if words:
            print("  captions timed from the voice engine's own word timings")
        elif args.tts != "silent":
            words = whisper_words(audio, args.whisper_model, args.device)
            if not words:
                print("  [warn] no word timings from the voice engine or Whisper: captions are timed by estimate and will drift behind the voice. Install faster-whisper and check for errors above.")
        if not words:
            words = estimate_words(text, dur)
        # The headline is on screen while it is read, so captions start after it
        n_head = len(re.findall(r"\S+", head))
        if head and args.card != "off" and len(words) > n_head:
            card_end = min(words[n_head - 1][2] + 0.35, words[n_head][1] + 0.05)
            words = words[n_head:]
        else:
            card_end = min(args.title_secs, dur) if args.card != "off" else 0.0
        card = None
        if args.card == "post" and card_end > 0 and (head or args.title_secs > 0):
            card = make_card(title, W, args.card_name, work / "card.png")
            if card is None:
                print("  pillow is not installed (pip install pillow): using the text card instead")
        text_card = card_end if (args.card != "off" and card is None) else 0.0
        (work / "subs.ass").write_text(make_ass(words, W, H, args.format == "vertical", args.font, title, text_card, speed),
                                       encoding="utf-8")
        total = dur + TAIL_SECONDS
        if long_vertical and total > SHORTS_MAX:
            print(f"  [warn] {total:.0f}s vertical video is over {SHORTS_MAX:.0f}s: it will NOT count as a YouTube "
                  f"Short or an Instagram Reel (shorts_eligible=false).")
        if args.format == "vertical" and limit:
            if total > SHORTS_MAX:
                print(f"  [warn] {total:.0f}s is over 3 minutes: YouTube will not treat it as a Short and Reels "
                      f"will reject it. Make shorter stories (story_engine --minutes 2.5) or use a faster --rate.")
            elif total < TIKTOK_REWARDS_MIN:
                print(f"  [warn] {total:.0f}s is under a minute: TikTok Creator Rewards only pays for videos over "
                      f"one minute. Use slightly longer stories or a slower --rate.")
        cut_stats = {}
        clip_min, clip_max = args.clip_min, args.clip_max
        est = total / ((clip_min + clip_max) / 2)
        if args.cuts != "continuous" and est > MAX_CLIPS:  # ffmpeg opens every clip at once: keep long videos sane
            f = est / MAX_CLIPS
            clip_min, clip_max = clip_min * f, clip_max * f
            print(f"  long video: clips lengthened to {clip_min:.0f}-{clip_max:.0f}s to keep it to ~{MAX_CLIPS} clips")
        segs = plan_segments(footage, durs, total, rng, args.cuts, clip_min, clip_max, args.max_wait,
                             envs, cut_stats)
        music = rng.choice(music_files) if music_files else None
        music_start = 0.0
        if music:
            try:  # start somewhere inside the track so every video does not open on the same bars
                music_start = rng.uniform(0, max(0.0, duration(music) - total) * 0.8)
            except Exception:
                pass
        why = (" (" + ", ".join(f"{k} {v}" for k, v in sorted(cut_stats.items())) + ")") if cut_stats else ""
        print(f"  voice {dur:.0f}s, {args.cuts} cuts: {len(segs)} clip(s) from {len({s[0] for s in segs})} file(s){why}"
              + (f", music: {music.name}" if music else ""))
        try:
            render(segs, audio, music, "subs.ass", W, H, args.crop_x, enc_args, part.resolve(), total, work,
                   args.music_volume, music_start, card, card_end)
            os.replace(part, out)
        except BaseException:
            part.unlink(missing_ok=True)
            raise
    finally:
        shutil.rmtree(work, ignore_errors=True)

    tags = TAGS.get(genre, ["storytime"])
    hashtags = ["#" + t.replace(" ", "") for t in ([genre, "storytime"] + ([] if imported else ["fiction"]) +
                                                   (["shorts"] if args.format == "vertical" else []))]
    meta = {
        "story_id": sid, "title": short_title(title), "format": args.format, "file": out.name,
        "duration": round(total, 1),
        "tts": args.tts, "voice": args.voice,   # analytics.py compares voices by these
        "voice_speed": speed,
        "voice_pitch": pitch,
        "description": f"{title}\n\n" + ("Narrated by a synthetic voice." if imported else
                       "This is a work of fiction, not a true account. The story was written with AI "
                       "and is read by a synthetic voice.") + "\n\n" + " ".join(dict.fromkeys(hashtags)),
        # Hand-off notes for the upload step. TikTok asks for an "AI-generated content" label on AI-made media;
        # YouTube's altered/synthetic toggle is for realistic content, so it is optional for clear fiction.
        "synthetic_media_disclosure": True,
        "shorts_eligible": args.format == "vertical" and total <= SHORTS_MAX,
        "tiktok_rewards_eligible": total >= TIKTOK_REWARDS_MIN,
        "tags": tags,
    }
    try:  # a platform title, hashtags and captions; a failure here must never lose the rendered video
        metadata.enrich(meta, genre, body)
        print(f"  title: {meta['upload_title']}  {' '.join(meta['hashtags'])}")
    except Exception as e:
        print(f"  [warn] could not generate title and hashtags: {type(e).__name__}: {e}")
    meta_path = out.with_suffix(".json")
    meta_tmp = meta_path.with_name(meta_path.name + ".tmp")
    meta_tmp.write_text(json.dumps(meta, indent=2))
    os.replace(meta_tmp, meta_path)
    naming.remove_others(VIDEO_DIR, sid, out)   # a re-render replaces files that used the old name
    con.execute("INSERT OR REPLACE INTO videos (story_id, path, fmt, created) VALUES (?,?,?,?)",
                (sid, str(out), args.format, time.time()))
    con.commit()
    con.close()
    print(f"  done in {time.time() - t0:.0f}s -> {out}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--id", type=int, nargs="+", help="story id(s) to render")
    ap.add_argument("--all", action="store_true", help="render every approved story that has no video yet")
    ap.add_argument("--force", action="store_true", help="re-render even if a video exists")
    ap.add_argument("--format", choices=sorted(FORMATS), default="vertical",
                    help="vertical = 9:16 for Shorts/Reels/TikTok (default); horizontal = 16:9")
    ap.add_argument("--tts", choices=["edge", "kokoro", "piper", "silent"], default=NARRATION["backend"])
    ap.add_argument("--voice", default=None, help="voice name; defaults to the selected backend's configured voice")
    ap.add_argument("--rate", default=NARRATION["rate"], help="speaking rate, e.g. -5%% or +10%%")
    ap.add_argument("--speed", type=float, default=NARRATION["speed"],
                    help="speed the finished voice up after synthesis, 1.0-2.0 (1.3 is the usual TikTok voice)")
    ap.add_argument("--pitch", type=float, default=NARRATION["pitch"],
                    help="raise the pitch after synthesis, in semitones (+2 is slightly higher)")
    ap.add_argument("--no-read-title", dest="read_title", action="store_false",
                    help="do not read the headline aloud before the story")
    ap.add_argument("--card", choices=["post", "text", "off"], default="post",
                    help="opening headline card: post (social-post style), text (box at the top), off")
    ap.add_argument("--card-name", default=CARD_NAME, help="channel name shown on the post card")
    ap.add_argument("--max-seconds", type=float, default=178.0,
                    help="vertical: speed the voice up to keep videos under this (0 = off)")
    ap.add_argument("--whisper-model", default="small.en")
    ap.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto", help="where Whisper runs")
    ap.add_argument("--encoder", choices=["auto", "nvenc", "qsv", "cpu"], default="auto")
    ap.add_argument("--cuts", choices=CUT_MODES, default="smart",
                    help="smart: cuts wait for a quiet/steady moment in the footage audio; random: fixed-length "
                         "random clips; continuous: one unbroken stretch of footage")
    ap.add_argument("--clip-min", type=float, default=18.0, help="shortest time before a cut falls due (seconds)")
    ap.add_argument("--clip-max", type=float, default=40.0, help="longest time before a cut falls due (seconds)")
    ap.add_argument("--max-wait", type=float, default=15.0,
                    help="smart mode: longest a due cut waits for a good moment before cutting anyway (seconds)")
    ap.add_argument("--crop-x", type=float, default=0.5, help="0-1: which part of wide footage to keep when cropping")
    ap.add_argument("--music-volume", type=float, default=0.08)
    ap.add_argument("--font", default="Noto Sans")
    ap.add_argument("--title-secs", type=float, default=3.0,
                    help="how long the card shows when the headline is not read aloud")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args(argv)
    args.voice = args.voice or NARRATION["local_voice" if args.tts == "kokoro" else "edge_voice"]
    if not 1.0 <= args.speed <= 2.0 or not -4.0 <= args.pitch <= 6.0:
        raise SystemExit("--speed must be 1.0-2.0 and --pitch between -4 and +6 semitones")
    if args.clip_min <= 0 or args.clip_min > args.clip_max:
        raise SystemExit("--clip-min must be above 0 and not larger than --clip-max")
    if not 0 <= args.crop_x <= 1 or not 0 <= args.music_volume <= 2 or args.max_wait < 0 or args.title_secs < 0:
        raise SystemExit("--crop-x must be 0-1, --music-volume 0-2, and --max-wait/--title-secs not negative")

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise SystemExit("ffmpeg not found. Install it (Arch: sudo pacman -S ffmpeg).")
    footage = [p for p in list_files(FOOTAGE_DIR, VIDEO_EXT) if has_video(p)]
    durs = {p: duration(p) for p in footage}
    footage = [p for p in footage if durs[p] >= 3]
    if not footage:
        raise SystemExit(f"No usable footage found in {FOOTAGE_DIR}/. Put .mp4/.mkv/.mov files there.")
    music_files = list_files(MUSIC_DIR, AUDIO_EXT)

    con = open_video_db()
    if args.all:
        done = {r[0] for r in con.execute("SELECT story_id FROM videos")} if not args.force else set()
        ids = [r[0] for r in con.execute("SELECT id FROM stories WHERE status='approved' ORDER BY id") if r[0] not in done]
    elif args.id:
        ids = args.id
    else:
        raise SystemExit("Give --id N [N ...] or --all")
    con.close()
    if not ids:
        print("Nothing to do: every approved story already has a video (use --force to redo).")
        return []

    envs = {}
    if args.cuts == "smart":
        print("Analysing footage audio to find good cut points (cached after the first time)...")
        envs = {p: audio_envelope(p, FOOTAGE_DIR / ".cache") for p in footage}
    enc_name, enc_args = pick_encoder(args.encoder)
    print(f"{len(footage)} footage file(s), {len(music_files)} music track(s); encoder: {enc_name}")
    rng = random.Random(args.seed)
    made, failed = [], []
    for sid in ids:
        if se.STOP.is_set():  # the web UI's Stop button
            print("Stopped before the remaining videos.")
            break
        try:
            made.append(make_video(sid, args, enc_name, enc_args, footage, durs, music_files, rng, envs))
        except Exception as e:  # network error in edge-tts, ffmpeg failure, corrupt footage...: skip this story, keep going
            print(f"[{sid:05d}] FAILED: {type(e).__name__}: {str(e)[:500]}", file=sys.stderr)
            failed.append(sid)
            if enc_name != "cpu" and any(k in str(e).lower() for k in ("nvenc", "qsv", "cuda", "encoder")):
                enc_name, enc_args = "cpu", ENCODERS["cpu"]
                print("  falling back to the CPU encoder for the rest")
    print(f"\nFinished {len(made)}/{len(ids)} video(s)." + (f" Failed: {failed} (re-run to retry them)." if failed else ""))
    return made


if __name__ == "__main__":
    main()
