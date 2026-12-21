"""Preferences learned from the editor's own review: what they keep and what they delete.

No platform metrics are implied. Deleting a clip is a rejection signal; saving
one is acceptance. Small counts stay close to neutral so a couple of clicks
cannot swing the system.
"""
import json
from pathlib import Path

DEFAULT_LENGTH = 30.0


def blank():
    return {'beats': {}, 'framing': {}, 'lengths': [], 'events': 0}


def _bump(bucket, key, kept):
    row = bucket.setdefault(key, {'kept': 0, 'del': 0})
    row['kept' if kept else 'del'] += 1


def record(state, beat, framing, duration, kept):
    _bump(state.setdefault('beats', {}), beat or 'desconocido', kept)
    _bump(state.setdefault('framing', {}), framing or 'desconocido', kept)
    if kept:
        state.setdefault('lengths', []).append(round(float(duration), 1))
        state['lengths'] = state['lengths'][-25:]
    state['events'] = state.get('events', 0) + 1
    return state


def _ratio(row):
    return (row.get('kept', 0) + 1) / (row.get('kept', 0) + row.get('del', 0) + 2)


def target_length(state):
    ls = state.get('lengths') or []
    if not ls:
        return DEFAULT_LENGTH
    return sum(ls) / len(ls)


def bias_for(state, beat, framing, duration):
    """Multiplier around 1.0 that nudges scoring toward what the editor keeps."""
    bias = 1.0
    beats = state.get('beats') or {}
    if beat in beats and (beats[beat]['kept'] + beats[beat]['del']) >= 3:
        bias *= 0.65 + 0.7 * _ratio(beats[beat])          # 0.65 … 1.35
    frames = state.get('framing') or {}
    if framing in frames and (frames[framing]['kept'] + frames[framing]['del']) >= 3:
        bias *= 0.85 + 0.3 * _ratio(frames[framing])      # gentler on framing
    ls = state.get('lengths') or []
    if len(ls) >= 3:
        drift = abs(duration - target_length(state))
        bias *= max(0.85, 1.0 - drift / 90.0)
    return round(bias, 3)


def summary(state):
    beats = state.get('beats') or {}
    line, best = 'Sin datos todavía: los descartes y los guardados ajustan el criterio.', None
    if beats:
        best = max(beats, key=lambda k: (_ratio(beats[k]), beats[k]['kept']))
        kept = sum(v['kept'] for v in beats.values())
        total = kept + sum(v['del'] for v in beats.values())
        line = f'Prefiere «{best}» · {kept} guardados de {total} propuestos'
    return {'best_beat': best, 'events': state.get('events', 0),
            'target_length': round(target_length(state), 1), 'line': line}


def load(path):
    p = Path(path)
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return blank()


def save(path, state):
    Path(path).write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
