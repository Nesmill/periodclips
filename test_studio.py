import os, tempfile, subprocess, time
from pathlib import Path
os.environ['CLIP_DATA']=str(Path(os.environ['TMPDIR'])/'clip-studio-test')
import app
from fastapi.testclient import TestClient
c=TestClient(app.app)
r=c.get('/'); assert r.status_code==200
r=c.post('/api/start',json={'url':'http://127.0.0.1/secret'}); assert r.status_code==400
rid='testrecording'
with app.db() as db: db.execute('INSERT OR REPLACE INTO recordings VALUES(?,?,?,?,?)',(rid,'https://youtube.com/watch?v=test',time.time(),'finalizada',None))
folder=app.DATA/'recordings'/rid; folder.mkdir(parents=True,exist_ok=True)
segment=folder/'segment_000000.ts'
subprocess.run([app.FFMPEG,'-hide_banner','-loglevel','error','-y','-f','lavfi','-i','testsrc=size=320x180:rate=15','-f','lavfi','-i','sine=frequency=440','-t','4','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac','-f','mpegts',str(segment)],check=True)
r=c.get(f'/api/preview/{rid}/{segment.name}'); assert r.status_code==200,r.text
r=c.post('/api/clip',json={'recording_id':rid,'segment':segment.name,'start':0,'duration':3,'layout':'fit'}); assert r.status_code==200,r.text
clip=app.DATA/'clips'/(r.json()['id']+'.mp4')
probe=subprocess.run(['ffprobe','-v','error','-show_entries','stream=codec_type,width,height','-of','json',str(clip)],capture_output=True,text=True,check=True)
print('PASS index, URL rejection, segment preview, 3-second clip export')
print(probe.stdout)
assert '720' in probe.stdout and '1280' in probe.stdout
assert c.get('/media/studio.sqlite3').status_code==404
print('PASS database not exposed')
