"""Check the colour tokens in web/tokens.css against WCAG 2.2 AA. Exits 1 and lists every failing pair.

Text pairs need 4.5:1; control edges, focus and status colours (which also carry a label) need 3:1 or 4.5:1 as noted.
Run it directly, or through tests/test_tokens.py."""
import re
import sys
from pathlib import Path

TOKENS = Path(__file__).resolve().parents[1] / "web" / "tokens.css"

# (foreground, background, minimum ratio, why)
PAIRS = [(fg, bg, 4.5, "body text") for fg in ("--text", "--dim") for bg in ("--bg", "--panel", "--raised")]
PAIRS += [("--signal", bg, 4.5, "links and selection") for bg in ("--bg", "--panel", "--raised")]
PAIRS += [("--on-signal", "--signal", 4.5, "primary button text")]
PAIRS += [(role, bg, 4.5, "status text") for role in ("--ready", "--attention", "--problem") for bg in ("--bg", "--panel", "--raised")]
PAIRS += [("--edge", bg, 3.0, "control edge") for bg in ("--bg", "--panel", "--raised")]
PAIRS += [("--signal", bg, 3.0, "focus ring") for bg in ("--bg", "--panel", "--raised")]


def luminance(hex_color):
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def ratio(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _variables(block):
    return {k: v.lower() for k, v in re.findall(r"(--[a-z-]+)\s*:\s*(#[0-9a-fA-F]{6})\b", block)}


def themes(css):
    """{'dark': {...}, 'light': {...}} from tokens.css: the :root block, and the explicit light theme block."""
    dark = _variables(re.search(r":root\{(.*?)\n\}", css, re.S).group(1))
    light_block = re.search(r':root\[data-theme="light"\]\{(.*?)\n\}', css, re.S).group(1)
    light = {**dark, **_variables(light_block)}
    # the system-preference block must carry the same colours as the explicit light block
    auto = re.search(r"prefers-color-scheme:light\)\{\s*:root:not\(\[data-theme=\"dark\"\]\)\{(.*?)\n\s*\}", css, re.S).group(1)
    return {"dark": dark, "light": light, "light-auto": {**dark, **_variables(auto)}}


def check(css=None):
    """Returns a list of failure descriptions (empty = every pair passes)."""
    css = TOKENS.read_text(encoding="utf-8") if css is None else css
    problems = []
    found = themes(css)
    if found["light"] != found["light-auto"]:
        problems.append("The light theme differs between prefers-color-scheme and data-theme=\"light\".")
    for theme in ("dark", "light"):
        values = found[theme]
        for fg, bg, minimum, why in PAIRS:
            if fg not in values or bg not in values:
                problems.append(f"{theme}: missing token {fg if fg not in values else bg}")
                continue
            got = ratio(values[fg], values[bg])
            if got < minimum:
                problems.append(f"{theme}: {fg} on {bg} is {got:.2f}:1, needs {minimum}:1 ({why})")
    return problems


if __name__ == "__main__":
    failures = check()
    print("\n".join(failures) if failures else "All colour pairs pass WCAG 2.2 AA.")
    sys.exit(1 if failures else 0)
