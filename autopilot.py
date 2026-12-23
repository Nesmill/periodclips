"""Automatic 2-hour windows for live recordings.

Every live recording keeps its footage in consecutive 2-hour batches. When a
window closes, a separate windowless process (tools/autopilot_run.py) picks the
best moment, renders one short, publishes it to the destinations routed for the
content type (game / other), and removes the raw window when nothing was usable.
Published windows keep their raw footage `keep_hours` so a clip can be re-cut.
Off by default; enable it and set the routes in settings (autopilot.routes).
"""
import json, os, sys, threading, time
from pathlib import Path

import proc

DEFAULT = {
    'enabled': False,
    'window_minutes': 120,
    'keep_hours': 24,
    'mode': 'now',
    'routes': {
        # e.g. 'game': [{'provider': 'zernio', 'account_id': '<id>', 'label': 'Instagram · @you'}]
        'game': [],
        'other': [],
    },
    'tiktok': {'privacy_level': 'PUBLIC_TO_EVERYONE', 'allow_comment': True, 'allow_duet': False, 'allow_stitch': False, 'consent': True},
    'game_words': ['gta', 'game', 'gaming', 'juego', 'jugando', 'playing', 'fortnite', 'minecraft', 'valorant', 'warzone',
                   'call of duty', 'fifa', 'fc 26', 'roblox', 'league of legends', 'cs2', 'counter-strike', 'rust', 'gameplay', 'modo historia'],
}
TICK = 30
studio = None
running = {}          # batch_id -> Popen


def settings():
    cfg = json.loads(json.dumps(DEFAULT))
    saved = studio.load_settings().get('autopilot') or {}
    for k, v in saved.items():
        cfg[k] = v
    return cfg


def schema():
    with studio.db() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS autopilot_windows(batch_id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
                     created REAL NOT NULL, status TEXT NOT NULL, kind TEXT, clip_id TEXT, note TEXT DEFAULT '',
                     updated REAL, raw_deleted INTEGER DEFAULT 0)''')


RETRY_HOURS = 24
_last_retry = 0.0


def schema_retry():
    with studio.db() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS autopilot_retry(clip_id TEXT NOT NULL, account_id TEXT NOT NULL, label TEXT,
                     body TEXT NOT NULL, created REAL NOT NULL, attempts INTEGER DEFAULT 0, status TEXT DEFAULT 'pending',
                     note TEXT DEFAULT '', PRIMARY KEY(clip_id, account_id))''')


def queue_retry(cid, dest, body, note=''):
    with studio.db() as c:
        c.execute('''INSERT OR REPLACE INTO autopilot_retry(clip_id,account_id,label,body,created,status,note)
                     VALUES(?,?,?,?,?,'pending',?)''', (cid, dest['account_id'], dest.get('label'), json.dumps(body), time.time(), note[:300]))


def active_accounts():
    import httpx
    r = httpx.get('http://127.0.0.1:8765/api/social/zernio/accounts', timeout=60)
    r.raise_for_status()
    return {a['id'] for a in r.json().get('accounts', [])}


def retry_pending():
    """Posts that failed because an account was disconnected go out once it is back (max 24 h)."""
    global _last_retry
    if time.time() - _last_retry < 300:
        return
    _last_retry = time.time()
    with studio.db() as c:
        c.execute("UPDATE autopilot_retry SET status='expired' WHERE status='pending' AND created<?", (time.time() - RETRY_HOURS * 3600,))
        rows = [dict(r) for r in c.execute("SELECT * FROM autopilot_retry WHERE status='pending' ORDER BY created")]
    if not rows:
        return
    import httpx
    live = active_accounts()
    for r in rows:
        if r['account_id'] not in live:
            continue
        with studio.db() as c:
            c.execute('UPDATE autopilot_retry SET attempts=attempts+1 WHERE clip_id=? AND account_id=?', (r['clip_id'], r['account_id']))
        try:
            resp = httpx.post(f"http://127.0.0.1:8765/api/clip/{r['clip_id']}/social", json=json.loads(r['body']),
                              headers={'Origin': 'http://127.0.0.1:8765'}, timeout=320)
            ok = resp.status_code < 300
            note = 'ok' if ok else f'{resp.status_code}: {resp.text[:200]}'
        except Exception as e:
            ok, note = False, f'sin confirmar: {e!r}'[:200]
        status = 'sent' if ok else ('unconfirmed' if note.startswith('sin confirmar') else 'pending')
        if not ok and r['attempts'] + 1 >= 3:
            status = 'failed'
        with studio.db() as c:
            c.execute('UPDATE autopilot_retry SET status=?, note=? WHERE clip_id=? AND account_id=?', (status, note, r['clip_id'], r['account_id']))


