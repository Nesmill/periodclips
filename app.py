import os, sys, json, time, uuid, shutil, signal, sqlite3, subprocess, threading
from pathlib import Path
from urllib.parse import urlparse
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get('CLIP_DATA', ROOT / 'data')).resolve()
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / 'studio.sqlite3'
FFMPEG = shutil.which('ffmpeg')
YTDLP = shutil.which('yt-dlp')
lock = threading.Lock()
processes = {}
app = FastAPI()
(DATA / 'clips').mkdir(exist_ok=True)
(DATA / 'previews').mkdir(exist_ok=True)
app.mount('/media/clips', StaticFiles(directory=str(DATA / 'clips')), name='clips')
app.mount('/media/previews', StaticFiles(directory=str(DATA / 'previews')), name='previews')

def db():
    c = sqlite3.connect(DB, timeout=10); c.row_factory = sqlite3.Row; return c
with db() as c:
    c.executescript('''CREATE TABLE IF NOT EXISTS recordings(id TEXT PRIMARY KEY,url TEXT,created REAL,status TEXT,error TEXT); CREATE TABLE IF NOT EXISTS clips(id TEXT PRIMARY KEY,recording_id TEXT,segment TEXT,start REAL,duration REAL,created REAL,path TEXT); UPDATE recordings SET status='interrumpida' WHERE status IN ('conectando','grabando');''')

class Start(BaseModel):
    url: str
class Clip(BaseModel):
    recording_id: str
    segment: str
    start: float
    duration: float
    layout: str = 'fit'

def row_recording(rid):
    with db() as c: r = c.execute('SELECT * FROM recordings WHERE id=?', (rid,)).fetchone()
    if not r: raise HTTPException(404,'Grabación no encontrada')
    return dict(r)

def work(rid, url):
    folder = DATA / 'recordings' / rid; folder.mkdir(parents=True, exist_ok=True)
    logfile = folder / 'recorder.log'
    try:
        with logfile.open('a',encoding='utf-8') as log:
            result = subprocess.run([YTDLP,'--no-playlist','-f','bestvideo[protocol^=m3u8]+bestaudio[protocol^=m3u8]/best/bestvideo+bestaudio','-g',url], capture_output=True, text=True, timeout=90)
            if result.returncode or not result.stdout.strip(): raise RuntimeError((result.stderr or 'No se pudo obtener el stream')[-1000:])
            sources = result.stdout.strip().splitlines()
            if len(sources) not in (1, 2): raise RuntimeError('El stream devolvió una cantidad inesperada de fuentes')
            cmd = [FFMPEG,'-hide_banner','-nostdin','-y','-i',sources[0]]
            if len(sources) == 2:
                cmd += ['-i',sources[1],'-map','0:v:0','-map','1:a:0']
            else:
                cmd += ['-map','0:v:0','-map','0:a:0?']
            cmd += ['-c','copy','-f','segment','-segment_time','60','-reset_timestamps','1',str(folder/'segment_%06d.ts')]
            with lock:
                with db() as c:
                    state=c.execute('SELECT status FROM recordings WHERE id=?',(rid,)).fetchone()[0]
                    if state != 'conectando': return
                    p=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=log,stderr=log)
                    processes[rid]=p
                    c.execute("UPDATE recordings SET status='grabando' WHERE id=?",(rid,))
            code=p.wait()
            with lock:
                processes.pop(rid,None)
                with db() as c:
                    state=c.execute('SELECT status FROM recordings WHERE id=?',(rid,)).fetchone()[0]
                    if state == 'grabando': c.execute('UPDATE recordings SET status=?,error=? WHERE id=?',('finalizada' if code==0 else 'error',None if code==0 else 'La grabación terminó inesperadamente; consulta recorder.log',rid))
    except Exception as e:
        with db() as c: c.execute("UPDATE recordings SET status='error',error=? WHERE id=? AND status!='detenida'",(str(e),rid))

