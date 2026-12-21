"""Exercises real local ASR, cross-boundary rendering, HLS, and deletion.
All outputs isolated; source recordings are read-only.
"""
import os, json, time, shutil, tempfile, subprocess
from pathlib import Path
root=Path(__file__).resolve().parent
os.environ['CLIP_DATA']=tempfile.mkdtemp(prefix='studio-integration-',dir=tempfile.gettempdir())
import studio
source=Path(__import__('sys').argv[1])   # any recorded segment (.ts) with speech and a face
sid='b'*32
folder=studio.DATA/'live'/sid;folder.mkdir(parents=True)
with studio.db() as c:c.execute('INSERT INTO sessions(id,url,created,status,note) VALUES(?,?,?,?,?)',(sid,'fixture:real-captured-speech',time.time(),'stopped','integration test'))
for i in range(3):
    name=f'a000_{i:06d}.ts';shutil.copy2(source,folder/name)
    with studio.db() as c:c.execute('INSERT INTO chunks(session_id,name,attempt,seq,status) VALUES(?,?,?,?,?)',(sid,name,0,i,'pending'))
    with studio.db() as c:row=dict(c.execute('SELECT * FROM chunks WHERE session_id=? AND name=?',(sid,name)).fetchone())
    studio.analyze_chunk(sid,row)
    studio.cleanup(sid)
with studio.db() as c:
    rows=[dict(x) for x in c.execute('SELECT * FROM chunks ORDER BY seq')]
assert [r['status'] for r in rows]==['deleted','done','done'],rows
assert not (folder/rows[0]['name']).exists()
assert all((folder/r['name']).exists() for r in rows[1:])
print('PASS real Whisper ASR + minute analysis + deletion + two-minute protection',flush=True)
# Renderer fixture deliberately spans a boundary. This is not a detected/viral clip claim.
start=rows[1]['duration']-6
studio.export_moment(sid,rows[1:],{'start':start,'end':start+12,'score':0,'text':'Integration render fixture, not automatically selected','reason':'boundary render test'})
with studio.db() as c:m=dict(c.execute('SELECT * FROM moments ORDER BY created DESC LIMIT 1').fetchone())
out=studio.DATA/m['path'];assert abs(studio.probe(out)-12)<.5
print('PASS cross-minute MP4 export, audio/video verified',flush=True)
preview_folder=studio.DATA/'hls-fixture';preview_folder.mkdir()
subprocess.run(studio.capture_command([str(source)],preview_folder,0),capture_output=True,timeout=60,check=True)
assert (preview_folder/'live.m3u8').exists()
assert list(preview_folder.glob('preview_*.ts'))
assert list(preview_folder.glob('a000_*.ts'))
print('PASS same-input archive + HLS preview',flush=True)
print('ARTIFACTS',studio.DATA)