def set_window(bid, **fields):
    fields['updated'] = time.time()
    keys = ', '.join(f'{k}=?' for k in fields)
    with studio.db() as c:
        c.execute(f'UPDATE autopilot_windows SET {keys} WHERE batch_id=?', (*fields.values(), bid))


def open_windows(cfg):
    """Every live (non-VOD) recording always has a collecting window."""
    with studio.db() as c:
        sessions = [dict(r) for r in c.execute(f"SELECT id,vod FROM sessions WHERE status IN {studio.ACTIVE} AND NOT EXISTS (SELECT 1 FROM pc_jobs WHERE sid=sessions.id)")]
        busy = {r['session_id'] for r in c.execute("SELECT session_id FROM batches WHERE status='collecting'")}
        mine = {r['batch_id'] for r in c.execute('SELECT batch_id FROM autopilot_windows')}
        collecting = [dict(r) for r in c.execute("SELECT id,session_id,created FROM batches WHERE status='collecting' AND NOT EXISTS (SELECT 1 FROM pc_jobs WHERE sid=batches.session_id)")]
    for b in collecting:
        # A window the user started by hand on a live recording also counts.
        if b['id'] not in mine and not any(s['id'] == b['session_id'] and s['vod'] for s in sessions):
            with studio.db() as c:
                c.execute("INSERT OR IGNORE INTO autopilot_windows(batch_id,session_id,created,status,updated) VALUES(?,?,?,'collecting',?)",
                          (b['id'], b['session_id'], b['created'], time.time()))
    for s in sessions:
        if s['vod'] or s['id'] in busy:
            continue
        try:
            bid = studio.create_batch(s['id'], cfg['window_minutes'])
        except Exception as e:
            studio.event(s['id'], 'error', 'Automático: no se pudo abrir la ventana de 2 h: ' + str(e)[:160]); continue
        with studio.db() as c:
            c.execute("INSERT OR IGNORE INTO autopilot_windows(batch_id,session_id,created,status,updated) VALUES(?,?,?,'collecting',?)",
                      (bid, s['id'], time.time(), time.time()))
        studio.event(s['id'], 'review', f"Automático: guardando la próxima ventana de {cfg['window_minutes'] // 60} h para publicar un clip")


def launch_ready():
    for bid, p in list(running.items()):
        if p.poll() is not None:
            running.pop(bid)
    with studio.db() as c:
        ready = [r['batch_id'] for r in c.execute('''SELECT w.batch_id FROM autopilot_windows w JOIN batches b ON b.id=w.batch_id
                     WHERE w.status='collecting' AND b.status='ready' ORDER BY b.created''')]
        stuck = [r['batch_id'] for r in c.execute("SELECT batch_id FROM autopilot_windows WHERE status='processing' AND updated<?",
                                                  (time.time() - 3 * 3600,))]
    for bid in stuck:
        if bid not in running:
            set_window(bid, status='error', note='El proceso automático no terminó.')
    if running or not ready:
        return            # one window at a time: rendering shares the CPU with live capture
    bid = ready[0]
    set_window(bid, status='processing', note='Buscando el mejor momento…')
    log = open(studio.DATA / 'autopilot.log', 'a', encoding='utf-8')
    py = Path(sys.executable)
    py = py.with_name('python.exe') if py.name.lower() == 'pythonw.exe' else py
    running[bid] = proc.popen([str(py), '-X', 'utf8', str(studio.ROOT / 'tools' / 'autopilot_run.py'), bid],
                              cwd=str(studio.ROOT), stdout=log, stderr=log,
                              creationflags=proc.NO_WINDOW | getattr(__import__('subprocess'), 'BELOW_NORMAL_PRIORITY_CLASS', 0))


