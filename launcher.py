"""Start the UI and, when needed, a project-local Ollama process."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent


def start_ollama(se):
    if se.BACKEND not in ('local', 'hybrid'):
        return None
    url, _, _ = se.local_story.validate_options(se.LOCAL_URL, se.LOCAL_MODEL, se.LOCAL_CONTEXT)
    try:
        se.local_story.request_json(url, '/api/tags', timeout=1)
        print('Using the running Ollama server.', flush=True)
        return None
    except RuntimeError:
        pass
    if not shutil.which('ollama'):
        print('Ollama is not installed. The readiness panel will show setup instructions.', flush=True)
        return None
    parts = urlsplit(url)
    if parts.scheme != 'http':
        print('Start the configured HTTPS Ollama server separately.', flush=True)
        return None
    env = dict(os.environ)
    host = parts.hostname
    if ':' in host:
        host = f'[{host}]'
    env.update(OLLAMA_HOST=f'{host}:{parts.port or 80}', OLLAMA_NO_CLOUD='1',
               OLLAMA_NUM_PARALLEL='1', OLLAMA_MODELS=str(ROOT / 'models' / 'ollama'))
    (ROOT / 'out').mkdir(exist_ok=True)
    with (ROOT / 'out' / 'ollama.log').open('a') as log:
        process = subprocess.Popen(['ollama', 'serve'], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    print('Starting local Ollama; server log: out/ollama.log', flush=True)
    try:
        for _ in range(20):
            if process.poll() is not None:
                print('Ollama exited. Check out/ollama.log and the readiness panel.', flush=True)
                return process
            try:
                se.local_story.request_json(url, '/api/tags', timeout=0.5)
                return process
            except RuntimeError:
                time.sleep(0.25)
        print('Ollama is still starting. Use Check again in the readiness panel.', flush=True)
        return process
    except BaseException:
        stop_owned(process)
        raise


def stop_owned(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def main():
    os.chdir(ROOT)
    process = None
    try:
        import webui
        # Let argparse handle help and errors before starting a service.
        if '--help' in sys.argv or '-h' in sys.argv:
            webui.main()
            return
        process = start_ollama(webui.se)
        webui.main()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, ImportError) as exc:
        print(f'Could not launch: {exc}', file=sys.stderr)
        raise SystemExit(1)
    finally:
        stop_owned(process)


if __name__ == '__main__':
    main()
