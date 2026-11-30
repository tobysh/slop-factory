"""Bounded, thread-safe answer text for the local UI's event stream."""
import threading
import time


class LiveOutput:
    def __init__(self, limit=100_000):
        self.limit = limit
        self.condition = threading.Condition()
        self.version = 0
        self.data = {}

    def reset(self):
        with self.condition:
            self.data = {}
            self.version += 1
            self.condition.notify_all()

    def update(self, event):
        with self.condition:
            now = time.time()
            if event['type'] == 'start':
                self.data = {'call_id': event['call_id'], 'stage': event['stage'],
                    'model': event['model'], 'state': 'waiting', 'text': '', 'characters': 0,
                    'chunks': 0, 'started': now, 'updated': now, 'first_chunk': None,
                    'finished': None, 'error': None, 'output_tokens': None, 'truncated': False}
            elif event.get('call_id') != self.data.get('call_id'):
                return
            elif event['type'] == 'delta':
                chunk = event.get('text', '')
                self.data['text'] = (self.data['text'] + chunk)[-self.limit:]
                self.data['characters'] += len(chunk)
                self.data['truncated'] = self.data['characters'] > self.limit
                self.data['chunks'] += 1
                self.data['state'] = 'streaming'
                self.data['first_chunk'] = self.data['first_chunk'] or now
                self.data['updated'] = now
            elif event['type'] in ('finish', 'error'):
                self.data['state'] = ('complete' if event['type'] == 'finish' else
                                      'stopped' if event.get('stopped') else 'error')
                self.data['finished'] = now
                self.data['updated'] = now
                self.data['error'] = event.get('error')
                self.data['output_tokens'] = event.get('output_tokens')
            self.version += 1
            self.condition.notify_all()

    def snapshot(self, include_text=True):
        with self.condition:
            result = dict(self.data)
            if not include_text:
                result.pop('text', None)
            return {'version': self.version, **result}

    def wait(self, version, timeout=1):
        with self.condition:
            self.condition.wait_for(lambda: self.version != version, timeout=timeout)
            return self.snapshot()
