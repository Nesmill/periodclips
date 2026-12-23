"""Producciones: a staged, visual production desk that a person and an agent share.

A production moves through six stages (idea, guion, mundo, storyboard, tomas,
montaje). An agent harness works through the MCP endpoint in director_mcp.py;
the person works in the browser. Both edit the same items, and three rules are
enforced here rather than left to the agent:
  * a stage with a stop on must be approved by the person before later work starts;
  * approved work and paused productions cannot be changed by the agent;
  * nothing is generated with paid credits unless the person approves that render,
    or it fits in the credit budget the person set for the production.
"""
import json, logging, re, shutil, tempfile, threading, time, uuid
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

import atelier, proc

STAGES = ['idea', 'guion', 'mundo', 'storyboard', 'tomas', 'montaje']
KIND_STAGE = {'brief': 'idea', 'scene': 'guion', 'character': 'mundo', 'location': 'mundo', 'prop': 'mundo',
              'shot': 'storyboard', 'audio': 'montaje', 'cut': 'montaje'}
FIELDS = {'title', 'text', 'place', 'time', 'dialogue', 'speaker', 'voice', 'prompt', 'motion', 'camera', 'duration', 'refs', 'role', 'sources'}
SIZES = {'16:9': (1920, 1080), '9:16': (1080, 1920), '1:1': (1080, 1080), '4:5': (1080, 1350), '21:9': (1920, 822)}
MAX_UPLOAD = 400 * 1024 ** 2

FORMATS = {
    'corto': dict(label='Cortometraje', aspect='16:9', brief=['Premisa', 'Tono y estilo visual', 'Final'],
                  guide='Cinematic short. One change the audience can see from first to last shot. 6-14 shots of 3-8 s; vary shot size; '
                        'keep screen direction. Dialogue on screen beats narration.'),
    'anime': dict(label='Serie anime', aspect='16:9', brief=['Premisa del episodio', 'Estilo de dibujo', 'Gancho para el próximo episodio'],
                  guide='Animated episode. Lock character sheets first and pass them as references in every shot. Open on the hook, end on an '
                        'unresolved question. Describe line, colour and light once in the style and reuse it word for word.'),
    'anuncio': dict(label='Anuncio', aspect='9:16', brief=['Producto y oferta', 'Público', 'Llamada a la acción'],
                    guide='Ad, 15-30 s. Shot 1 is the hook in the first 2 s. Then problem, product in use, proof, call to action. Only use claims, '
                          'prices and results the person gave you; never invent reviews or numbers.'),
    'historia': dict(label='Historia', aspect='9:16', brief=['Tema y época', 'Pregunta que engancha', 'Fuentes'],
                     guide='Factual history video, 45-90 s. Research first and put a source for every date, number and quote in the "sources" field of its '
                           'scene. Mark reconstruction as reconstruction. Clothing, weapons and architecture must fit the period and place.'),
    'explicador': dict(label='Explicador', aspect='16:9', brief=['Qué debe entender la gente', 'Público', 'Ejemplo central'],
                       guide='Explainer. One idea per scene, a concrete example before the abstract rule, narration in "dialogue".'),
    'libre': dict(label='Libre', aspect='9:16', brief=['Idea'], guide='Follow the brief.'),
}

lock = threading.RLock()
cutting = threading.Lock()
wake = threading.Condition()
s = None


def need(ok, msg='Solicitud no válida', code=422):
    if not ok:
        raise HTTPException(code, msg)


def ident():
    return uuid.uuid4().hex


def folder(pid):
    d = s.MEDIA / 'producciones' / pid
    d.mkdir(parents=True, exist_ok=True)
    return d


def clean(v, limit=6000):
    return str(v if v is not None else '').replace('\x00', '').strip()[:limit]


