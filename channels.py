import json,re,time,threading,shutil,logging
from urllib.parse import urlsplit
from fastapi import HTTPException
import proc

def yt(args,timeout=120):
    try:
        p=proc.run([s.YTDLP,'--ignore-config','--no-warnings','--encoding','utf-8','--socket-timeout','18',*args],capture_output=True,timeout=timeout)
        if not p.returncode:return p.stdout.decode('utf8')
    except (OSError,TypeError,proc.subprocess.TimeoutExpired):pass
    raise HTTPException(422,'No se pudo leer el contenido público. Comprueba el enlace o sube un archivo.')

def channel_url(text):
    text=str(text).strip()
    if re.fullmatch(r'@?[\w.\-]+',text):text='https://www.youtube.com/'+('channel/'+text if re.fullmatch(r'UC[\w-]{22}',text) else '@'+text.lstrip('@'))
    u=urlsplit(text if '://' in text else 'https://'+text)
    m=re.fullmatch(r'/(@[\w.\-]+|(?:channel|c|user)/[\w.\-]+)(?:/(?:videos|shorts|streams|featured|live))?/?',u.path)
    if u.hostname not in ('youtube.com','www.youtube.com','m.youtube.com') or not m:raise HTTPException(422,'Usa @canal o el enlace del canal de YouTube.')
    return 'https://www.youtube.com/'+m[1]

def listing(url,full=False):
    d=json.loads(yt(['--flat-playlist','-J',*([] if full else ['--playlist-end','24']),url],1800 if full else 120))
    k=d.get('channel_id') or d.get('id'); items={}
    def walk(node,tab=''):
        if 'entries' in node:
            for a in node['entries'] or []:
                if a:walk(a,node.get('title','').lower())
        else:
            v=node.get('id',''); state=node.get('live_status'); link=node.get('url','')
            if not re.fullmatch(r'[\w-]{11}',v) or node.get('availability') in ('private','premium_only','subscriber_only'):return
            kind='next' if state=='is_upcoming' else 'live' if state=='is_live' else 'short' if '/shorts/' in link or ' - shorts' in tab else 'video'
            items[v]=(v,node.get('title') or v,kind,int(node.get('duration') or 0))
    walk(d)
    if not items or not re.fullmatch(r'UC[\w-]{22}',k or ''):raise HTTPException(422,'No encontramos videos públicos para ese canal.')
    return k,d.get('channel') or d.get('title') or k,list(items.values())

def store(k,title,items,scan=False,full=False):
    with s.db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('INSERT OR IGNORE INTO pc_channels(k,title) VALUES(?,?)',(k,title))
        row=c.execute('SELECT * FROM pc_channels WHERE k=?',(k,)).fetchone()
        before={a['v']:a['kind'] for a in c.execute('SELECT v,kind FROM pc_videos WHERE k=?',(k,))}
        stamp=time.time()
        for i,(v,name,kind,seconds) in enumerate(items):
            c.execute('INSERT OR REPLACE INTO pc_videos VALUES(?,?,?,?,?,?)',(k,v,name,kind,seconds,stamp-i/100000))
            if not full and row['watch'] and kind!='next' and (v not in before or before[v]=='next'):
                c.execute("INSERT OR IGNORE INTO pc_jobs(k,v,state) VALUES(?,?,'queued')",(k,v))
        c.execute("UPDATE pc_channels SET title=?,checked=?,complete=max(complete,?),note='' WHERE k=?",(title,stamp,int(full),k))

def pending(k):
    with s.db() as c:return c.execute("SELECT count(*) FROM pc_jobs WHERE k=? AND state='queued'",(k,)).fetchone()[0]

def scan(k,full):
    try:
        actual,title,items=listing('https://www.youtube.com/channel/'+k,full)
        if actual!=k:raise ValueError()
        store(k,title,items,True,full)
    except Exception:
        with s.db() as c:c.execute("UPDATE pc_channels SET note='No se pudo actualizar. Reintenta.',checked=? WHERE k=?",(time.time(),k))
    finally:
        with s.db() as c:c.execute('UPDATE pc_channels SET busy=0 WHERE k=?',(k,))

def launch_scan(k,full=False):
    with s.db() as c:
        if not c.execute('UPDATE pc_channels SET busy=1 WHERE k=? AND busy=0',(k,)).rowcount:return
    threading.Thread(target=scan,args=(k,full),daemon=True).start()

