"""Validated appearance defaults shared by rendering and the web preview.

Every key here is editable from the web UI's Video design page. New keys must have a default that keeps
existing videos looking the same, so a saved config.json from an earlier version still renders identically."""
import math
import re

DEFAULTS = {
    # shared
    'font': 'Noto Sans',
    # background footage
    'footage_crop_x': 0.5, 'footage_zoom': 1.0, 'footage_dim': 0.0, 'footage_blur': 0,
    'footage_saturation': 1.0, 'footage_vignette': False,
    'footage_grade': 'none', 'footage_contrast': 1.0, 'footage_brightness': 0.0, 'footage_grain': 0,
    # custom graphic (a PNG from assets/graphics/: logo, sticker, frame)
    'graphic': '', 'graphic_x': 0.85, 'graphic_y': 0.1, 'graphic_size': 0.2, 'graphic_opacity': 1.0,
    'graphic_timing': 'always',
    # effects over the whole video
    'cut_effect': 'none', 'video_fade_in': 0.0, 'video_fade_out': 0.0,
    # title card
    'card': 'post', 'card_name': 'Story Time', 'card_handle': '',
    'read_title': True, 'title_secs': 3.0, 'card_width': 0.86,
    'card_y': 0.5, 'card_font_scale': 1.0, 'card_image': '',
    'card_background': '#FFFFFF', 'card_text': '#111111',
    'card_muted': '#6E727D', 'card_accent': '#2563EB',
    'card_radius': 28, 'card_shadow': 1.0, 'card_padding': 1.0, 'card_opacity': 1.0,
    'card_avatar': True, 'card_awards': True, 'card_footer': True, 'card_align': 'left',
    'card_name_scale': 1.0, 'card_avatar_scale': 1.0, 'card_line_height': 1.2,
    'card_border_width': 0, 'card_border_color': '#E5E7EB',
    'card_award_emoji': '\U0001F3C6 \U0001F947 \U0001F48E \u2764\uFE0F \U0001F602 \U0001F631 \U0001F525 \U0001F44F \U0001F381',
    'card_share_label': 'Share', 'card_fade_in': 0.2, 'card_fade_out': 0.25, 'title_wrap_chars': 22,
    # captions
    'captions': True, 'caption_font': '', 'caption_scale': 1.0, 'caption_words': 3,
    'caption_y': 0.5, 'caption_y_horizontal': 0.9,
    'caption_color': '#FFE500', 'caption_base_color': '#FFFFFF',
    'caption_outline_color': '#000000', 'caption_outline': 1.0,
    'caption_animation': True, 'caption_highlight': 'karaoke',
    'caption_bold': True, 'caption_uppercase': False,
    'caption_shadow': 1.0, 'caption_spacing': 0,
    'caption_box': False, 'caption_box_color': '#000000', 'caption_box_opacity': 0.6,
    'caption_italic': False, 'caption_pop': 2, 'caption_x': 0.5,
    # overlays
    'watermark': '', 'watermark_y': 0.75, 'watermark_opacity': 0.55, 'watermark_scale': 1.0,
    'watermark_color': '#FFFFFF',
    'progress_bar': False, 'progress_color': '#FFE500', 'progress_height': 8, 'progress_position': 'top',
    'progress_track_color': '#000000', 'progress_track_opacity': 0.0,
    'next_part_text': 'part {n} on profile',
}
RANGES = {'title_secs': (0, 15), 'card_width': (0.5, .95), 'card_y': (.15, .85),
          'card_font_scale': (.6, 1.5), 'card_radius': (0, 60), 'card_shadow': (0, 2),
          'card_padding': (.6, 1.8), 'card_opacity': (.4, 1),
          'caption_scale': (.5, 1.5), 'caption_words': (1, 8), 'caption_y': (.1, .9),
          'caption_y_horizontal': (.1, .9), 'caption_outline': (0, 3), 'caption_shadow': (0, 3),
          'caption_spacing': (0, 10), 'caption_box_opacity': (0, 1),
          'watermark_y': (.03, .97), 'watermark_opacity': (.1, 1), 'watermark_scale': (.5, 2),
          'progress_height': (2, 24),
          'footage_crop_x': (0, 1), 'footage_zoom': (1, 1.6), 'footage_dim': (0, .8), 'footage_blur': (0, 20),
          'footage_saturation': (0, 2), 'card_name_scale': (.6, 1.6), 'card_avatar_scale': (.6, 1.6),
          'card_line_height': (1, 1.6), 'card_border_width': (0, 8), 'card_fade_in': (0, 1), 'card_fade_out': (0, 1),
          'title_wrap_chars': (12, 40), 'caption_pop': (0, 10), 'caption_x': (.1, .9),
          'progress_track_opacity': (0, 1), 'footage_contrast': (.5, 1.6), 'footage_brightness': (-.3, .3),
          'footage_grain': (0, 40), 'graphic_x': (0, 1), 'graphic_y': (0, 1), 'graphic_size': (.05, 1),
          'graphic_opacity': (.1, 1), 'video_fade_in': (0, 2), 'video_fade_out': (0, 2)}
