"""«Descubrir»: watched sources, ranked candidates, the build queue and the
learning loop, mounted on the PeriodClips app (see studio.py, bottom).

Nothing is posted anywhere. Built clips land in the Panel as unapproved
drafts; approving, deleting, Watchlist and the audience numbers you record
after posting are what the ranking learns from.
"""
import json, threading, time, uuid, re, shutil, tempfile, traceback
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

import discover, learn, viral, draft_editor

S = None                      # the studio module
LOCK = threading.Lock()
SCAN = {'running': False, 'started': None, 'message': ''}
WAKE = threading.Event()
SIGNALS = {'twitch_top': 'Top clip de Twitch', 'youtube_replayed': 'Lo más repetido', 'youtube_views': 'Video en tendencia', 'manual_link': 'Enlace importado'}
DEFAULTS = {'auto': False, 'every_hours': 2, 'per_run': 3, 'period': '24h'}


def learning_path():
    return S.DATA / 'discover_learning.json'


def settings():
    return {**DEFAULTS, **(S.load_settings().get('discover') or {})}


def schema():
    with S.db() as c:
        c.executescript('''
CREATE TABLE IF NOT EXISTS watch_sources(id TEXT PRIMARY KEY,kind TEXT NOT NULL,value TEXT NOT NULL,label TEXT NOT NULL,language TEXT,
  created REAL NOT NULL,active INTEGER NOT NULL DEFAULT 1,last_run REAL,last_error TEXT,UNIQUE(kind,value));
CREATE TABLE IF NOT EXISTS discoveries(key TEXT PRIMARY KEY,source_id TEXT,found REAL NOT NULL,updated REAL NOT NULL,data TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'new',clip_id TEXT,error TEXT,auto INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS discoveries_status ON discoveries(status,found);
CREATE TABLE IF NOT EXISTS clip_results(clip_id TEXT PRIMARY KEY,platform TEXT,views INTEGER,likes INTEGER,shares INTEGER,comments INTEGER,updated REAL);
''')


# ---------- storing candidates ----------
def upsert(items, source_id=None):
    now = time.time(); added = 0
    with S.db() as c:
        for it in items:
            row = c.execute('SELECT data FROM discoveries WHERE key=?', (it['key'],)).fetchone()
            if row:
                old = json.loads(row['data']); old.update({k: v for k, v in it.items() if v not in (None, '')})
                c.execute('UPDATE discoveries SET data=?,updated=? WHERE key=?', (json.dumps(old, ensure_ascii=False), now, it['key']))
            else:
                c.execute('INSERT INTO discoveries(key,source_id,found,updated,data) VALUES(?,?,?,?,?)',
                          (it['key'], source_id, now, now, json.dumps(it, ensure_ascii=False))); added += 1
    return added


def ranked(limit=80, statuses=None):
    state = learn.load(learning_path()); now = time.time()
    with S.db() as c:
        q = 'SELECT * FROM discoveries'
        rows = [dict(r) for r in c.execute(q + (" WHERE status IN (%s)" % ','.join('?' * len(statuses)) if statuses else '') +
                                            ' ORDER BY found DESC LIMIT 400', statuses or ())]
    out = []
    for r in rows:
        item = json.loads(r.pop('data'))
        sc = learn.score(state, item, now)
        out.append({**item, **{k: r[k] for k in ('status', 'clip_id', 'error', 'found', 'auto', 'source_id')}, **sc,
                    'signal_label': SIGNALS.get(item.get('signal'), item.get('signal')),
                    'buildable': not (item.get('platform') == 'youtube' and not item.get('window'))})
    out.sort(key=lambda x: (not x['buildable'], -x['score']))   # ready-to-build first
    return out[:limit]


