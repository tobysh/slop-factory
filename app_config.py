"""Persistent defaults shared by the CLI and web UI; environment overrides JSON."""
import json
import os
import tempfile
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent / "config.json"


def load(path=None):
    path = Path(path) if path is not None else CONFIG_PATH
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object.")
    for key in ("local", "local_models", "models", "narration", "video", "video_genres"):
        if key in data and not isinstance(data[key], dict):
            raise ValueError(f"{path}: {key} must be an object.")
    return data


def save(data, path=None):
    """Replace atomically, preserving additional user-defined settings."""
    path = Path(path) if path is not None else CONFIG_PATH
    merged = load(path)
    for key, value in data.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".config-", suffix=".json", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(merged, handle, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


DEFAULTS = load()


def install_defaults():
    mapping = {
        "backend": "STORY_BACKEND", "workers": "STORY_WORKERS",
        "samples_per_prompt": "STORY_SAMPLES_PER_PROMPT",
        "pairwise_rounds": "STORY_PAIRWISE_ROUNDS", "pairwise_min_wins": "STORY_PAIRWISE_MIN_WINS",
        "continuity": "STORY_CONTINUITY", "engagement": "STORY_ENGAGEMENT",
        "comment_bait": "STORY_COMMENT_BAIT", "minutes": "STORY_MINUTES",
        "ask_style": "STORY_ASK_STYLE", "model": "STORY_MODEL",
        "pass_mean": "STORY_PASS_MEAN", "premise_sim": "STORY_PREMISE_SIM", "wild_bait": "STORY_WILD_BAIT",
    }
    groups = {
        "local": {"url": "STORY_LOCAL_URL", "model": "STORY_LOCAL_MODEL", "context": "STORY_LOCAL_CONTEXT"},
        "local_models": {key: f"STORY_LOCAL_MODEL_{key.upper()}" for key in
                         ("premises", "beats", "write", "repair", "continuity", "score", "compare", "metadata")},
        "narration": {"backend": "VIDEO_TTS", "local_voice": "KOKORO_VOICE",
                      "edge_voice": "VIDEO_VOICE", "rate": "VIDEO_RATE",
                      "speed": "VIDEO_SPEED", "pitch": "VIDEO_PITCH"},
        "models": {key: f"STORY_MODEL_{key.upper()}" for key in
                   ("premises", "beats", "write", "continuity", "score", "compare", "metadata")},
    }
    def install(values, names):
        for key, name in names.items():
            if key in values:
                value = values[key]
                if not isinstance(value, (str, int, float, bool)):
                    raise ValueError(f"config.json: {key} must be a scalar value.")
                os.environ.setdefault(name, str(int(value)) if isinstance(value, bool) else str(value))
    install(DEFAULTS, mapping)
    for group, names in groups.items():
        install(DEFAULTS.get(group, {}), names)
