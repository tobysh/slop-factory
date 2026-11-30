"""Append-only, local model transcripts. No credentials or environment dumps."""
import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import threading
import time
import uuid
import zipfile

SESSION_ID = uuid.uuid4().hex
_LOCK = threading.RLock()
_CONTEXT = threading.local()
_WARNED = False


def directory(out_dir):
    return Path(os.environ.get('STORY_MODEL_LOG_DIR', str(Path(out_dir) / 'model_logs')))


def append(out_dir, kind, **fields):
    """A log failure must not discard a model answer or break the pipeline."""
    global _WARNED
    try:
        now = datetime.now(timezone.utc)
        event = dict(version=1, type=kind, session_id=SESSION_ID, timestamp=now.isoformat(), **fields)
        line = json.dumps(event, ensure_ascii=False, default=str) + '\n'
        with _LOCK:
            folder = directory(out_dir)
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            path = folder / f'{now:%Y-%m-%d}-{SESSION_ID}.jsonl'
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, 'a', encoding='utf-8') as handle:
                handle.write(line)
    except (OSError, ValueError, TypeError) as exc:
        if not _WARNED:
            _WARNED = True
            print(f'[warn] Could not save model audit log: {exc}', file=sys.__stderr__)


def capture_response(text, **metadata):
    """Keep the raw answer even when a backend then raises for truncation/refusal."""
    active = getattr(_CONTEXT, 'active', None)
    if active is not None:
        active['response'] = text
        active.update(metadata)


def capture_delta(text):
    active = getattr(_CONTEXT, 'active', None)
    if active is not None:
        active.setdefault('_chunks', []).append(text)


def capture_usage(**fields):
    active = getattr(_CONTEXT, 'active', None)
    if active is not None:
        active.update(fields)


@contextlib.contextmanager
def call(out_dir, **request):
    # ask() routes through ask_local()/ask_cli(); these are one logical call.
    if getattr(_CONTEXT, 'active', None) is not None:
        yield
        return
    call_id = uuid.uuid4().hex
    _CONTEXT.last_call_id = call_id
    active = {'response': None}
    _CONTEXT.active = active
    started = time.monotonic()
    append(out_dir, 'model_request', call_id=call_id, **request)
    try:
        yield
    except BaseException as exc:
        active.update(status='error', error_type=type(exc).__name__, error=str(exc))
        raise
    else:
        active['status'] = 'ok'
    finally:
        chunks = active.pop('_chunks', [])
        if active['response'] is None and chunks:
            active['response'] = ''.join(chunks)
        append(out_dir, 'model_response', call_id=call_id, run_id=request.get('run_id'),
               stage=request.get('stage'), seconds=round(time.monotonic() - started, 3), **active)
        _CONTEXT.active = None


def last_call_id():
    return getattr(_CONTEXT, 'last_call_id', None)


def export(out_dir, target):
    """Snapshot complete JSONL lines; writers can continue while the ZIP downloads."""
    with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        folder = directory(out_dir)
        for path in sorted(folder.glob('*.jsonl')):
            if path.is_symlink() or not path.is_file():
                continue
            # Hold the lock only while reading one file, never for compression/network IO.
            with _LOCK:
                data = path.read_bytes()
            data = data[:data.rfind(b'\n') + 1]
            archive.writestr('model_logs/' + path.name, data)
        archive.writestr('README.txt',
            'Local model audit logs, JSONL schema version 1.\n'
            'Join model_request, model_response and model_validation by call_id.\n'
            'Group by run_id/session_id; story_outcome includes the saved draft and scores.\n'
            'Prompts and answer text are complete. Records may contain your story/sample text.\n'
            'A request without a response indicates an interrupted call or process.\n'
            'Logging starts when this feature is installed; older transcripts cannot be reconstructed.\n')