def tick():
    with s.db() as c:
        due=c.execute('SELECT k FROM pc_channels WHERE watch=1 AND busy=0 AND checked<? ORDER BY checked LIMIT 1',(time.time()-600,)).fetchone()
        busy=c.execute(f"SELECT 1 FROM pc_jobs j JOIN sessions a ON a.id=j.sid JOIN pc_videos v ON v.k=j.k AND v.v=j.v WHERE a.status IN {s.ACTIVE} AND v.kind!='live'").fetchone()
        job=c.execute('''SELECT j.*,kind FROM pc_jobs j JOIN pc_channels USING(k) JOIN pc_videos USING(k,v)
            WHERE paused=0 AND state='queued' AND (kind='live' OR ?=0) ORDER BY kind='live' DESC,j.rowid LIMIT 1''',(int(bool(busy)),)).fetchone()
    if due:launch_scan(due[0])
    if not job or shutil.disk_usage(s.MEDIA).free<3*1024**3:return
    url='https://www.youtube.com/watch?v='+job['v']
    with s.SESSION_LOCK:
        try:s.check_capacity(url)
        except HTTPException:return
        with s.db() as c:
            if not c.execute("UPDATE pc_jobs SET state='starting' WHERE v=? AND state='queued' AND k IN (SELECT k FROM pc_channels WHERE paused=0)",(job['v'],)).rowcount:return
        try:s.new_session(url,channel_video=job['v'])
        except Exception:
            with s.db() as c:c.execute("UPDATE pc_jobs SET state='error' WHERE v=?",(job['v'],))
            raise

def worker():
    with s.db() as c:
        c.execute('UPDATE pc_channels SET busy=0');c.execute("UPDATE pc_jobs SET state='queued' WHERE state='starting' AND sid IS NULL")
    while not s.closing.wait(3):
        try:tick()
        except Exception:logging.exception('Cola de canales')

def setup(studio):
    global s
    s=studio
    with s.db() as c:c.executescript('''
    CREATE TABLE IF NOT EXISTS pc_channels(k TEXT PRIMARY KEY,title TEXT,watch INTEGER DEFAULT 0,paused INTEGER DEFAULT 0,checked REAL DEFAULT 0,busy INTEGER DEFAULT 0,complete INTEGER DEFAULT 0,note TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS pc_videos(k TEXT,v TEXT,title TEXT,kind TEXT,seconds INTEGER,stamp REAL,PRIMARY KEY(k,v));
    CREATE TABLE IF NOT EXISTS pc_jobs(k TEXT,v TEXT PRIMARY KEY,state TEXT,sid TEXT);
    CREATE INDEX IF NOT EXISTS pc_sid ON pc_jobs(sid);''')
    @s.app.get('/api/channels')
    def library():
        with s.db() as c:return {'channels':[dict(a,queued=pending(a['k'])) for a in c.execute('SELECT *, (SELECT count(*) FROM pc_videos v WHERE v.k=h.k) AS total FROM pc_channels h ORDER BY checked DESC')], 'space':shutil.disk_usage(s.MEDIA).free>=3*1024**3}
    @s.app.post('/api/channels/open')
    def open_channel(body:dict):
        k,title,items=listing(channel_url(body.get('url','')));store(k,title,items);return {'id':k}
    @s.app.get('/api/channels/{k}')
    def videos(k:str,q:str='',page:int=0):
        with s.db() as c:
            return [dict(a) for a in c.execute('''SELECT v.*,coalesce(a.status,j.state) AS state,j.sid,(SELECT count(*) FROM moments m WHERE m.session_id=j.sid) AS cuts FROM pc_videos v LEFT JOIN pc_jobs j ON j.v=v.v LEFT JOIN sessions a ON j.sid=a.id WHERE v.k=? AND v.title LIKE ? ORDER BY v.kind='live' DESC,v.stamp DESC LIMIT 37 OFFSET ?''',(k,'%'+q[:120]+'%',max(0,page)*36))]
    @s.app.post('/api/channels/{k}')
    def action(k:str,body:dict):
        op=body.get('action')
        with s.db() as c:
            c.execute('BEGIN IMMEDIATE');r=c.execute('SELECT * FROM pc_channels WHERE k=?',(k,)).fetchone()
            if not r:raise HTTPException(404)
            if op in ('watch','paused'):c.execute(f'UPDATE pc_channels SET {op}=? WHERE k=?',(int(body.get('enabled') is True),k))
            elif op=='clear':c.execute("DELETE FROM pc_jobs WHERE k=? AND state='queued'",(k,))
            elif op in ('queue','all'):
                if op=='all' and (not r['complete'] or r['busy'] or body.get('confirmed') is not True):raise HTTPException(409,'Primero carga todo el catálogo y confirma.')
                ids=set(body.get('ids',[]))
                for a in c.execute("SELECT v FROM pc_videos WHERE k=? AND kind!='next' ORDER BY stamp DESC",(k,)):
                    if op=='all' or a[0] in ids:
                        if op=='queue':c.execute("DELETE FROM pc_jobs WHERE v=? AND (state='error' OR sid IN (SELECT id FROM sessions WHERE status IN ('error','stopped')))",(a[0],))
                        c.execute("INSERT OR IGNORE INTO pc_jobs(k,v,state) VALUES(?,?,'queued')",(k,a[0]))
            elif op not in ('refresh','catalog'):raise HTTPException(422)
        if op in ('refresh','catalog'):launch_scan(k,op=='catalog')
        return {'queued':pending(k)}
