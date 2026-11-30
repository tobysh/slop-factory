"""Render a local preview frame using the production card and ASS caption builders."""
import math
import subprocess
import tempfile
from pathlib import Path

import video_appearance


def render_preview(data):
    import video_stage as vs
    style = video_appearance.validate(data.get('video', {}), vs.APPEARANCE)
    fmt = data.get('format', 'vertical')
    if fmt not in vs.FORMATS:
        raise ValueError('Choose a vertical or horizontal preview.')
    stage = data.get('stage', 'title')
    if stage not in ('title', 'captions', 'next_part'):
        raise ValueError('Choose title, captions or next-part preview.')
    title = str(data.get('title', 'My landlord charged rent for my houseplant.')).strip()
    caption = str(data.get('caption', 'It was printed on a cushion.')).strip()
    if not 1 <= len(title) <= 300 or not 1 <= len(caption) <= 200:
        raise ValueError('Preview title must be 1–300 characters and captions 1–200 characters.')
    footage_name = data.get('footage', '')
    files = vs.list_files(vs.FOOTAGE_DIR, vs.VIDEO_EXT)
    footage = next((p for p in files if p.name == footage_name and not p.is_symlink()), None)
    if footage_name and footage is None:
        raise ValueError('Choose a footage file from the list.')
    try:
        crop_x = float(data.get('crop_x', style['footage_crop_x']))
        frame_at = float(data.get('frame_at', 1))
        if not math.isfinite(crop_x) or not 0 <= crop_x <= 1 or not math.isfinite(frame_at) or not 0 <= frame_at <= 3600:
            raise ValueError()
    except (TypeError, ValueError):
        raise ValueError('Crop must be 0–1 and frame time 0–3600 seconds.') from None
    W, H = vs.FORMATS[fmt]
    with tempfile.TemporaryDirectory(prefix='video_preview_') as tmp:
        work = Path(tmp)
        card = None
        text_title = ''
        if stage == 'title':
            if style['card'] == 'post':
                card = vs.make_card(title, W, style['card_name'], work / 'card.png', appearance=style)
                if card is None:
                    raise ValueError('Install Pillow to preview post cards: .venv/bin/pip install pillow')
            elif style['card'] == 'text':
                text_title = title
        words = []
        if stage == 'captions':
            # A held sentence shows one caption group with a visible karaoke highlight.
            words = [(word, i * .3, (i + 1) * .3) for i, word in enumerate(caption.split())]
        if stage == 'next_part':
            ass = vs.series_ass([], W, H, type('Options', (), {'format': fmt, 'font': style['font']})(),
                                '', 0, 3, 2, 1, appearance=style)
        else:
            # A short total shows the progress bar about a third full on the preview frame (t = 0.5 s).
            ass = vs.make_ass(words, W, H, fmt == 'vertical', style['font'], text_title, 10,
                              appearance=style, total=1.5)
        (work / 'preview.ass').write_text(ass, encoding='utf-8')
        cmd = ['ffmpeg', '-y', '-hide_banner', '-loglevel', 'error']
        if footage:
            cmd += ['-ss', str(frame_at), '-i', str(footage.resolve())]
        else:
            cmd += ['-f', 'lavfi', '-i', f'color=c=0x202a34:s={W}x{H}:r=1']
        if card:
            cmd += ['-i', str(card)]
        look = video_appearance.footage_look(style) if footage else ''
        fc = f'[0:v]{video_appearance.footage_fit(W, H, crop_x, style)}' + (f',{look}' if look else '') + '[bg];'
        if card:
            fc += f'[bg][1:v]overlay=(W-w)/2:(H-h)*{style["card_y"]}[card];[card]'
        else:
            fc += '[bg]'
        # Offset timestamps so the first frame shows captions mid-word rather than their fade-in.
        fc += 'setpts=PTS-STARTPTS+0.5/TB,ass=preview.ass[out]'
        out = work / 'preview.png'
        cmd += ['-filter_complex', fc, '-map', '[out]', '-frames:v', '1', '-update', '1', str(out)]
        try:
            result = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f'Could not create the preview: {exc}') from exc
        if result.returncode or not out.is_file():
            raise RuntimeError('Preview render failed. Check the selected footage and ffmpeg installation. ' + result.stderr[-500:])
        return out.read_bytes()
