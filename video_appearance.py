"""Validated appearance defaults shared by rendering and the web preview."""
import math
import re

DEFAULTS = {
    'font': 'Noto Sans', 'card': 'post', 'card_name': 'Story Time',
    'read_title': True, 'title_secs': 3.0, 'card_width': 0.86,
    'card_y': 0.5, 'card_font_scale': 1.0,
    'card_background': '#FFFFFF', 'card_text': '#111111',
    'captions': True, 'caption_scale': 1.0, 'caption_words': 3,
    'caption_y': 0.5, 'caption_y_horizontal': 0.9,
    'caption_color': '#FFE500', 'caption_base_color': '#FFFFFF',
    'caption_outline_color': '#000000', 'caption_outline': 1.0,
    'caption_animation': True,
}
RANGES = {'title_secs': (0, 15), 'card_width': (0.5, .95), 'card_y': (.15, .85),
          'card_font_scale': (.6, 1.5), 'caption_scale': (.5, 1.5),
          'caption_words': (1, 8), 'caption_y': (.1, .9),
          'caption_y_horizontal': (.1, .9), 'caption_outline': (0, 3)}
COLORS = ('card_background', 'card_text', 'caption_color', 'caption_base_color', 'caption_outline_color')


def validate(data, base=None):
    if not isinstance(data, dict):
        raise ValueError('Video appearance must be an object.')
    result = dict(DEFAULTS if base is None else base)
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
            if key == 'caption_words':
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
    for key in ('captions', 'caption_animation', 'read_title'):
        if not isinstance(result[key], bool):
            raise ValueError(f'{key} must be true or false.')
    if result['card'] not in ('post', 'text', 'off'):
        raise ValueError('Choose a post card, text title or no card.')
    if not isinstance(result['font'], str) or not re.fullmatch(r'[A-Za-z0-9 -]{1,60}', result['font']):
        raise ValueError('Use a font family name with letters, spaces and numbers.')
    if (not isinstance(result['card_name'], str) or not 1 <= len(result['card_name'].strip()) <= 40
            or any(ord(c) < 32 for c in result['card_name'])):
        raise ValueError('Channel name must be 1–40 characters on one line.')
    result['card_name'] = result['card_name'].strip()
    return result


def ass_color(hex_color):
    rgb = hex_color.lstrip('#')
    return '&H00' + rgb[4:6] + rgb[2:4] + rgb[0:2]
