"""Read-only startup checks; never generate text or download models."""
import importlib.util
import os
import shutil
from pathlib import Path


def package_available(name):
    return importlib.util.find_spec(name) is not None


def check(se, vs):
    checks = []

    def add(name, scope, ok, detail, fix='', warning=False):
        checks.append(dict(name=name, scope=scope, state='ready' if ok else 'warning' if warning else 'missing',
                           detail=detail, fix='' if ok else fix))

    if se.BACKEND in ('local', 'hybrid'):
        try:
            url, model, _ = se.local_story.validate_options(se.LOCAL_URL, se.LOCAL_MODEL, se.LOCAL_CONTEXT)
            models = se.local_story.installed_models(url)
            assignments = se.local_stage_models()
            for selected in set(assignments.values()):
                se.local_story.validate_options(url, selected, se.LOCAL_CONTEXT)
            missing = [selected for selected in dict.fromkeys(assignments.values())
                       if selected not in models and not (':' not in selected.rsplit('/', 1)[-1] and selected + ':latest' in models)]
            detail = 'Ollama: ' + ', '.join(f'{stage}: {selected}' for stage, selected in assignments.items())
            commands = '; '.join(f'OLLAMA_MODELS="{Path(__file__).resolve().parent / "models" / "ollama"}" ollama pull {selected}' for selected in missing)
            add('Story model', 'stories', not missing, detail,
                'Download the missing task models on the configured Ollama server, then check again. For the project server use: ' + commands)
        except (ValueError, RuntimeError) as exc:
            add('Story model', 'stories', False, str(exc), 'Start the app with ./start.sh, or check the Ollama address in Settings.')
    if se.BACKEND == 'api':
        add('Story backend', 'stories', bool(os.environ.get('ANTHROPIC_API_KEY')),
            'Anthropic API key configured (credentials not verified).',
            'Set ANTHROPIC_API_KEY before launching, or choose another backend in Settings.')
    elif se.BACKEND in ('cli', 'hybrid'):
        add('Story backend', 'stories', bool(shutil.which('claude')),
            'Claude command installed (login not verified).', 'Install Claude Code and log in, or change backend in Settings.')
    elif se.BACKEND != 'local':
        add('Story backend', 'stories', False, f'Unknown backend: {se.BACKEND}', 'Choose a backend in Settings.')
    try:
        options = vs.narration_options(vs.NARRATION)
        local = options['backend'] == 'kokoro'
        ok = (vs.local_tts.ready() and package_available('kokoro_onnx')) if local else package_available('edge_tts')
        add('Narration', 'videos', ok,
            f"{options['backend']}: {options['local_voice'] if local else options['edge_voice']}" +
            (' (online service not tested).' if not local else ' (files and package checked; use Preview voice to test).'),
            'Run .venv/bin/python -m pip install -r requirements-tts.txt and .venv/bin/python scripts/setup_kokoro.py'
            if local else 'Run .venv/bin/python -m pip install edge-tts, then use Preview voice in Settings.')
    except ValueError as exc:
        add('Narration', 'videos', False, str(exc), 'Choose a valid voice and speaking rate in Settings.')
    missing = [name for name in ('ffmpeg', 'ffprobe') if not shutil.which(name)]
    add('Video renderer', 'videos', not missing, 'ffmpeg and ffprobe installed.' if not missing else 'Missing: ' + ', '.join(missing),
        'Install ffmpeg using your system package manager, then restart the app.')
    footage = vs.list_files(vs.FOOTAGE_DIR, vs.VIDEO_EXT)
    add('Footage', 'videos', bool(footage), f'{len(footage)} clip(s) in {vs.FOOTAGE_DIR.resolve()} (files not decoded).',
        f'Add .mp4, .mkv, .mov, .webm, .avi, or .m4v clips to {vs.FOOTAGE_DIR.resolve()}.')
    gpu_ok, gpu_detail = vs.gpu_status()
    if gpu_ok is not None:   # only shown when there is a GPU that could be used
        add('Whisper GPU', 'videos', gpu_ok, gpu_detail,
            'Run .venv/bin/python -m pip install -r requirements-gpu.txt (about 580 MB). Without it Whisper uses the CPU.',
            warning=True)
    add('Opening card', 'videos', package_available('PIL'), 'Pillow image package.',
        'Run .venv/bin/python -m pip install pillow. A text card is used without it.', warning=True)
    add('Caption alignment', 'videos', package_available('faster_whisper'), 'Whisper caption package (model not loaded).',
        'Optional: .venv/bin/python -m pip install faster-whisper. Captions use fallback timing without it.', warning=True)
    return dict(app='story-engine', checks=checks,
                stories_ready=all(c['state'] != 'missing' for c in checks if c['scope'] == 'stories'),
                videos_ready=all(c['state'] != 'missing' for c in checks if c['scope'] == 'videos'))
