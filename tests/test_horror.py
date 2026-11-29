"""Horror-specific prompts and seeds; other genres must keep the conflict-and-closure rules. Offline."""
import random
import unittest
from unittest.mock import patch

import horror_seeds
import story_engine as se


class SeedTests(unittest.TestCase):
    def test_seeds_are_numbered_varied_and_cover_psychological_and_body(self):
        rng = random.Random(1)
        lines = horror_seeds.seed_lines(10, rng).splitlines()
        self.assertEqual(len(lines), 10)
        self.assertEqual(len({l.split("Wrongness:")[1].split(". Setting")[0] for l in lines}), 10)
        kinds = "".join(lines)
        self.assertIn("psychological horror", kinds)
        self.assertIn("body horror", kinds)

    def test_more_seeds_than_options_still_works(self):
        self.assertEqual(len(horror_seeds.seed_lines(60, random.Random(2)).splitlines()), 60)


class PromptTests(unittest.TestCase):
    def capture(self, fn, *args, **kwargs):
        with patch.object(se, "ask_json", return_value={"premises": []}) as ask_json, \
             patch.object(se, "ask", return_value="text") as ask:
            try:
                fn(*args, **kwargs)
            except Exception:
                pass
            calls = ask_json.call_args_list + ask.call_args_list
            return calls[0].args[1]

    def test_horror_premise_prompt_uses_seeds_and_bans_saturated_template(self):
        prompt = self.capture(se.propose_premises, "horror", 3, ["x (twist: y)"] * 30)
        self.assertIn("Type: ", prompt)
        self.assertIn("starts noticing", prompt)
        self.assertNotIn("confrontation and escalating", prompt)
        self.assertEqual(prompt.count("\n- x"), 12)   # avoid list shortened for horror

    def test_horror_writing_prompt_wants_dread_not_closure(self):
        premise = {"premise": "p", "twist": "t", "hook": ""}
        with patch.object(se, "BACKEND", "api"):
            horror = self.capture(se.write_story, "horror", premise, 400)
            revenge = self.capture(se.write_story, "revenge", premise, 400)
        self.assertIn("psychological or body horror", horror)
        self.assertIn("never gory", horror)
        self.assertNotIn("emotional closure, reassurance", horror)
        self.assertNotIn("brief, concrete aftermath", horror)
        self.assertIn("emotional closure, reassurance", revenge)

    def test_beats_ending_differs(self):
        premise = {"premise": "p", "twist": "t"}
        self.assertIn("no explanation of the entity", self.capture(se.plan_beats, "horror", premise, 400))
        self.assertIn("reveal, its explanation", self.capture(se.plan_beats, "aita", premise, 400))

    def test_continuity_does_not_demand_horror_explain_itself(self):
        story = {"title": "T", "body": "x"}
        horror = self.capture(se.check_continuity, story, "horror")
        other = self.capture(se.check_continuity, story, "aita")
        self.assertIn("may leave its central mystery unexplained", horror)
        self.assertNotIn("mystery left unexplained;", horror)
        self.assertIn("mystery left unexplained", other)

    def test_scoring_and_judging_use_horror_criteria(self):
        story = {"title": "T", "body": "x"}
        self.assertIn("HORROR", self.capture(se.score_story, story, 400, "horror"))
        self.assertNotIn("HORROR", self.capture(se.score_story, story, 400))
        with patch.object(se, "ask_json", return_value={"winner": "A", "reason": ""}) as ask_json:
            se.judge_vs_sample("horror", story, "sample")
            self.assertIn("more frightening", ask_json.call_args.args[1])
            se.judge_vs_sample("aita", story, "sample")
            self.assertIn("resolved ending", ask_json.call_args.args[1])

    def test_horror_headline_style(self):
        self.assertIs(se.HEADLINES["horror"], horror_seeds.HEADLINE)


if __name__ == "__main__":
    unittest.main()
