"""Render a local preview frame using the production card and ASS caption builders.

`render_preview_layout` also reports where each element landed in the frame, so the web UI can make the
preview clickable. Boxes are measured from the real renderer's output, never guessed from the settings."""
import math
import subprocess
import tempfile
from pathlib import Path

import video_appearance


# The time the preview frame shows: captions mid-word rather than their fade-in.
FRAME_T = 0.5
KEY = (255, 0, 255)   # layers are drawn alone on this colour and measured by what differs from it


def render_preview(data):
    return render_preview_layout(data, measure=False)[0]


def _kind(line):
    """Which on-screen element an ASS Dialogue line draws."""
    layer, style = line.split(',', 4)[0].split(':')[1].strip(), line.split(',', 4)[3]
    if '\\p1' in line:
        return 'progress'
    if style == 'Title':
        return 'title_text'
    if style == 'Mark':
        return 'watermark'
    return 'next_part' if layer == '3' else 'captions'


def _measure_layers(ass, W, H, work):
    """Draw each kind of ASS line on its own and return its bounding box in pixels."""
    head, _, body = ass.partition('[Events]\n')
    fmt, *events = body.splitlines()
    groups = {}
    for line in events:
        if line.startswith('Dialogue:'):
            groups.setdefault(_kind(line), []).append(line)
    groups.pop('progress', None)   # the bar's box is exact from the settings; its fill is only partly drawn
    if not groups:
        return {}
    from PIL import Image, ImageChops
    names = list(groups)
    for i, kind in enumerate(names):
        (work / f'layer{i}.ass').write_text(head + '[Events]\n' + fmt + '\n' + '\n'.join(groups[kind]) + '\n', encoding='utf-8')
    fc = f'[0:v]setpts=PTS-STARTPTS+{FRAME_T}/TB,split={len(names)}' + ''.join(f'[s{i}]' for i in range(len(names))) + ';'
    fc += ';'.join(f'[s{i}]ass=layer{i}.ass[o{i}]' for i in range(len(names)))
    cmd = ['ffmpeg', '-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
           '-i', f'color=c=0x{KEY[0]:02X}{KEY[1]:02X}{KEY[2]:02X}:s={W}x{H}:r=30', '-filter_complex', fc]
    for i in range(len(names)):
        cmd += ['-map', f'[o{i}]', '-frames:v', '1', '-update', '1', f'layer{i}.png']
    try:
        result = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=20)
        if result.returncode:
            return {}
    except (OSError, subprocess.TimeoutExpired):
        return {}
    boxes = {}
    blank = Image.new('RGB', (W, H), KEY)
    for i, kind in enumerate(names):
        try:
            img = Image.open(work / f'layer{i}.png').convert('RGB')
        except OSError:
            continue
        box = ImageChops.difference(img, blank).convert('L').point(lambda v: 255 if v > 24 else 0).getbbox()
        if box:
            boxes[kind] = (box[0], box[1], box[2] - box[0], box[3] - box[1])
    return boxes


def render_preview_layout(data, measure=True):
    """The preview PNG, and {'width', 'height', 'items': [{'kind', 'box': [x, y, w, h] as frame fractions}]}.

    Items are listed bottom to top, so a click should go to the last one that contains it."""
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
        regions = {}
        if stage == 'title':
            if style['card'] == 'post':
                card = vs.make_card(title, W, style['card_name'], work / 'card.png', appearance=style, regions=regions)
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
            # 30 fps: at 1 fps the timestamp offset below rounds to a whole second
            cmd += ['-f', 'lavfi', '-i', f'color=c=0x202a34:s={W}x{H}:r=30']
        if card:
            cmd += ['-i', str(card)]
        graphic = vs.graphic_file(style['graphic']) if video_appearance.graphic_shown(style, stage) else None
        if graphic:
            cmd += ['-i', str(graphic.resolve())]
        look = video_appearance.footage_look(style) if footage else ''
        fc = f'[0:v]{video_appearance.footage_fit(W, H, crop_x, style)}' + (f',{look}' if look else '') + '[bg];'
        if card:
            fc += f'[bg][1:v]overlay=(W-w)/2:(H-h)*{style["card_y"]}[card];[card]'
        else:
            fc += '[bg]'
        if graphic:   # the same size, fade and placement as the render; over the card, under the captions
            fc += 'null[base];' + video_appearance.graphic_filters(style, W, 2 if card else 1) + ';'
            fc += f'[base][gr]{video_appearance.graphic_overlay(style)}[withgr];[withgr]'
        # Offset timestamps so the first frame shows captions mid-word rather than their fade-in.
        fc += f'setpts=PTS-STARTPTS+{FRAME_T}/TB,ass=preview.ass[out]'
        out = work / 'preview.png'
        cmd += ['-filter_complex', fc, '-map', '[out]', '-frames:v', '1', '-update', '1', str(out)]
        try:
            result = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f'Could not create the preview: {exc}') from exc
        if result.returncode or not out.is_file():
            raise RuntimeError('Preview render failed. Check the selected footage and ffmpeg installation. ' + result.stderr[-500:])
        png = out.read_bytes()
        items, moves = [], {}
        if measure:
            if card:
                from PIL import Image
                with Image.open(card) as im:
                    cw, ch = im.size
                # the same placement as the overlay filter above and in the render
                ox, oy = int((W - cw) / 2), int((H - ch) * style['card_y'])
                for kind in ('card', 'card_avatar', 'card_name', 'card_awards', 'card_title', 'card_footer'):
                    if kind in regions:
                        x, y, w, h = regions[kind]
                        items.append((kind, (ox + x, oy + y, w, h)))
            if graphic:
                from PIL import Image
                with Image.open(graphic) as im:
                    gw = max(2, round(W * style['graphic_size'] / 2) * 2)
                    gh = max(2, round(gw * im.height / im.width / 2) * 2)
                items.append(('graphic', (int(W * style['graphic_x'] - gw / 2), int(H * style['graphic_y'] - gh / 2), gw, gh)))
            layers = _measure_layers(ass, W, H, work)
            for kind in ('title_text', 'captions', 'next_part', 'watermark'):
                if kind in layers:
                    items.append((kind, layers[kind]))
            if style['progress_bar']:
                bar_h = max(2, round(style['progress_height'] * W / 1080))
                items.append(('progress', (0, 0 if style['progress_position'] == 'top' else H - bar_h, W, bar_h)))
            # Dragging an element by one frame width/height changes these settings by this much.
            caption_y = 'caption_y' if fmt == 'vertical' else 'caption_y_horizontal'
            moves = {'title_text': {'y': ['card_y', 1]}, 'captions': {'x': ['caption_x', 1], 'y': [caption_y, 1]},
                     'next_part': {'y': [caption_y, 1]}, 'watermark': {'y': ['watermark_y', 1]},
                     'graphic': {'x': ['graphic_x', 1], 'y': ['graphic_y', 1]}}
            if card:
                moves['card'] = {'y': ['card_y', round(H / max(1, H - ch), 4)]}
        layout = {'width': W, 'height': H, 'items': [
            {'kind': kind, 'box': [round(x / W, 4), round(y / H, 4), round(w / W, 4), round(h / H, 4)],
             **({'move': moves[kind]} if kind in moves else {})}
            for kind, (x, y, w, h) in items]}
        return png, layout
