"""Per-install branding and caption tags, read from data/settings.json.

Nothing personal ships with the code. Set these in settings.json, e.g.
  "brand": "PeriodClips · @yourhandle",
  "cover_tag": "YOUR BRAND",
  "hashtags": {"game": "#gaming", "other": "", "rules": [{"match": "gta", "tags": "#GTA6"}]}
"""
import json, os
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def settings():
    data = Path(os.environ.get('CLIP_DATA', ROOT / 'data'))
    try:
        return json.loads((data / 'settings.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def brand():
    return str(settings().get('brand') or 'PeriodClips')


def cover_tag():
    return str(settings().get('cover_tag') or brand().split('·')[-1].strip().lstrip('@').upper())


def hashtags(kind, text):
    cfg = settings().get('hashtags') or {}
    text = (text or '').lower()
    extra = [r.get('tags', '') for r in cfg.get('rules', []) if r.get('match') and r['match'].lower() in text]
    base = cfg.get(kind, '#gaming #streamer' if kind == 'game' else '')
    return ' '.join(x for x in [*extra, base] if x).strip()
