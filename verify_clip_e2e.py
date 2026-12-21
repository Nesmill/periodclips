"""End-to-end proof that one minute of real Spanish speech becomes a vertical clip.

Runs against a throwaway CLIP_DATA so the user's library is untouched.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

WORK = Path(tempfile.mkdtemp(prefix='clip-verify-', dir=tempfile.gettempdir()))
os.environ['CLIP_DATA'] = str(WORK)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import studio  # noqa: E402

SRC = 'https://www.youtube.com/watch?v=IiiAXuFCrMU'
chunk = WORK / 'live' / ('b' * 32) / 'a000_000000.ts'
chunk.parent.mkdir(parents=True, exist_ok=True)

print('descargando 75 s de habla real…')
dl = WORK / 'src.mp4'
subprocess.run([studio.YTDLP, '--no-playlist', '-f', 'bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720]',
                '--download-sections', '*10-85', '--force-keyframes-at-cuts', '-o', str(dl), SRC],
               capture_output=True, timeout=600)
if not dl.exists():
    raise SystemExit('no se pudo descargar el material de prueba')
subprocess.run([studio.FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-i', str(dl), '-t', '60',
                '-c:v', 'libx264', '-preset', 'veryfast', '-c:a', 'aac', '-b:a', '160k', '-ar', '48000',
                '-f', 'mpegts', str(chunk)], check=True)

sid = 'b' * 32
now = time.time()
with studio.db() as c:
    c.execute('INSERT OR REPLACE INTO sessions(id,url,created,status,note) VALUES(?,?,?,?,?)',
              (sid, SRC, now, 'stopped', 'verificación'))
    c.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?)',
              (sid, 'Material de prueba', 'Referencia', 'IiiAXuFCrMU', now))
    c.execute('INSERT OR REPLACE INTO chunks(session_id,name,attempt,seq,status) VALUES(?,?,?,?,?)',
              (sid, chunk.name, 0, 0, 'pending'))
    row = dict(c.execute('SELECT * FROM chunks WHERE session_id=? AND name=?', (sid, chunk.name)).fetchone())

print('analizando…')
studio.analyze_chunk(sid, row)
with studio.db() as c:
    chunks = [dict(r) for r in c.execute('SELECT name,status,duration,error FROM chunks WHERE session_id=?', (sid,))]
    moments = [dict(r) for r in c.execute('SELECT path,start,end,score,text,framing,beat FROM moments WHERE session_id=?', (sid,))]
print('chunks:', json.dumps(chunks, ensure_ascii=False)[:300])
print('momentos:', len(moments))
if not moments:
    raise SystemExit('FALLA: no se creó ningún clip')
m = moments[0]
clip = studio.DATA / m['path']
size = clip.stat().st_size if clip.exists() else 0
probe = subprocess.run([studio.PROBE, '-v', 'error', '-show_entries', 'stream=codec_type,width,height:format=duration',
                        '-of', 'json', str(clip)], capture_output=True, text=True).stdout
print('clip:', str(clip), size, 'bytes')
print('probe:', probe.replace('\n', ' ')[:400])
print('RESULTADO:', 'OK — clip creado' if size > 100_000 else 'FALLA — clip vacío')
