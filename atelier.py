"""Local reference library and explicit, single-use Higgsfield quotes."""
import json,os,re,shutil,tempfile,threading,time,uuid,subprocess
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
import httpx
from fastapi import HTTPException,Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
import channels,proc

MAX=150*1024**2
cache={}; quotes={}; lock=threading.Lock()

def need(ok,msg='Solicitud no válida'):
    if not ok:raise HTTPException(422,msg)

def ident():return uuid.uuid4().hex

def hf(*args):
    js=Path(os.environ.get('APPDATA',''))/'npm/node_modules/@higgsfield/cli/bin/higgsfield.js'
    cli=[shutil.which('node'),str(js)] if js.is_file() else [shutil.which('higgsfield.exe')]
    need(cli[0],'Instala la CLI de Higgsfield e inicia sesión.')
    try:r=proc.run([*cli,*args,'--json'],capture_output=True,timeout=300,encoding='utf8',errors='replace')
    except (OSError,subprocess.TimeoutExpired):raise HTTPException(502,'Higgsfield no respondió. Comprueba el historial antes de repetir.')
    if r.returncode:
        msg=next((l for l in r.stderr.splitlines() if l.startswith('Error:')),'Comprueba la sesión y los parámetros de Higgsfield.')
        raise HTTPException(422,re.sub(r'https?://\S+','…',msg)[:220])
    try:return json.loads(r.stdout)
    except ValueError:raise HTTPException(502,'Respuesta inesperada de Higgsfield.')

def catalog_all():
    if '' not in cache or cache[''][0]<time.time():cache['']=(time.time()+1800,hf('model','list'))
    return cache[''][1]

def models(key=''):
    if not key:return [m for m in catalog_all() if m['type']=='video']
    need(key in {m['job_type'] for m in catalog_all()},'Ese modelo no existe en Higgsfield.')
    if key not in cache or cache[key][0]<time.time():cache[key]=(time.time()+1800,hf('model','get',key)['params'])
    return cache[key][1]

def social(url):
    u=urlsplit(url);h=u.hostname or '';path=u.path.rstrip('/')
    need(u.scheme=='https' and u.netloc==h and not re.search(r'[^a-zA-Z0-9_./@-]',path),'Usa un enlace público HTTPS sin credenciales.')
    if h in ('www.youtube.com','youtube.com','m.youtube.com','youtu.be'):
        v=parse_qs(u.query).get('v',[''])[0] if path=='/watch' else path.split('/')[-1]
        need(re.fullmatch('[a-zA-Z0-9_-]{11}',v));return 'https://www.youtube.com/watch?v='+v
    if h in ('www.instagram.com','instagram.com') and re.fullmatch(r'/(reel|p|tv)/[\w-]+',path):return 'https://www.instagram.com'+path+'/'
    if h in ('www.tiktok.com','tiktok.com','vm.tiktok.com','vt.tiktok.com') and re.fullmatch(r'/(?:@[\w.-]+/video/\d+|(?:t/)?[\w-]+)',path):return 'https://'+h+path+'/'
    raise HTTPException(422,'Enlace no admitido. Usa YouTube, Instagram o TikTok.')

def fetch(url,dest,asset=False):
    u=urlsplit(url);h=u.hostname or ''
    need(u.scheme=='https' and (h=='api.openverse.org' if asset else h.endswith(('.cloudfront.net','.higgsfield.ai','.higgsfieldapp.com'))))
    with httpx.stream('GET',url,timeout=80,headers={'User-Agent':'PeriodClips/1.0 (local media browser)'}) as r:
        need(r.status_code==200,'No se pudo descargar el archivo.')
        with dest.open('wb') as out:
            for b in r.iter_bytes(65536):
                need(out.tell()+len(b)<=(MAX if asset else 600*1024**2),'Archivo demasiado grande.');out.write(b)

def refpath(key):
    need(re.fullmatch(r'[0-9a-f]{32}\.(jpg|mp4)',key));p=folder/key;need(p.is_file(),'No existe esa referencia.');return p