@app.get('/')
def index(): return FileResponse(ROOT/'index.html')
@app.get('/api/status')
def status():
    with db() as c:
        recordings=[dict(x) for x in c.execute('SELECT * FROM recordings ORDER BY created DESC')]
        clips=[dict(x) for x in c.execute('SELECT * FROM clips ORDER BY created DESC')]
    for r in recordings:
        folder=DATA/'recordings'/r['id']; files=sorted(folder.glob('segment_*.ts')) if folder.exists() else []
        # The active final segment is still being written and is never offered for cuts.
        if r['status']=='grabando' and files: files=files[:-1]
        r['segments']=[{'name':f.name,'bytes':f.stat().st_size} for f in files if f.is_file()]
    return {'recordings':recordings,'clips':clips,'tools':{'ffmpeg':bool(FFMPEG),'yt_dlp':bool(YTDLP)}}
@app.post('/api/start')
def start(body:Start):
    parsed=urlparse(body.url)
    if parsed.scheme not in ('https','http') or parsed.hostname not in ('www.youtube.com','youtube.com','m.youtube.com','youtu.be'):
        raise HTTPException(400,'Usa un enlace público de YouTube válido')
    if not FFMPEG or not YTDLP: raise HTTPException(500,'Falta ffmpeg o yt-dlp')
    rid=uuid.uuid4().hex
    with db() as c: c.execute('INSERT INTO recordings VALUES(?,?,?,?,?)',(rid,body.url,time.time(),'conectando',None))
    threading.Thread(target=work,args=(rid,body.url),daemon=True).start()
    return {'id':rid}
@app.post('/api/stop/{rid}')
def stop(rid:str):
    row_recording(rid)
    with lock:
        with db() as c:
            c.execute("UPDATE recordings SET status='detenida' WHERE id=? AND status IN ('grabando','conectando')",(rid,))
        p=processes.get(rid)
        if p: p.terminate()
    return {'ok':True}
@app.get('/api/preview/{rid}/{name}')
def preview(rid:str,name:str):
    row_recording(rid)
    listing=next((x for x in status()['recordings'] if x['id']==rid),None)
    if not listing or name not in [x['name'] for x in listing['segments']]: raise HTTPException(400,'El segmento no está listo')
    src=DATA/'recordings'/rid/name
    dest=DATA/'previews'/f'{rid}_{name}.mp4'
    if not dest.exists():
        result=subprocess.run([FFMPEG,'-hide_banner','-loglevel','error','-y','-i',str(src),'-map','0:v:0','-map','0:a:0?','-c','copy','-movflags','+faststart',str(dest)],capture_output=True,text=True,timeout=120)
        if result.returncode:
            dest.unlink(missing_ok=True); raise HTTPException(500,'No se pudo preparar la vista previa')
    return {'url':'/media/previews/'+dest.name}
@app.post('/api/clip')
def clip(body:Clip):
    row_recording(body.recording_id)
    if body.start < 0 or not 1 <= body.duration <= 180: raise HTTPException(400,'Usa una duración de 1 a 180 segundos')
    if body.layout not in ('fit','crop'): raise HTTPException(400,'Formato no válido')
    name=Path(body.segment).name
    if name != body.segment or not name.startswith('segment_') or not name.endswith('.ts'): raise HTTPException(400,'Segmento inválido')
    listing=next((x for x in status()['recordings'] if x['id']==body.recording_id),None)
    if name not in [x['name'] for x in listing['segments']]: raise HTTPException(400,'El segmento no está listo')
    src=DATA/'recordings'/body.recording_id/name
    cid=uuid.uuid4().hex; dest=DATA/'clips'/f'{cid}.mp4'; dest.parent.mkdir(exist_ok=True)
    vf = 'scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2:black,setsar=1' if body.layout=='fit' else 'scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,setsar=1'
    result=subprocess.run([FFMPEG,'-hide_banner','-loglevel','error','-y','-ss',str(body.start),'-i',str(src),'-t',str(body.duration),'-vf',vf,'-c:v','libx264','-preset','veryfast','-c:a','aac','-movflags','+faststart',str(dest)],capture_output=True,text=True,timeout=300)
    if result.returncode or not dest.exists() or dest.stat().st_size<1000:
        dest.unlink(missing_ok=True); raise HTTPException(500,'No se pudo exportar: '+result.stderr[-600:])
    with db() as c: c.execute('INSERT INTO clips VALUES(?,?,?,?,?,?,?)',(cid,body.recording_id,name,body.start,body.duration,time.time(),f'clips/{cid}.mp4'))
    return {'id':cid,'url':'/media/clips/'+cid+'.mp4'}
if __name__=='__main__':
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=8765)
