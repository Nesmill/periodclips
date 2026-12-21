"""Render a clip from the running live stream to inspect the facecam/game layout."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else None
WORK = Path(tempfile.mkdtemp(prefix='layout-', dir=tempfile.gettempdir()))
os.environ['CLIP_DATA'] = str(WORK)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import studio  # noqa: E402

sid = 'c' * 32
folder = WORK / 'live' / sid
folder.mkdir(parents=True, exist_ok=True)
chunk = sorted(SRC_DIR.glob('a*.ts'), key=lambda p: p.stat().st_size)[-1]
dest = folder / 'a000_000000.ts'
shutil.copy2(chunk, dest)
print('chunk', chunk.name, round(dest.stat().st_size / 1e6, 1), 'MB')

with studio.db() as c:
    c.execute('INSERT OR REPLACE INTO sessions(id,url,created,status,note,language) VALUES(?,?,?,?,?,?)',
              (sid, 'local', time.time(), 'stopped', 'layout', 'en'))
    c.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?)', (sid, 'Live', 'Canal', 'local', time.time()))
    c.execute('INSERT OR REPLACE INTO chunks(session_id,name,attempt,seq,status) VALUES(?,?,?,?,?)',
              (sid, dest.name, 0, 0, 'pending'))
    row = dict(c.execute('SELECT * FROM chunks WHERE session_id=? AND name=?', (sid, dest.name)).fetchone())

studio.analyze_chunk(sid, row)
with studio.db() as c:
    moments = [dict(r) for r in c.execute('SELECT * FROM moments WHERE session_id=?', (sid,))]
print('clips', len(moments))
for m in moments:
    print(' ', m['framing'], round(m['end'] - m['start'], 1), 's ·', (m['reason'] or '')[:60])
    clip = studio.DATA / m['path']
    frames = WORK / 'frame.jpg'
    subprocess.run([studio.FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-ss', '2', '-i', str(clip),
                    '-frames:v', '1', str(frames)], check=False)
    print('  frame:', frames if frames.exists() else 'no frame')
    print('  clip:', clip)