def expire(cfg):
    """Raw footage of finished windows goes after keep_hours (empty windows are removed at once)."""
    with studio.db() as c:
        old = [r['batch_id'] for r in c.execute('''SELECT batch_id FROM autopilot_windows WHERE raw_deleted=0
                   AND status IN ('published','partial','error','ready_draft') AND updated<?''', (time.time() - cfg['keep_hours'] * 3600,))]
    for bid in old:
        remove_raw(bid)


def close_orphans():
    """A collecting window whose batch no longer exists can never finish; close it instead of showing it forever."""
    with studio.db() as c:
        c.execute("""UPDATE autopilot_windows SET status='empty',raw_deleted=1,note='La grabación terminó sin guardar material.',updated=?
                     WHERE status='collecting' AND batch_id NOT IN (SELECT id FROM batches)""", (time.time(),))


def remove_raw(bid):
    import shutil
    with studio.BATCH_LOCK, studio.db() as c:
        shutil.rmtree(studio.batch_dir(bid), ignore_errors=True)
        c.execute('DELETE FROM batch_chunks WHERE batch_id=?', (bid,))
        c.execute('DELETE FROM batches WHERE id=?', (bid,))
        c.execute('UPDATE autopilot_windows SET raw_deleted=1, updated=? WHERE batch_id=?', (time.time(), bid))


def worker():
    studio.closing.wait(25)   # let lifespan resume captures first
    while not studio.closing.is_set():
        try:
            cfg = settings()
            close_orphans()
            if cfg['enabled']:
                open_windows(cfg)
                launch_ready()
            expire(cfg)
            retry_pending()
        except Exception as e:
            try:
                (studio.DATA / 'autopilot.log').open('a', encoding='utf-8').write(f'{time.ctime()} worker: {e!r}\n')
            except OSError:
                pass
        studio.closing.wait(TICK)


def setup(s):
    global studio
    studio = s
    schema()
    schema_retry()
    from fastapi import Request, HTTPException

    @s.app.get('/api/autopilot')
    def autopilot_status():
        with s.db() as c:
            rows = [dict(r) for r in c.execute('''SELECT w.*, b.seconds, b.target_seconds, src.title, src.channel FROM autopilot_windows w
                        LEFT JOIN batches b ON b.id=w.batch_id LEFT JOIN sources src ON src.session_id=w.session_id
                        ORDER BY w.created DESC LIMIT 40''')]
        with s.db() as c:
            pending = [dict(r) for r in c.execute("SELECT clip_id,account_id,label,status,note,created FROM autopilot_retry ORDER BY created DESC LIMIT 20")]
        try:
            live = active_accounts()
            cfg = settings()
            down = sorted({d['label'] for k in cfg['routes'] for d in cfg['routes'][k] if d['account_id'] not in live})
        except Exception:
            down = []
        return {'settings': settings(), 'windows': rows, 'retry': pending, 'disconnected': down}

    @s.app.put('/api/autopilot')
    async def autopilot_update(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(422)
        state = s.load_settings()
        cur = state.get('autopilot') or {}
        if 'enabled' in body:
            cur['enabled'] = bool(body['enabled'])
        if 'window_minutes' in body:
            m = int(body['window_minutes'])
            if not 30 <= m <= 180:
                raise HTTPException(422, 'La ventana debe durar entre 30 y 180 minutos.')
            cur['window_minutes'] = m
        state['autopilot'] = cur
        s.save_settings(state)
        return autopilot_status()

    # Only the real engine (studio.py run as a script) automates; tests and fixtures import it.
    if s.__name__ == '__main__' and os.environ.get('PERIODCLIPS_AUTOPILOT', '1') != '0':
        threading.Thread(target=worker, name='autopilot', daemon=True).start()
