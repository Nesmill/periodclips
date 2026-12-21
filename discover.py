"""Find what audiences are already watching, from free public data.

* Twitch: most-viewed clips of a channel or a game category (Twitch's public
  web GraphQL endpoint, the same one the website and yt-dlp use).
* YouTube: recent uploads of a channel or a search, with view counts; the
  "most replayed" heatmap marks the exact stretch people rewatch (YouTube only
  shows it once a video has enough views).
* Any other link (TikTok, Instagram, X, Kick...): imported one by one with
  yt-dlp. There is no free listing of trending posts for those platforms.

Fetchers are thin; the parsers and the window/hook choices are pure functions
so they can be tested without the network.
"""
import json, math, re, shutil, time, urllib.request
from datetime import datetime
from urllib.parse import urlparse, quote

import proc

YTDLP = shutil.which('yt-dlp')
GQL = 'https://gql.twitch.tv/gql'
GQL_CLIENT = 'kimne78kx3ncx6brgo4mv6wki5h1ko'   # Twitch's public web client id
PERIODS = {'24h': 'LAST_DAY', '7d': 'LAST_WEEK', '30d': 'LAST_MONTH'}
YT_RECENT = {'24h': 'EgIIAg%3D%3D', '7d': 'EgIIAw%3D%3D', '30d': 'EgIIBA%3D%3D'}


# ---------- watch sources ----------
def parse_source(text):
    """A pasted URL or short form -> {'kind','value','label'}; ValueError if unknown."""
    t = (text or '').strip()
    if not t or len(t) > 300:
        raise ValueError('Escribe un enlace o una búsqueda.')
    if not re.match(r'^https?://', t):
        if t.lower().startswith('twitch:'):
            return _twitch_path(t.split(':', 1)[1].strip().strip('/'))
        return {'kind': 'youtube_search', 'value': t, 'label': f'YouTube: «{t}»'}
    u = urlparse(t)
    host = (u.hostname or '').lower()
    if u.username or u.password or u.port:
        raise ValueError('Enlace no válido.')
    if host in ('twitch.tv', 'www.twitch.tv', 'm.twitch.tv'):
        return _twitch_path(u.path.strip('/'))
    if host in ('youtube.com', 'www.youtube.com', 'm.youtube.com'):
        path = u.path.strip('/')
        m = re.fullmatch(r'(@[\w.\-]{2,60})(?:/.*)?', path) or re.fullmatch(r'(channel/UC[\w-]{20,30})(?:/.*)?', path)
        if m:
            return {'kind': 'youtube_channel', 'value': m.group(1), 'label': f'YouTube {m.group(1)}'}
        if path == 'results':
            q = dict(p.split('=', 1) for p in u.query.split('&') if '=' in p).get('search_query', '')
            q = urllib.request.unquote(q.replace('+', ' ')).strip()
            if q:
                return {'kind': 'youtube_search', 'value': q, 'label': f'YouTube: «{q}»'}
    raise ValueError('Usa un canal o categoría de Twitch, un canal de YouTube o una búsqueda. Los videos sueltos se importan con «Importar enlace».')


def _twitch_path(path):
    m = re.fullmatch(r'directory/(?:category|game)/([a-z0-9\-]{2,80})(?:/.*)?', path.lower())
    if m:
        return {'kind': 'twitch_category', 'value': m.group(1), 'label': f'Twitch · {m.group(1).replace("-", " ")}'}
    m = re.fullmatch(r'([a-z0-9_]{3,25})(?:/(?:clips|videos))?', path.lower())
    if m and m.group(1) not in ('directory', 'videos', 'settings', 'search'):
        return {'kind': 'twitch_channel', 'value': m.group(1), 'label': f'Twitch @{m.group(1)}'}
    raise ValueError('No reconozco ese enlace de Twitch.')