# ---------- scanning ----------
def scan_source(src, period):
    kind, value = src['kind'], src['value']
    if kind.startswith('twitch'):
        items = discover.twitch_clips(kind, value, period, first=20)
    else:
        entries = discover.youtube_list(kind, value, period if kind == 'youtube_search' else '7d', first=12)
        entries.sort(key=lambda e: -(e.get('view_count') or 0))
        items = []
        for e in entries[:5]:
            try:
                d = discover.youtube_detail(e['id'])
                if not d['live']: items.append(d)
            except Exception:
                continue
    lang = src.get('language')
    if lang:
        items = [i for i in items if not i.get('language') or i['language'] == lang]
    return items


def run_scan(auto=False):
    with LOCK:
        if SCAN['running']: return False
        SCAN.update(running=True, started=time.time(), message='Buscando…')
    try:
        cfg = settings(); total = 0
        with S.db() as c:
            sources = [dict(r) for r in c.execute('SELECT * FROM watch_sources WHERE active=1 ORDER BY created')]
        for src in sources:
            SCAN['message'] = f"Buscando en {src['label']}…"
            try:
                total += upsert(scan_source(src, cfg['period']), src['id'])
                err = None
            except Exception as e:
                err = str(e)[:200]
            with S.db() as c:
                c.execute('UPDATE watch_sources SET last_run=?,last_error=? WHERE id=?', (time.time(), err, src['id']))
        queued = 0
        if auto:
            for item in ranked(200, ['new']):
                if queued >= int(cfg['per_run']): break
                if item['buildable'] and item.get('duration', 0) >= 6:
                    queue(item['key'], auto=True); queued += 1
        SCAN['message'] = f'{total} nuevos' + (f' · {queued} en cola' if auto else '')
        return True
    finally:
        SCAN.update(running=False)


def scheduler():
    while not S.closing.is_set():
        cfg = settings()
        if cfg['auto']:
            last = S.load_settings().get('discover_last_auto') or 0
            if time.time() - last >= float(cfg['every_hours']) * 3600:
                state = S.load_settings(); state['discover_last_auto'] = time.time(); S.save_settings(state)
                try: run_scan(auto=True)
                except Exception: traceback.print_exc()
        S.closing.wait(60)


# ---------- building ----------
def queue(key, auto=False):
    with S.db() as c:
        row = c.execute('SELECT status FROM discoveries WHERE key=?', (key,)).fetchone()
        if not row: raise HTTPException(404, 'Ese contenido ya no está en la lista.')
        if row['status'] in ('queued', 'building', 'built'):
            raise HTTPException(409, 'Ya está en cola o creado.')
        c.execute("UPDATE discoveries SET status='queued',error=NULL,auto=? WHERE key=?", (1 if auto else 0, key))
    WAKE.set()


def builder():
    while not S.closing.is_set():
        with S.db() as c:
            row = c.execute("SELECT * FROM discoveries WHERE status='queued' ORDER BY auto, found LIMIT 1").fetchone()
        if not row:
            WAKE.wait(5); WAKE.clear(); continue
        with S.db() as c:
            c.execute("UPDATE discoveries SET status='building' WHERE key=?", (row['key'],))
        try:
            cid = build_one(dict(row))
            with S.db() as c:
                c.execute("UPDATE discoveries SET status='built',clip_id=? WHERE key=?", (cid, row['key']))
        except Exception as e:
            with S.db() as c:
                c.execute("UPDATE discoveries SET status='failed',error=? WHERE key=?", (str(e)[:300] or 'Error', row['key']))


