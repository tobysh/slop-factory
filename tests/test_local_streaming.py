"""Incremental Ollama answers stay lossless and private, and incomplete streams fail."""
import contextlib
import io
import json
import unittest
from unittest.mock import Mock, patch

import local_story
from live_output import LiveOutput
import story_engine as se


def transport(chunks):
    response = io.BytesIO(b''.join(json.dumps(chunk).encode() + b'\n' for chunk in chunks))
    opener = Mock()
    opener.open.return_value = response
    return opener


class TransportTests(unittest.TestCase):
    def call(self, chunks, callback=None, cancelled=None):
        with patch.object(local_story.urllib.request, 'build_opener', return_value=transport(chunks)):
            return local_story.request_stream('http://127.0.0.1:11434', '/api/chat', {}, callback or Mock(),
                                               cancelled=cancelled)

    def test_chunks_preserve_json_unicode_and_final_usage_without_thinking(self):
        on_chunk = Mock()
        result = self.call([
            {'message': {'content': '{"body":"', 'thinking': 'private reasoning'}},
            {'message': {'content': '£5\nhello'}},
            {'message': {'content': '"}'}, 'done': True, 'done_reason': 'stop', 'eval_count': 10,
             'prompt_eval_count': 50}], on_chunk)
        self.assertEqual(result['message']['content'], '{"body":"£5\nhello"}')
        self.assertEqual(result['eval_count'], 10)
        self.assertEqual(''.join(c.args[0] for c in on_chunk.call_args_list), result['message']['content'])
        self.assertNotIn('private reasoning', str(on_chunk.call_args_list))

    def test_incomplete_stream_never_passes_a_partial_draft(self):
        with self.assertRaisesRegex(RuntimeError, 'before the response was complete'):
            self.call([{'message': {'content': 'partial'}}])

    def test_stream_error_and_stop_close_the_response(self):
        with self.assertRaisesRegex(RuntimeError, 'out of memory'):
            self.call([{'error': 'out of memory'}])
        on_chunk = Mock()
        with self.assertRaisesRegex(RuntimeError, 'stopped'):
            self.call([{'message': {'content': 'unused'}}], on_chunk, lambda: True)
        on_chunk.assert_not_called()

    def test_chat_streams_only_when_a_consumer_is_attached(self):
        reply = {'done': True, 'message': {'content': 'ok'}}
        with patch.object(local_story, 'request_stream', return_value=reply) as stream, \
             patch.object(local_story, 'request_json') as regular:
            local_story.chat('http://localhost:11434','example:8b',8192,'s','u',None,500,'write',900,on_chunk=Mock())
        regular.assert_not_called()
        self.assertTrue(stream.call_args.args[2]['stream'])
        self.assertFalse(stream.call_args.args[2]['think'])


class LiveBufferTests(unittest.TestCase):
    def test_output_is_bounded_and_new_stage_resets_the_previous_answer(self):
        live = LiveOutput(limit=5)
        start = {'type': 'start', 'call_id': 'a', 'stage': 'write', 'model': 'local'}
        live.update(start)
        live.update({'type': 'delta', 'call_id': 'a', 'text': 'abcdef'})
        state = live.snapshot()
        self.assertEqual(state['text'], 'bcdef')
        self.assertEqual(state['characters'], 6)
        self.assertTrue(state['truncated'])
        self.assertNotIn('text', live.snapshot(include_text=False))
        live.update({**start, 'call_id': 'b', 'stage': 'score'})
        live.update({'type': 'delta', 'call_id': 'a', 'text': 'late old event'})
        self.assertEqual(live.snapshot()['text'], '')
        live.update({'type': 'error', 'call_id': 'b', 'error': 'stopped', 'stopped': True})
        self.assertEqual(live.snapshot()['state'], 'stopped')

    def test_web_observer_receives_chunks_and_usage_without_changing_the_reply(self):
        live = LiveOutput()
        def chat(*args, **kwargs):
            kwargs['on_chunk']('{"ok":')
            kwargs['on_chunk']('true}')
            return {'done':True,'message':{'content':'{"ok":true}'},'eval_count':12,'prompt_eval_count':40}
        with patch.object(se, 'LOCAL_STREAM_OBSERVER', live.update), patch.object(local_story, 'chat', side_effect=chat), \
             patch.object(se, 'record_usage'), contextlib.redirect_stdout(io.StringIO()):
            result = se.ask_local('private system', 'private user', 1000, None, 'score')
        self.assertEqual(result, '{"ok":true}')
        state = live.snapshot()
        self.assertEqual(state['state'], 'complete')
        self.assertEqual(state['text'], result)
        self.assertEqual(state['output_tokens'], 12)
        self.assertNotIn('private system', str(state))
