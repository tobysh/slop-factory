"""Download Kokoro's official ONNX model assets into the project (one-time setup)."""
from pathlib import Path
import shutil
import urllib.request

root = Path(__file__).resolve().parents[1] / 'models' / 'kokoro'
root.mkdir(parents=True, exist_ok=True)
base = 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/'
for name in ('kokoro-v1.0.onnx', 'voices-v1.0.bin'):
    target = root / name
    if target.exists():
        print(f'Already present: {target}')
        continue
    print(f'Downloading {name}...', flush=True)
    partial = target.with_suffix(target.suffix + '.part')
    with urllib.request.urlopen(base + name, timeout=120) as response, partial.open('wb') as out:
        shutil.copyfileobj(response, out)
    partial.replace(target)
    print(f'Saved {target.stat().st_size:,} bytes', flush=True)
