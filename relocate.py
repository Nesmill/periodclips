"""Move PeriodClips' video data between folders.

Runs as a separate windowless process while the engine is stopped, because live
captures, analysis and exports all hold files inside the video folder:

    pythonw relocate.py <plan.json>

The plan says where the data is, where it goes, whether to move everything or leave
the old data behind, which port to wait on and how to start the engine again. The
engine resumes its recordings by itself on startup (resume_after_restart).

Safety rules: a file is copied to ``.part`` and renamed before the original is removed
(a plain rename when it stays on the same drive), the database only ever points at a
complete file, and any root still holding files is kept as a readable fallback.
"""
import json, os, shutil, socket, sqlite3, subprocess, sys, time, traceback
from pathlib import Path

SUBDIRS = ('live', 'batches', 'review', 'draft_sources', 'auto_clips')
NO_WINDOW = 0x08000000


def same(a, b):
    return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))


def wait_closed(port, timeout=90):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with socket.socket() as s:
            s.settimeout(.5)
            if s.connect_ex(('127.0.0.1', port)) != 0:
                time.sleep(1.5)   # let FFmpeg children finish closing their files
                return True
        time.sleep(.5)
    return False


def move_file(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        if dst.stat().st_size == src.stat().st_size:
            src.unlink(); return
        raise FileExistsError(str(dst))
    try:
        os.rename(src, dst); return          # same drive: instant
    except OSError:
        pass
    part = dst.with_name(dst.name + '.part')
    shutil.copy2(src, part); os.replace(part, dst); src.unlink()


def move_tree(src, dst, log):
    """Move every file under src into dst, keeping the layout. Returns (bytes, failures)."""
    moved = 0; failed = []
    if not src.is_dir(): return moved, failed
    if not dst.exists():
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            size = sum(f.stat().st_size for f in src.rglob('*') if f.is_file())
            os.rename(src, dst)               # whole folder on the same drive
            return size, failed
        except OSError:
            pass
    for f in sorted(p for p in src.rglob('*') if p.is_file()):
        if f.name.endswith('.part'): f.unlink(missing_ok=True); continue
        try:
            size = f.stat().st_size
            move_file(f, dst / f.relative_to(src)); moved += size
        except Exception as e:
            failed.append(f'{f}: {e}'); log(f'FAILED {f}: {e}')
    for d in sorted((p for p in src.rglob('*') if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        try: d.rmdir()
        except OSError: pass
    try: src.rmdir()
    except OSError: pass
    return moved, failed


def ref(data, dest):
    try: return Path(dest).resolve().relative_to(Path(data).resolve()).as_posix()
    except ValueError: return str(Path(dest).resolve())


def fix_clip_paths(data, target, roots, log):
    """Point every clip row at its file in the new folder; move clips stored anywhere else."""
    db = sqlite3.connect(Path(data) / 'auto.sqlite3', timeout=30)
    moved = 0; failed = []
    clips = target / 'auto_clips'
    for cid, path in db.execute('SELECT id,path FROM moments').fetchall():
        current = Path(data) / path
        new = clips / current.name
        if not current.is_file() and not new.is_file():
            continue
        if current.is_file() and not same(current.parent, clips):
            try:
                for suffix in ('.mp4', '.jpg', '.ass', '.json'):
                    sib = current.with_suffix(suffix)
                    if sib.is_file(): move_file(sib, new.with_suffix(suffix))
                moved += 1
            except Exception as e:
                failed.append(f'{current}: {e}'); log(f'FAILED clip {cid}: {e}'); continue
        if new.is_file():
            with db: db.execute('UPDATE moments SET path=? WHERE id=?', (ref(data, new), cid))
    db.close()
    return moved, failed


def run(plan, log=print):
    data = Path(plan['data']); target = Path(plan['to']); old = Path(plan['from'])
    previous = [Path(p) for p in plan.get('previous', [])]
    target.mkdir(parents=True, exist_ok=True)
    roots = [r for r in [old, *previous] if not same(r, target)]
    result = {'from': str(old), 'to': str(target), 'move': plan['move'], 'bytes': 0, 'failed': [], 'started': time.time()}
    keep = []
    if plan['move']:
        for root in roots:
            for sub in SUBDIRS:
                b, f = move_tree(root / sub, target / sub, log)
                result['bytes'] += b; result['failed'] += f
            if any((root / sub).exists() and any((root / sub).rglob('*')) for sub in SUBDIRS):
                keep.append(str(root))      # still holds something: stays readable
        n, f = fix_clip_paths(data, target, roots, log)
        result['clips_moved'] = n; result['failed'] += f
    else:
        # Leave recorded data behind, but in-progress capture buffers must follow the engine.
        b, f = move_tree(old / 'live', target / 'live', log)
        result['bytes'] += b; result['failed'] += f
        keep = [str(r) for r in roots if not same(r, target)]
    settings_path = data / 'settings.json'
    try: settings = json.loads(settings_path.read_text(encoding='utf-8'))
    except (OSError, ValueError): settings = {}
    settings.pop('clips_dir', None)
    if same(target, data): settings.pop('media_dir', None)
    else: settings['media_dir'] = str(target.resolve())
    settings['media_previous'] = [k for k in dict.fromkeys(keep) if not same(k, target)]
    if not settings['media_previous']: settings.pop('media_previous')
    result['finished'] = time.time(); result['ok'] = not result['failed']
    settings['media_last_move'] = {k: v for k, v in result.items() if k != 'failed'} | {'failed': len(result['failed'])}
    tmp = settings_path.with_suffix('.tmp'); tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, settings_path)
    return result


def main(plan_path):
    plan_path = Path(plan_path)
    plan = json.loads(plan_path.read_text(encoding='utf-8'))
    logf = (Path(plan['data']) / 'relocate.log').open('a', encoding='utf-8', buffering=1)
    log = lambda m: logf.write(time.strftime('%Y-%m-%d %H:%M:%S ') + m + '\n')
    log(f"Moving video data {plan['from']} -> {plan['to']} (move={plan['move']})")
    try:
        if not wait_closed(plan['port']):
            log('Engine did not stop; nothing moved.')
        else:
            r = run(plan, log)
            log(f"Done: {r['bytes']} bytes, {len(r['failed'])} failures")
    except Exception:
        log(traceback.format_exc())
    finally:
        plan_path.unlink(missing_ok=True)
        if plan.get('relaunch'):
            subprocess.Popen(plan['relaunch'], cwd=plan.get('cwd'), creationflags=NO_WINDOW | 0x00000008)
        log('Engine relaunched')


if __name__ == '__main__':
    main(sys.argv[1])
