"""Video data folder: where PeriodClips keeps everything that takes space.

``studio.MEDIA`` holds live capture buffers, the 60-minute AI batches, lead previews
(Pistas), draft sources and finished clips. The database and settings stay in DATA.
Changing the folder stops the engine, moves the data in a separate process
(relocate.py) and starts the engine again, which resumes its recordings.
"""
import json, os, re, shutil, sys, threading, time, uuid
from pathlib import Path
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import relocate

PARTS = {'batches': 'Lotes IA (grabaciones de 60 min)', 'review': 'Pistas y marcas', 'auto_clips': 'Clips terminados',
         'live': 'Grabación en curso', 'draft_sources': 'Fuentes de borradores'}
LOCK = threading.Lock()
SIZE_CACHE = {}
studio = None


class Folder(BaseModel):
    folder: str = Field(min_length=1, max_length=1024)
    move: bool = True


def clips_dir():
    return studio.MEDIA / 'auto_clips'


def ref(dest):
    """Value stored in moments.path: relative to DATA when inside it, else absolute."""
    try: return Path(dest).resolve().relative_to(studio.DATA.resolve()).as_posix()
    except ValueError: return str(Path(dest).resolve())


def folder_size(path):
    total = 0
    stack = [str(path)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False): stack.append(e.path)
                        elif e.is_file(follow_symlinks=False): total += e.stat().st_size
                    except OSError: pass
        except OSError: pass
    return total


def sizes(root, fresh=False):
    key = str(root); hit = SIZE_CACHE.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < 60: return hit[1]
    out = {sub: folder_size(Path(root) / sub) for sub in PARTS}
    SIZE_CACHE[key] = (time.monotonic(), out)
    return out


def inside(child, parent):
    c, p = os.path.normcase(str(Path(child).resolve())), os.path.normcase(str(Path(parent).resolve()))
    return c == p or c.startswith(p.rstrip('\\/') + os.sep)


def validate(raw):
    s = studio
    text = raw.strip().strip('"')
    folder = Path(os.path.expandvars(os.path.expanduser(text)))
    if not folder.is_absolute():
        raise HTTPException(422, 'Escribe una ruta completa, por ejemplo D:\\PeriodClips.')
    folder = folder.resolve()
    if relocate.same(folder, s.MEDIA):
        raise HTTPException(422, 'Esa ya es la carpeta actual.')
    for base in (s.MEDIA, *s.MEDIA_PREVIOUS, s.DATA):
        for sub in (*PARTS, 'previews', 'recordings', 'clips'):
            if inside(folder, Path(base) / sub):
                raise HTTPException(422, 'Esa carpeta está dentro de los datos de PeriodClips. Elige otra.')
    if not relocate.same(folder, s.DATA) and (relocate.same(folder, s.ROOT) or
            any(inside(folder, s.ROOT / n) for n in ('static', '.venv', '__pycache__'))):
        raise HTTPException(422, 'Elige una carpeta fuera del programa.')
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f'.periodclips-{uuid.uuid4().hex}.tmp'
        probe.write_bytes(b'ok'); probe.unlink()
    except OSError:
        raise HTTPException(422, 'No se puede escribir en esa carpeta. Revisa la ruta y los permisos.')
    return folder


def drive(p):
    return os.path.splitdrive(str(Path(p).resolve()))[0].lower()


def summary(fresh=False):
    s = studio
    parts = sizes(s.MEDIA, fresh)
    left = [{'folder': str(p), 'bytes': sum(sizes(p, fresh).values())} for p in s.MEDIA_PREVIOUS if Path(p).exists()]
    try: free = shutil.disk_usage(s.MEDIA).free
    except OSError: free = None
    with s.db() as c:
        active = c.execute("SELECT COUNT(*) FROM sessions WHERE status IN ('connecting','recording','reconnecting','analyzing')").fetchone()[0]
    return {'folder': str(s.MEDIA), 'default': str(s.DATA), 'is_default': relocate.same(s.MEDIA, s.DATA),
            'parts': [{'key': k, 'label': PARTS[k], 'bytes': parts[k]} for k in PARTS],
            'bytes': sum(parts.values()), 'left_behind': left, 'free': free, 'active': active,
            'last_move': s.load_settings().get('media_last_move')}


def spawn(plan_path):
    exe = Path(sys.executable)
    gui = exe.with_name('pythonw.exe') if exe.with_name('pythonw.exe').is_file() else exe
    args = [str(gui), str(studio.ROOT / 'relocate.py'), str(plan_path)]
    flags = 0x08000000 | 0x00000008 | 0x00000200   # no window, detached, own process group
    try: return studio.winproc.popen(args, creationflags=flags | 0x01000000, close_fds=True)   # break away from a job
    except OSError: return studio.winproc.popen(args, creationflags=flags, close_fds=True)