# ---------- Twitch ----------
def _gql(query):
    req = urllib.request.Request(GQL, data=json.dumps([{'query': query}]).encode(),
                                 headers={'Client-Id': GQL_CLIENT, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read())[0]
    if data.get('errors') and not data.get('data'):
        raise RuntimeError('Twitch no respondió: ' + data['errors'][0].get('message', '')[:120])
    return data.get('data') or {}


CLIP_FIELDS = 'slug title viewCount durationSeconds createdAt language thumbnailURL broadcaster{login displayName} game{name}'


def twitch_clips(kind, value, period='24h', first=20):
    crit = f'criteria:{{period:{PERIODS[period]}}}'
    if kind == 'twitch_channel':
        q = f'query{{user(login:"{value}"){{clips(first:{first},{crit}){{edges{{node{{{CLIP_FIELDS}}}}}}}}}}}'
        node = (_gql(q).get('user') or {})
    else:
        q = f'query{{game(slug:"{value}"){{clips(first:{first},{crit}){{edges{{node{{{CLIP_FIELDS}}}}}}}}}}}'
        node = (_gql(q).get('game') or {})
    return parse_twitch_clips(node)


def _ts(iso):
    try:
        return datetime.fromisoformat(iso.replace('Z', '+00:00')).timestamp()
    except (AttributeError, ValueError):
        return None


def parse_twitch_clips(node):
    out = []
    for edge in ((node or {}).get('clips') or {}).get('edges') or []:
        n = edge.get('node') or {}
        if not n.get('slug'):
            continue
        b = n.get('broadcaster') or {}
        out.append({'key': f"twitch:{n['slug']}", 'platform': 'twitch', 'url': f"https://clips.twitch.tv/{n['slug']}",
                    'title': (n.get('title') or '').strip(), 'creator': b.get('login') or '', 'creator_name': b.get('displayName') or b.get('login') or '',
                    'category': ((n.get('game') or {}).get('name') or ''), 'language': (n.get('language') or '').lower()[:2] or None,
                    'views': int(n.get('viewCount') or 0), 'duration': float(n.get('durationSeconds') or 0),
                    'created_at': _ts(n.get('createdAt')), 'thumb': n.get('thumbnailURL'), 'signal': 'twitch_top'})
    return out


# ---------- YouTube ----------
def _ytdlp_json(args, timeout=120):
    p = proc.run([YTDLP, '--no-warnings', '-J', *args], capture_output=True, text=True, encoding='utf-8', timeout=timeout)
    if p.returncode or not p.stdout.strip():
        raise RuntimeError('YouTube no respondió: ' + (p.stderr or '')[-200:])
    return json.loads(p.stdout)


def youtube_list(kind, value, period='7d', first=12):
    if kind == 'youtube_channel':
        url = f'https://www.youtube.com/{value}/videos'
    else:
        url = f'https://www.youtube.com/results?search_query={quote(value)}&sp={YT_RECENT[period]}'
    d = _ytdlp_json(['--flat-playlist', '--playlist-end', str(first), url])
    return [e for e in d.get('entries') or [] if e.get('id') and (e.get('duration') or 0) >= 60]


def youtube_detail(video_id):
    d = _ytdlp_json(['--skip-download', f'https://www.youtube.com/watch?v={video_id}'])
    return parse_youtube(d)


def parse_youtube(d):
    window = replay_window(d.get('heatmap') or [], d.get('duration') or 0)
    return {'key': f"youtube:{d['id']}", 'platform': 'youtube', 'url': f"https://www.youtube.com/watch?v={d['id']}",
            'title': d.get('title') or '', 'creator': (d.get('uploader_id') or d.get('channel') or '').lstrip('@'),
            'creator_name': d.get('channel') or d.get('uploader') or '', 'category': (d.get('categories') or [''])[0],
            'language': (d.get('language') or '')[:2] or None, 'views': int(d.get('view_count') or 0),
            'duration': (window['end'] - window['start']) if window else float(d.get('duration') or 0),
            'created_at': d.get('timestamp'), 'thumb': f"https://i.ytimg.com/vi/{d['id']}/hqdefault.jpg",
            'signal': 'youtube_replayed' if window else 'youtube_views', 'window': window,
            'live': d.get('live_status') in ('is_live', 'is_upcoming')}


def replay_window(heatmap, duration, lead=10.0, tail=12.0, shortest=20.0, longest=50.0):
    """The stretch viewers replay most: the top heatmap marker grown over its
    neighbours that stay within 75 % of the peak, padded for setup and payoff.
    The intro (first 3 %) is ignored: it is high on every video."""
    rows = [h for h in heatmap if h.get('end_time') is not None and h['start_time'] >= 0.03 * (duration or 0)]
    if not rows or not duration:
        return None
    top = max(rows, key=lambda h: h['value'])
    if top['value'] <= 0:
        return None
    rows.sort(key=lambda h: h['start_time'])
    i = rows.index(top); lo = hi = i
    while lo > 0 and rows[lo - 1]['value'] >= 0.75 * top['value']: lo -= 1
    while hi < len(rows) - 1 and rows[hi + 1]['value'] >= 0.75 * top['value']: hi += 1
    peak = (top['start_time'] + top['end_time']) / 2
    start = max(0.0, rows[lo]['start_time'] - lead)
    end = min(float(duration), rows[hi]['end_time'] + tail)
    if end - start > longest:
        start, end = max(0.0, peak - longest * 0.45), min(float(duration), peak + longest * 0.55)
    if end - start < shortest:
        end = min(float(duration), start + shortest)
    return {'start': round(start, 2), 'end': round(end, 2), 'peak': round(peak, 2), 'strength': round(float(top['value']), 3)}


# ---------- other links ----------
def single_link(url):
    """Metadata for any yt-dlp supported clip link (TikTok, Instagram, X, Kick, Twitch clip, YouTube)."""
    d = _ytdlp_json(['--skip-download', '--no-playlist', url], timeout=90)
    host = (urlparse(url).hostname or '').replace('www.', '')
    platform = host.split('.')[0] if host else 'web'
    if 'youtu' in host:
        item = parse_youtube(d)
        if item['live']:
            raise ValueError('Es un directo: añádelo en Directos.')
        return item
    if d.get('live_status') == 'is_live' or d.get('is_live'):
        raise ValueError('Es un directo: añádelo en Directos.')
    return {'key': f"{platform}:{d.get('id')}", 'platform': platform, 'url': d.get('webpage_url') or url,
            'title': (d.get('title') or d.get('description') or '').strip()[:140], 'creator': (d.get('uploader_id') or d.get('uploader') or '').lstrip('@'),
            'creator_name': d.get('uploader') or d.get('channel') or '', 'category': '', 'language': None,
            'views': int(d.get('view_count') or 0), 'duration': float(d.get('duration') or 0),
            'created_at': d.get('timestamp'), 'thumb': d.get('thumbnail'), 'signal': 'manual_link'}


# ---------- hook ----------
def pick_hook(curve, hop, duration, lead=1.2, tail=1.6, skip_start=3.0):
    """The loudest, most changing instant becomes a 2-3 s cold open.
    None when the strongest moment is already in the opening seconds or the
    clip is too short for a reprise to make sense."""
    if duration < 8 or curve is None or len(curve) < 10:
        return None
    lo, hi = int(1.0 / hop), max(int(1.0 / hop) + 1, int((duration - 1.0) / hop))
    seg = curve[lo:hi]
    if not len(seg):
        return None
    idx = lo + int(max(range(len(seg)), key=lambda i: seg[i]))
    t = idx * hop
    if t < skip_start or float(curve[idx]) < 0.35:
        return None
    a, b = max(0.0, t - lead), min(duration, t + tail)
    return {'start': round(a, 2), 'end': round(b, 2), 'peak': round(t, 2), 'strength': round(float(curve[idx]), 3)}


GENERIC = re.compile(r'^(clip|clips?\s*\d*|lol+|xd+|w+|l+|omg|wtf|\W*|.* clip at \d+h\d+m\d+s)$', re.I)


def hook_text(item, speech, peak=None, limit=60):
    """A truthful hook: the clip's own title when it says something (viewers
    write Twitch clip titles), otherwise the line spoken at the peak."""
    title = ' '.join((item.get('title') or '').split())
    if item.get('platform') != 'youtube' and title and not GENERIC.match(title) and title.lower() != (item.get('creator') or '').lower():
        return title[:limit]
    near = sorted(speech or [], key=lambda s: abs(((s['start'] + s['end']) / 2) - (peak if peak is not None else 0)))
    for s in near:
        words = s['text'].split()
        if len(words) >= 3:
            line = ' '.join(words[:9])
            return (line if len(line) <= limit else line[:limit - 1] + '…')
    return title[:limit] if title else ''


def credit(item):
    who = item.get('creator_name') or item.get('creator') or 'creador'
    where = {'twitch': f"twitch.tv/{item.get('creator')}", 'youtube': 'YouTube'}.get(item.get('platform'), item.get('platform') or '')
    return f'@{who} · {where}'.strip(' ·')


def post_caption(item, hook):
    who = item.get('creator') or item.get('creator_name') or ''
    tags = ['#' + re.sub(r'\W+', '', item['category']).lower()] if item.get('category') else []
    platform = {'twitch': 'Twitch', 'youtube': 'YouTube'}.get(item.get('platform'), item.get('platform', ''))
    return ' '.join(x for x in [hook, f'🎥 Créditos: @{who} en {platform}' if who else '', ' '.join(tags + ['#clips'])] if x)
