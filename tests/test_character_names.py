"""Name rotation and prompt propagation stay local and stable across drafts."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import character_names as cn
import story_engine as se


class NameTests(unittest.TestCase):
    def test_load_real_file_and_escaped_lines(self):
        names = cn.load()
        self.assertGreater(len(names), 4000)
        self.assertTrue(all('\\' not in n and '\n' not in n for n in names))
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'names.txt'
            file.write_text('Alice\\r\\nBob\\r\\nAlice\\r\\n')
            self.assertEqual(cn.load(file), ['Alice', 'Bob'])
            self.assertEqual(cn.draw(6, avoid=['ALICE'], path=file), ['Bob'])
            file.write_text('')
            with self.assertRaisesRegex(ValueError, 'No names'):
                cn.load(file)

    def test_pool_does_not_repeat_across_threads_before_exhaustion(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'names.txt'
            file.write_text('\n'.join('Name' + str(i) for i in range(60)))
            with ThreadPoolExecutor(max_workers=4) as pool:
                casts = list(pool.map(lambda _: cn.draw(6, path=file), range(10)))
            self.assertEqual(len(set(n for cast in casts for n in cast)), 60)

    def test_same_names_in_plan_story_rewrite_and_saved_scores(self):
        premise = {'premise': 'A dispute.', 'twist': 'A receipt.'}
        prompts = []
        with patch.object(cn, 'draw', return_value=['Ada', 'Robin']) as draw, \
             patch.object(se, 'ask', side_effect=lambda *a, **k: prompts.append(a[1]) or '1. A receipt.'), \
             patch.object(se, 'ask_json', side_effect=lambda *a, **k: prompts.append(a[1]) or {'title': 'The Receipt', 'body': 'A complete draft.'}), \
             patch.object(se, 'BACKEND', 'api'):
            plan = se.plan_beats('revenge', premise, 400)
            story = se.write_story('revenge', premise, 400, beats=plan)
            se.write_story('revenge', premise, 400, previous=story['body'])
        draw.assert_called_once()
        self.assertTrue(all('Character first names: Ada, Robin.' in p for p in prompts))
        self.assertEqual(story['character_names'], ['Ada', 'Robin'])
        with tempfile.TemporaryDirectory() as tmp, patch.object(se, 'OUT_DIR', Path(tmp) / 'out'):
            con = se.open_db(Path(tmp) / 'stories.db')
            try:
                sid = se.save_approved(con, 'revenge', premise, story, {}, np.array([1]), np.array([1]))
                saved = json.loads(con.execute('SELECT scores FROM stories WHERE id=?', (sid,)).fetchone()[0])
                self.assertEqual(saved['character_names'], ['Ada', 'Robin'])
            finally:
                con.close()
