"""Explicit social sends for approved local clips. No automatic publishing."""
import ctypes
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
import ipaddress
import os
from pathlib import Path
import re
import threading
import time
import uuid
from typing import Literal
from urllib.parse import quote, urlsplit

import httpx
from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr, ConfigDict

Provider = Literal['zernio', 'buffer']
PROVIDERS = ('zernio', 'buffer')
VIDEO_NETWORKS = {'instagram', 'facebook', 'tiktok', 'youtube', 'twitter', 'x', 'threads', 'linkedin'}
ZERNIO = 'https://zernio.com/api/v1'
BUFFER = 'https://api.buffer.com'


class Input(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, extra='forbid')


class Connection(Input):
    key: SecretStr


class TikTok(Input):
    # TikTok forbids defaulting these: the person sending chooses each one.
    privacy_level: Literal['PUBLIC_TO_EVERYONE', 'MUTUAL_FOLLOW_FRIENDS', 'FOLLOWER_OF_CREATOR', 'SELF_ONLY']
    allow_comment: bool
    allow_duet: bool
    allow_stitch: bool
    consent: bool = False


class Send(Input):
    provider: Provider
    account_id: str = Field(min_length=1, max_length=200)
    caption: str = Field(max_length=5000)
    title: str = Field(default='', max_length=100)
    media_url: str = Field(default='', max_length=2048)
    mode: Literal['draft', 'schedule', 'now'] = 'draft'
    scheduled_for: datetime | None = None
    confirmed: bool = False
    tiktok: TikTok | None = None


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(raw, protect):
    """Encrypt with the current Windows user's DPAPI, never machine scope."""
    if os.name != 'nt':
        raise HTTPException(501, 'Guardar claves requiere el almacén seguro de Windows.')
    buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    source, out = Blob(len(raw), buf), Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out)):
        raise HTTPException(503, 'Windows no pudo acceder a la clave guardada. Conecta el proveedor de nuevo.')
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel.LocalFree(out.data)


def client():
    return httpx.Client(timeout=httpx.Timeout(30, connect=8), follow_redirects=False, trust_env=False)


class RemoteFailure(Exception):
    def __init__(self, message, *, rejected=False):
        super().__init__(message)
        self.rejected = rejected


def exchange(http, method, url, key=None, **kwargs):
    headers = kwargs.pop('headers', {})
    if key: headers['Authorization'] = 'Bearer ' + key
    try:
        r = http.request(method, url, headers=headers, **kwargs)
    except httpx.HTTPError as exc:
        raise RemoteFailure('El proveedor no respondió. Comprueba el estado antes de volver a enviar.') from exc
    if not 200 <= r.status_code < 300:
        code = r.status_code
        message = {401:'La clave no es válida o expiró.', 403:'La clave no tiene permiso para esta operación.',
                   402:'Revisa el saldo o plan del proveedor.', 429:'El proveedor alcanzó su límite de solicitudes.'}.get(code)
        raise RemoteFailure(message or f'El proveedor rechazó la operación (HTTP {code}). Revisa la cuenta y los requisitos del video.',
                            rejected=code in (400,401,402,403,404,413,415,422,429))
    return r


def document(r):
    try:
        d = r.json()
        if isinstance(d, dict): return d
    except ValueError:
        pass
    raise RemoteFailure('El proveedor respondió en un formato inesperado.')


def gql(http, key, query, **variables):
    d = document(exchange(http, 'POST', BUFFER, key, json={'query':query,'variables':variables}))
    if d.get('errors') or not isinstance(d.get('data'), dict):
        raise RemoteFailure('Buffer no pudo completar la solicitud. Revisa los permisos de la clave y del canal.')
    return d['data']


def accounts(http, provider, key):
    result = {}
    if provider == 'zernio':
        d = document(exchange(http,'GET',ZERNIO+'/accounts',key))
        for a in d.get('accounts', []):
            ident = a.get('_id') or a.get('id')
            platform = a.get('platform')
            if not isinstance(ident,str) or platform not in VIDEO_NETWORKS or a.get('isActive') is False: continue
            result[ident] = {'id':ident,'platform':platform,'name':a.get('username') or a.get('displayName') or ident}
    else:
        orgs = gql(http,key,'query { account { organizations { id name } } }')['account']['organizations']
        for org in orgs:
            channels = gql(http,key,'query($input:ChannelsInput!) { channels(input:$input) { id name displayName service isLocked isDisconnected } }',
                           input={'organizationId':org['id']})['channels']
            for ch in channels:
                if ch['service'] not in VIDEO_NETWORKS or ch['isLocked'] or ch['isDisconnected']: continue
                result[ch['id']] = {'id':ch['id'],'platform':ch['service'],'name':ch.get('name') or ch.get('displayName') or ch['id'],
                                    'organization':org.get('name') or ''}
    return list(result.values())


