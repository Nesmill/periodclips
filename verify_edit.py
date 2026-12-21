"""Real-footage proof that a clip is now edited: sentence bounds + jump cuts."""
import json, shutil, time, tempfile
from pathlib import Path
import os
os.environ.setdefault('CLIP_DATA', str(Path(tempfile.mkdtemp(prefix='edit-proof-'))))
import studio, storyboard

src = sorted(Path('data/live').glob('*/a0*.ts'))[0]
sid = 'e' * 32
folder = studio.DATA / 'live' / sid; folder.mkdir(parents=True, exist_ok=True)
name = 'a000_000000.ts'; shutil.copy2(src, folder / name)
speech = studio.transcribe(folder / name)
duration = studio.probe(folder / name)
print('source seconds', round(duration, 1), 'speech segments', len(speech))
with studio.db() as c:
    c.execute('INSERT OR REPLACE INTO sessions(id,url,created,status,note) VALUES(?,?,?,?,?)',
              (sid, 'https://youtube.com/watch?v=DxgDeW-gIcU', time.time(), 'stopped', 'edit proof'))
    c.execute('INSERT OR REPLACE INTO chunks(session_id,name,attempt,seq,status,duration,speech) VALUES(?,?,?,?,?,?,?)',
              (sid, name, 0, 0, 'done', duration, json.dumps(speech, ensure_ascii=False)))
    c.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?)', (sid, 'proof', 'HotSpanish Vlogs', 'DxgDeW-gIcU', time.time()))

rows = [dict(name=name, duration=duration, speech=json.dumps(speech, ensure_ascii=False))]
window = 45.0
start, end = storyboard.snap_bounds(speech, 5.0, 5.0 + window)
cuts = storyboard.build_cuts(speech, start, end)
print('snapped', (round(start, 2), round(end, 2)), 'cuts', [(round(a, 1), round(b, 1)) for a, b in cuts],
      'out', round(storyboard.total(cuts), 1))
studio.export_moment(sid, rows, {'start': start, 'end': end, 'score': 9,
                                 'text': 'Prueba de edición real con cortes.', 'reason': 'edit verification'})
clip = json.loads(next((studio.DATA / 'auto_clips').glob('*.json')).read_text(encoding='utf-8'))
media = studio.DATA / 'auto_clips' / (clip['clip_id'] + '.mp4')
print('FINAL', json.dumps({'duration': round(studio.probe(media), 2), 'edit': clip['edit'],
                           'framing': clip['framing']['mode']}, ensure_ascii=False))
print('CLIP', media)