# ---------- store ----------
def schema():
    with s.db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS pd_projects(id TEXT PRIMARY KEY,title TEXT,format TEXT,aspect TEXT,style TEXT DEFAULT '',budget REAL DEFAULT 0,
            spent REAL DEFAULT 0,stages TEXT,gates TEXT,paused INTEGER DEFAULT 0,doing TEXT DEFAULT '',agent TEXT DEFAULT '',agent_seen REAL DEFAULT 0,
            created REAL,updated REAL);
        CREATE TABLE IF NOT EXISTS pd_items(id TEXT PRIMARY KEY,pid TEXT,kind TEXT,pos REAL,data TEXT,states TEXT DEFAULT '{}',by TEXT,updated REAL);
        CREATE INDEX IF NOT EXISTS pd_items_pid ON pd_items(pid,kind,pos);
        CREATE TABLE IF NOT EXISTS pd_takes(id TEXT PRIMARY KEY,pid TEXT,item TEXT,kind TEXT,file TEXT,state TEXT,model TEXT DEFAULT '',prompt TEXT DEFAULT '',
            args TEXT DEFAULT '',credits REAL DEFAULT 0,remote TEXT,note TEXT DEFAULT '',chosen INTEGER DEFAULT 0,by TEXT,seconds REAL DEFAULT 0,created REAL);
        CREATE INDEX IF NOT EXISTS pd_takes_pid ON pd_takes(pid,item);
        CREATE TABLE IF NOT EXISTS pd_feed(id INTEGER PRIMARY KEY AUTOINCREMENT,pid TEXT,ts REAL,who TEXT,kind TEXT,text TEXT,item TEXT);
        CREATE INDEX IF NOT EXISTS pd_feed_pid ON pd_feed(pid,id);''')


def feed(pid, who, kind, text, item=None):
    with s.db() as c:
        c.execute('INSERT INTO pd_feed(pid,ts,who,kind,text,item) VALUES(?,?,?,?,?,?)', (pid, time.time(), who, kind, clean(text, 1500), item))
        c.execute('UPDATE pd_projects SET updated=? WHERE id=?', (time.time(), pid))
    with wake:
        wake.notify_all()


def project(pid):
    with s.db() as c:
        r = c.execute('SELECT * FROM pd_projects WHERE id=?', (str(pid),)).fetchone()
    need(r, 'No existe esa producción.', 404)
    p = dict(r); p['stages'] = json.loads(p['stages']); p['gates'] = json.loads(p['gates'])
    return p


def item(iid):
    with s.db() as c:
        r = c.execute('SELECT * FROM pd_items WHERE id=?', (str(iid),)).fetchone()
    need(r, 'No existe ese elemento.', 404)
    d = dict(r); d['data'] = json.loads(d['data']); d['states'] = json.loads(d['states'])
    return d


def take(tid):
    with s.db() as c:
        r = c.execute('SELECT * FROM pd_takes WHERE id=?', (str(tid),)).fetchone()
    need(r, 'No existe esa toma.', 404)
    return dict(r)


def set_stage(pid, stage, value):
    with lock:
        p = project(pid)
        if p['stages'][stage] == value:
            return
        p['stages'][stage] = value
        with s.db() as c:
            c.execute('UPDATE pd_projects SET stages=?,updated=? WHERE id=?', (json.dumps(p['stages']), time.time(), pid))


def current_stage(p):
    """Where the work is now: the furthest stage touched, or the next one when that is approved."""
    waiting = next((x for x in STAGES if p['stages'][x] in ('review', 'changes')), None)
    if waiting: return waiting
    last = max((i for i, x in enumerate(STAGES) if p['stages'][x] != 'open'), default=0)
    return STAGES[min(last + (p['stages'][STAGES[last]] == 'approved'), len(STAGES) - 1)]


def check_agent(p, stage):
    """Rules the agent cannot talk its way around."""
    need(not p['paused'], 'La persona pausó esta producción. Espera con wait_for_user.', 409)
    for before in STAGES[:STAGES.index(stage)]:
        need(not (p['gates'].get(before) and p['stages'][before] != 'approved'),
             f'La etapa "{before}" necesita la aprobación de la persona antes de trabajar en "{stage}". Usa request_review y wait_for_user.', 409)
    need(p['stages'][stage] != 'approved', f'La etapa "{stage}" ya está aprobada. Pide a la persona que la reabra.', 409)


def create(title, fmt='libre', aspect=None, brief=None, style='', who='user', agent=''):
    need(fmt in FORMATS, 'Formato desconocido.')
    title = clean(title, 120); need(title, 'Ponle un título.')
    aspect = aspect or FORMATS[fmt]['aspect']; need(aspect in SIZES, 'Proporción no admitida.')
    pid = ident(); now = time.time(); brief = brief if isinstance(brief, dict) else {}
    with s.db() as c:
        c.execute('INSERT INTO pd_projects(id,title,format,aspect,style,stages,gates,agent,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)',
                  (pid, title, fmt, aspect, clean(style, 2000), json.dumps({x: 'open' for x in STAGES}),
                   json.dumps({x: x in ('guion', 'mundo', 'storyboard', 'tomas') for x in STAGES}), clean(agent, 60), now, now))
        for i, name in enumerate(list(dict.fromkeys([*FORMATS[fmt]['brief'], *map(str, brief)]))):
            c.execute('INSERT INTO pd_items(id,pid,kind,pos,data,by,updated) VALUES(?,?,?,?,?,?,?)',
                      (ident(), pid, 'brief', i + 1, json.dumps({'title': name[:80], 'text': clean(brief.get(name))}, ensure_ascii=False), who, now))
    feed(pid, who, 'nuevo', f'Producción creada: {title}')
    return pid


def tidy(kind, raw, old=None):
    data = dict(old or {})
    for k, v in raw.items():
        if k not in FIELDS:
            continue
        if k == 'duration':
            try: v = round(min(60.0, max(0.5, float(v))), 2)
            except (TypeError, ValueError): need(False, 'Duración no válida.')
        elif k in ('refs', 'sources'):
            v = [clean(x, 600) for x in v][:12] if isinstance(v, list) else [clean(v, 600)] if v else []
        else:
            v = clean(v, 200 if k in ('title', 'role', 'speaker', 'place', 'time') else 6000)
        data[k] = v
    if kind == 'shot':
        data.setdefault('duration', 4.0)
    if kind == 'audio' and data.get('role') not in ('music', 'voice'):
        data['role'] = 'music'
    return data


def write(pid, entries, who='user'):
    """Create or update items. Returns the ids in order."""
    need(isinstance(entries, list) and 0 < len(entries) <= 60, 'Envía entre 1 y 60 elementos.')
    p = project(pid); out = []; touched = {}
    with lock:
        plan = []
        for e in entries:
            need(isinstance(e, dict))
            old = item(e['id']) if e.get('id') else None
            need(not old or old['pid'] == pid, 'Ese elemento es de otra producción.')
            kind = old['kind'] if old else e.get('kind')
            need(kind in KIND_STAGE and kind != 'cut', 'Tipo desconocido: usa brief, scene, character, location, prop, shot o audio.')
            stage = 'tomas' if old and kind == 'shot' and set(e) <= {'id', 'motion'} else KIND_STAGE[kind]
            if who != 'user':
                check_agent(p, stage)
                need(not old or old['states'].get(stage) != 'approved', f'"{old and old["data"].get("title")}" ya está aprobado por la persona.', 409)
            data = tidy(kind, e, old['data'] if old else None)
            need(old or data.get('title') or data.get('text'), 'Cada elemento necesita título o texto.')
            plan.append((old, kind, stage, data, e))
        with s.db() as c:
            for old, kind, stage, data, e in plan:
                now = time.time(); body = json.dumps(data, ensure_ascii=False)
                if old:
                    states = dict(old['states'])
                    if who != 'user' and states.get(stage) == 'changes': states[stage] = 'review'
                    pos = float(e['pos']) if isinstance(e.get('pos'), (int, float)) else old['pos']
                    c.execute('UPDATE pd_items SET data=?,states=?,pos=?,by=?,updated=? WHERE id=?', (body, json.dumps(states), pos, who, now, old['id'])); iid = old['id']
                else:
                    iid = ident()
                    last = c.execute('SELECT max(pos) FROM pd_items WHERE pid=? AND kind=?', (pid, kind)).fetchone()[0] or 0
                    pos = float(e['pos']) if isinstance(e.get('pos'), (int, float)) else last + 1
                    c.execute('INSERT INTO pd_items(id,pid,kind,pos,data,by,updated) VALUES(?,?,?,?,?,?,?)', (iid, pid, kind, pos, body, who, now))
                out.append(iid); touched.setdefault((stage, bool(old)), []).append((iid, data.get('title') or data.get('text', '')[:50]))
    for (stage, old), rows in touched.items():
        if project(pid)['stages'][stage] in ('open', 'changes') and who != 'user': set_stage(pid, stage, 'working')
        names = ', '.join(n for _, n in rows[:4]) + (f' y {len(rows) - 4} más' if len(rows) > 4 else '')
        feed(pid, who, 'edita' if old else 'crea', ('Actualizó: ' if old else 'Añadió: ') + names, rows[0][0])
    return out


def remove(iid, who='user'):
    it = item(iid); p = project(it['pid'])
    if who != 'user':
        check_agent(p, KIND_STAGE[it['kind']])
        need(it['states'].get(KIND_STAGE[it['kind']]) != 'approved', 'Ese elemento está aprobado.', 409)
    with s.db() as c:
        need(not c.execute("SELECT 1 FROM pd_takes WHERE item=? AND state IN ('sending','running')", (iid,)).fetchone(), 'Espera a que termine su generación.', 409)
        files = [r[0] for r in c.execute('SELECT file FROM pd_takes WHERE item=? AND file IS NOT NULL', (iid,))]
        c.execute('DELETE FROM pd_takes WHERE item=?', (iid,)); c.execute('DELETE FROM pd_items WHERE id=?', (iid,))
    for f in files: (folder(it['pid']) / f).unlink(missing_ok=True)
    feed(it['pid'], who, 'quita', 'Quitó: ' + (it['data'].get('title') or it['kind']))


def reorder(pid, ids):
    with s.db() as c:
        for i, iid in enumerate(ids):
            c.execute('UPDATE pd_items SET pos=?,updated=? WHERE id=? AND pid=?', (i + 1, time.time(), iid, pid))
    feed(pid, 'user', 'orden', 'Cambió el orden de los planos')


def request_review(pid, stage, note='', who='agent'):
    need(stage in STAGES); p = project(pid)
    if who != 'user': check_agent(p, stage)
    set_stage(pid, stage, 'review')
    feed(pid, who, 'revisar', note or f'"{stage}" listo para revisar')


def decide(pid, body):
    """The person approves, asks for changes or reopens: a whole stage or one item."""
    p = project(pid); stage = body.get('stage'); verdict = body.get('verdict'); note = clean(body.get('note'), 1500)
    need(stage in STAGES and verdict in ('approved', 'changes', 'open'))
    need(verdict != 'changes' or note, 'Escribe qué quieres cambiar.')
    word = {'approved': 'Aprobó', 'changes': 'Pidió cambios en', 'open': 'Reabrió'}[verdict]
    if body.get('item'):
        it = item(body['item']); need(it['pid'] == pid)
        it['states'][stage] = verdict
        with s.db() as c: c.execute('UPDATE pd_items SET states=?,updated=? WHERE id=?', (json.dumps(it['states']), time.time(), it['id']))
        if verdict == 'changes': set_stage(pid, stage, 'changes')
        elif verdict == 'open' and p['stages'][stage] == 'approved': set_stage(pid, stage, 'open')
        feed(pid, 'user', verdict, f"{word} «{it['data'].get('title') or it['kind']}»" + (f': {note}' if note else ''), it['id'])
    else:
        set_stage(pid, stage, verdict)
        feed(pid, 'user', verdict, f'{word} la etapa "{stage}"' + (f': {note}' if note else ''))


# ---------- media ----------
def media_info(path):
    r = proc.run([s.PROBE, '-v', 'error', '-show_entries', 'format=duration:stream=codec_type', '-of', 'json', str(path)], capture_output=True, text=True, timeout=30)
    d = json.loads(r.stdout or '{}')
    kinds = {x['codec_type'] for x in d.get('streams', [])}
    try: seconds = float(d.get('format', {}).get('duration') or 0)
    except ValueError: seconds = 0
    return kinds, seconds


def ingest(src, pid):
    """Decode anything supplied by a person, an agent or a provider into one safe local format."""
    src = Path(src); need(src.is_file(), 'No existe ese archivo.')
    need(src.stat().st_size <= MAX_UPLOAD, 'Máximo 400 MB por archivo.')
    with src.open('rb') as f: head = f.read(16)
    image = head.startswith((b'\xff\xd8\xff', b'\x89PNG')) or (head[:4] == b'RIFF' and head[8:12] == b'WEBP')
    safe = ['-protocol_whitelist', 'file,pipe', '-format_whitelist', 'mov,matroska,webm,jpeg_pipe,png_pipe,webp_pipe,image2,wav,mp3,ogg,flac,aac']
    base = [s.FFMPEG, '-nostdin', '-v', 'error', '-y', *safe]
    kinds, seconds = ({'video'}, 0) if image else media_info(src)
    need(kinds & {'video', 'audio'}, 'Usa imagen, video o audio.')
    kind = 'image' if image else 'video' if 'video' in kinds else 'audio'
    out = folder(pid) / (ident() + {'image': '.jpg', 'video': '.mp4', 'audio': '.m4a'}[kind])
    shrink = "scale='min(1920,iw)':'min(1920,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1"
    if kind == 'image': cmd = [*base, '-i', str(src), '-frames:v', '1', '-vf', shrink, '-q:v', '2', str(out)]
    elif kind == 'audio': cmd = [*base, '-i', str(src), '-map', '0:a:0', '-vn', '-ac', '2', '-ar', '48000', '-c:a', 'aac', '-b:a', '192k', str(out)]
    else:
        silent = 'audio' not in kinds
        cmd = [*base, '-i', str(src), *(['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo'] if silent else []), '-map', '0:v:0', '-map', '1:a:0' if silent else '0:a:0',
               *(['-shortest'] if silent else []), '-vf', shrink, '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p',
               '-c:a', 'aac', '-ar', '48000', '-ac', '2', '-movflags', '+faststart', str(out)]
    r = proc.run(cmd, capture_output=True, text=True, timeout=900)
    if r.returncode or not out.is_file() or not out.stat().st_size:
        out.unlink(missing_ok=True); logging.warning('director ingest: %s', (r.stderr or '')[-300:]); need(False, 'No se pudo leer ese archivo.')
    return kind, out.name, (media_info(out)[1] if kind != 'image' else 0)


def take_stage(it, kind):
    return 'tomas' if it['kind'] == 'shot' and kind == 'video' else KIND_STAGE[it['kind']]


def choose(tid, who='user'):
    t = take(tid); need(t['state'] == 'ready', 'Esa toma no está lista.')
    with s.db() as c:
        c.execute('UPDATE pd_takes SET chosen=0 WHERE item=? AND kind=?', (t['item'], t['kind']))
        c.execute('UPDATE pd_takes SET chosen=1 WHERE id=?', (tid,))
    if who == 'user': feed(t['pid'], who, 'elige', 'Eligió otra toma', t['item'])


def attach(iid, src, note='', who='user'):
    it = item(iid); p = project(it['pid'])
    kind, name, seconds = ingest(src, it['pid'])
    stage = take_stage(it, kind)
    if who != 'user':
        try:
            check_agent(p, stage); need(it['states'].get(stage) != 'approved', 'Ese elemento está aprobado.', 409)
        except HTTPException:
            (folder(it['pid']) / name).unlink(missing_ok=True); raise
    tid = ident()
    with s.db() as c:
        c.execute("INSERT INTO pd_takes(id,pid,item,kind,file,state,note,by,seconds,created) VALUES(?,?,?,?,?,'ready',?,?,?,?)",
                  (tid, it['pid'], iid, kind, name, clean(note, 300), who, seconds, time.time()))
    choose(tid, 'app')
    if who != 'user':
        if it['states'].get(stage) == 'changes':
            it['states'][stage] = 'review'
            with s.db() as c: c.execute('UPDATE pd_items SET states=? WHERE id=?', (json.dumps(it['states']), iid))
        if p['stages'][stage] in ('open', 'changes'): set_stage(it['pid'], stage, 'working')
    feed(it['pid'], who, 'media', {'image': 'Imagen', 'video': 'Video', 'audio': 'Audio'}[kind] + ' para «' + (it['data'].get('title') or it['kind']) + '»', iid)
    return tid


# ---------- paid renders ----------
def quote(iid, model, prompt, params=None, refs=None, who='user'):
    """Price a render and leave it waiting. It only starts by the person's approval or inside their budget."""
    it = item(iid); p = project(it['pid']); prompt = clean(prompt); params = dict(params or {})
    kind = next((m['type'] for m in atelier.catalog_all() if m['job_type'] == model), None)
    need(kind in ('image', 'video', 'audio'), 'Ese modelo no genera imagen, video ni audio.')
    stage = take_stage(it, kind)
    if who != 'user':
        check_agent(p, stage); need(it['states'].get(stage) != 'approved', 'Ese elemento está aprobado.', 409)
    names = {x['name']: x for x in atelier.models(model)}
    if 'prompt' in names: params['prompt'] = prompt
    if 'aspect_ratio' in names and 'aspect_ratio' not in params and p['aspect'] in (names['aspect_ratio'].get('enum') or []): params['aspect_ratio'] = p['aspect']
    if kind == 'video' and 'duration' in names and 'duration' not in params and it['data'].get('duration'):
        params['duration'] = max(4, round(it['data']['duration'])) if not names['duration'].get('enum') else min(names['duration']['enum'], key=lambda v: abs(float(v) - it['data']['duration']))
    chosen = []
    for r in refs or []:
        need(isinstance(r, dict) and r.get('take'), 'Cada referencia lleva "take" y "role".')
        t = take(r['take']); need(t['pid'] == it['pid'] and t['state'] == 'ready', 'Esa referencia no está lista.')
        chosen.append({'key': t['file'], 'role': r.get('role') or ('video_references' if t['kind'] == 'video' else 'image_references')})
    if chosen and params.get('mode') is None and 'omni_reference' in ((names.get('mode') or {}).get('enum') or []): params['mode'] = 'omni_reference'
    args = atelier.arguments({'model': model, 'params': params, 'refs': chosen}, resolve=lambda key: folder(it['pid']) / key)
    credits = float(atelier.hf('generate', 'cost', *args)['credits'])
    tid = ident()
    with s.db() as c:
        c.execute("INSERT INTO pd_takes(id,pid,item,kind,state,model,prompt,args,credits,by,created) VALUES(?,?,?,?,'waiting',?,?,?,?,?,?)",
                  (tid, it['pid'], iid, kind, model, prompt, json.dumps(args, ensure_ascii=False), credits, who, time.time()))
    auto = False
    if who != 'user':
        with lock:
            p = project(it['pid'])
            if p['budget'] - p['spent'] >= credits: auto = start(tid, 'budget')
    feed(it['pid'], who, 'render', f"{'Generando' if auto else 'Pide permiso para generar'} «{it['data'].get('title') or it['kind']}» · {model} · {credits:g} créditos", iid)
    return {'take_id': tid, 'credits': credits, 'state': 'sending' if auto else 'waiting'}


def start(tid, why='user'):
    """waiting -> sending happens once, so a double click or a retry can never pay twice."""
    with lock:
        t = take(tid)
        with s.db() as c:
            if not c.execute("UPDATE pd_takes SET state='sending' WHERE id=? AND state='waiting'", (tid,)).rowcount: return False
            c.execute('UPDATE pd_projects SET spent=spent+? WHERE id=?', (t['credits'], t['pid']))
    if why == 'user': feed(t['pid'], 'user', 'approved', f"Aprobó generar por {t['credits']:g} créditos", t['item'])
    threading.Thread(target=run, args=(tid,), daemon=True).start()
    return True


def mark(tid, state, note='', **extra):
    sets = ','.join(['state=?', 'note=?', *(f'{k}=?' for k in extra)])
    with s.db() as c: c.execute(f'UPDATE pd_takes SET {sets} WHERE id=?', (state, clean(note, 400), *extra.values(), tid))
    t = take(tid)
    if state in ('ready', 'failed', 'unknown', 'check'):
        feed(t['pid'], 'app', 'listo' if state == 'ready' else 'fallo', {'ready': 'Montaje listo' if item(t['item'])['kind'] == 'cut' else 'Toma lista', 'failed': 'La generación falló', 'check': 'Generación sin terminar',
             'unknown': 'Envío sin confirmar'}[state] + (f': {note}' if note else ''), t['item'])


def run(tid):
    t = take(tid); remote = t['remote']
    try:
        if not remote:
            remote = atelier.job_id(atelier.hf('generate', 'create', *json.loads(t['args'])))
            mark(tid, 'running', remote=remote)
        for _ in range(360):
            r = atelier.hf('generate', 'get', remote)
            if r['status'] == 'completed':
                with tempfile.TemporaryDirectory(dir=folder(t['pid'])) as tmp:
                    raw = Path(tmp) / 'result'; atelier.fetch(r['result_url'], raw)
                    kind, name, seconds = ingest(raw, t['pid'])
                mark(tid, 'ready', kind=kind, file=name, seconds=seconds); choose(tid, 'app'); return
            if r['status'] in ('failed', 'canceled', 'cancelled', 'rejected', 'nsfw'):
                mark(tid, 'failed', 'Higgsfield no completó el trabajo. Revisa allí si cobró créditos.'); return
            if s.closing.wait(8): return
        mark(tid, 'check', 'Sigue pendiente en Higgsfield.')
    except Exception as e:
        logging.warning('director render %s: %r', tid, e)
        mark(tid, 'check' if remote else 'unknown', getattr(e, 'detail', '') or 'Revisa el historial de Higgsfield antes de repetir.')


def resume():
    with s.db() as c:
        c.execute("UPDATE pd_takes SET state='unknown',note='La app se cerró durante el envío. Revisa Higgsfield antes de repetir.' WHERE state='sending'")
        rows = [r['id'] for r in c.execute("SELECT id FROM pd_takes WHERE state='running' AND remote IS NOT NULL")]
        c.execute("UPDATE pd_takes SET state='failed',note='La app se cerró durante el montaje.' WHERE state='cutting'")
    for tid in rows: threading.Thread(target=run, args=(tid,), daemon=True).start()


# ---------- cut ----------
def ass_time(t):
    t = max(0, t); return f'{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}'


def ass_text(v):
    return clean(v, 400).replace('\\', '/').replace('{', '(').replace('}', ')').replace('\n', '\\N')


def ass_file(path, w, h, lines):
    size = round(min(w, h) * .05)
    styles = (f'Style: Say,Arial,{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{max(2, size // 14)},0,2,{w // 14},{w // 14},{round(h * (.17 if h > w else .07))},1\n'
              f'Style: Slate,Arial,{round(size * 1.15)},&H00EEF4F0,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,5,{w // 10},{w // 10},0,1\n')
    path.write_text(f'[Script Info]\nScriptType: v4.00+\nPlayResX: {w}\nPlayResY: {h}\nWrapStyle: 0\n[V4+ Styles]\nFormat: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,'
                    'OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n'
                    + styles + '[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n'
                    + ''.join(f'Dialogue: 0,{ass_time(a)},{ass_time(b)},{st},,0,0,0,,{tx}\n' for a, b, st, tx in lines), encoding='utf-8')


def pick(takes, iid, *kinds):
    for k in kinds:
        rows = [t for t in takes if t['item'] == iid and t['kind'] == k and t['state'] == 'ready']
        if rows: return max(rows, key=lambda t: (t['chosen'], t['created']))
    return None


def assemble(pid, captions=True, who='user'):
    """Cut every shot in order. Shots without video use their frame, and without a frame a slate, so there is always something to watch."""
    p = project(pid)
    if who != 'user': need(not p['paused'], 'La persona pausó esta producción.', 409)
    with s.db() as c:
        shots = [dict(r, data=json.loads(r['data'])) for r in c.execute("SELECT * FROM pd_items WHERE pid=? AND kind='shot' ORDER BY pos", (pid,))]
        need(shots, 'Añade planos antes de montar.')
        row = c.execute("SELECT id FROM pd_items WHERE pid=? AND kind='cut'", (pid,)).fetchone(); cut = row['id'] if row else ident()
        need(not c.execute("SELECT 1 FROM pd_takes WHERE pid=? AND state='cutting'", (pid,)).fetchone(), 'Ya se está montando.', 409)
        if not row: c.execute("INSERT INTO pd_items(id,pid,kind,pos,data,by,updated) VALUES(?,?,'cut',1,?,?,?)", (cut, pid, json.dumps({'title': 'Montaje'}), who, time.time()))
        tid = ident()
        c.execute("INSERT INTO pd_takes(id,pid,item,kind,state,by,created) VALUES(?,?,?,'video','cutting',?,?)", (tid, pid, cut, who, time.time()))
    feed(pid, who, 'monta', f'Montando {len(shots)} planos', cut)
    threading.Thread(target=cut_job, args=(tid, p, shots, captions), daemon=True).start()
    return tid


def cut_job(tid, p, shots, captions):
    pid = p['id']; w, h = SIZES[p['aspect']]; home = folder(pid)
    try:
        with cutting, tempfile.TemporaryDirectory(dir=home) as tmp:
            tmp = Path(tmp)
            with s.db() as c:
                takes = [dict(r) for r in c.execute('SELECT * FROM pd_takes WHERE pid=?', (pid,))]
                tracks = [dict(r, data=json.loads(r['data'])) for r in c.execute("SELECT * FROM pd_items WHERE pid=? AND kind='audio' ORDER BY pos", (pid,))]
            enc = ['-r', '30', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-ar', '48000', '-ac', '2', '-video_track_timescale', '15360']
            cover = f'scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1'
            quiet = ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
            at, says, names, used = 0.0, [], [], {'video': 0, 'image': 0, 'slate': 0}
            for i, shot in enumerate(shots):
                d = shot['data']; dur = float(d.get('duration') or 4); t = pick(takes, shot['id'], 'video', 'image'); name = f's{i:03d}.mp4'
                if t and t['kind'] == 'video': dur = min(dur, t['seconds'] or dur)
                frames = max(2, round(dur * 30)); dur = frames / 30
                if t and t['kind'] == 'video':
                    cmd = ['-i', str(home / t['file']), '-map', '0:v:0', '-map', '0:a:0', '-vf', cover + ',fps=30,tpad=stop_mode=clone:stop_duration=1',
                           '-af', f'apad,afade=t=in:d=0.02,afade=t=out:st={max(0, dur - .04):.3f}:d=0.04']
                elif t:
                    zoom = f'1+0.07*on/{frames}' if i % 2 == 0 else f'1.07-0.07*on/{frames}'
                    cmd = ['-i', str(home / t['file']), *quiet, '-map', '0:v:0', '-map', '1:a:0', '-vf',
                           f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps=30,setsar=1"]
                else:
                    ass_file(tmp / f's{i}.ass', w, h, [(0, dur + 1, 'Slate', ass_text(f"{i + 1}. {d.get('title') or 'Plano'}") + '\\N\\N{\\fs' + str(round(min(w, h) * .036)) + '\\b0}' + ass_text(d.get('text', '')[:260]))])
                    cmd = ['-f', 'lavfi', '-i', f'color=c=0x0b110e:s={w}x{h}:r=30', *quiet, '-map', '0:v:0', '-map', '1:a:0', '-vf', f'ass=s{i}.ass']
                s.command([s.FFMPEG, '-nostdin', '-v', 'error', '-y', *cmd, '-frames:v', str(frames), '-t', f'{dur:.4f}', *enc, name], timeout=600, cwd=tmp)
                used[t['kind'] if t else 'slate'] += 1
                if captions and d.get('dialogue'): says.append((at + .05, at + dur - .05, 'Say', ass_text(d['dialogue'])))
                names.append(name); at += dur
            (tmp / 'list.txt').write_text('\n'.join(f"file '{n}'" for n in names), encoding='utf-8')
            inputs, mix, labels = ['-f', 'concat', '-safe', '0', '-i', 'list.txt'], [], ['[0:a]']
            for tr in tracks:
                t = pick(takes, tr['id'], 'audio')
                if not t: continue
                n = len(labels); music = tr['data'].get('role') != 'voice'
                inputs += [*(['-stream_loop', '-1'] if music else []), '-i', str(home / t['file'])]
                mix.append(f'[{n}:a]volume={0.28 if music else 1.0}' + (f',afade=t=out:st={max(0, at - 1.5):.2f}:d=1.5' if music else '') + f'[a{n}]'); labels.append(f'[a{n}]')
            mix.append(''.join(labels) + f'amix=inputs={len(labels)}:normalize=0:duration=first[m]')
            audible = len(labels) > 1 or used['video']
            mix.append('[m]' + ('loudnorm=I=-15:TP=-1.5:LRA=11,' if audible else '') + 'aresample=48000[out]')
            if says: ass_file(tmp / 'say.ass', w, h, says); mix.append('[0:v]ass=say.ass[v]')
            s.command([s.FFMPEG, '-nostdin', '-v', 'error', '-y', *inputs, '-filter_complex', ';'.join(mix), '-map', '[v]' if says else '0:v', '-map', '[out]', '-t', f'{at:.4f}',
                       *enc, '-movflags', '+faststart', 'final.mp4'], timeout=1800, cwd=tmp)
            name = ident() + '.mp4'; seconds = media_info(tmp / 'final.mp4')[1]
            need(abs(seconds - at) < 1.0, 'La duración del montaje no coincide.')
            shutil.move(str(tmp / 'final.mp4'), home / name)
        note = ', '.join(f'{used[k]} con {v}' for k, v in (('video', 'video'), ('image', 'imagen fija'), ('slate', 'cartela')) if used[k])
        mark(tid, 'ready', note, file=name, seconds=seconds); choose(tid, 'app')
    except Exception as e:
        logging.warning('director cut %s: %r', tid, e); mark(tid, 'failed', getattr(e, 'detail', '') or 'No se pudo montar. ' + str(e)[-200:])


def to_panel(tid):
    """Copy a finished cut into the Panel as an unapproved draft."""
    t = take(tid); need(t['state'] == 'ready' and item(t['item'])['kind'] == 'cut', 'Elige un montaje terminado.')
    p = project(t['pid']); cid = ident(); dest = s.clips_dir() / f'{cid}.mp4'
    shutil.copy2(folder(p['id']) / t['file'], dest)
    dest.with_suffix('.json').write_text(json.dumps({'style': 'produccion', 'status': 'needs_editorial_review', 'auto_publish': False, 'subtitles': True,
        'originality_verified': False, 'manual_edit': {'title': p['title']}, 'post_caption': p['title'], 'edit': {'duration': round(t['seconds'], 2)}}, ensure_ascii=False), encoding='utf-8')
    with s.db() as c:
        c.execute("INSERT OR IGNORE INTO sessions(id,url,created,status,note,language) VALUES(?,'',?,'imported','Producción','auto')", (cid, time.time()))
        c.execute("INSERT INTO moments(id,session_id,created,path,start_chunk,start,end,score,text,reason) VALUES(?,?,?,?,'produccion',0,?,0,?,'Producción')",
                  (cid, cid, time.time(), s.clip_ref(dest), t['seconds'], p['title']))
    feed(p['id'], 'user', 'panel', 'Envió el montaje al Panel', t['item'])
    return cid


# ---------- read ----------
def rev(pid):
    with s.db() as c: return c.execute('SELECT coalesce(max(id),0) FROM pd_feed WHERE pid=?', (pid,)).fetchone()[0]


def view(pid):
    p = project(pid)
    with s.db() as c:
        items = [dict(r, data=json.loads(r['data']), states=json.loads(r['states']), takes=[]) for r in c.execute('SELECT * FROM pd_items WHERE pid=? ORDER BY kind,pos', (pid,))]
        by = {i['id']: i for i in items}
        for t in c.execute('SELECT id,item,kind,file,state,model,prompt,credits,note,chosen,by,seconds,created FROM pd_takes WHERE pid=? ORDER BY created DESC', (pid,)):
            if t['item'] in by: by[t['item']]['takes'].append(dict(t))
        log = [dict(r) for r in c.execute('SELECT id,ts,who,kind,text,item FROM pd_feed WHERE pid=? ORDER BY id DESC LIMIT 80', (pid,))]
    p.update(items=items, feed=log[::-1], rev=log[0]['id'] if log else 0, stage=current_stage(p), agent_live=time.time() - (p['agent_seen'] or 0) < 90, stage_order=STAGES)
    return p


def listing():
    with s.db() as c:
        out = []
        for r in c.execute('SELECT * FROM pd_projects ORDER BY updated DESC LIMIT 100'):
            p = dict(r); p['stages'] = json.loads(p['stages']); p.pop('gates')
            cover = c.execute("SELECT t.file FROM pd_takes t JOIN pd_items i ON i.id=t.item WHERE t.pid=? AND t.state='ready' AND t.kind='image' ORDER BY i.kind='shot' DESC,i.pos,t.chosen DESC LIMIT 1", (p['id'],)).fetchone()
            p['cover'] = cover['file'] if cover else None; p['stage'] = current_stage(p)
            p['shots'], p['seconds'] = c.execute("SELECT count(*),coalesce(sum(json_extract(data,'$.duration')),0) FROM pd_items WHERE pid=? AND kind='shot'", (p['id'],)).fetchone()
            p['waiting'] = c.execute("SELECT count(*) FROM pd_takes WHERE pid=? AND state='waiting'", (p['id'],)).fetchone()[0]
            p['agent_live'] = time.time() - (p['agent_seen'] or 0) < 90; out.append(p)
    return out


def setup(studio):
    global s
    s = studio; schema()
    import director_mcp
    director_mcp.setup(studio)
    app = s.app

    @app.get('/api/producciones')
    def all_projects(): return {'projects': listing(), 'formats': {k: {'label': v['label'], 'aspect': v['aspect'], 'brief': v['brief']} for k, v in FORMATS.items()}}

    @app.post('/api/producciones', status_code=201)
    def new(body: dict): return {'id': create(body.get('title'), body.get('format', 'libre'), body.get('aspect'), body.get('brief'), body.get('style', ''))}

    @app.get('/api/producciones/{pid}')
    def one(pid: str, known: int = -1):
        p = project(pid)
        if known >= 0 and known == rev(pid): return {'same': True, 'doing': p['doing'], 'agent': p['agent'], 'agent_live': time.time() - (p['agent_seen'] or 0) < 90}
        return view(pid)

    @app.patch('/api/producciones/{pid}')
    def change(pid: str, body: dict):
        p = project(pid); sets = {}
        if 'title' in body: sets['title'] = clean(body['title'], 120); need(sets['title'], 'Ponle un título.')
        if 'style' in body: sets['style'] = clean(body['style'], 2000)
        if 'aspect' in body: need(body['aspect'] in SIZES); sets['aspect'] = body['aspect']
        if 'paused' in body: sets['paused'] = int(body['paused'] is True)
        if 'budget' in body:
            try: sets['budget'] = float(body['budget'])
            except (TypeError, ValueError): need(False, 'Presupuesto no válido.')
            need(0 <= sets['budget'] <= 100000, 'Presupuesto no válido.')
        if 'gates' in body: need(isinstance(body['gates'], dict)); sets['gates'] = json.dumps({x: bool(body['gates'].get(x, p['gates'].get(x))) for x in STAGES})
        need(sets)
        with s.db() as c: c.execute('UPDATE pd_projects SET ' + ','.join(f'{k}=?' for k in sets) + ' WHERE id=?', (*sets.values(), pid))
        text = ('Pausó al agente' if sets['paused'] else 'Reanudó al agente') if 'paused' in sets else f"Presupuesto: {sets['budget']:g} créditos" if 'budget' in sets else 'Cambió las paradas' if 'gates' in sets else 'Cambió los ajustes'
        feed(pid, 'user', 'ajuste', text); return view(pid)

    @app.delete('/api/producciones/{pid}')
    def drop(pid: str):
        project(pid)
        with s.db() as c:
            need(not c.execute("SELECT 1 FROM pd_takes WHERE pid=? AND state IN ('sending','running','cutting')", (pid,)).fetchone(), 'Espera a que terminen las generaciones.', 409)
            for t in ('pd_items', 'pd_takes', 'pd_feed'): c.execute(f'DELETE FROM {t} WHERE pid=?', (pid,))
            c.execute('DELETE FROM pd_projects WHERE id=?', (pid,))
        shutil.rmtree(folder(pid), ignore_errors=True); return {'ok': True}

    @app.post('/api/producciones/{pid}/items')
    def items(pid: str, body: dict): return {'ids': write(pid, body.get('items'))}

    @app.post('/api/producciones/{pid}/orden')
    def order(pid: str, body: dict): project(pid); reorder(pid, body.get('ids', [])); return {'ok': True}

    @app.post('/api/producciones/{pid}/decidir')
    def verdict(pid: str, body: dict): decide(pid, body); return {'ok': True}

    @app.post('/api/producciones/{pid}/mensaje')
    def message(pid: str, body: dict):
        project(pid); text = clean(body.get('text'), 1500); need(text, 'Escribe un mensaje.'); feed(pid, 'user', 'mensaje', text, body.get('item')); return {'ok': True}

    @app.post('/api/producciones/{pid}/montar')
    def cut(pid: str, body: dict): return {'take': assemble(pid, body.get('captions') is not False)}

    @app.delete('/api/producciones/items/{iid}')
    def delete_item(iid: str): remove(iid); return {'ok': True}

    @app.post('/api/producciones/items/{iid}/subir')
    async def upload(iid: str, request: Request):
        it = item(iid)
        with tempfile.TemporaryDirectory(dir=folder(it['pid'])) as tmp:
            src = Path(tmp) / 'input'; size = 0
            with src.open('wb') as f:
                async for b in request.stream():
                    size += len(b); need(size <= MAX_UPLOAD, 'Máximo 400 MB por archivo.'); f.write(b)
            return {'take': await run_in_threadpool(attach, iid, src)}

    @app.post('/api/producciones/items/{iid}/cotizar')
    def price(iid: str, body: dict): return quote(iid, body.get('model'), body.get('prompt'), body.get('params'), body.get('refs'))

    @app.post('/api/producciones/tomas/{tid}')
    def act(tid: str, body: dict):
        op = body.get('action'); t = take(tid)
        if op == 'choose': choose(tid)
        elif op == 'start': need(body.get('credits') == t['credits'], 'Confirma el precio mostrado.'); need(start(tid), 'Esa generación ya se envió.', 409)
        elif op == 'check':
            with s.db() as c: need(c.execute("UPDATE pd_takes SET state='running' WHERE id=? AND state='check' AND remote IS NOT NULL", (tid,)).rowcount, 'Nada que consultar.')
            threading.Thread(target=run, args=(tid,), daemon=True).start()
        elif op == 'panel': return {'clip': to_panel(tid)}
        elif op == 'discard':
            need(t['state'] not in ('sending', 'running', 'cutting'), 'Espera a que termine.', 409)
            with s.db() as c: c.execute('DELETE FROM pd_takes WHERE id=?', (tid,))
            if t['file']: (folder(t['pid']) / t['file']).unlink(missing_ok=True)
            feed(t['pid'], 'user', 'quita', 'Descartó una toma', t['item'])
        else: need(False)
        return {'ok': True}

    @app.get('/media/produccion/{pid}/{name}')
    def media(pid: str, name: str):
        need(re.fullmatch(r'[0-9a-f]{32}', pid) and re.fullmatch(r'[0-9a-f]{32}\.(jpg|mp4|m4a)', name), code=404)
        f = s.MEDIA / 'producciones' / pid / name; need(f.is_file(), 'No existe.', 404)
        return FileResponse(f, headers={'Cache-Control': 'max-age=31536000, immutable'})
