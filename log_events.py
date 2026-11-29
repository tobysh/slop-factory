"""Turn existing CLI output into readable activity entries without losing raw logs."""
import re


def parse_line(line):
    raw = line.strip()
    tag = re.match(r'^\[([^]]+)\]\s*(.*)', raw)
    kind, text = (tag.group(1), tag.group(2)) if tag else ('info', raw)
    event = dict(kind='info', title=text, detail='', stage='', raw=line)
    if kind == 'reject':
        parts = text.split(' | ', 3)
        event.update(kind='retry', title=parts[0], stage=parts[1] if len(parts) > 1 else 'Review',
                     detail='\n'.join(parts[2:]), reason=parts[2].split(':', 1)[0].replace('_', ' ').capitalize() if len(parts) > 2 else '')
    elif kind == 'drop':
        parts = text.split(' | ')
        event.update(kind='dropped', title=parts[0], stage='Not approved', detail='\n'.join(parts[1:]))
    elif kind == 'ok':
        title, _, scores = text.partition('  scores=')
        event.update(kind='success', title=title, stage='Approved', detail=('Scores: ' + scores) if scores else '')
    elif kind.startswith('usage'):
        event.update(kind='usage', title=text, stage='Token usage')
    elif kind in ('error', 'stop', 'refused') or 'FAILED:' in raw:
        event.update(kind='error', stage='Needs attention')
    elif kind in ('warn', 'note'):
        event.update(kind='warning', stage='Notice')
    elif kind == 'stage':
        stage, _, title = text.partition(' | ')
        event.update(kind='info', title=stage + (' — ' + title if title else ''), stage=stage)
    elif kind == 'repair':
        event.update(kind='repair', stage='Editing draft')
    elif raw.startswith('done in '):
        event.update(kind='success', stage='Video complete')
    return event