def reference(src,start=0,seconds=10):
    need(src.is_file() and src.stat().st_size<=MAX,'Máximo 150 MB. Para enlaces largos, sube un fragmento.')
    with src.open('rb') as f:head=f.read(24)
    image=head.startswith((b'\xff\xd8\xff',b'\x89PNG')) or head[8:12]==b'WEBP'
    need(image or head[4:8]==b'ftyp' or head.startswith(b'\x1aE\xdf\xa3'),'Usa JPG, PNG, WebP, MP4, MOV o WebM.')
    out=folder/(ident()+('.jpg' if image else '.mp4'))
    flags=['-frames:v','1','-q:v','2'] if image else ['-t',str(seconds),'-c:v','libx264','-preset','veryfast','-pix_fmt','yuv420p','-an','-movflags','+faststart']
    args=[s.FFMPEG,'-nostdin','-v','error','-protocol_whitelist','file,pipe','-format_whitelist','mov,matroska,webm,jpeg_pipe,png_pipe,webp_pipe,image2','-threads','2']
    try:
        proc.run(args+([] if image else ['-ss',str(start)])+['-i',str(src),'-map','0:v:0','-vf','scale=1280:1280:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1',*flags,str(out)],capture_output=True,timeout=120,check=True)
        s.frame_size(out)
    except Exception:
        out.unlink(missing_ok=True);raise HTTPException(422,'No se pudo leer la imagen o ese fragmento de video.')
    return {'key':out.name,'kind':'image' if image else 'video','look':describe(out,image)}

def describe(path,image):
    import cv2,numpy as np
    cap=cv2.VideoCapture(str(path));samples=[];cuts=[]
    try:
        fps=max(1,cap.get(cv2.CAP_PROP_FPS));step=max(1,round(fps/5))
        for index in range(1800):
            if not cap.grab():break
            if index%step:continue
            ok,f=cap.retrieve()
            if not ok:break
            small=cv2.resize(f,(48,32)).astype(float)
            if samples and np.abs(small-samples[-1]).mean()>45:cuts.append(round(index/fps,1))
            samples.append(small)
            if image:break
    finally:cap.release()
    if not samples:return ''
    b,g,r=np.mean(samples,axis=(0,1,2));light='luz baja' if (b+r+g)/3<85 else 'luz alta' if (b+r+g)/3>165 else 'luz media'
    tone='cálida' if r>b+15 else 'fría' if b>r+15 else 'neutra'
    return light+', paleta '+tone+('' if image else (', cambios visuales cerca de '+', '.join(map(str,cuts[:8]))+' s' if cuts else ', plano continuo'))


def arguments(body,resolve=None):
    key=body.get('model','');need(isinstance(key,str) and key);schema={a['name']:a for a in models(key)};args=[key];params=body.get('params',{})
    need(isinstance(params,dict))
    for name,val in params.items():
        if val is None or val=='':continue
        need(name in schema and re.fullmatch('[a-z][a-z0-9_]*',name) and schema[name]['type'].split('|')[0] in ('integer','number','string','boolean') and name not in ('medias','input','output','wait','json','config','file','count','batch_size') and not name.endswith(('_path','_url')))
        v=str(val).strip();need(v and len(v)<6000 and not v.startswith(('@','--')) and '\x00' not in v,'Revisa los parámetros. No empieces con @ o --.')
        if schema[name].get('enum'):need(v in list(map(str,schema[name]['enum'])))
        args.extend(['--'+name,v])
    refs=body.get('refs',[]);need(isinstance(refs,list) and len(refs)<=10)
    for ref in refs:
        p=(resolve or refpath)(ref['key']);kind='image' if p.suffix=='.jpg' else 'video';role=ref.get('role','')
        need(role in ('image','video','start_image','end_image','image_references','video_references','input_video','input_image','reference_image','reference_video') and kind in role and (role in schema or 'medias' in schema),'El modelo no admite esta referencia.')
        args.extend(['--'+role.replace('_','-'),str(p)])
    return args

def update(j,state,note='',remote=None):
    with s.db() as c:c.execute('UPDATE pc_renders SET state=?,note=?,remote=coalesce(?,remote) WHERE id=?',(state,note,remote,j))