def relaunch_command():
    custom = os.environ.get('PERIODCLIPS_RELAUNCH')
    if custom: return json.loads(custom)
    return [str(Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32' / 'wscript.exe'), str(studio.ROOT / 'PeriodClips motor.vbs')]


def pick_folder(initial):
    """Native Windows folder dialog in a windowless helper process (no console flash)."""
    exe = Path(sys.executable)
    gui = exe.with_name('pythonw.exe') if exe.with_name('pythonw.exe').is_file() else exe
    code = ('import sys,tkinter as t;from tkinter import filedialog as f;r=t.Tk();r.withdraw();'
            'r.attributes("-topmost",True);p=f.askdirectory(parent=r,initialdir=sys.argv[1],mustexist=False,'
            'title="Carpeta para los videos de PeriodClips");sys.stdout.write(p or "")')
    out = studio.winproc.run([str(gui), '-c', code, str(initial)], capture_output=True, text=True, encoding='utf-8', timeout=600)
    return str(Path(out.stdout.strip())) if out.stdout.strip() else None


def setup(s):
    global studio
    studio = s
    app = s.app
    s.clips_dir = clips_dir
    s.clip_ref = ref

    @app.get('/media/clip/{cid}.mp4')
    def clip_media(cid: str):
        if not re.fullmatch('[a-f0-9]{32}', cid): raise HTTPException(404)
        with s.db() as c: r = c.execute('SELECT path FROM moments WHERE id=?', (cid,)).fetchone()
        f = s.DATA / r['path'] if r else None
        if not f or f.suffix.lower() != '.mp4' or not f.is_file(): raise HTTPException(404)
        return FileResponse(f, media_type='video/mp4', filename=f.name, content_disposition_type='inline')

    @app.get('/api/storage')
    def storage(fresh: bool = False): return summary(fresh)

    @app.post('/api/storage/pick')
    def storage_pick():
        if not LOCK.acquire(blocking=False): raise HTTPException(409, 'Ya hay un selector abierto o un cambio en curso.')
        try: return {'folder': pick_folder(s.MEDIA)}
        except Exception: raise HTTPException(500, 'No se pudo abrir el selector de carpetas. Escribe la ruta.')
        finally: LOCK.release()

    @app.post('/api/storage/open')
    def storage_open():
        s.MEDIA.mkdir(parents=True, exist_ok=True); os.startfile(str(s.MEDIA))
        return {'ok': True}

    @app.put('/api/storage', status_code=202)
    def storage_set(body: Folder, request: Request):
        if not LOCK.acquire(blocking=False): raise HTTPException(409, 'Ya hay un cambio de carpeta en curso.')
        testing = bool(os.environ.get('PERIODCLIPS_NO_EXIT'))
        ok = False
        try:
            folder = validate(body.folder)
            roots = [s.MEDIA, *s.MEDIA_PREVIOUS] if body.move else [s.MEDIA]
            subs = list(PARTS) if body.move else ['live']
            need = sum(sizes(r, True).get(k, 0) for r in roots if drive(r) != drive(folder) for k in subs)
            free = shutil.disk_usage(folder).free
            if need and free - need < 2 * 1024 ** 3:
                raise HTTPException(507, f'No hay espacio suficiente: hacen falta {need/1024**3:.1f} GB y quedan {free/1024**3:.1f} GB libres.')
            plan = {'data': str(s.DATA), 'from': str(s.MEDIA), 'previous': [str(p) for p in s.MEDIA_PREVIOUS],
                    'to': str(folder), 'move': body.move, 'port': request.url.port or 8765,
                    'relaunch': relaunch_command(), 'cwd': str(s.ROOT), 'bytes': need, 'at': time.time()}
            plan_path = s.DATA / 'relocate.json'
            plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
            if not testing: spawn(plan_path)
            # Same as /api/shutdown: stop captures cleanly, then exit so the helper can move the files.
            for e in list(s.stops.values()): e.set()
            for p in list(s.captures.values()): s.stop_capture(p)
            def bye():
                time.sleep(0.8); os._exit(0)
            if not testing: threading.Thread(target=bye, daemon=True).start()
            ok = True
            return {'restarting': True, 'to': str(folder), 'bytes': need, 'move': body.move}
        finally:
            if testing or not ok: LOCK.release()   # the engine exits right after a successful request
