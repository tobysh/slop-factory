"""Check local generation without calling Claude or changing stories.db.

Use --pipeline to exercise premises, planning, writing, continuity, scoring and comparison.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import story_engine as se

args = argparse.ArgumentParser(description=__doc__)
args.add_argument('--pipeline', action='store_true')
options = args.parse_args()
se.BACKEND = 'local'
models = se.local_story.installed_models(se.LOCAL_URL)
print('Downloaded local models:', ', '.join(models) or '(none)', flush=True)
se._usage_context.tracker = se.UsageLog()
if options.pipeline:
    genre, words = 'revenge', 400
    se._RUN_WORDS[0] = words
    premises, _ = se.propose_premises(genre, 1, [])
    if not premises:
        raise RuntimeError('Local model returned no usable premise.')
    premise = premises[0]
    beats = se.plan_beats(genre, premise, words)
    story = se.write_story(genre, premise, words, beats=beats)
    issues = se.check_continuity(story)
    scores = se.score_story(story, words)
    # A fixed reference keeps the comparison independent of the user's sample files.
    reference = ('My manager made me log every minute I spent helping the other team. I followed his rule. '
                 'When the deadline slipped, I brought the time sheets to the review meeting. '
                 'His own signature was on every one. The director assigned the work to his team, '
                 'and my evenings were mine again.')
    won, feedback = se.judge_vs_sample(genre, story, reference)
    result = dict(premise=premise, beats=beats, story=story, continuity_issues=issues,
                  scores=scores, comparison_won=won, comparison_feedback=feedback,
                  word_count=len(story['body'].split()))
    se.OUT_DIR.mkdir(parents=True, exist_ok=True)
    target = se.OUT_DIR / 'local-mode-check.json'
    target.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(f'All six local stages returned usable responses. Sample saved to {target}', flush=True)
else:
    schema = {'type': 'object', 'properties': {'ok': {'type': 'boolean'}},
              'required': ['ok'], 'additionalProperties': False}
    reply = se.ask_json('Reply with JSON only.', 'Return {"ok": true}.', schema, 'low',
                        max_tokens=64, stage='compare')
    assert reply == {'ok': True}, reply
    print('Local structured response passed. Claude was not used.', flush=True)
se._usage_context.tracker.summary(0)