def job_id(obj):
    if isinstance(obj,list) and obj:return job_id(obj[0])
    if isinstance(obj,dict):
        for k in ('jobs','job_ids','job_id','data','id'):
            if k in obj:return job_id(obj[k])
    need(isinstance(obj,str) and re.fullmatch('[a-zA-Z0-9_-]{8,100}',obj),'No se pudo confirmar el envío. Revisa Higgsfield antes de repetir.');return obj

def save_result(j,url,prompt):
    dest=s.clips_dir()/(j+'.mp4')
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        src=Path(tmp)/'result.mp4';fetch(url,src)
        opts=[s.FFMPEG,'-nostdin','-v','error','-protocol_whitelist','file,pipe','-f','mov','-i',str(src),'-f','lavfi','-i','anullsrc=r=44100:cl=stereo','-map','0:v:0']
        try:s.probe(src);audio='0:a:0'
        except Exception:audio='1:a:0'
        temp=Path(tmp)/'final.mp4'
        proc.run(opts+['-map',audio,'-shortest','-vf','scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1','-c:v','libx264','-threads','3','-preset','fast','-pix_fmt','yuv420p','-c:a','aac','-movflags','+faststart',str(temp)],capture_output=True,timeout=600,check=True)
        dur=s.probe(temp);temp.replace(dest)
    dest.with_suffix('.json').write_text(json.dumps({'style':'higgsfield','status':'needs_editorial_review','auto_publish':False,'subtitles':False,'originality_verified':False}),encoding='utf8')
    with s.db() as c:
        c.execute("INSERT OR IGNORE INTO sessions(id,url,created,status,note,language) VALUES(?,?,?,'imported','Higgsfield','auto')",(j,'',time.time()))
        c.execute("INSERT OR IGNORE INTO moments(id,session_id,created,path,start_chunk,start,end,score,text,reason) VALUES(?,?,?,?,?,0,?,0,?,'Estudio IA')",(j,j,time.time(),s.clip_ref(dest),'higgsfield',dur,prompt[:140] or 'Reel IA'))
        c.execute("UPDATE pc_renders SET state='ready',note='' WHERE id=?",(j,))

def render(j,prompt,args=None,remote=None):
    try:
        if args:
            remote=job_id(hf('generate','create',*args));update(j,'running',remote=remote)
        for _ in range(360):
            if s.closing.wait(10):return
            result=hf('generate','get',remote)
            if result['status']=='completed':save_result(j,result['result_url'],prompt);return
            if result['status'] in ('failed','canceled','cancelled','rejected'):update(j,'failed','Higgsfield no completó el trabajo.');return
        update(j,'check','Sigue pendiente. Consulta de nuevo sin pagar.')
    except Exception as e:update(j,'check' if remote else 'unknown',getattr(e,'detail','Comprueba el historial de Higgsfield antes de repetir.'))

def spawn(*args):threading.Thread(target=render,args=args,daemon=True).start()

def resume():
    with s.db() as c:
        c.execute("UPDATE pc_renders SET state='unknown',note='Verifica el historial antes de repetir.' WHERE state='sending'")
        for r in c.execute("SELECT * FROM pc_renders WHERE state='running' AND remote IS NOT NULL"):spawn(r['id'],r['prompt'],None,r['remote'])

