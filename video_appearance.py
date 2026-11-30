"""Validated appearance defaults shared by rendering and the web preview.

Every key here is editable from the web UI's Video design page. New keys must have a default that keeps
existing videos looking the same, so a saved config.json from an earlier version still renders identically."""
import math
import re

DEFAULTS = {
    # shared
    'font': 'Noto Sans',
    # title card
    'card': 'post', 'card_name': 'Story Time', 'card_handle': '',
    'read_title': True, 'title_secs': 3.0, 'card_width': 0.86,
    'card_y': 0.5, 'card_font_scale': 1.0,
    'card_background': '#FFFFFF', 'card_text': '#111111',
    'card_muted': '#6E727D', 'card_accent': '#2563EB',
    'card_radius': 28, 'card_shadow': 1.0, 'card_padding': 1.0, 'card_opacity': 1.0,
    'card_avatar': True, 'card_awards': True, 'card_footer': True, 'card_align': 'left',
    # captions
    'captions': True, 'caption_font': '', 'caption_scale': 1.0, 'caption_words': 3,
    'caption_y': 0.5, 'caption_y_horizontal': 0.9,
    'caption_color': '#FFE500', 'caption_base_color': '#FFFFFF',
    'caption_outline_color': '#000000', 'caption_outline': 1.0,
    'caption_animation': True, 'caption_highlight': 'karaoke',
    'caption_bold': True, 'caption_uppercase': False,
    'caption_shadow': 1.0, 'caption_spacing': 0,
    'caption_box': False, 'caption_box_color': '#000000', 'caption_box_opacity': 0.6,
    # overlays
    'watermark': '', 'watermark_y': 0.75, 'watermark_opacity': 0.55, 'watermark_scale': 1.0,
    'progress_bar': False, 'progress_color': '#FFE500', 'progress_height': 8, 'progress_position': 'top',
}
RANGES = {'title_secs': (0, 15), 'card_width': (0.5, .95), 'card_y': (.15, .85),
          'card_font_scale': (.6, 1.5), 'card_radius': (0, 60), 'card_shadow': (0, 2),
          'card_padding': (.6, 1.8), 'card_opacity': (.4, 1),
          'caption_scale': (.5, 1.5), 'caption_words': (1, 8), 'caption_y': (.1, .9),
          'caption_y_horizontal': (.1, .9), 'caption_outline': (0, 3), 'caption_shadow': (0, 3),
          'caption_spacing': (0, 10), 'caption_box_opacity': (0, 1),
          'watermark_y': (.03, .97), 'watermark_opacity': (.1, 1), 'watermark_scale': (.5, 2),
          'progress_height': (2, 24)}
INTEGERS = ('caption_words', 'card_radius', 'progress_height')
COLORS = ('card_background', 'card_text', 'card_muted', 'card_accent', 'caption_color', 'caption_base_color',
          'caption_outline_color', 'caption_box_color', 'progress_color')
BOOLS = ('captions', 'caption_animation', 'read_title', 'card_avatar', 'card_awards', 'card_footer',
         'caption_bold', 'caption_uppercase', 'caption_box', 'progress_bar')
CHOICES = {'card': ('post', 'text', 'off'), 'card_align': ('left', 'center'),
           'caption_highlight': ('karaoke', 'off'), 'progress_position': ('top', 'bottom')}
CHOICE_ERRORS = {'card': 'Choose a post card, text title or no card.'}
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
    result['card_name'] = _line(result['card_name'], 'card_name', 1, 40, 'Channel name')
    result['card_handle'] = _line(result['card_handle'], 'card_handle', 0, 30, 'Handle')
    result['watermark'] = _line(result['watermark'], 'watermark', 0, 40, 'Watermark')
    return result


def ass_color(hex_color, opacity=1.0):
    """ASS &HAABBGGRR colour; ASS alpha counts transparency, so opacity 1 is 00."""
    rgb = hex_color.lstrip('#')
    alpha = max(0, min(255, round((1 - opacity) * 255)))
    return f'&H{alpha:02X}' + rgb[4:6] + rgb[2:4] + rgb[0:2]


def rgba(hex_color, opacity=1.0):
    rgb = hex_color.lstrip('#')
    return tuple(int(rgb[i:i + 2], 16) for i in (0, 2, 4)) + (max(0, min(255, round(opacity * 255))),)