def https_url(url, *, upload=False):
    try:
        u = urlsplit(url)
        host = u.hostname or ''
        if u.scheme != 'https' or u.port not in (None,443) or u.username or u.password or u.fragment or not u.path:
            return None
        if not re.fullmatch(r'[a-z0-9.-]+',host) or '.' not in host or '..' in host or host.endswith(('.local','.localhost','.internal','.lan','.home','.test','.invalid')):
            return None
        if not re.search(r'[a-z]',host.split('.')[-1]) or any(c.isspace() or c=='\\' for c in url): return None
        try:
            ipaddress.ip_address(host)
            return None
        except ValueError:
            pass
        if upload and not host.endswith('.r2.cloudflarestorage.com'): return None
        return url
    except (ValueError, TypeError):
        return None


def upload_zernio(http, key, file, content_type='video/mp4'):
    d = document(exchange(http,'POST',ZERNIO+'/media/presign',key,json={'filename':file.name,'contentType':content_type}))
    url = https_url(d.get('uploadUrl',''), upload=True)
    public = https_url(d.get('publicUrl') or d.get('fileUrl') or '')
    if not url or not public: raise RemoteFailure('Zernio no devolvió una URL de carga reconocida.')
    with file.open('rb') as f:
        exchange(http,'PUT',url,headers={'Content-Type':content_type,'Content-Length':str(file.stat().st_size)},
                 content=f,timeout=httpx.Timeout(120,connect=8))
    return public


def schedule_time(body):
    if body.mode != 'schedule': return None
    value = body.scheduled_for
    if not value or value.utcoffset() is None or value <= datetime.now(timezone.utc)+timedelta(minutes=2):
        raise HTTPException(422,'Elige una fecha con zona horaria al menos dos minutos en el futuro.')
    return value.astimezone(timezone.utc).isoformat(timespec='seconds')


def create_remote(http, key, body, account, media, operation, due, cover=None):
    p = account['platform']
    if body.provider == 'zernio':
        target = {'platform':p,'accountId':account['id']}
        if p == 'youtube': target['platformSpecificData'] = {'title':body.title.strip(),'visibility':'public','madeForKids':False}
        if p == 'facebook': target['platformSpecificData'] = {'contentType':'reel'}
        if p == 'instagram' and cover: target['platformSpecificData'] = {'instagramThumbnail':cover}
        item = {'type':'video','url':media}
        if cover and p in ('facebook','youtube'): item['thumbnail'] = cover
        payload = {'platforms':[target], 'content':body.caption.strip(), 'mediaItems':[item],
                   'isDraft':body.mode=='draft','publishNow':body.mode=='now'}
        if p == 'tiktok' and body.mode != 'draft':
            tk = body.tiktok
            payload['tiktokSettings'] = {'privacy_level':tk.privacy_level,'allow_comment':tk.allow_comment,
                                         'allow_duet':tk.allow_duet,'allow_stitch':tk.allow_stitch,
                                         'content_preview_confirmed':True,'express_consent_given':True}
            if cover: payload['tiktokSettings']['video_cover_image_url'] = cover
        if due: payload.update(scheduledFor=due,timezone='UTC')
        d = document(exchange(http,'POST',ZERNIO+'/posts',key,json=payload,headers={'Idempotency-Key':operation},
                              timeout=httpx.Timeout(120,connect=8)))
        post = d.get('post') or d
    else:
        payload = {'text':body.caption.strip(),'channelId':account['id'],'schedulingType':'automatic',
                   'mode':{'draft':'addToQueue','schedule':'customScheduled','now':'shareNow'}[body.mode],
                   'saveToDraft':body.mode=='draft','assets':[{'video':{'url':media}}]}
        if due: payload['dueAt'] = due
        if p == 'instagram': payload['metadata'] = {'instagram':{'type':'reel','shouldShareToFeed':True}}
        if p == 'facebook': payload['metadata'] = {'facebook':{'type':'reel'}}
        if p == 'youtube': payload['metadata'] = {'youtube':{'title':body.title.strip(),'categoryId':'22','madeForKids':False}}
        d = gql(http,key,'mutation($input:CreatePostInput!) { createPost(input:$input) { ... on PostActionSuccess { post { id } } ... on MutationError { message } } }',input=payload)['createPost']
        if d.get('message') and not d.get('post'):
            raise RemoteFailure('Buffer rechazó el envío. Revisa el canal, texto y enlace del video.',rejected=True)
        post = d.get('post') or {}
    ident = post.get('_id') or post.get('id')
    if not isinstance(ident,str) or not ident or len(ident)>200:
        raise RemoteFailure('No se obtuvo un ID remoto. Revisa tu cuenta antes de reenviar.')
    return ident


