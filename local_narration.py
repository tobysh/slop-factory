"""Free local Kokoro narration, loaded lazily and shared across render jobs."""
import math
import os
import re
import subprocess
import tempfile
import threading
import wave
from pathlib import Path

import numpy as np

MODEL_DIR = Path(os.environ.get('KOKORO_MODEL_DIR', str(Path(__file__).resolve().parent / 'models' / 'kokoro')))
MODEL_PATH = MODEL_DIR / 'kokoro-v1.0.onnx'
VOICES_PATH = MODEL_DIR / 'voices-v1.0.bin'
VOICES = {
    'bm_george': 'George · British male',
    'bm_daniel': 'Daniel · British male',
    'bf_emma': 'Emma · British female',
    'bf_isabella': 'Isabella · British female',
    'am_michael': 'Michael · American male',
    'am_fenrir': 'Fenrir · American male',
    'af_heart': 'Heart · American female',
    'af_bella': 'Bella · American female',
}
_lock = threading.Lock()
_engine = None


def ready():
    return MODEL_PATH.is_file() and VOICES_PATH.is_file()


def speech_blocks(text):
    """Keep short dialogue turns together so the model retains conversational context."""
    pending = []
    for paragraph in re.split(r'\n\s*\n', text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if pending and len((' '.join(pending) + ' ' + paragraph).split()) > 100:
            yield ' '.join(pending)
            pending = []
        pending.append(paragraph)
        if len(' '.join(pending).split()) >= 60:
            yield ' '.join(pending)
            pending = []
    if pending:
        yield ' '.join(pending)


def clean_audio(path):
    """Light hiss reduction without a gate that cuts breaths or quiet syllables."""
    path = Path(path)
    with tempfile.TemporaryDirectory(prefix='kokoro_clean_', dir=path.parent) as tmp:
        cleaned = Path(tmp) / 'cleaned.wav'
        result = subprocess.run(
            ['ffmpeg', '-nostdin', '-y', '-v', 'error', '-i', str(path),
             '-af', 'highpass=f=50,lowpass=f=10500,afftdn=nr=4:nf=-55:gs=5',
             '-ar', '24000', '-ac', '1', '-c:a', 'pcm_s16le', str(cleaned)],
            capture_output=True, text=True,
        )
        if result.returncode:
            raise RuntimeError(f'Kokoro audio cleanup failed: {result.stderr[-1500:]}')
        cleaned.replace(path)


def synthesize(text, out, voice='bm_george', rate='-5%', pause=0.12, cleanup=True):
    global _engine
    if voice not in VOICES:
        raise ValueError('Choose one of the available Kokoro voices.')
    if not re.fullmatch(r'[+-]\d+%', rate):
        raise ValueError('Speaking rate must look like -5% or +10%.')
    speed = 1 + int(rate[:-1]) / 100
    if not 0.5 <= speed <= 1.5 or not math.isfinite(pause) or not 0 <= pause <= 2:
        raise ValueError('Rate must be between -50% and +50%, and pause between 0 and 2 seconds.')
    if not ready():
        raise RuntimeError('Kokoro model files are missing. Run .venv/bin/python scripts/setup_kokoro.py')
    try:
        from kokoro_onnx import Kokoro
    except ImportError as exc:
        raise RuntimeError('Install local narration: .venv/bin/python -m pip install -r requirements-tts.txt') from exc
    # The phonemizer and shared ONNX session are used serially, including previews.
    with _lock:
        if _engine is None:
            # kokoro-onnx 0.4.7 sends int32 speed to newer exports, which expect float.
            # Read the model's input names and preserve fractional speed explicitly.
            class NarrationKokoro(Kokoro):
                def _create_audio(self, phonemes, voice, speed):
                    ids = self.tokenizer.tokenize(phonemes)
                    if len(ids) > 510:
                        raise ValueError("Speech block exceeds the model context; shorten the paragraph.")
                    names = {item.name for item in self.sess.get_inputs()}
                    token_name = "input_ids" if "input_ids" in names else "tokens"
                    feed = {token_name: np.asarray([[0, *ids, 0]], dtype=np.int64),
                            "style": np.asarray(voice[len(ids)], dtype=np.float32),
                            "speed": np.asarray([speed], dtype=np.float32)}
                    return self.sess.run(None, feed)[0], 24000
            _engine = NarrationKokoro(str(MODEL_PATH), str(VOICES_PATH))
        with wave.open(str(out), 'wb') as wav:
            wav.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
            for i, block in enumerate(speech_blocks(text)):
                audio, sr = _engine.create(block, voice=voice, speed=speed,
                                           lang='en-gb' if voice.startswith('b') else 'en-us')
                if sr != 24000:
                    raise RuntimeError(f'Unexpected Kokoro sample rate: {sr}')
                if i:
                    wav.writeframes(b'\0\0' * round(sr * pause))
                # Preserve headroom if a voice produces an unusually loud block.
                peak = float(np.max(np.abs(audio))) if audio.size else 0.0
                if peak > 0.98:
                    audio = audio * (0.98 / peak)
                pcm = (np.clip(audio, -1, 1) * 32767).astype('<i2')
                wav.writeframes(pcm.tobytes())
    if cleanup:
        clean_audio(out)
    return Path(out)
