"""Small shuffled casts from the local first-name list, without replacement."""
from collections import deque
from pathlib import Path
import random
import threading

NAME_FILE = Path(__file__).resolve().parent / 'data' / 'first-names.txt'
_LOCK = threading.Lock()
_POOLS = {}


def load(path=NAME_FILE):
    text = Path(path).read_text(encoding='utf-8-sig')
    text = text.replace('\\r\\n', '\n').replace('\\n', '\n').replace('\\r', '\n')
    seen, names = set(), []
    for line in text.splitlines():
        name = line.strip()
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            names.append(name)
    if not names:
        raise ValueError(f'No names found in {path}. Add one first name per line.')
    return names


def draw(count=6, avoid=(), path=None):
    path = Path(path or NAME_FILE)
    fingerprint = (str(path.resolve()), path.stat().st_mtime_ns, path.stat().st_size)
    avoid = {name.casefold() for name in avoid}
    with _LOCK:
        if fingerprint not in _POOLS:
            names = load(path)
            random.shuffle(names)
            _POOLS.clear()
            _POOLS[fingerprint] = (names, deque(names))
        names, deck = _POOLS[fingerprint]
        eligible = [n for n in names if n.casefold() not in avoid]
        if not eligible:
            eligible = names  # tiny lists eventually need to cycle
        wanted, picked = min(count, len(eligible)), []
        while len(picked) < wanted:
            if not deck:
                refill = list(names)
                random.shuffle(refill)
                deck.extend(refill)
            name = deck.popleft()
            if name not in eligible or name in picked:
                continue
            picked.append(name)
        return picked


def prompt(names):
    return ('Character first names: ' + ', '.join(names) + '. Use only these for named characters; '
            'use roles for others. Replace any names suggested by premises/examples. '
            'Keep assignments consistent; do not force every name into the story.\n')