INTEGERS = ('caption_words', 'card_radius', 'progress_height', 'footage_blur', 'card_border_width',
            'title_wrap_chars', 'caption_pop', 'footage_grain')
COLORS = ('card_background', 'card_text', 'card_muted', 'card_accent', 'caption_color', 'caption_base_color',
          'caption_outline_color', 'caption_box_color', 'progress_color', 'card_border_color', 'watermark_color',
          'progress_track_color')
BOOLS = ('captions', 'caption_animation', 'read_title', 'card_avatar', 'card_awards', 'card_footer',
         'caption_bold', 'caption_uppercase', 'caption_box', 'progress_bar', 'footage_vignette', 'caption_italic')
CHOICES = {'card': ('post', 'text', 'off'), 'card_align': ('left', 'center'),
           'caption_highlight': ('karaoke', 'off'), 'progress_position': ('top', 'bottom'),
           'footage_grade': ('none', 'warm', 'cool', 'noir', 'horror', 'vhs'),
           'graphic_timing': ('always', 'title', 'after_title'), 'cut_effect': ('none', 'flash', 'dip')}
CHOICE_ERRORS = {'card': 'Choose a post card, text title or no card.'}
GRAPHIC_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9 ._-]{0,59}\.(?:png|webp)', re.IGNORECASE)
FONT_RE = re.compile(r'[A-Za-z0-9 -]{1,60}')


def _line(value, key, low, high, label):
    if not isinstance(value, str) or not low <= len(value.strip()) <= high or any(ord(c) < 32 for c in value):
        raise ValueError(f'{label} must be {low}–{high} characters on one line.' if low else
                         f'{label} must be at most {high} characters on one line.')
    return value.strip()


