"""Make an imported story advertiser-friendly: swap swear words, then let a model fix the rest.

Layer 1 is a fixed word list (offline, instant, same result every time). Layer 2 asks the repair-stage model for a few
minimal edits (graphic violence, sexual content, slurs, drug use, self-harm detail, real-brand villains) using
`story_engine.repair_story`, so it follows the normal backend routing (a local model stays local).
A failure of layer 2 never loses the story: the swapped text is kept and the report says the check was skipped.
"""
import re

# word (lower case) -> mild replacement. Longer forms first so "motherfucker" is not left as "mother" + "frick".
SWAPS = {
    "motherfucking": "freaking", "motherfucker": "jerk", "motherfuckers": "jerks",
    "fucking": "freaking", "fucked": "messed", "fucker": "jerk", "fuckers": "jerks", "fuck": "frick",
    "bullshit": "nonsense", "shitty": "crummy", "shithead": "jerk", "shit": "crap",
    "bitches": "jerks", "bitch": "jerk", "bastards": "jerks", "bastard": "jerk",
    "assholes": "jerks", "asshole": "jerk", "dickhead": "jerk", "jackass": "fool",
    "pissed off": "furious", "goddamn": "darn", "goddamned": "darned", "dammit": "darn it",
}
_WORD = re.compile(r"\b(" + "|".join(sorted(map(re.escape, SWAPS), key=len, reverse=True)) + r")\b", re.I)

AI_FEEDBACK = (
    "Make this story safe for advertisers on YouTube, TikTok and Instagram with the fewest possible edits. "
    "Fix only passages that contain: slurs or hateful language; remaining profanity; sexual content or nudity; "
    "graphic violence, gore or cruelty to animals; detailed self-harm or suicide; drug use shown in detail; harm to "
    "children; real people, tragedies or brands presented as villains. Soften or cut the passage and keep the plot, voice "
    "and length. Intense arguments, betrayal, non-graphic danger and scary tension are fine: leave them alone. "
    "If nothing needs fixing, return no edits."
)


def _match_case(original, replacement):
    if original.isupper() and len(original) > 1:
        return replacement.upper()
    if original[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement


def swap_profanity(text):
    """Returns (new text, {word: count}) with each swear word replaced by a mild one."""
    found = {}

    def swap(match):
        word = match.group(0)
        found[word.lower()] = found.get(word.lower(), 0) + 1
        return _match_case(word, SWAPS[word.lower()])
    return _WORD.sub(swap, text), found


def clean_story(genre, story, words=None, ask=True, rounds=3):
    """story is {'title', 'body'}. Returns (cleaned story, report lines). `ask=False` skips the model pass."""
    report = []
    cleaned = dict(story)
    for field in ("title", "body"):
        cleaned[field], found = swap_profanity(cleaned[field])
        if found:
            report.append(f"Swapped {sum(found.values())} swear word(s) in the {field}: " + ", ".join(sorted(found)))
    if not ask:
        return cleaned, report
    import story_engine as se
    target = words or len(cleaned["body"].split())
    for n in range(rounds):  # repair_story is capped at six edits per call, so a long story may need a few passes
        try:
            revised = se.repair_story(genre, cleaned, target, AI_FEEDBACK, allow_none=True)
        except Exception as exc:  # no model available, bad JSON, local model down...
            report.append(f"The model check was skipped ({type(exc).__name__}: {exc}). Review the story yourself before posting.")
            break
        if revised == cleaned:
            break
        report.append(f"Model edit pass {n + 1}: rewrote parts of the story to be advertiser-friendly.")
        cleaned = revised
    else:
        report.append("The model was still making edits after three passes. Read the story before posting.")
    # The model may reintroduce a swear word; the word list gets the last say.
    for field in ("title", "body"):
        cleaned[field] = swap_profanity(cleaned[field])[0]
    return cleaned, report
