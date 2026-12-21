"""Force a render of one chunk to eyeball the facecam layout (no speech needed)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC_DIR = Path(sys.argv[1])
WORK = Path(tempfile.mkdtemp(prefix='layout2-', dir=tempfile.gettempdir()))
os.environ['CLIP_DATA'] = str(WORK)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import studio  # noqa: E402

sid = 'd' * 32
folder = WORK / 'live' / sid
folder.mkdir(parents=True, exist_ok=True)
chunk = max(SRC_DIR.glob('a*.ts'), key=lambda p: p.stat().st_size)
dest = folder / 'a000_000000.ts'
shutil.copy2(chunk, dest)

with studio.db() as c:
    c.execute('INSERT OR REPLACE INTO sessions(id,url,created,status,note,language) VALUES(?,?,?,?,?,?)',
              (sid, 'local', time.time(), 'stopped', 'layout', 'en'))
    c.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?)', (sid, 'Live', 'Canal', 'local', time.time()))
    c.execute('INSERT OR REPLACE INTO chunks(session_id,name,attempt,seq,status,duration) VALUES(?,?,?,?,?,?)',
              (sid, dest.name, 0, 0, 'done', 24.0))
    row = dict(c.execute('SELECT * FROM chunks WHERE session_id=? AND name=?', (sid, dest.name)).fetchone())

candidate = {'start': 0.0, 'end': 24.0, 'score': 6,
             'text': 'prueba de encuadre con facecam', 'reason': 'prueba manual'}
result = studio.export_moment(sid, [row], candidate)
print('export', result)
with studio.db() as c:
    moments = [dict(r) for r in c.execute('SELECT * FROM moments WHERE session_id=?', (sid,))]
for m in moments:
    clip = studio.DATA / m['path']
    print('clip', clip, m['framing'], m.get('edit'))
    for t in (3, 14, 21):
        out = WORK / f'f{t}.jpg'
        subprocess.run([studio.FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-ss', str(t),
                        '-i', str(clip), '-frames:v', '1', str(out)], check=False)
        print(' frame', t, out, out.exists())
