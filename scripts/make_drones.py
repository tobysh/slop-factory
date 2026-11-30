#!/usr/bin/env python3
"""Synthesise original dark-ambient drone tracks for horror videos (no samples, no licensing questions).

    .venv/bin/python scripts/make_drones.py            # writes music/horror/drone-*.mp3
    .venv/bin/python scripts/make_drones.py --seconds 300 --count 5 --out music/horror

Each track is a low detuned pad with a sub bass, a faint dissonant partial, slowly moving brightness and wind.
Needs numpy and ffmpeg. Tracks are quiet and sparse on purpose: they sit under a voiceover at music volume 0.08.
"""
import argparse
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

SR = 44100
# root note (Hz), dissonant interval above it (ratio): minor second, tritone, minor ninth
VOICINGS = [(55.0, 16 / 15), (49.0, 45 / 32), (41.2, 17 / 16), (46.25, 64 / 45), (58.27, 16 / 15)]


def lowpass(x, cutoff):
    """Zero-phase FFT low-pass; cutoff in Hz."""
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1 / SR)
    spec *= 1 / (1 + (freqs / cutoff) ** 4)
    return np.fft.irfft(spec, len(x))


def lfo(t, period, phase, depth, centre=1.0):
    return centre + depth * np.sin(2 * np.pi * t / period + phase)


def pad(t, f, rng, partials=7):
    out = np.zeros_like(t)
    for detune in (-0.35, 0.0, 0.4):                       # slow beating between detuned voices
        ff = f * 2 ** (detune / 12 / 8)
        for k in range(1, partials + 1):
            # each partial's level drifts slowly, so the tone brightens and darkens over time
            level = (1 / k ** 1.3) * lfo(t, rng.uniform(25, 70), rng.uniform(0, 6.28), 0.6, 0.7) * (0.4 if k > 3 else 1)
            out += level * np.sin(2 * np.pi * ff * k * t + rng.uniform(0, 6.28))
    return out


def make_track(seconds, voicing, seed):
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    t = np.arange(n) / SR
    root, dissonance = voicing
    sig = 0.9 * pad(t, root, rng)
    sig += 0.55 * np.sin(2 * np.pi * (root / 2) * t) * lfo(t, rng.uniform(18, 40), 0, 0.3, 0.7)  # sub bass
    sig += 0.16 * pad(t, root * dissonance * 2, rng, partials=3) * lfo(t, rng.uniform(12, 30), 1.0, 0.9, 0.9).clip(0)  # unease
    wind = lowpass(rng.standard_normal(n), 420) * 14
    wind *= lfo(t, rng.uniform(9, 20), rng.uniform(0, 6.28), 0.7, 0.8).clip(0)
    sig += 0.35 * wind
    # slow swells: a few long, low events so the track breathes instead of sitting flat
    for centre in np.sort(rng.uniform(0.1, 0.9, 4)) * seconds:
        width = rng.uniform(6, 12)
        sig += 0.5 * np.exp(-((t - centre) / width) ** 2) * pad(t, root * rng.choice([1, 1.5, 2]), rng, partials=4)
    sig = lowpass(sig, 1800)
    sig /= np.abs(sig).max() + 1e-9
    fade = int(6 * SR)
    sig[:fade] *= np.linspace(0, 1, fade) ** 2
    sig[-fade:] *= np.linspace(1, 0, fade) ** 2
    left = sig
    right = np.roll(sig, int(0.013 * SR)) * 0.96          # a few milliseconds of width
    return (np.stack([left, right], axis=1) * 0.8 * 32767).astype(np.int16)


def write_mp3(samples, path):
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "drone.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(2), w.setsampwidth(2), w.setframerate(SR)
            w.writeframes(samples.tobytes())
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav),
                        "-af", "aecho=0.8:0.7:900|1700:0.35|0.25,loudnorm=I=-22:TP=-3:LRA=7",
                        "-codec:a", "libmp3lame", "-q:a", "4", str(path)], check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=int, default=240)
    ap.add_argument("--count", type=int, default=3)
    ap.add_argument("--out", default="music/horror")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for i in range(args.count):
        path = out / f"drone-{i + 1}.mp3"
        write_mp3(make_track(args.seconds, VOICINGS[i % len(VOICINGS)], 1000 + i), path)
        print(f"wrote {path} ({args.seconds}s)")


if __name__ == "__main__":
    main()
