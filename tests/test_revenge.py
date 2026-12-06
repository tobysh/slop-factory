import random
import unittest

import revenge_seeds
import story_engine as se


class RevengeSeedTests(unittest.TestCase):
    def test_seed_lines_one_per_premise_and_varied(self):
        lines = revenge_seeds.seed_lines(10, random.Random(1)).splitlines()
        self.assertEqual(len(lines), 10)
        self.assertEqual(len({l.split("Engine:")[1].split(". Antagonist")[0] for l in lines}), 10)
        self.assertEqual(len(revenge_seeds.seed_lines(40, random.Random(2)).splitlines()), 40)

    def test_genre_uses_status_reversal_rules(self):
        self.assertIs(se.craft_for("revenge"), revenge_seeds.CRAFT)
        self.assertIs(se.HEADLINES["revenge"], revenge_seeds.HEADLINE)
        self.assertIsNot(se.craft_for("aita"), revenge_seeds.CRAFT)
        self.assertNotIn("malicious compliance", se.GENRES["revenge"])

    def test_premise_prompt_bans_old_template(self):
        seen = {}
        orig = se.ask_json
        se.ask_json = lambda system, user, *a, **k: seen.setdefault("user", user) and {"premises": []}
        try:
            se.propose_premises("revenge", 3, [])
        finally:
            se.ask_json = orig
        self.assertIn("Engine:", seen["user"])
        self.assertIn("falsify", seen["user"])

    def test_continuity_check_covers_cohesion_for_revenge_only(self):
        prompts = {}
        orig = se.ask_json

        def fake(system, user, *a, **k):
            prompts.setdefault(len(prompts), user)
            return {"ok": True, "issues": []}
        se.ask_json = fake
        try:
            story = {"title": "t", "body": "b"}
            se.check_continuity(story, "revenge")
            se.check_continuity(story, "aita")
        finally:
            se.ask_json = orig
        self.assertIn("stray plant", prompts[0])
        self.assertNotIn("stray plant", prompts[1])

    def test_cohesion_rules_and_no_copied_example_lines(self):
        self.assertIn("It must hang together", revenge_seeds.CRAFT)
        self.assertIn("present for the key scenes", revenge_seeds.CRAFT)
        self.assertNotIn("irreplaceable", revenge_seeds.BAIT)

    def test_document_wins_and_ambushes_are_ruled_out(self):
        self.assertIn("never the win", revenge_seeds.CRAFT)
        self.assertIn("does not stage an ambush", revenge_seeds.CRAFT)
        self.assertIn("At most four named people", revenge_seeds.CRAFT)
        self.assertIn("read aloud", revenge_seeds.BANNED)
        self.assertIn("unclear or contradictory", revenge_seeds.CONTINUITY_NOTE)


if __name__ == "__main__":
    unittest.main()