def build_one(row):
    item = json.loads(row['data'])
    if item.get('platform') == 'youtube' and not item.get('window'):
        raise RuntimeError('Este video aún no tiene «lo más repetido»; añádelo en Directos para analizarlo completo.')
    state = learn.load(learning_path()); sc = learn.score(state, item, time.time())
    cid = uuid.uuid4().hex; sid = uuid.uuid4().hex
    dest = S.clips_dir() / f'{cid}.mp4'
    language = item.get('language') or 'auto'
    with tempfile.TemporaryDirectory(prefix='viral-', dir=S.MEDIA) as work:
        try:
            info = viral.build(item, work, dest, transcribe=S.transcribe_words, language=language if language in ('es', 'en') else 'auto')
            plan=info.pop('draft_plan',None)
            if plan:
                draft_editor.save_source(S,cid,Path(work)/'source.mp4',{**plan,'speech':info['speech']})
        except Exception:
            for suffix in ('.mp4', '.ass'): dest.with_suffix(suffix).unlink(missing_ok=True)
            raise
    speech = info.pop('speech')
    record = S.review_record(item['url'], bool(speech))
    record.update(clip_id=cid, transcript=info['transcript'], edit={'duration': info['duration'], 'cuts': len(info['cuts'])},
                  captions_source='asr', viral={**info, 'item': item, 'score': sc['score'], 'reasons': sc['reasons'],
                                                 'signal_label': SIGNALS.get(item.get('signal'))})
    dest.with_suffix('.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    with S.db() as c:
        c.execute('INSERT INTO sessions(id,url,created,status,note,language) VALUES(?,?,?,?,?,?)',
                  (sid, item['url'], time.time(), 'imported', 'Descubrir', language))
        c.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?)', (sid, item.get('title'), item.get('creator_name') or item.get('creator'), item['key'], time.time()))
        c.execute('INSERT INTO moments(id,session_id,created,path,start_chunk,start,end,score,text,reason,framing,beat) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                  (cid, sid, time.time(), S.clip_ref(dest), f"discover:{item['key']}", 0, info['duration'], None,
                   info['transcript'], 'Descubrir · revisar antes de publicar', info['layout'], 'viral'))
    return cid


# ---------- learning hooks (called by the clip routes) ----------
def viral_item(cid):
    try:
        with S.db() as c:
            r = c.execute('SELECT path FROM moments WHERE id=?', (cid,)).fetchone()
        if not r: return None
        return json.loads((S.DATA / r['path']).with_suffix('.json').read_text(encoding='utf-8')).get('viral', {}).get('item')
    except (OSError, ValueError):
        return None


def feedback(cid, verdict):
    item = viral_item(cid)
    if not item: return
    path = learning_path(); state = learn.load(path)
    learn.save(path, learn.review(state, item, verdict))


# ---------- API ----------
class SourceIn(BaseModel):
    text: str = Field(max_length=300)
    language: Literal['', 'es', 'en'] = ''


class ImportIn(BaseModel):
    url: str = Field(max_length=500)


class SettingsIn(BaseModel):
    auto: bool
    every_hours: float = Field(ge=1, le=24)
    per_run: int = Field(ge=1, le=10)
    period: Literal['24h', '7d', '30d']


class ResultIn(BaseModel):
    platform: Literal['tiktok', 'instagram', 'facebook', 'youtube', 'x', 'otra'] = 'tiktok'
    views: int = Field(ge=0, le=10**10)
    likes: int | None = Field(default=None, ge=0)
    shares: int | None = Field(default=None, ge=0)
    comments: int | None = Field(default=None, ge=0)


