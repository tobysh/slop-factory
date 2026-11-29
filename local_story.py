"""Loopback-only Ollama transport for story generation; no API keys or cloud fallback."""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

MODEL_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,149}')


def validate_options(url, model, context):
    parts = urllib.parse.urlsplit(url)
    if (parts.scheme not in ('http', 'https') or parts.hostname not in ('localhost', '127.0.0.1', '::1')
            or parts.username or parts.password or parts.query or parts.fragment or parts.path not in ('', '/')):
        raise ValueError('Ollama URL must be a local address such as http://127.0.0.1:11434.')
    try:
        parts.port
    except ValueError as exc:
        raise ValueError('Invalid Ollama port.') from exc
    if not isinstance(model, str) or not MODEL_RE.fullmatch(model) or 'cloud' in model.lower():
        raise ValueError('Choose a downloaded local model, such as qwen3:8b; cloud models are disabled.')
    if not isinstance(context, int) or isinstance(context, bool) or not 4096 <= context <= 65536:
        raise ValueError('Local context size must be between 4096 and 65536 tokens.')
    return url.rstrip('/'), model, context


def request_json(url, path, payload=None, timeout=10):
    # Ignore environment proxy settings: local prompts must stay on the loopback connection.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url + path, data=json.dumps(payload).encode() if payload is not None else None,
                                     headers={'Content-Type': 'application/json'})
    try:
        with opener.open(request, timeout=timeout) as response:
            result = json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read()).get('error', str(exc))
        except (ValueError, AttributeError):
            detail = str(exc)
        raise RuntimeError(f'Ollama: {detail}') from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f'Cannot reach Ollama at {url}. Start it with ollama serve. Details: {exc}') from exc
    if not isinstance(result, dict):
        raise RuntimeError('Ollama returned an invalid response.')
    if result.get('error'):
        raise RuntimeError(f"Ollama: {result['error']}")
    return result


def installed_models(url):
    url, _, _ = validate_options(url, 'qwen3:8b', 16384)
    return [m['name'] for m in request_json(url, '/api/tags').get('models', [])
            if isinstance(m.get('name'), str) and 'cloud' not in m['name'].lower()]


def chat(url, model, context, system, user, schema, max_tokens, stage, timeout):
    url, model, context = validate_options(url, model, context)
    budget = {'score': 1024, 'compare': 1024, 'continuity': 2048, 'premises': 4096, 'beats': 2048, 'metadata': 1024}.get(stage, 8192)
    payload = {
        'model': model,
        'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}],
        'stream': False, 'think': False, 'keep_alive': '10m',
        'options': {'num_ctx': context, 'num_predict': min(max_tokens, budget, context // 2),
                    'temperature': 0.8 if stage in ('write', 'premises') else 0.5 if stage == 'beats' else 0.2,
                    # small models sometimes ramble on a plan instead of stopping; discourage loops
                    **({'repeat_penalty': 1.1} if stage == 'beats' else {})},
    }
    if schema:
        payload['format'] = schema
    result = request_json(url, '/api/chat', payload, timeout=timeout)
    if not result.get('done'):
        raise RuntimeError('Ollama did not finish the response.')
    return result