def setup(studio):
    global s,folder
    s=studio;folder=s.MEDIA/'references';folder.mkdir(exist_ok=True)
    with s.db() as c:c.execute('CREATE TABLE IF NOT EXISTS pc_renders(id TEXT PRIMARY KEY,model TEXT,prompt TEXT,state TEXT,remote TEXT,note TEXT,created REAL)')
    @s.app.get('/api/atelier/models')
    def catalog(key:str='',type:str='video'):return models(key) if key or type=='video' else [m for m in catalog_all() if m['type']==type]
    @s.app.get('/api/atelier/media/{key}')
    def media(key:str):return FileResponse(refpath(key))
    @s.app.post('/api/atelier/upload')
    async def upload(request:Request,start:int=0,seconds:int=10):
        need(0<=start<=86400 and 1<=seconds<=15)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            src=Path(tmp)/'input'
            with src.open('wb') as f:
                async for b in request.stream():need(f.tell()+len(b)<=MAX,'Máximo 150 MB');f.write(b)
            return await run_in_threadpool(reference,src,start,seconds)
    @s.app.post('/api/atelier/search')
    def search(body:dict):
        q=str(body.get('q','')).strip();need(1<=len(q)<=100)
        if body.get('kind')=='video':
            d=json.loads(channels.yt(['--flat-playlist','-J','ytsearch8:'+q]))
            return [{'name':a['title'],'thumb':'https://i.ytimg.com/vi/'+a['id']+'/mqdefault.jpg','url':'https://www.youtube.com/watch?v='+a['id']} for a in d['entries'] if a and re.fullmatch('[a-zA-Z0-9_-]{11}',a.get('id',''))]
        r=httpx.get('https://api.openverse.org/v1/images/',params={'q':q,'page_size':8,'license':'cc0,by,pdm'},timeout=30);need(r.is_success,'Openverse no respondió. Prueba más tarde.')
        return [{'name':(a.get('title') or 'Imagen')+' · '+(a.get('creator') or '')+' · '+str(a.get('license','')).upper(),'url':a['thumbnail'],'thumb':a['thumbnail'],'source':a['foreign_landing_url']} for a in r.json()['results'] if a.get('thumbnail','').startswith('https://api.openverse.org/') and str(a.get('foreign_landing_url')).startswith('https://')]
    @s.app.post('/api/atelier/link')
    def link(body:dict):
        url=str(body.get('url',''));start=int(body.get('start',0));sec=int(body.get('seconds',10));need(0<=start<=86400 and 1<=sec<=15)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            src=Path(tmp)/'input'
            if re.fullmatch('https://api[.]openverse[.]org/v1/images/[a-f0-9-]{36}/thumb/',url):fetch(url,src,True)
            else:
                url=social(url)
                channels.yt(['--no-playlist','--max-filesize','150M','--match-filter','!is_live','--download-sections',f'*{start}-{start+sec}','-f','bv*[height<=1080][ext=mp4]/b[ext=mp4]/b','-o',str(src),url],240)
                start=0
                if not src.is_file():src=next(Path(tmp).glob('input.*'),src)
            return reference(src,start,sec)
    @s.app.post('/api/atelier/quote')
    def quote(body:dict):
        args=arguments(body);price=hf('generate','cost',*args)['credits'];key=ident()
        with lock:
            for old in list(quotes):
                if quotes[old][0]<time.time():quotes.pop(old)
            quotes[key]=(time.time()+300,args,str(body.get('params',{}).get('prompt','')),price)
        return {'quote':key,'credits':price}
    @s.app.post('/api/atelier/create')
    def create(body:dict):
        need(body.get('confirmed') is True)
        with lock:item=quotes.pop(body.get('quote',''),None)
        need(item and item[0]>time.time() and item[3]==body.get('credits'),'Cotización vencida o usada. Vuelve a calcular.')
        _,args,prompt,_=item;j=ident()
        with s.db() as c:c.execute("INSERT INTO pc_renders VALUES(?,?,?,'sending',NULL,'',?)",(j,args[0],prompt,time.time()))
        spawn(j,prompt,args);return {'id':j}
    @s.app.get('/api/atelier/jobs')
    def jobs():
        with s.db() as c:return [dict(r) for r in c.execute('SELECT id,model,prompt,state,note FROM pc_renders ORDER BY created DESC LIMIT 25')]
    @s.app.post('/api/atelier/check/{j}')
    def check(j:str):
        with s.db() as c:
            need(c.execute("UPDATE pc_renders SET state='running' WHERE id=? AND state='check' AND remote IS NOT NULL",(j,)).rowcount)
            r=c.execute('SELECT * FROM pc_renders WHERE id=?',(j,)).fetchone()
        spawn(j,r['prompt'],None,r['remote']);return {'ok':True}