def read_remote(http, provider, key, ident):
    if provider == 'zernio':
        d = document(exchange(http,'GET',ZERNIO+'/posts/'+quote(ident,safe=''),key))
        post = d.get('post') or d
        link = next((x.get('platformPostUrl') for x in post.get('platforms',[]) if x.get('platformPostUrl')),None)
    else:
        post = gql(http,key,'query($input:PostInput!) { post(input:$input) { id status externalLink } }',input={'id':ident})['post']
        link = post.get('externalLink')
    if (post.get('_id') or post.get('id')) != ident or not post.get('status'):
        raise RemoteFailure('No se pudo confirmar el estado de la publicación remota.')
    return str(post['status'])[:40], https_url(link or '')


def setup(studio):
    app = studio.app

    @app.exception_handler(RequestValidationError)
    async def redact_social_validation(request, exc):
        path = request.url.path
        if path.startswith('/api/social/') or (path.startswith('/api/clip/') and path.endswith('/social')):
            return JSONResponse({'detail':'Revisa los campos del formulario.'},status_code=422,headers={'Cache-Control':'no-store'})
        return await request_validation_exception_handler(request,exc)

    with studio.db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS social_connections(provider TEXT PRIMARY KEY, secret BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS social_posts(id TEXT PRIMARY KEY, clip_id TEXT NOT NULL, provider TEXT NOT NULL,
            account_id TEXT NOT NULL, account_name TEXT NOT NULL, platform TEXT NOT NULL, mode TEXT NOT NULL,
            created_at REAL NOT NULL, scheduled_for TEXT, remote_id TEXT, status TEXT NOT NULL,
            verified INTEGER NOT NULL DEFAULT 0, public_url TEXT,
            UNIQUE(clip_id,provider,account_id));
        ''')

    def guard(request, write=False):
        host = request.headers.get('host','')
        allowed = ('127.0.0.1:8765','localhost:8765','127.0.0.1:8766','localhost:8766')
        if host not in allowed or (write and request.headers.get('origin') != 'http://'+host):
            raise HTTPException(403,'Usa PeriodClips desde su dirección local.')

    def load_key(provider):
        with studio.db() as c:
            r = c.execute('SELECT secret FROM social_connections WHERE provider=?',(provider,)).fetchone()
        if r is None: raise HTTPException(409,'Conecta el proveedor primero.')
        return dpapi(r['secret'],False).decode()

    def receipt(ident):
        with studio.db() as c:
            r = c.execute('SELECT * FROM social_posts WHERE id=?',(ident,)).fetchone()
        return {**dict(r),'verified':bool(r['verified'])}

    def verify(http, row, key):
        try:
            status, link = read_remote(http,row['provider'],key,row['remote_id'])
        except (RemoteFailure, ValueError, KeyError, TypeError, AttributeError):
            with studio.db() as c:
                c.execute('UPDATE social_posts SET verified=0 WHERE id=?',(row['id'],))
        else:
            with studio.db() as c:
                c.execute('UPDATE social_posts SET status=?,verified=1,public_url=? WHERE id=?',(status,link,row['id']))
        return receipt(row['id'])

    @app.get('/api/social')
    def status(request: Request):
        guard(request)
        with studio.db() as c:
            have = {r['provider'] for r in c.execute('SELECT provider FROM social_connections')}
        return {p:{'connected':p in have} for p in PROVIDERS}

    @app.put('/api/social/{provider}')
    def connect(provider: Provider, body: Connection, request: Request):
        guard(request,True)
        key = body.key.get_secret_value().strip()
        if not re.fullmatch(r'[!-~]{8,2048}',key): raise HTTPException(422,'Introduce una clave API válida.')
        try:
            with client() as http: found = accounts(http,provider,key)
        except (RemoteFailure, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise HTTPException(502,str(exc) if isinstance(exc,RemoteFailure) else 'No se pudieron leer las cuentas del proveedor.') from None
        secret = dpapi(key.encode(),True)
        with studio.db() as c:
            c.execute('INSERT OR REPLACE INTO social_connections VALUES (?,?)',(provider,secret))
        return {'connected':True,'accounts':found}

    @app.delete('/api/social/{provider}')
    def disconnect(provider: Provider, request: Request):
        guard(request,True)
        with studio.db() as c: c.execute('DELETE FROM social_connections WHERE provider=?',(provider,))
        return {'connected':False}

    @app.get('/api/social/{provider}/accounts')
    def account_list(provider: Provider, request: Request):
        guard(request)
        key = load_key(provider)
        try:
            with client() as http: return {'accounts':accounts(http,provider,key)}
        except (RemoteFailure, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise HTTPException(502,str(exc) if isinstance(exc,RemoteFailure) else 'No se pudieron leer las cuentas del proveedor.') from None

    @app.get('/api/social/zernio/tiktok/{account_id}')
    def tiktok_info(account_id: str, request: Request):
        """Privacy levels and interaction toggles the creator allows (read-only)."""
        guard(request)
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',account_id): raise HTTPException(404)
        key = load_key('zernio')
        try:
            with client() as http:
                d = document(exchange(http,'GET',ZERNIO+f'/accounts/{account_id}/tiktok/creator-info',key,params={'mediaType':'video'}))
        except (RemoteFailure, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise HTTPException(502,str(exc) if isinstance(exc,RemoteFailure) else 'No se pudo leer la configuración de TikTok.') from None
        inter = (d.get('postingLimits') or {}).get('interactionSettings') or {}
        return {'creator':(d.get('creator') or {}).get('nickname'),'can_post':(d.get('creator') or {}).get('canPostMore',True),
                'privacy':[{'value':x.get('value'),'label':x.get('label')} for x in d.get('privacyLevels') or [] if x.get('value')],
                'interactions':{k:bool((inter.get(k) or {}).get('enabled',True)) for k in ('allow_comment','allow_duet','allow_stitch')}}

    checked = {}
    settled = {'published','failed','error','deleted','cancelled','partial','draft'}

    def recheck(rows):
        for r in rows:
            try:
                key = load_key(r['provider'])
                with client() as http: verify(http,r,key)
            except Exception:
                pass

    @app.get('/api/social/summary')
    def summary(request: Request):
        """Per clip: where it was sent and what the provider says now. Posts still
        publishing or scheduled are re-read in the background (at most once a minute)."""
        guard(request)
        with studio.db() as c:
            rows = [dict(r) for r in c.execute('SELECT * FROM social_posts ORDER BY created_at')]
        now = time.time()
        due = [r for r in rows if r['remote_id'] and (r['status'] not in settled or (r['mode']=='draft' and not r['public_url']))
               and now - checked.get(r['id'], 0) > (600 if r['status'] in ('scheduled','draft','published') else 60)]
        if due:
            for r in due: checked[r['id']] = now
            threading.Thread(target=recheck,args=(due[:10],),daemon=True).start()
        out = {}
        for r in rows:
            out.setdefault(r['clip_id'],[]).append({k:r[k] for k in ('platform','account_name','account_id','mode','status','public_url','provider')})
        return out

    @app.get('/api/clip/{cid}/social')
    def history(cid: str, request: Request):
        guard(request)
        with studio.db() as c:
            rows = c.execute('SELECT * FROM social_posts WHERE clip_id=? ORDER BY created_at DESC',(cid,)).fetchall()
        return [{**dict(r),'verified':bool(r['verified'])} for r in rows]

    @app.post('/api/social/post/{ident}/refresh')
    def refresh(ident: str, request: Request):
        guard(request,True)
        with studio.db() as c:
            row = c.execute('SELECT * FROM social_posts WHERE id=?',(ident,)).fetchone()
        if row is None: raise HTTPException(404,'Envío no encontrado.')
        if not row['remote_id']: raise HTTPException(409,'No hay ID remoto. Comprueba la cuenta en el proveedor antes de intentar otro envío.')
        key = load_key(row['provider'])
        with client() as http: return verify(http,row,key)

    @app.post('/api/clip/{cid}/social', status_code=201)
    def send(cid: str, body: Send, request: Request):
        guard(request,True)
        if not re.fullmatch('[a-f0-9]{32}',cid): raise HTTPException(404)
        with studio.db() as c:
            row = c.execute('SELECT kept,path FROM moments WHERE id=?',(cid,)).fetchone()
            # A send the provider confirmed as failed may be retried; anything else blocks duplicates.
            previous = c.execute("SELECT 1 FROM social_posts WHERE clip_id=? AND provider=? AND account_id=? AND status!='failed'",
                                 (cid,body.provider,body.account_id)).fetchone()
        if not row: raise HTTPException(404,'El clip no existe.')
        if not row['kept']: raise HTTPException(409,'Aprueba el clip antes de enviarlo.')
        if not body.confirmed: raise HTTPException(422,'Confirma la cuenta, el contenido y los derechos del clip.')
        if previous: raise HTTPException(409,'Ya hay un envío para este clip y cuenta. Revisa el historial.')
        file = (studio.DATA/row['path']).resolve()
        if file.suffix.lower() != '.mp4' or not file.is_file():
            raise HTTPException(404,'No se encontró el archivo MP4 del clip.')
        if body.provider == 'buffer' and not https_url(body.media_url):
            raise HTTPException(422,'Buffer necesita un enlace HTTPS público y directo al MP4.')
        due = schedule_time(body)
        key = load_key(body.provider)
        ident = uuid.uuid4().hex
        reserved = creating = False
        try:
            with client() as http:
                target = next((a for a in accounts(http,body.provider,key) if a['id']==body.account_id),None)
                if not target: raise HTTPException(422,'La cuenta no está disponible para esta clave.')
                if target['platform']=='youtube' and not body.title.strip(): raise HTTPException(422,'YouTube requiere un título.')
                if target['platform']=='tiktok' and body.mode!='draft':
                    if body.provider != 'zernio':
                        raise HTTPException(422,'Con Buffer, envía TikTok como borrador.')
                    if not body.tiktok or not body.tiktok.consent:
                        raise HTTPException(422,'TikTok necesita privacidad, interacciones y tu aceptación de sus condiciones.')
                with studio.db() as c:
                    c.execute("DELETE FROM social_posts WHERE clip_id=? AND provider=? AND account_id=? AND status='failed'",
                              (cid,body.provider,target['id']))
                    cursor = c.execute('''INSERT OR IGNORE INTO social_posts(id,clip_id,provider,account_id,account_name,platform,mode,created_at,scheduled_for,status)
                        VALUES (?,?,?,?,?,?,?,?,?,?)''',(ident,cid,body.provider,target['id'],target['name'],target['platform'],body.mode,time.time(),due,'sending'))
                    if not cursor.rowcount: raise HTTPException(409,'Ya hay un envío para este clip y cuenta. Revisa el historial.')
                reserved = True
                media = upload_zernio(http,key,file) if body.provider=='zernio' else body.media_url
                cover = None
                cover_file = file.with_name(file.stem + '.cover.jpg')
                if body.provider=='zernio' and cover_file.exists():
                    try: cover = upload_zernio(http,key,cover_file,'image/jpeg')
                    except Exception: cover = None   # a missing cover must never block the post
                due = schedule_time(body)  # Never let an upload turn a schedule into a post-now.
                creating = True
                remote_id = create_remote(http,key,body,target,media,ident,due,cover)
                with studio.db() as c:
                    c.execute("UPDATE social_posts SET remote_id=?,status='unverified' WHERE id=?",(remote_id,ident))
                return verify(http,receipt(ident),key)
        except (RemoteFailure, HTTPException, OSError, KeyError, ValueError, TypeError, AttributeError) as exc:
            if reserved:
                with studio.db() as c:
                    if not creating or (isinstance(exc,RemoteFailure) and exc.rejected):
                        c.execute('DELETE FROM social_posts WHERE id=?',(ident,))
                    else:
                        c.execute("UPDATE social_posts SET status='unknown' WHERE id=?",(ident,))
            if isinstance(exc,HTTPException): raise
            detail = str(exc) if isinstance(exc,RemoteFailure) else 'No se pudo completar el envío.'
            if creating and not (isinstance(exc,RemoteFailure) and exc.rejected):
                detail += ' No se reenviará automáticamente. Comprueba el historial y tu proveedor.'
            raise HTTPException(502,detail) from None