def validate(data, base=None):
    if not isinstance(data, dict):
        raise ValueError('Video appearance must be an object.')
    result = dict(DEFAULTS)
    if base is not None:
        result.update(base)
    unknown = set(data) - set(DEFAULTS)
    if unknown:
        raise ValueError('Unknown video setting: ' + ', '.join(sorted(unknown)))
    result.update(data)
    for key, (low, high) in RANGES.items():
        try:
            if isinstance(result[key], bool):
                raise ValueError()
            value = float(result[key])
            if not math.isfinite(value) or not low <= value <= high:
                raise ValueError()
            if key in INTEGERS:
                if not value.is_integer():
                    raise ValueError()
                value = int(value)
            result[key] = value
        except (TypeError, ValueError):
            raise ValueError(f'{key} must be between {low} and {high}.') from None
    for key in COLORS:
        if not isinstance(result[key], str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', result[key]):
            raise ValueError(f'{key} must be a six-digit hex colour.')
        result[key] = result[key].upper()
    for key in BOOLS:
        if not isinstance(result[key], bool):
            raise ValueError(f'{key} must be true or false.')
    for key, options in CHOICES.items():
        if result[key] not in options:
            raise ValueError(CHOICE_ERRORS.get(key, f'{key} must be one of: {", ".join(options)}.'))
    if not isinstance(result['font'], str) or not FONT_RE.fullmatch(result['font']):
        raise ValueError('Use a font family name with letters, spaces and numbers.')
    if not isinstance(result['caption_font'], str) or (result['caption_font'] and not FONT_RE.fullmatch(result['caption_font'])):
        raise ValueError('Use a caption font name with letters, spaces and numbers, or leave it blank.')
    if not isinstance(result['graphic'], str) or (result['graphic'] and not GRAPHIC_RE.fullmatch(result['graphic'])):
        raise ValueError('Choose a .png or .webp graphic from the list, or none.')
    if not isinstance(result['card_image'], str) or (result['card_image'] and not GRAPHIC_RE.fullmatch(result['card_image'])):
        raise ValueError('Choose a .png or .webp card background from the list, or none.')
    result['card_name'] = _line(result['card_name'], 'card_name', 1, 40, 'Channel name')
    result['card_handle'] = _line(result['card_handle'], 'card_handle', 0, 30, 'Handle')
    result['watermark'] = _line(result['watermark'], 'watermark', 0, 40, 'Watermark')
    result['card_award_emoji'] = _line(result['card_award_emoji'], 'card_award_emoji', 0, 60, 'Award emoji')
    result['card_share_label'] = _line(result['card_share_label'], 'card_share_label', 0, 12, 'Share label')
    result['next_part_text'] = _line(result['next_part_text'], 'next_part_text', 1, 40, 'Next-part text')
    return result


GRADES = {
    'warm': 'colorbalance=rs=.08:gs=.02:bs=-.08:rm=.06:bm=-.06',
    'cool': 'colorbalance=rs=-.06:bs=.1:rm=-.04:bm=.08',
    'noir': 'hue=s=0,eq=contrast=1.25',
    'horror': 'eq=saturation=.55:contrast=1.15:brightness=-.04,colorbalance=gs=.03:bs=.06:bm=.04',
    'vhs': 'eq=saturation=1.3:contrast=1.05,colorbalance=rs=.05:bs=.05,noise=alls=10:allf=t',
}


def footage_look(style):
    """ffmpeg filters for the background footage's look (empty when nothing is changed)."""
    parts = []
    if style['footage_saturation'] != 1:
        parts.append(f"eq=saturation={style['footage_saturation']:.2f}")
    if style['footage_contrast'] != 1 or style['footage_brightness'] != 0:
        parts.append(f"eq=contrast={style['footage_contrast']:.2f}:brightness={style['footage_brightness']:.2f}")
    if style['footage_grade'] in GRADES:
        parts.append(GRADES[style['footage_grade']])
    if style['footage_blur'] > 0:
        parts.append(f"gblur=sigma={style['footage_blur']}")
    if style['footage_grain'] > 0:
        parts.append(f"noise=alls={style['footage_grain']}:allf=t+u")
    if style['footage_vignette']:
        parts.append('vignette=PI/5')
    if style['footage_dim'] > 0:
        parts.append(f"drawbox=c=black@{style['footage_dim']:.2f}:t=fill")
    return ','.join(parts)


def graphic_filters(style, W, index):
    """Filter chain for the custom graphic input `index`, ending in the label [gr] (sized and faded to the settings)."""
    return (f"[{index}:v]format=rgba,scale={max(2, round(W * style['graphic_size'] / 2) * 2)}:-2,"
            f"colorchannelmixer=aa={style['graphic_opacity']:.2f}[gr]")


def graphic_overlay(style, card_end=None):
    """The overlay filter that puts [gr] with its centre at the chosen point (shared by the render and the preview).

    With `card_end` (seconds the title card shows), `graphic_timing` limits it to the title or to after it."""
    enable = ''
    if card_end is not None and style['graphic_timing'] == 'title':
        enable = f":enable='lt(t,{card_end:.2f})'"
    elif card_end is not None and style['graphic_timing'] == 'after_title' and card_end > 0:
        enable = f":enable='gte(t,{card_end:.2f})'"
    return f"overlay=W*{style['graphic_x']}-w/2:H*{style['graphic_y']}-h/2:eof_action=pass{enable}"


def graphic_shown(style, stage):
    """Whether the graphic is on screen in a preview of the title card ('title') or the story ('captions')."""
    return style['graphic_timing'] == 'always' or (style['graphic_timing'] == 'title') == (stage == 'title')


# A cut effect is two stacked boxes: a short strong one inside a longer faint one, so it ramps in and out.
CUT_EFFECTS = {'flash': (('white@0.35', .07), ('white@0.35', .03)),
               'dip': (('black@0.5', .12), ('black@0.6', .05))}


def cut_filters(style, cuts):
    """Filters that flash white or dip to black at each cut time (seconds); empty when off or with no cuts."""
    if style['cut_effect'] not in CUT_EFFECTS or not cuts:
        return ''
    parts = []
    for colour, half in CUT_EFFECTS[style['cut_effect']]:
        when = '+'.join(f"between(t,{max(0.0, c - half):.3f},{c + half:.3f})" for c in cuts)
        parts.append(f"drawbox=c={colour}:t=fill:enable='{when}'")
    return ','.join(parts)


def video_fades(style, total):
    """Fade the finished picture in from black and out to black (empty when both are 0)."""
    parts = []
    if style['video_fade_in'] > 0:
        parts.append(f"fade=t=in:st=0:d={style['video_fade_in']:.2f}")
    if style['video_fade_out'] > 0:
        d = min(style['video_fade_out'], total)
        parts.append(f"fade=t=out:st={max(0.0, total - d):.2f}:d={d:.2f}")
    return ','.join(parts)


def footage_fit(W, H, crop_x, style):
    """Scale footage to cover the frame (zoomed in if asked) and crop it, keeping `crop_x` of the width."""
    zw, zh = (round(W * style['footage_zoom'] / 2) * 2, round(H * style['footage_zoom'] / 2) * 2)
    return (f"scale={zw}:{zh}:force_original_aspect_ratio=increase,"
            f"crop={W}:{H}:(in_w-{W})*{crop_x}:(in_h-{H})/2,setsar=1")


def ass_color(hex_color, opacity=1.0):
    """ASS &HAABBGGRR colour; ASS alpha counts transparency, so opacity 1 is 00."""
    rgb = hex_color.lstrip('#')
    alpha = max(0, min(255, round((1 - opacity) * 255)))
    return f'&H{alpha:02X}' + rgb[4:6] + rgb[2:4] + rgb[0:2]


def rgba(hex_color, opacity=1.0):
    rgb = hex_color.lstrip('#')
    return tuple(int(rgb[i:i + 2], 16) for i in (0, 2, 4)) + (max(0, min(255, round(opacity * 255))),)
