"""What PeriodClips learns about discovered content.

Every candidate is described by a few plain features (platform, creator,
category, language, length bucket, signal). Each feature keeps a running tally
of evidence:

* your review: approving (+1) or deleting (-1) a clip, Watchlist (+0.5);
* the audience: views you record after posting, compared with the median of
  everything you have posted (a real audience signal weighs double).

A candidate's score is its popularity right now (views per hour, total views)
times one multiplier per feature. Multipliers start at 1.0 and only move once a
feature has evidence, and they are shrunk toward 1.0 while the evidence is thin,
so two clicks cannot swing the system. Every score comes with the reasons.
"""
import json, math, statistics
from pathlib import Path

MIN_EVIDENCE = 2.0


def blank():
    return {'features': {}, 'results': [], 'events': 0}


def length_bucket(seconds):
    s = float(seconds or 0)
    return 'corto' if s < 15 else 'medio' if s < 35 else 'largo'


def features(c):
    out = [f"platform:{c.get('platform') or '?'}"]
    if c.get('creator'): out.append(f"creator:{c['creator'].lower()}")
    if c.get('category'): out.append(f"category:{c['category'].lower()}")
    if c.get('language'): out.append(f"lang:{c['language'].lower()}")
    out.append(f"len:{length_bucket(c.get('duration'))}")
    if c.get('signal'): out.append(f"signal:{c['signal']}")
    return out


LABELS = {'platform': 'Plataforma', 'creator': 'Creador', 'category': 'Categoría', 'lang': 'Idioma', 'len': 'Duración', 'signal': 'Señal'}


def label(key):
    kind, _, value = key.partition(':')
    return f'{LABELS.get(kind, kind)} {value}'


def multiplier(row):
    """0.55 … 1.6 once there is evidence; 1.0 before."""
    pos, neg = row.get('pos', 0.0), row.get('neg', 0.0)
    n = pos + neg
    if n < MIN_EVIDENCE:
        return 1.0
    ratio = (pos + 1) / (n + 2)                       # 0..1, smoothed
    raw = 0.55 + 1.05 * ratio
    trust = min(1.0, n / 8.0)                         # shrink while evidence is thin
    return round(1.0 + (raw - 1.0) * trust, 3)


def popularity(c, now):
    views = max(0, int(c.get('views') or 0))
    created = c.get('created_at')
    hours = max(1.0, (now - created) / 3600) if created else 24.0
    velocity = views / hours
    return round(math.log10(1 + velocity) * 2 + math.log10(1 + views), 3), round(velocity, 1)


def score(state, c, now):
    base, velocity = popularity(c, now)
    total, reasons = base, []
    table = state.get('features', {})
    for key in features(c):
        m = multiplier(table.get(key, {}))
        if m != 1.0:
            total *= m
            reasons.append({'feature': label(key), 'x': m})
    reasons.sort(key=lambda r: -abs(r['x'] - 1))
    return {'score': round(total, 3), 'base': base, 'velocity': velocity, 'reasons': reasons[:4]}


def _add(state, c, amount):
    table = state.setdefault('features', {})
    for key in features(c):
        row = table.setdefault(key, {'pos': 0.0, 'neg': 0.0})
        row['pos' if amount > 0 else 'neg'] += abs(amount)
    state['events'] = state.get('events', 0) + 1


def review(state, c, verdict):
    """verdict: 'keep' | 'delete' | 'watch' | 'unwatch'"""
    _add(state, c, {'keep': 1.0, 'delete': -1.0, 'watch': 0.5, 'unwatch': -0.5}[verdict])
    return state


def result(state, c, views, clip_id):
    """Audience result for a posted clip; replaces an earlier result for the same clip."""
    results = [r for r in state.setdefault('results', []) if r['clip'] != clip_id]
    previous = next((r for r in state['results'] if r['clip'] == clip_id), None)
    if previous and previous['weight']:   # undo the old contribution before applying the new one
        for key in features(c):
            row = state['features'].get(key)
            if row:
                side = 'pos' if previous['weight'] > 0 else 'neg'
                row[side] = max(0.0, row[side] - abs(previous['weight']))
    others = [r['views'] for r in results]
    median = statistics.median(others) if others else None
    weight = 0.0
    if median and median > 0:
        weight = max(-2.0, min(2.0, 2.0 * math.log2(max(1, views) / median)))
    if weight:
        _add(state, c, weight)
    results.append({'clip': clip_id, 'views': int(views), 'weight': round(weight, 3)})
    state['results'] = results[-200:]
    return state, weight


def summary(state):
    table = state.get('features', {})
    rows = [(k, multiplier(v), v['pos'] + v['neg']) for k, v in table.items() if v['pos'] + v['neg'] >= MIN_EVIDENCE]
    best = sorted([r for r in rows if r[1] > 1.0], key=lambda r: -r[1])[:5]
    worst = sorted([r for r in rows if r[1] < 1.0], key=lambda r: r[1])[:5]
    pack = lambda r: {'feature': label(r[0]), 'x': r[1], 'evidence': round(r[2], 1)}
    return {'events': state.get('events', 0), 'results': len(state.get('results', [])),
            'best': [pack(r) for r in best], 'worst': [pack(r) for r in worst]}


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return blank()


def save(path, state):
    Path(path).write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