def setup(studio):
    global S
    S = studio
    schema()
    app = studio.app

    @app.get('/api/discover')
    def get_discover():
        with S.db() as c:
            sources = [dict(r) for r in c.execute('SELECT * FROM watch_sources ORDER BY created')]
            counts = dict(c.execute('SELECT status,count(*) FROM discoveries GROUP BY status').fetchall())
        return {'sources': sources, 'items': ranked(80, ['new', 'queued', 'building', 'built', 'failed']),
                'counts': counts, 'settings': settings(), 'scan': dict(SCAN),
                'learning': learn.summary(learn.load(learning_path()))}

    @app.post('/api/discover/sources', status_code=201)
    def add_source(body: SourceIn):
        try: parsed = discover.parse_source(body.text)
        except ValueError as e: raise HTTPException(422, str(e))
        ident = uuid.uuid4().hex
        try:
            with S.db() as c:
                c.execute('INSERT INTO watch_sources(id,kind,value,label,language,created) VALUES(?,?,?,?,?,?)',
                          (ident, parsed['kind'], parsed['value'], parsed['label'], body.language or None, time.time()))
        except S.sqlite3.IntegrityError:
            raise HTTPException(409, 'Ya vigilas esa fuente.')
        return {'id': ident, **parsed}

    @app.delete('/api/discover/sources/{ident}')
    def remove_source(ident: str):
        with S.db() as c:
            if not c.execute('DELETE FROM watch_sources WHERE id=?', (ident,)).rowcount: raise HTTPException(404)
            c.execute("DELETE FROM discoveries WHERE source_id=? AND status IN ('new','failed')", (ident,))
        return {'ok': True}

    @app.post('/api/discover/scan', status_code=202)
    def scan_now():
        if SCAN['running']: raise HTTPException(409, 'Ya se está buscando.')
        with S.db() as c:
            if not c.execute('SELECT 1 FROM watch_sources WHERE active=1').fetchone():
                raise HTTPException(422, 'Añade primero un canal, una categoría o una búsqueda.')
        threading.Thread(target=run_scan, daemon=True, name='discover-scan').start()
        return {'ok': True}

    @app.post('/api/discover/import', status_code=202)
    def import_link(body: ImportIn):
        url = body.url.strip()
        if not re.match(r'^https://[^/@\s]+/\S+$', url): raise HTTPException(422, 'Pega un enlace https completo.')
        try: item = discover.single_link(url)
        except ValueError as e: raise HTTPException(422, str(e))
        except Exception: raise HTTPException(422, 'No se pudo leer ese enlace.')
        upsert([item]); queue(item['key'])
        return {'key': item['key']}

    @app.post('/api/discover/item/build', status_code=202)
    def build_item(body: dict):
        queue(str(body.get('key', ''))[:200]); return {'ok': True}

    @app.post('/api/discover/item/dismiss')
    def dismiss_item(body: dict):
        with S.db() as c:
            if not c.execute("UPDATE discoveries SET status='dismissed' WHERE key=? AND status IN ('new','failed')",
                             (str(body.get('key', ''))[:200],)).rowcount:
                raise HTTPException(409, 'No se puede descartar en su estado actual.')
        return {'ok': True}

    @app.put('/api/discover/settings')
    def put_settings(body: SettingsIn):
        state = S.load_settings(); state['discover'] = body.model_dump(); S.save_settings(state)
        return settings()

    @app.put('/api/clip/{cid}/results')
    def clip_results(cid: str, body: ResultIn):
        if not re.fullmatch('[a-f0-9]{32}', cid): raise HTTPException(404)
        with S.db() as c:
            if not c.execute('SELECT 1 FROM moments WHERE id=?', (cid,)).fetchone(): raise HTTPException(404, 'Clip no encontrado')
            c.execute('INSERT OR REPLACE INTO clip_results VALUES(?,?,?,?,?,?,?)',
                      (cid, body.platform, body.views, body.likes, body.shares, body.comments, time.time()))
        item = viral_item(cid); weight = None
        if item:
            path = learning_path(); state = learn.load(path)
            state, weight = learn.result(state, item, body.views, cid); learn.save(path, state)
        return {'ok': True, 'learned': item is not None, 'weight': weight}

    @app.get('/api/clip/{cid}/results')
    def get_results(cid: str):
        with S.db() as c:
            r = c.execute('SELECT * FROM clip_results WHERE clip_id=?', (cid,)).fetchone()
        return dict(r) if r else {}


def start_workers():
    for name, fn in (('discover-builder', builder), ('discover-scheduler', scheduler)):
        threading.Thread(target=fn, daemon=True, name=name).start()
