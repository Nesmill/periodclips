"""PeriodClips: automatic local clipping desk. No paid APIs and no social publishing."""
import os, json, time, uuid, re, shutil, sqlite3, subprocess, threading, contextlib
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from autoclips import capture_command, deletable_chunks, av_offset, prepare_capture_input
from editorial import caption_ass, caption_ass_timed, duplicate_text, review_record
from storyboard import snap_bounds, build_cuts, remap, total as cuts_total, detect_silences, cuts_around_silences
import beats, prefs, clip_quality, hype, review_lane, stream_profile, review_batch
import reframe
import proc as winproc
from autoclips import prune_previews

ROOT=Path(__file__).resolve().parent
DATA=Path(os.environ.get('CLIP_DATA',ROOT/'data')).resolve()
DATA.mkdir(exist_ok=True,parents=True)
DB=DATA/'auto.sqlite3'
FFMPEG=shutil.which('ffmpeg'); PROBE=shutil.which('ffprobe'); YTDLP=shutil.which('yt-dlp') or shutil.which('yt-dlp',path=str(ROOT/'.venv'/'Scripts'))
def _media_settings():
    try:return json.loads((DATA/'settings.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):return {}
# Video data (live buffers, batches, lead previews, draft sources, finished clips) lives in
# MEDIA, which the user can relocate; the database and settings always stay in DATA.
# Earlier video folders the user chose to leave behind stay readable through media_path().
MEDIA=Path(_media_settings().get('media_dir') or DATA).resolve()
MEDIA_PREVIOUS=[Path(p) for p in _media_settings().get('media_previous',[]) if Path(p).resolve()!=MEDIA]
LIVE=MEDIA/'live'
for d in ('live','auto_clips'): (MEDIA/d).mkdir(parents=True,exist_ok=True)
def media_path(sub,name):
    """Existing item in the current video folder or a left-behind one; new items go to MEDIA."""
    for base in (MEDIA,*MEDIA_PREVIOUS):
        p=base/sub/name
        if p.exists():return p
    return MEDIA/sub/name
def review_file(ident,suffix='.mp4'):
    return media_path('review',ident+'.mp4').parent/(ident+suffix)
def batch_dir(bid):return media_path('batches',bid)
GUARD=threading.RLock(); MODEL_LOCK=threading.Lock(); threads={}; captures={}; stops={}; model=None; closing=threading.Event()

@contextlib.contextmanager
def db():
    c=sqlite3.connect(DB,timeout=20); c.row_factory=sqlite3.Row
    try:
        with c: yield c
    finally:
        c.close()
with db() as c:
    c.executescript('''PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,url TEXT,created REAL,status TEXT,note TEXT,reconnects INTEGER DEFAULT 0,attempt INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS chunks(session_id TEXT,name TEXT,attempt INTEGER,seq INTEGER,status TEXT,duration REAL DEFAULT 0,speech TEXT DEFAULT '[]',error TEXT,PRIMARY KEY(session_id,name));
CREATE TABLE IF NOT EXISTS moments(id TEXT PRIMARY KEY,session_id TEXT,created REAL,path TEXT,start_chunk TEXT,start REAL,end REAL,score INTEGER,text TEXT,reason TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,session_id TEXT,created REAL,kind TEXT,message TEXT);
CREATE TABLE IF NOT EXISTS sources(session_id TEXT PRIMARY KEY,title TEXT,channel TEXT,video_id TEXT,extracted REAL);
CREATE TABLE IF NOT EXISTS review_leads(id TEXT PRIMARY KEY,session_id TEXT,created REAL,kind TEXT,status TEXT,reason TEXT,anchor REAL,duration REAL DEFAULT 0);
CREATE INDEX IF NOT EXISTS review_leads_session ON review_leads(session_id,kind,created);
CREATE TABLE IF NOT EXISTS lead_feedback(lead_id TEXT PRIMARY KEY,session_id TEXT NOT NULL,kind TEXT NOT NULL,verdict TEXT NOT NULL,lead_created REAL NOT NULL,anchor REAL NOT NULL,duration REAL NOT NULL,reason TEXT NOT NULL,judged REAL NOT NULL,coverage TEXT);
CREATE INDEX IF NOT EXISTS lead_feedback_session ON lead_feedback(session_id,kind,verdict);
CREATE TABLE IF NOT EXISTS source_profiles(session_id TEXT PRIMARY KEY,profile TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY,session_id TEXT NOT NULL,created REAL NOT NULL,status TEXT NOT NULL,target_seconds REAL NOT NULL,seconds REAL NOT NULL DEFAULT 0,note TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS batch_chunks(batch_id TEXT NOT NULL,position INTEGER NOT NULL,name TEXT NOT NULL,attempt INTEGER NOT NULL,seq INTEGER NOT NULL,duration REAL NOT NULL,speech TEXT NOT NULL,wall_start REAL,PRIMARY KEY(batch_id,name));
''')
try:
    with db() as c: c.execute('ALTER TABLE moments ADD COLUMN framing TEXT')
except sqlite3.OperationalError:
    pass
for column, kind in (('beat','TEXT'), ('beat_score','REAL'), ('kept','INTEGER'), ('final_score','REAL'), ('watchlist','INTEGER DEFAULT 0')):
    try:
        with db() as c: c.execute(f'ALTER TABLE moments ADD COLUMN {column} {kind}')
    except sqlite3.OperationalError:
        pass
try:
    with db() as c: c.execute("ALTER TABLE sessions ADD COLUMN language TEXT DEFAULT 'auto'")
except sqlite3.OperationalError:
    pass
try:
    with db() as c: c.execute("ALTER TABLE sessions ADD COLUMN vod INTEGER DEFAULT 0")
except sqlite3.OperationalError:
    pass
try:
    with db() as c: c.execute('ALTER TABLE review_leads ADD COLUMN wall_at REAL')
except sqlite3.OperationalError:
    pass
try:
    with db() as c: c.execute('ALTER TABLE lead_feedback ADD COLUMN wall_at REAL')
except sqlite3.OperationalError:
    pass
PREFS_PATH = DATA / 'preferences.json'
SETTINGS_PATH = DATA / 'settings.json'

def load_settings():
    try:
        return json.loads(SETTINGS_PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}

def save_settings(values):
    SETTINGS_PATH.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding='utf-8')

def remember_url(url):
    """Keep the last link the user actually entered, not just the last session's."""
    state=load_settings(); state['last_url']=url; save_settings(state)

def audio_trim():
    """Manual fine-tune in seconds: whatever the measurement still misses."""
    try:
        return max(-1.5, min(1.5, float(load_settings().get('audio_trim_ms', 0)) / 1000))
    except (TypeError, ValueError):
        return 0.0

def event(sid,kind,message):
    with db() as c:
        c.execute('INSERT INTO events(session_id,created,kind,message) VALUES(?,?,?,?)',(sid,time.time(),kind,message))
        c.execute('UPDATE sessions SET note=? WHERE id=?',(message,sid))

def set_status(sid,status):
    with db() as c:c.execute('UPDATE sessions SET status=? WHERE id=?',(status,sid))

def session(sid):
    with db() as c:r=c.execute('SELECT * FROM sessions WHERE id=?',(sid,)).fetchone()
    if not r: raise HTTPException(404,'Sesión no encontrada')
    return dict(r)

def frame_size(path):
    p=winproc.run([PROBE,'-v','error','-select_streams','v:0','-show_entries','stream=width,height','-of','json',str(path)],capture_output=True,text=True,timeout=30,check=True)
    v=json.loads(p.stdout)['streams'][0]; return int(v['width']),int(v['height'])

def probe(path):
    p=winproc.run([PROBE,'-v','error','-show_entries','format=duration:stream=codec_type,width,height','-of','json',str(path)],capture_output=True,text=True,timeout=30,check=True)
    d=json.loads(p.stdout); kinds={s['codec_type'] for s in d['streams']}
    if not {'video','audio'}<=kinds: raise RuntimeError('Falta video o audio; no se eliminará la fuente')
    return float(d['format']['duration'])

def fps_of(path):
    try:
        p=winproc.run([PROBE,'-v','error','-select_streams','v:0','-show_entries','stream=r_frame_rate','-of','default=nw=1:nk=1',str(path)],capture_output=True,text=True,timeout=20,check=True)
        num,den=(p.stdout.strip().split('/')+['1'])[:2]
        rate=float(num)/float(den or 1)
        return round(rate) if 10 <= rate <= 120 else 30
    except Exception:
        return 30

def command(args,timeout=180,cwd=None):
    p=winproc.run(args,capture_output=True,text=True,timeout=timeout,cwd=cwd)
    if p.returncode: raise RuntimeError('FFmpeg no pudo procesar el archivo; fuente conservada')

def get_model():
    global model
    if model is None:
        from faster_whisper import WhisperModel
        opts=dict(device='cpu',compute_type='int8',cpu_threads=4,num_workers=1,download_root=str(ROOT/'models'/'base'))
        try:model=WhisperModel('base',local_files_only=True,**opts)
        except Exception:model=WhisperModel('base',**opts)   # first run on a new install: download once (~150 MB)
    return model

def transcribe(path, language='auto', *, word_timestamps=False):
    """Local ASR on a normalized copy: stream audio is often very quiet (-40 dB
    mean), and Whisper base returns nothing on it without gain.

    language='auto' lets Whisper detect it (the shows switch between Spanish and
    English); a fixed code is only passed when the user picks one.
    """
    lang=None if not language or language=='auto' else language
    with MODEL_LOCK:
        m=get_model()
        src=Path(path)
        audio=src.with_suffix('.asr.wav')
        try:
            command([FFMPEG,'-hide_banner','-loglevel','error','-y','-i',str(src),'-vn','-ac','1','-ar','16000','-af','loudnorm=I=-16:TP=-1.5:LRA=11',str(audio)],timeout=300)
            segments,info=m.transcribe(str(audio),language=lang,beam_size=2,vad_filter=True,condition_on_previous_text=False,word_timestamps=word_timestamps)
            segments=list(segments)
        finally:
            audio.unlink(missing_ok=True)
        result=[]
        for s in segments:
            if s.no_speech_prob>=0.7 or not s.text.strip():continue
            row={'start':s.start,'end':s.end,'text':s.text.strip()}
            if word_timestamps:
                row['words']=[{'start':w.start,'end':w.end,'text':w.word.strip()} for w in (s.words or [])
                              if 0<=w.start<w.end and w.word.strip()]
            result.append(row)
        return result

def transcribe_words(path, language='auto'):
    return transcribe(path,language,word_timestamps=True)

def register(sid,attempt,final=False):
    folder=LIVE/sid; files=sorted(folder.glob(f'a{attempt:03d}_*.ts'))
    if not final: files=files[:-1]
    with db() as c:
        for f in files:
            seq=int(f.stem.split('_')[1]); c.execute("INSERT OR IGNORE INTO chunks(session_id,name,attempt,seq,status) VALUES(?,?,?,?,'pending')",(sid,f.name,attempt,seq))

def export_moment(sid, rows, candidate):
    decision=candidate.get('editorial')
    proposal=decision['clips'][0] if decision else None
    folder=LIVE/sid; cid=uuid.uuid4().hex; dest=clips_dir()/f'{cid}.mp4'
    manifest=folder/f'{cid}.concat'; joined=folder/f'{cid}.joined.ts'
    manifest.write_text('\n'.join("file '"+(folder/r['name']).as_posix()+"'" for r in rows),encoding='utf-8')
    try:
        command([FFMPEG,'-hide_banner','-loglevel','error','-y','-f','concat','-safe','0','-i',str(manifest),'-map','0:v:0','-map','0:a:0','-c','copy',str(joined)])
        source_url=session(sid)['url']
        from urllib.parse import parse_qs
        parsed=urlparse(source_url)
        source_id=parse_qs(parsed.query).get('v',[parsed.path.rstrip('/').split('/')[-1]])[0]
        speech=[];offset=0
        for row in rows:
            speech.extend(dict(s,start=s['start']+offset,end=s['end']+offset) for s in json.loads(row.get('speech','[]')))
            offset+=float(row.get('duration',0))
        subtitle=dest.with_suffix('.ass')
        with db() as c:identity=c.execute('SELECT title,channel FROM sources WHERE session_id=?',(sid,)).fetchone()
        platform='Twitch' if parsed.hostname in ('twitch.tv','www.twitch.tv','m.twitch.tv') else 'YouTube'
        channel=str(identity['channel'] or platform)[:35] if identity else platform
        source_label=f'{platform} / {channel}' if platform=='Twitch' and channel!=platform else (channel+' / '+source_id)
        # Edit decisions: start/end on a sentence, drop the long silences inside.
        start,end=(candidate['start'],candidate['end']) if proposal else snap_bounds(speech,candidate['start'],candidate['end'])
        if not proposal and end-start>38:
            end=start+38
            start,end=snap_bounds(speech,start,end)
        # Label the moment, but never let the classifier starve the queue:
        # only a silent/uninteresting window is dropped.
        beat=beats.classify([s for s in speech if start<=s['start']<=end], beats.audio_features(joined,start,end-start))
        state=prefs.load(PREFS_PATH)
        bias=prefs.bias_for(state,beat['dominant'],'solo',end-start)
        final=round(float(candidate['score'])*bias,2)
        if not proposal and beat['dominant']=='calma' and final<3:
            event(sid,'analysis','Descartado sin exportar: minuto tranquilo, sin señal para un clip')
            return {'skipped':True,'beat':beat['dominant'],'score':final}
        def media_duration(path):
            p=winproc.run([PROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],capture_output=True,text=True,timeout=20)
            try: return float(p.stdout.strip())
            except ValueError: return None

        joined_len=media_duration(joined) or (end-start)
        if proposal:
            if end>joined_len+0.15:
                raise RuntimeError('El material termina antes del remate; fuente conservada')
            cuts=[(clip_quality.seconds(s['start']),clip_quality.seconds(s['end'])) for s in proposal['segments']]
        else:
            if end>joined_len: end=max(start+5,joined_len)
            cuts=build_cuts(speech,start,end)
            window=end-start
            silences=detect_silences(joined,start,window,noise='-30dB',min_silence=0.6)
            audio_cuts=cuts_around_silences(window,silences)
            if cuts_total(audio_cuts) <= cuts_total(cuts)-1.5 and cuts_total(audio_cuts) >= 0.55*window:
                cuts=[(start+a,start+b) for a,b in audio_cuts]
            if cuts_total(cuts)<8: cuts=[(start,end)]

        def render(plan_cuts):
            out_duration=cuts_total(plan_cuts)
            subtitle.write_text(caption_ass_timed(remap(speech,plan_cuts),out_duration,source_label,
                                title=proposal['on_screen_title_hook'] if proposal else None),encoding='utf-8')
            draw=[]
            for a,b in plan_cuts:
                shot=reframe.plan(joined,a,b-a)
                base=a if proposal else a-start
                if not shot['segments']:
                    draw.append({'start':base,'end':base+(b-a),'mode':'wide','rect':(0,0,0,0),'zoom':1.0})
                else:
                    for seg in shot['segments']:
                        draw.append(dict(seg,start=base+seg['start'],end=base+seg['end']))
            base_cmd=[FFMPEG,'-hide_banner','-loglevel','error','-y',*accurate_seek(start),str(joined),*after_seek(start),'-t',str(end-start)]
            if proposal:
                # The graph owns every cut and the timeline. An input seek on
                # joined TS can jump to a later keyframe and silently lose setup.
                base_cmd=[FFMPEG,'-hide_banner','-loglevel','error','-y','-i',str(joined)]
            tail=['-c:v','libx264','-preset','veryfast','-crf','23','-c:a','aac','-movflags','+faststart',str(dest)]
            if draw:
                graph,_=reframe.ffmpeg_graph(draw,subtitle.name,fps=fps_of(joined))
                cmd=base_cmd+['-filter_complex',graph,'-map','[vout]','-map','[ac]']+tail
                framing={'mode':'+'.join(sorted({d['mode'] for d in draw})),'segments':draw}
            else:   # no face model / unreadable frames: keep the previous safe padded fit
                cmd=base_cmd+['-vf','scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2:color=0x10110f,setsar=1,ass=filename='+subtitle.name]+tail
                draw=[]; framing={'mode':'fit','segments':[]}
            command(cmd,timeout=300,cwd=dest.parent)
            return out_duration,draw,framing

        out_duration,draw,framing=render(cuts)
        actual=probe(dest)
        if proposal and (not 12<=actual<=58 or abs(actual-out_duration)>0.35):
            raise RuntimeError('La exportación no coincide con el montaje editorial; fuente conservada')
        if abs(actual-out_duration)>max(2.5,0.04*out_duration):
            # A keyframe seek or an overrun can shorten the join: retry whole.
            cuts=[(start,end)]
            out_duration,draw,framing=render(cuts)
            actual=probe(dest)
            if abs(actual-out_duration)>max(3.0,0.05*out_duration):
                raise RuntimeError('Duración de exportación no válida; fuente conservada')
        provenance=review_record(source_url,True)
        if proposal:
            provenance['editorial_selection']=decision
            provenance['editorial_score_type']='offline_heuristic_not_predicted_performance'
        if identity:provenance.update({'source_title':identity['title'],'source_channel':identity['channel']})
        provenance.update({'clip_id':cid,'source_chunks':[r['name'] for r in rows],'start_seconds_in_window':round(start,2),'end_seconds_in_window':round(end,2),'transcript':candidate['text'],'created':time.time(),
                           'beat':{'kind':beat['dominant'],'label':beats.LABEL[beat['dominant']],'scores':beat['scores'],'worth_clipping':beat['worth_clipping']},'score':{'raw':candidate['score'],'bias':bias,'final':final},
                           'edit':{'cuts':len(cuts),'removed_seconds':round((end-start)-out_duration,2),'duration':round(out_duration,2),'cuts_list':[[round(a,2),round(b,2)] for a,b in cuts]},
                           'framing':{'mode':framing['mode'],'shots':[{'start':round(s['start'],2),'end':round(s['end'],2),'mode':s['mode']} for s in draw]}})
        dest.with_suffix('.json').write_text(json.dumps(provenance,ensure_ascii=False,indent=2),encoding='utf-8')
        with db() as c:
            c.execute('''INSERT INTO moments(id,session_id,created,path,start_chunk,start,end,score,text,reason,framing,beat,beat_score,kept,final_score)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                      (cid,sid,time.time(),clip_ref(dest),rows[0]['name'],start,end,candidate['score'],candidate['text'],candidate['reason'],framing['mode'],beat['dominant'],beat['scores'][beat['dominant']],None,final))
        event(sid,'clip',f'Nuevo clip ({beats.LABEL[beat["dominant"]].lower()}) · revísalo antes de publicarlo')
        return {'skipped':False,'id':cid}
    except Exception:
        for suffix in ('.mp4','.ass','.json'):dest.with_suffix(suffix).unlink(missing_ok=True)
        raise
    finally:
        manifest.unlink(missing_ok=True); joined.unlink(missing_ok=True)

def analyze_chunk(sid,row):
    folder=LIVE/sid; src=folder/row['name']
    # Persist transcription first. Render errors may be retried without a paid call.
    duration=probe(src)
    lang=(session(sid).get('language') or 'auto')
    speech=transcribe(src,lang)
    curve=None
    try:
        db_env, flux_env = hype.envelope(src)
        curve = hype.hype_curve(db_env, flux_env)
    except Exception:
        curve = None
    with db() as c:
        c.execute('UPDATE chunks SET duration=?,speech=? WHERE session_id=? AND name=?',(duration,json.dumps(speech,ensure_ascii=False),sid,row['name']))
        prev=c.execute("SELECT * FROM chunks WHERE session_id=? AND attempt=? AND seq=? AND status='done'",(sid,row['attempt'],row['seq']-1)).fetchone()
    rows=[]; combined=[]; offset=0
    if prev and (folder/prev['name']).exists():
        prev=dict(prev); rows.append(prev); offset=prev['duration']; combined.extend(json.loads(prev['speech']))
    rows.append(dict(row,duration=duration,speech=json.dumps(speech,ensure_ascii=False))); combined.extend(dict(s,start=s['start']+offset,end=s['end']+offset) for s in speech)
    with db() as c:
        identity=c.execute('SELECT title FROM sources WHERE session_id=?',(sid,)).fetchone()
        profile=stream_profile.detect(identity['title'] if identity else '',combined)
        c.execute('INSERT OR REPLACE INTO source_profiles VALUES(?,?)',(sid,json.dumps(profile,ensure_ascii=False)))
    story=stream_profile.reality_lead(combined,duration+offset,fresh_after=offset,curve=curve) if profile['kind']=='reality' else None
    decision=clip_quality.select(combined,duration+offset,fresh_after=offset,curve=curve) if not story else {'clips':[]}
    if decision['clips']:
        proposal=decision['clips'][0]
        start=clip_quality.seconds(proposal['segments'][0]['start'])
        end=clip_quality.seconds(proposal['segments'][-1]['end'])
        candidate=dict(start=start,end=end,score=proposal['viral_score'],editorial=decision,
                       text=' '.join(s['text'] for s in combined if s['end']>start and s['start']<end),
                       reason=f"{proposal['on_screen_title_hook']} · {proposal['trigger_type']} · Revisión editorial")
        # Suppress near-identical excerpts within our own library, not an assertion
        # about duplicates or rights across external social platforms.
        with db() as c: existing=c.execute('SELECT text FROM moments ORDER BY created DESC LIMIT 1000').fetchall()
        duplicate=any(duplicate_text(candidate['text'],x['text']) for x in existing)
        if not duplicate: export_moment(sid,rows,candidate)
    story_saved=False
    if story or (not decision['clips'] and curve is not None):
        try:
            if story:story_saved=save_story_lead(sid,rows,offset,story)
            else:scan_review_lead(sid,src,curve,duration,profile=profile['kind'])
        except Exception:
            event(sid,'review','No se pudo preparar una pista para este segmento.')
    with db() as c:c.execute("UPDATE chunks SET status='done',error=NULL WHERE session_id=? AND name=?",(sid,row['name']))
    if story and story_saved:
        msg='Pista para revisar · '+story['label']
    elif decision['clips']:
        msg='Minuto analizado · propuesta editorial'+(' · repetida, no se exportó' if duplicate else '')
    elif not speech:
        msg='Minuto sin voz detectable · el audio de la fuente suena muy bajo; se descarta'
    else:
        msg='Minuto analizado · sin gancho y remate verificables en la transcripción; no se exportó'
    event(sid,'analysis',msg)

REVIEW_ROOT=MEDIA/'review'
REVIEW_ROOT.mkdir(exist_ok=True)
REVIEW_LOCK=threading.RLock()

def chunk_wall_start(path,duration):
    """Wall-clock start of a closed archive/preview file: its last write minus its length."""
    try:return Path(path).stat().st_mtime-float(duration)
    except OSError:return time.time()-float(duration)

def add_review(sid,kind,reason,anchor,wall_at=None):
    with REVIEW_LOCK, db() as c:
        if kind=='manual' and c.execute("SELECT COUNT(*) FROM review_leads WHERE kind='manual'").fetchone()[0]>=50:
            raise HTTPException(409,'Hay 50 marcas guardadas. Descarta alguna para añadir otra.')
        ident=uuid.uuid4().hex
        c.execute('INSERT INTO review_leads(id,session_id,created,kind,status,reason,anchor,wall_at) VALUES(?,?,?,?,?,?,?,?)',
                  (ident,sid,time.time(),kind,'preparing',reason,anchor,wall_at))
        return ident

# MPEG-TS has no index, so an input seek (-ss before -i) lands near the time and
# FFmpeg then waits for the next decodable frame: the picture started seconds
# after the voice. Seek on input to a point well before (covers GOPs up to 12 s),
# then decode the rest exactly with an output seek.
SEEK_SLACK=12.0
def accurate_seek(start):
    return ['-ss',f'{max(0.0,start-SEEK_SLACK):.3f}','-i']
def after_seek(start):
    return ['-ss',f'{start-max(0.0,start-SEEK_SLACK):.3f}']

def render_review(ident,source,start,length):
    dest=REVIEW_ROOT/f'{ident}.mp4'; temp=dest.with_suffix('.part.mp4')
    try:
        command([FFMPEG,'-v','error','-y','-threads','2',*accurate_seek(start),str(source),*after_seek(start),'-t',f'{length:.3f}',
                 '-map','0:v:0','-map','0:a:0','-vf','scale=w=min(960\\,iw):h=-2','-c:v','libx264','-threads','2',
                 '-preset','ultrafast','-crf','25','-c:a','aac','-movflags','+faststart',str(temp)],timeout=90)
        actual=probe(temp)
        if actual<2 or abs(actual-length)>1.5:raise ValueError('Recorte incompleto')
        temp.replace(dest)
        with db() as c:c.execute("UPDATE review_leads SET status='ready',duration=? WHERE id=?",(actual,ident))
    finally:
        temp.unlink(missing_ok=True)

def save_story_lead(sid,rows,offset,story):
    with db() as c:
        if c.execute("SELECT 1 FROM review_leads WHERE session_id=? AND kind='story' AND status='ready' AND created>?",(sid,time.time()-45)).fetchone():return
    folder=LIVE/sid
    host=rows[-1] if story['at']>=offset else rows[0]
    within=story['at']-(offset if host is rows[-1] else 0)
    ident=add_review(sid,'story',story['label']+' · '+story['reason'],story['at']-story['start'],wall_at=chunk_wall_start(folder/host['name'],host['duration'])+within)
    manifest=REVIEW_ROOT/f'{ident}.story.concat'; joined=REVIEW_ROOT/f'{ident}.story.ts'
    try:
        if offset and story['start']<offset:
            manifest.write_text('\n'.join("file '"+(folder/r['name']).as_posix()+"'" for r in rows),encoding='utf-8')
            command([FFMPEG,'-v','error','-y','-f','concat','-safe','0','-i',str(manifest),'-map','0:v:0','-map','0:a:0','-c','copy',str(joined)],timeout=45)
            source,start=joined,story['start']
        else:
            source,start=folder/rows[-1]['name'],story['start']-offset
        render_review(ident,source,start,story['end']-story['start'])
    except Exception:
        with db() as c:c.execute('DELETE FROM review_leads WHERE id=?',(ident,))
        raise
    finally:
        manifest.unlink(missing_ok=True);joined.unlink(missing_ok=True)
    prune_review_leads()
    return True

def scan_review_lead(sid,src,curve,duration,*,profile='general'):
    with db() as c:
        recent=c.execute("SELECT 1 FROM review_leads WHERE session_id=? AND kind IN ('visual','story') AND status='ready' AND created>?",(sid,time.time()-(180 if profile=='reality' else 90))).fetchone()
    if recent:return
    hit=review_lane.scan(FFMPEG,src,curve,profile=profile)
    if hit is None:return
    start=max(0,hit['at']-8); length=min(18,duration-start)
    if length<12:return
    ident=add_review(sid,'visual','Cambios de imagen sostenidos cerca de un pico de audio. Verifica el contexto.',hit['at']-start,
                     wall_at=chunk_wall_start(src,duration)+hit['at'])
    try:render_review(ident,src,start,length)
    except Exception:
        with db() as c:c.execute('DELETE FROM review_leads WHERE id=?',(ident,))
        raise
    prune_review_leads()

def prune_review_leads():
    with REVIEW_LOCK, db() as c:
        # Per stream, so one busy source cannot push another's leads out of the queue.
        old=c.execute("""SELECT id FROM (SELECT id,ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY created DESC) AS n
                         FROM review_leads WHERE kind IN ('visual','story') AND status='ready') WHERE n>24""").fetchall()
        for item in old:
            for suffix in ('.mp4','.jpg'):review_file(item['id'],suffix).unlink(missing_ok=True)
            c.execute('DELETE FROM review_leads WHERE id=?',(item['id'],))

def preserve_mark(ident,sid,attempt,staging,chosen,anchor):
    folder=LIVE/sid
    elapsed=sum(row[1] for row in chosen); last=chosen[-1][0]
    try:
        deadline=time.monotonic()+22
        while elapsed<anchor+review_lane.POST and time.monotonic()<deadline and not closing.is_set():
            state=session(sid)
            try:
                _,items=review_lane.parse_playlist((folder/'live.m3u8').read_text(encoding='utf-8'),attempt)
            except OSError:
                if state['attempt']!=attempt or state['status']!='recording':break
                closing.wait(.5)
                continue
            for seq,duration,name in items:
                if seq!=last+1:continue
                with staging.open('ab') as f, (folder/name).open('rb') as part:shutil.copyfileobj(part,f)
                last=seq; elapsed+=duration
                if elapsed>=anchor+review_lane.POST:break
            if elapsed>=anchor+review_lane.POST or state['attempt']!=attempt or state['status']!='recording':break
            closing.wait(.5)
        start=max(0,anchor-review_lane.PRE); length=min(elapsed,anchor+review_lane.POST)-start
        if elapsed<anchor+review_lane.POST-.15:
            with db() as c:c.execute("UPDATE review_leads SET reason=? WHERE id=?",('Marca manual · la señal no entregó todo el contexto posterior.',ident))
        with db() as c:c.execute('UPDATE review_leads SET anchor=? WHERE id=?',(anchor-start,ident))
        render_review(ident,staging,start,length)
        staging.unlink(missing_ok=True)
    except Exception:
        with db() as c:c.execute("UPDATE review_leads SET status='error',reason=? WHERE id=?",('No se pudo abrir el recorte. Se conservaron los fragmentos copiados.',ident))

def cleanup(sid):
    with db() as c: rows=[dict(x) for x in c.execute('SELECT * FROM chunks WHERE session_id=? ORDER BY attempt,seq',(sid,))]
    for name in deletable_chunks(rows):
        (LIVE/sid/name).unlink(missing_ok=True)
        with db() as c:c.execute("UPDATE chunks SET status='deleted',speech='[]' WHERE session_id=? AND name=?",(sid,name))

BATCH_ROOT=MEDIA/'batches'
BATCH_ROOT.mkdir(exist_ok=True)
BATCH_LOCK=threading.RLock()
BATCH_MIN_FREE=10*1024**3
BASE_URL=f"http://127.0.0.1:{os.environ.get('CLIP_PORT','8765')}"

def create_batch(sid,minutes):
    minutes=int(minutes)
    if not 1<=minutes<=180:raise HTTPException(422,'El lote debe durar entre 1 y 180 minutos.')
    with BATCH_LOCK, db() as c:
        if c.execute("SELECT 1 FROM batches WHERE session_id=? AND status='collecting'",(sid,)).fetchone():
            raise HTTPException(409,'Esta captura ya está guardando un lote.')
        bid=uuid.uuid4().hex
        c.execute("INSERT INTO batches(id,session_id,created,status,target_seconds) VALUES(?,?,?,'collecting',?)",(bid,sid,time.time(),minutes*60))
    (BATCH_ROOT/bid).mkdir(parents=True,exist_ok=True)
    event(sid,'review',f'Guardando {minutes} min completos para revisión posterior')
    return bid

def batch_manifest(bid):
    with db() as c:
        batch=c.execute('SELECT * FROM batches WHERE id=?',(bid,)).fetchone()
        if not batch:raise HTTPException(404,'Lote no encontrado.')
        sid=batch['session_id']
        chunks=[dict(r) for r in c.execute('SELECT * FROM batch_chunks WHERE batch_id=? ORDER BY position',(bid,))]
        source=c.execute('SELECT title,channel FROM sources WHERE session_id=?',(sid,)).fetchone()
        leads=[dict(r) for r in c.execute('SELECT l.*,f.verdict,f.coverage FROM review_leads l LEFT JOIN lead_feedback f ON f.lead_id=l.id WHERE l.session_id=? AND l.wall_at IS NOT NULL',(sid,))]
        # A judgment outlives its discarded or pruned review video; keep it in the record.
        leads+=[dict(r) for r in c.execute('''SELECT lead_id AS id,kind,reason,verdict,coverage,wall_at,'discarded' AS status FROM lead_feedback f
                    WHERE session_id=? AND wall_at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM review_leads l WHERE l.id=f.lead_id)''',(sid,))]
        clips=[dict(r) for r in c.execute('SELECT id,start_chunk,start,end,text,kept FROM moments WHERE session_id=?',(sid,))]
    return review_batch.manifest(dict(batch),session(sid),dict(source) if source else {},chunks,leads,clips,BASE_URL)

def write_batch_docs(bid):
    m=batch_manifest(bid)
    folder=batch_dir(bid); folder.mkdir(parents=True,exist_ok=True)
    (folder/'manifest.json').write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding='utf-8')
    (folder/'TRANSCRIPT.md').write_text(review_batch.transcript_md(m),encoding='utf-8')
    (folder/'AI-REVIEW.md').write_text(review_batch.review_md(m),encoding='utf-8')
    return m

def finish_batch(bid,note=''):
    with BATCH_LOCK, db() as c:
        row=c.execute('SELECT session_id,status FROM batches WHERE id=?',(bid,)).fetchone()
        if not row or row['status']!='collecting':return
        c.execute("UPDATE batches SET status='ready',note=? WHERE id=?",(note,bid))
    write_batch_docs(bid)
    event(row['session_id'],'review','Lote listo para revisión'+(f' · {note}' if note else ''))

def preserve_for_batch(sid,name):
    """Keep an analyzed archive minute for the session's collecting batch.

    A hard link costs no extra disk space and survives the rolling live
    cleanup, which only removes the link inside the live folder.
    """
    with BATCH_LOCK:
        with db() as c:
            batch=c.execute("SELECT * FROM batches WHERE session_id=? AND status='collecting'",(sid,)).fetchone()
            row=c.execute("SELECT * FROM chunks WHERE session_id=? AND name=? AND status='done'",(sid,name)).fetchone()
        if not batch or not row:return
        bid=batch['id']; src=LIVE/sid/name; dest=batch_dir(bid)/name
        if shutil.disk_usage(MEDIA).free<BATCH_MIN_FREE:
            finish_batch(bid,'se cerró antes por poco espacio en disco');return
        dest.parent.mkdir(parents=True,exist_ok=True)
        if not dest.exists():
            try:os.link(src,dest)
            except OSError:shutil.copy2(src,dest)
        with db() as c:
            position=c.execute('SELECT count(*) FROM batch_chunks WHERE batch_id=?',(bid,)).fetchone()[0]
            c.execute('INSERT OR IGNORE INTO batch_chunks VALUES(?,?,?,?,?,?,?,?)',
                      (bid,position,name,row['attempt'],row['seq'],row['duration'],row['speech'],chunk_wall_start(dest,row['duration'])))
            total=c.execute('SELECT coalesce(sum(duration),0) FROM batch_chunks WHERE batch_id=?',(bid,)).fetchone()[0]
            c.execute('UPDATE batches SET seconds=? WHERE id=?',(total,bid))
        if total>=batch['target_seconds']-1:finish_batch(bid)

def finish_session_batches(sid,note='la captura terminó antes de completar el tiempo'):
    with db() as c:ids=[r['id'] for r in c.execute("SELECT id FROM batches WHERE session_id=? AND status='collecting'",(sid,))]
    for bid in ids:finish_batch(bid,note)

def calibrate_offset(sources, video_id, workdir):
    """Measure the real audio lead from the content, once per stream.

    Manifest arithmetic lies: the playlists can differ by a whole segment while
    the actual speech sits ~1 s off. So a short silent sample of both renditions
    is compared (mouth movement vs speech energy) and the answer is cached per
    video id.
    """
    import lipsync
    cache = load_settings().get('sync_offsets') or {}
    if video_id and video_id in cache:
        return float(cache[video_id]), 'cache'
    if len(sources) != 2:
        return 0.0, 'single'
    probe = Path(workdir) / 'probe'
    probe.mkdir(exist_ok=True)
    video, audio = probe / 'v.mp4', probe / 'a.m4a'
    try:
        p1 = winproc.popen([FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-t', '28', '-i', sources[0], '-c', 'copy', str(video)])
        p2 = winproc.popen([FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-t', '28', '-i', sources[1], '-c', 'copy', str(audio)])
        p1.wait(timeout=120); p2.wait(timeout=120)
        result = lipsync.estimate(video, audio)
    except Exception:
        result = None
    finally:
        for f in (video, audio):
            f.unlink(missing_ok=True)
    if not result or result.get('score', 0) < 0.3:
        fallback = av_offset(sources)
        return fallback, 'manifest'
    # lipsync reports how far the sound LEADS the picture (negative = early), so
    # the delay to apply is its opposite.
    value = round(max(-2.5, min(2.5, -float(result['seconds']))), 2)
    if video_id:
        state = load_settings()
        offsets = state.get('sync_offsets') or {}
        offsets[video_id] = value
        state['sync_offsets'] = offsets
        save_settings(state)
    return value, 'content'

def analyzer(sid):
    while not closing.is_set():
        with db() as c:
            pending=c.execute("SELECT * FROM chunks WHERE session_id=? AND status='pending' ORDER BY attempt,seq LIMIT 1",(sid,)).fetchone()
        if pending and session(sid)['vod'] and session(sid)['status']=='stopped':
            pending=None   # a stopped upload ends now; its unanalyzed files stay on disk
        if pending:
            try:
                analyze_chunk(sid,dict(pending))
                try:preserve_for_batch(sid,pending['name'])
                except Exception as e:event(sid,'error','No se pudo guardar este minuto en el lote: '+str(e)[:200])
                cleanup(sid)
            except Exception as e:
                with db() as c:c.execute("UPDATE chunks SET status='error',error=? WHERE session_id=? AND name=?",(str(e)[:400],sid,pending['name']))
                event(sid,'error','Análisis detenido para este minuto: '+str(e)[:220]+'. Archivo conservado.')
            continue
        state=session(sid)['status']
        if state=='analyzing':
            set_status(sid,'ended'); event(sid,'analysis','Video analizado completo'); state='ended'
        if state in ('stopped','error','ended'):
            finish_session_batches(sid); break
        closing.wait(2)

# Uploaded videos (not live) download much faster than real time while Whisper
# runs at roughly real time on CPU, so the download is paused while too many
# minutes wait for analysis and resumed once it catches up.
VOD_AHEAD=12; VOD_RESUME=4
def is_uploaded(info):
    return not info.get('is_live') and info.get('live_status') not in ('is_live','is_upcoming')
def backlog_action(pending,paused):
    if not paused and pending>=VOD_AHEAD: return 'pause'
    if paused and pending<=VOD_RESUME: return 'resume'
    return None
def pending_count(sid):
    with db() as c: return c.execute("SELECT count(*) FROM chunks WHERE session_id=? AND status='pending'",(sid,)).fetchone()[0]
def suspend(proc,on):
    import psutil
    try:
        p=psutil.Process(proc.pid)
        for q in [p,*p.children(recursive=True)]:
            (q.suspend if on else q.resume)()
    except psutil.Error: pass

def capture(sid,initial_attempt=0):
    folder=LIVE/sid; folder.mkdir(exist_ok=True); stop=stops[sid]
    attempt=initial_attempt; failures=0
    try:
        while not stop.is_set() and not closing.is_set():
            input_manifest=None
            if attempt:
                with db() as c:c.execute('UPDATE sessions SET attempt=? WHERE id=?',(attempt,sid))
            set_status(sid,'connecting' if attempt==0 else 'reconnecting')
            event(sid,'capture','Conectando a la fuente…' if attempt==0 else 'Intentando reconectar…')
            source=session(sid)['url']
            try:
                # Prefer browser-compatible H.264/AAC HLS; video and audio can be separate.
                p=winproc.run([YTDLP,'--no-playlist','-f','best[vcodec^=avc1][protocol^=m3u8]/bestvideo[vcodec^=avc1][protocol^=m3u8]+bestaudio[protocol^=m3u8]/best[protocol^=m3u8]/best','--dump-single-json',source],capture_output=True,text=True,timeout=90)
                if p.returncode or not p.stdout.strip(): raise RuntimeError('No se pudo obtener la fuente: '+(p.stderr[-350:] or 'sin formatos'))
                info=json.loads(p.stdout)
                if urlparse(source).hostname in ('twitch.tv','www.twitch.tv','m.twitch.tv') and not info.get('is_live'):
                    raise RuntimeError('El canal de Twitch no está en directo.')
                vod=is_uploaded(info)
                if vod and attempt:
                    # never download an upload twice: whatever arrived is analyzed, the rest is reported
                    raise_upload_interrupted(sid); return
                if vod:
                    with db() as c:c.execute('UPDATE sessions SET vod=1 WHERE id=?',(sid,))
                    event(sid,'capture',f"Video subido · {round((info.get('duration') or 0)/60)} min · se descarga y analiza entero")
                formats=info.get('requested_formats',[info])
                sources=[f['url'] for f in formats]
                if len(sources) not in (1,2): raise RuntimeError('Cantidad de pistas no compatible')
                inputs,input_manifest=prepare_capture_input(sources,[f.get('protocol') for f in formats],folder)
                if input_manifest:
                    base_shift,how=0.0,'HLS compartido'
                    event(sid,'capture','Audio y video HLS en la misma entrada · sin desfase automático estimado')
                elif len(sources)==1:
                    base_shift,how=0.0,'fuente combinada'
                else:
                    event(sid,'capture','Midiendo la sincronía de audio (muestra de 28 s)…')
                    base_shift,how=calibrate_offset(sources,info.get('id'),folder)
                shift = base_shift + audio_trim()
                if abs(shift)>0.05:
                    origen = {'content':'medido del audio','cache':'guardado','manifest':'estimado'}.get(how, how)
                    event(sid,'capture',f'Ajuste de audio aplicado · {shift:+.2f} s ({origen})')
                with db() as c:c.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?)',(sid,info.get('title'),info.get('channel') or info.get('uploader'),info.get('id'),time.time()))
                if stop.is_set() or closing.is_set():break
                log=(folder/'capture.log').open('ab')
                with REVIEW_LOCK:
                    (folder/'live.m3u8').unlink(missing_ok=True)
                    child=winproc.popen(capture_command(inputs,folder,attempt,offset=shift,shared_hls=input_manifest is not None),stdin=subprocess.PIPE,stdout=log,stderr=log,cwd=str(folder))
                with GUARD:captures[sid]=child
                set_status(sid,'recording'); event(sid,'capture','Grabando · esperando el primer segmento')
                start=time.monotonic(); last_size=0; last_growth=start; halt=None; paused=False
                while child.poll() is None and not stop.is_set() and not closing.is_set():
                    register(sid,attempt)
                    if int(time.monotonic()-start)%20<2: prune_previews(folder)
                    files=list(folder.glob('a*.ts')); size=sum(f.stat().st_size for f in files if f.exists())
                    if size!=last_size:last_growth=time.monotonic();last_size=size
                    if vod:
                        action=backlog_action(pending_count(sid),paused)
                        if action:
                            paused=action=='pause'; suspend(child,paused)
                            if paused: event(sid,'capture','Descarga en pausa hasta que el análisis se ponga al día')
                        if paused: last_growth=time.monotonic()
                    if size>2*1024**3 or shutil.disk_usage(MEDIA).free<3*1024**3:
                        halt='Límite de almacenamiento: grabación detenida; archivos no analizados conservados';stop.set();break
                    if time.monotonic()-last_growth>65:
                        halt='La fuente dejó de entregar datos';break
                    stop.wait(2)
                if paused: suspend(child,False)
                finished=child.poll()==0 and not halt
                graceful_stop(child); log.close(); register(sid,attempt,True)
                with GUARD:captures.pop(sid,None)
                if halt:event(sid,'error',halt)
                if vod and finished and not stop.is_set():
                    set_status(sid,'analyzing'); event(sid,'capture','Video descargado completo · terminando el análisis'); return
                if vod and closing.is_set(): return
                if stop.is_set() or closing.is_set():break
                failures=0 if time.monotonic()-start>60 else failures+1
            except Exception as e:
                failures+=1;event(sid,'error',str(e)[:450])
            finally:
                if input_manifest:input_manifest.unlink(missing_ok=True)
            if failures>=5:
                set_status(sid,'error');event(sid,'error','No se pudo recuperar la fuente tras cinco intentos. Archivos conservados.');return
            attempt+=1
            with db() as c:c.execute('UPDATE sessions SET reconnects=reconnects+1,attempt=? WHERE id=?',(attempt,sid))
            set_status(sid,'reconnecting')
            if stop.wait(min(5*max(1,failures),30)):break
        set_status(sid,'stopped');event(sid,'capture','Grabación detenida · se termina de analizar lo pendiente')
    finally:
        with GUARD:captures.pop(sid,None)

def graceful_stop(proc):
    if proc.poll() is not None:return
    try:
        proc.stdin.write(b'q\n');proc.stdin.flush();proc.wait(timeout=10)
    except Exception:
        proc.terminate()
        try:proc.wait(timeout=5)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()

def launch_analysis(sid):
    stops.setdefault(sid,threading.Event())
    t=threading.Thread(target=analyzer,args=(sid,),daemon=True,name='analysis-'+sid);threads[(sid,'analysis')]=t;t.start()

def raise_upload_interrupted(sid):
    set_status(sid,'analyzing')
    event(sid,'capture','La descarga del video se interrumpió; se analiza lo que llegó. Vuelve a añadir el enlace para procesarlo entero.')

def resume_after_restart():
    with db() as c: unfinished=[dict(r) for r in c.execute("SELECT * FROM sessions WHERE status IN ('connecting','recording','reconnecting','analyzing')")]
    for r in unfinished:
        register(r['id'],r['attempt'],True)
        if r.get('vod'):
            if r['status']!='analyzing': raise_upload_interrupted(r['id'])
            launch_analysis(r['id'])
        else: launch(r['id'],r['attempt']+1)

def launch(sid,attempt=0):
    stops[sid]=threading.Event()
    for name,fn,args in [('capture',capture,(sid,attempt)),('analysis',analyzer,(sid,))]:
        t=threading.Thread(target=fn,args=args,daemon=True,name=name+'-'+sid);threads[(sid,name)]=t;t.start()

def kill_orphan_captures():
    """Each restart used to leave its FFmpeg running: several writers on one
    playlist is what made the live view jump around and report a huge duration."""
    import psutil
    roots=[str(b/'live') for b in (MEDIA,*MEDIA_PREVIOUS)]
    killed=[]
    for proc in psutil.process_iter(['pid','name','cmdline']):
        try:
            name=(proc.info.get('name') or '').lower()
            cmd=' '.join(proc.info.get('cmdline') or [])
            if name.startswith('ffmpeg') and any(r in cmd for r in roots):
                proc.terminate(); killed.append(proc.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return killed

def stop_capture(proc):
    """Kill FFmpeg and any children it spawned (Windows does not cascade)."""
    import psutil
    if proc is None: return
    try:
        parent=psutil.Process(proc.pid)
        for child in parent.children(recursive=True):
            try: child.terminate()
            except psutil.NoSuchProcess: pass
        proc.terminate(); proc.wait(timeout=10)
    except Exception:
        try: proc.kill()
        except Exception: pass

@asynccontextmanager
async def lifespan(app):
    kill_orphan_captures()
    with db() as c:c.execute("UPDATE review_leads SET status='error',reason='La app se cerró antes de terminar este recorte.' WHERE status='preparing'")
    # On a process restart, treat previously open files as finalized and reconnect under a new attempt.
    resume_after_restart()
    with db() as c:
        orphans=[r['id'] for r in c.execute(f"SELECT b.id FROM batches b JOIN sessions s ON s.id=b.session_id WHERE b.status='collecting' AND s.status NOT IN {ACTIVE}")]
    for bid in orphans:finish_batch(bid,'la captura terminó antes de completar el tiempo')
    with db() as c:c.execute("UPDATE discoveries SET status='queued' WHERE status='building'")
    discover_api.start_workers()
    threading.Thread(target=channels.worker,daemon=True).start()
    atelier.resume()
    director.resume()
    yield
    closing.set()
    for e in list(stops.values()):e.set()
    for p in list(captures.values()):graceful_stop(p)

app=FastAPI(lifespan=lifespan)
app.mount('/static',StaticFiles(directory=str(ROOT/'static')),name='static')
LOCAL_ORIGINS={f'http://{h}:{p}' for h in ('127.0.0.1','localhost') for p in ('8765','8766',os.environ.get('CLIP_PORT','8765'))}
@app.middleware('http')
async def local_write_guard(request:Request,call_next):
    origin=request.headers.get('origin')
    if request.method not in ('GET','HEAD','OPTIONS') and origin and origin not in LOCAL_ORIGINS:
        return JSONResponse({'detail':'Origen no permitido'},status_code=403)
    response=await call_next(request)
    if request.url.path=='/' or request.url.path.startswith('/live/'): response.headers['Cache-Control']='no-store'
    return response
@app.get('/')
def index():
    # Stamp asset URLs with their modification time so an update is never hidden by a cached file.
    from fastapi.responses import HTMLResponse
    html=(ROOT/'app.html').read_text(encoding='utf-8')
    for name in ('app.css','app.js','creator.css','creator.js','director.css','director.js'):
        html=html.replace(f'/static/{name}?v=1',f"/static/{name}?v={int((ROOT/'static'/name).stat().st_mtime)}")
    return HTMLResponse(html,headers={'Cache-Control':'no-cache'})
@app.get('/clasico')
def classic():return FileResponse(ROOT/'dashboard.html',headers={'Cache-Control':'no-store'})
@app.get('/manifest.webmanifest')
def manifest():return FileResponse(ROOT/'static'/'manifest.webmanifest',media_type='application/manifest+json')
@app.get('/sw.js')
def service_worker():
    # Served from the root so its scope covers the whole app; never cached so updates land.
    return FileResponse(ROOT/'static'/'sw.js',media_type='text/javascript',headers={'Cache-Control':'no-cache'})
@app.get('/api/status')
def status(sid:str|None=None):
    with db() as c:
        current=c.execute('SELECT * FROM sessions WHERE id=?',(sid,)).fetchone() if sid else None
        current=current or c.execute(f"SELECT * FROM sessions WHERE status IN {ACTIVE} ORDER BY created DESC LIMIT 1").fetchone() \
                        or c.execute("SELECT * FROM sessions WHERE status!='imported' ORDER BY created DESC LIMIT 1").fetchone()
        running=[dict(r) for r in c.execute(f"""SELECT s.id,s.url,s.status,s.language,s.created,s.attempt,s.reconnects,s.vod,src.title,src.channel,
                     (SELECT count(*) FROM review_leads l WHERE l.session_id=s.id AND l.status='ready') AS leads
                     FROM sessions s LEFT JOIN sources src ON src.session_id=s.id WHERE s.status IN {ACTIVE} ORDER BY s.created""")]
        batches=[dict(r) for r in c.execute('''SELECT b.*,s.url,src.title,src.channel FROM batches b JOIN sessions s ON s.id=b.session_id
                     LEFT JOIN sources src ON src.session_id=b.session_id ORDER BY b.created DESC LIMIT 20''')]
        moments=[dict(r) for r in c.execute('''SELECT m.*,s.url AS source_url,s.language,src.title AS source_title,src.channel AS source_channel
                     FROM moments m LEFT JOIN sessions s ON s.id=m.session_id LEFT JOIN sources src ON src.session_id=m.session_id
                     ORDER BY m.created DESC LIMIT 100''')]
        for r in running:
            r['analyzed']=c.execute("SELECT count(*) FROM chunks WHERE session_id=? AND status IN ('done','deleted')",(r['id'],)).fetchone()[0]
            r['pending']=c.execute("SELECT count(*) FROM chunks WHERE session_id=? AND status IN ('pending','processing')",(r['id'],)).fetchone()[0]
            r['errors']=c.execute("SELECT count(*) FROM chunks WHERE session_id=? AND status='error'",(r['id'],)).fetchone()[0]
            r['events']=[dict(e) for e in c.execute('SELECT created,kind,message FROM events WHERE session_id=? ORDER BY id DESC LIMIT 6',(r['id'],))]
            r['eval']=editorial_evaluation(c,r)
        if current:
            sid=current['id']; counts=dict(c.execute('SELECT status,count(*) FROM chunks WHERE session_id=? GROUP BY status',(sid,)).fetchall())
            errors=c.execute("SELECT count(*) FROM chunks WHERE session_id=? AND status='error'",(sid,)).fetchone()[0]
            events=[dict(r) for r in c.execute('SELECT created,kind,message FROM events WHERE session_id=? ORDER BY id DESC LIMIT 8',(sid,))]
        else:counts={};events=[];errors=0
    for r in running:
        r['preview']='/live/'+r['id']+'/live.m3u8' if r['status']=='recording' and (LIVE/r['id']/'live.m3u8').exists() else None
    for b in batches:b['folder']=str(batch_dir(b['id']))
    s=dict(current) if current else None
    if s:
        playlist=LIVE/s['id']/'live.m3u8'
        s['preview']='/live/'+s['id']+'/live.m3u8' if playlist.exists() and s['status']=='recording' else None
        s['counts']=counts;s['events']=events;s['analysis_errors']=errors
        with db() as c:
            identity=c.execute('SELECT title,channel,video_id,extracted FROM sources WHERE session_id=?',(s['id'],)).fetchone()
            profile=c.execute('SELECT profile FROM source_profiles WHERE session_id=?',(s['id'],)).fetchone()
        s['source']=dict(identity) if identity else None
        s['profile']=json.loads(profile['profile']) if profile else stream_profile.detect(identity['title'] if identity else '',[])
    for m in moments:
        sidecar=(DATA/m['path']).with_suffix('.json')
        try:
            m['editorial']=json.loads(sidecar.read_text(encoding='utf-8'))
            m['edit']=m['editorial'].get('edit')
        except (OSError,ValueError):m['editorial']={'status':'needs_editorial_review','subtitles':False,'originality_verified':False,'auto_publish':False}
    with db() as c:
        review=[dict(r) for r in c.execute('''SELECT l.*,f.verdict,f.coverage,src.channel AS source_channel,src.title AS source_title FROM review_leads l
                     LEFT JOIN lead_feedback f ON f.lead_id=l.id LEFT JOIN sources src ON src.session_id=l.session_id ORDER BY l.created DESC LIMIT 74''')]
        evaluation=editorial_evaluation(c,s) if s else None
    return {'session':s,'clips':moments,'review_leads':review,'review_editor':True,'draft_editor':True,'social_publish':True,'editorial_eval':evaluation,'sessions':running,'batches':batches,'max_active':MAX_ACTIVE,'engine':{'type':'local-whisper-base + heuristic','cloud_calls':0,'review_required':True},
            'learning':prefs.summary(prefs.load(PREFS_PATH)),'last_url':load_settings().get('last_url'),
            'language':load_settings().get('language','auto'),
            'audio_trim_ms':load_settings().get('audio_trim_ms',0)}
class Start(BaseModel):
    url:str
    language:str='auto'
    sid:str|None=None
    review_minutes:int=0

LANGS={'auto','es','en'}
MAX_ACTIVE=4
SESSION_LOCK=threading.Lock()   # never held by capture threads, so a stop can be awaited
ACTIVE=('connecting','recording','reconnecting','analyzing')

def valid_language(code):
    code=(code or 'auto').lower()[:2] if (code or '').lower()!='auto' else 'auto'
    return code if code in LANGS else 'auto'

def valid_url(url):
    url=url.strip()
    try:
        u=urlparse(url)
        if u.scheme in ('https','http') and u.username is None and u.password is None and u.port is None:
            if u.hostname in ('youtube.com','www.youtube.com','m.youtube.com','youtu.be'):
                return url
            if u.hostname in ('twitch.tv','www.twitch.tv','m.twitch.tv') and re.fullmatch(r'/[A-Za-z0-9_]{1,25}/?',u.path):
                if u.path.strip('/').lower() not in {'videos','directory','downloads','settings','subscriptions','inventory','search','clips','turbo','drops','wallet'}:
                    return url
    except ValueError:
        pass
    raise HTTPException(400,'Pega un enlace de YouTube o de un canal de Twitch válido.')

def new_session(url, language='auto', review_minutes=0, channel_video=None):
    sid=uuid.uuid4().hex
    language=valid_language(language)
    with db() as c:
        c.execute('INSERT INTO sessions(id,url,created,status,note,language) VALUES(?,?,?,?,?,?)',(sid,url,time.time(),'connecting','Iniciando',language))
        if channel_video:c.execute("UPDATE pc_jobs SET sid=?,state='started' WHERE v=?",(sid,channel_video))
    if not channel_video:
        remember_url(url)
        state=load_settings(); state['language']=language; save_settings(state)
    if review_minutes:create_batch(sid,review_minutes)
    launch(sid)
    return sid

def same_source(a,b):
    def key(url):
        u=urlparse(url.strip())
        host=(u.hostname or '').removeprefix('www.').removeprefix('m.')
        if host=='youtu.be':return ('youtube',u.path.strip('/'))
        if host=='youtube.com':
            from urllib.parse import parse_qs
            return ('youtube',parse_qs(u.query).get('v',[u.path.rstrip('/')])[0])
        return (host,u.path.strip('/').lower())
    return key(a)==key(b)

def check_capacity(url,replacing=None):
    with db() as c:
        active=[r for r in c.execute(f"SELECT id,url FROM sessions WHERE status IN {ACTIVE}") if r['id']!=replacing]
    if any(same_source(r['url'],url) for r in active):
        raise HTTPException(409,'Ese directo ya se está grabando.')
    if len(active)>=MAX_ACTIVE:
        raise HTTPException(409,f'Ya hay {MAX_ACTIVE} directos grabándose. Detén uno para añadir otro.')

def halt_session(sid):
    """Stop one capture and wait until its thread has recorded the stop."""
    if session(sid)['status']=='analyzing': set_status(sid,'stopped')
    if sid in stops: stops[sid].set()
    proc=captures.get(sid)
    if proc: stop_capture(proc)
    deadline=time.time()+25
    while time.time()<deadline:
        with db() as c: row=c.execute('SELECT status FROM sessions WHERE id=?',(sid,)).fetchone()
        if not row or row['status'] not in ACTIVE: break
        time.sleep(0.4)

@app.post('/api/switch')
def switch(body:Start):
    """Replace one capture (the chosen one, or the newest) in a single step."""
    url=valid_url(body.url)
    if not all([FFMPEG,PROBE,YTDLP]):raise HTTPException(500,'Faltan herramientas de grabación')
    with SESSION_LOCK:
        with db() as c:
            if body.sid:
                active=c.execute(f"SELECT id FROM sessions WHERE id=? AND status IN {ACTIVE}",(body.sid,)).fetchone()
                if not active:raise HTTPException(409,'Esa captura ya no está activa.')
            else:
                active=c.execute(f"SELECT id FROM sessions WHERE status IN {ACTIVE} ORDER BY created DESC LIMIT 1").fetchone()
        check_capacity(url,active['id'] if active else None)
        if active:halt_session(active['id'])
        return {'id':new_session(url, body.language, body.review_minutes)}

class Trim(BaseModel):
    ms:int
    sid:str|None=None

@app.post('/api/trim')
def set_trim(body:Trim):
    """Fine-tune the audio delay when the automatic correction still misses.

    Restarts the running capture so the new value applies immediately.
    """
    ms=max(-1500,min(1500,int(body.ms)))
    state=load_settings(); state['audio_trim_ms']=ms; save_settings(state)
    with db() as c:
        if body.sid:active=c.execute(f"SELECT id,url,language FROM sessions WHERE id=? AND status IN {ACTIVE}",(body.sid,)).fetchone()
        else:active=c.execute(f"SELECT id,url,language FROM sessions WHERE status IN {ACTIVE} ORDER BY created DESC LIMIT 1").fetchone()
    if not active:
        return {'ok':True,'restarted':False,'ms':ms}
    new=switch(Start(url=active['url'],language=active['language'] or 'auto',sid=active['id']))
    return {'ok':True,'restarted':True,'id':new['id'],'ms':ms}

@app.post('/api/start')
def start(body:Start):
    url=valid_url(body.url)
    if not all([FFMPEG,PROBE,YTDLP]):raise HTTPException(500,'Faltan herramientas de grabación')
    with SESSION_LOCK:
        check_capacity(url)
        return {'id':new_session(url,body.language,body.review_minutes)}
@app.post('/api/stop/{sid}')
def stop(sid:str):
    if session(sid)['status']=='analyzing':
        set_status(sid,'stopped'); event(sid,'capture','Análisis detenido por ti · los minutos sin analizar quedan guardados')
    if sid in stops:stops[sid].set()
    proc=captures.get(sid)
    if proc: stop_capture(proc)
    return {'ok':True}
@app.post('/api/shutdown')
def shutdown():
    """Stop capture and exit this process so the desktop shortcut can start it again."""
    for e in list(stops.values()): e.set()
    for proc in list(captures.values()): stop_capture(proc)
    def bye():
        time.sleep(0.8)
        os._exit(0)
    threading.Thread(target=bye,daemon=True).start()
    return {'ok':True,'message':'PeriodClips se está cerrando'}
@app.post('/api/clip/{cid}/keep')
def keep_clip(cid:str):
    if not re.fullmatch('[a-f0-9]{32}',cid): raise HTTPException(404)
    with db() as c:r=c.execute('SELECT * FROM moments WHERE id=?',(cid,)).fetchone()
    if not r: raise HTTPException(404,'Clip no encontrado')
    state=prefs.load(PREFS_PATH)
    state=prefs.record(state,r['beat'],r['framing'],(r['end'] or 0)-(r['start'] or 0),True)
    prefs.save(PREFS_PATH,state)
    with db() as c:c.execute('UPDATE moments SET kept=1 WHERE id=?',(cid,))
    if not r['kept']:discover_api.feedback(cid,'keep')
    return {'ok':True,'summary':prefs.summary(state)}
class Watch(BaseModel):
    on:bool

@app.post('/api/clip/{cid}/watchlist')
def watch_clip(cid:str,body:Watch):
    if not re.fullmatch('[a-f0-9]{32}',cid): raise HTTPException(404)
    with db() as c:
        before=c.execute('SELECT watchlist FROM moments WHERE id=?',(cid,)).fetchone()
        if not before:raise HTTPException(404,'Clip no encontrado')
        c.execute('UPDATE moments SET watchlist=? WHERE id=?',(int(body.on),cid))
    if bool(before['watchlist'])!=body.on:discover_api.feedback(cid,'watch' if body.on else 'unwatch')
    return {'on':body.on}

def poster(video,dest):
    """A cached still for cards and thumbnails, taken a moment in so it is not a black first frame."""
    if dest.is_file() and dest.stat().st_mtime>=video.stat().st_mtime:return dest
    try:at=min(1.0,probe(video)*0.3)
    except Exception:at=0
    temp=dest.with_suffix('.part.jpg')
    try:
        command([FFMPEG,'-v','error','-y','-ss',f'{at:.2f}','-i',str(video),'-frames:v','1','-vf','scale=480:-2,format=yuvj420p','-q:v','4',str(temp)],timeout=30)
        temp.replace(dest)
    finally:temp.unlink(missing_ok=True)
    return dest

@app.get('/api/clip/{cid}/poster.jpg')
def clip_poster(cid:str):
    if not re.fullmatch('[a-f0-9]{32}',cid): raise HTTPException(404)
    with db() as c:r=c.execute('SELECT path FROM moments WHERE id=?',(cid,)).fetchone()
    video=DATA/r['path'] if r else None
    if not video or not video.is_file():raise HTTPException(404)
    cover=video.with_name(video.stem+'.cover.jpg')   # designed thumbnail (people cut-out + phrase) wins
    if cover.is_file():return FileResponse(cover,media_type='image/jpeg',headers={'Cache-Control':'max-age=60'})
    try:return FileResponse(poster(video,video.with_suffix('.jpg')),media_type='image/jpeg',headers={'Cache-Control':'max-age=3600'})
    except RuntimeError:raise HTTPException(404)

@app.get('/api/review/{ident}/poster.jpg')
def review_poster(ident:str):
    if not re.fullmatch('[a-f0-9]{32}',ident):raise HTTPException(404)
    with db() as c:row=c.execute("SELECT anchor FROM review_leads WHERE id=? AND status='ready'",(ident,)).fetchone()
    video=review_file(ident)
    if not row or not video.is_file():raise HTTPException(404)
    try:return FileResponse(poster(video,review_file(ident,'.jpg')),media_type='image/jpeg',headers={'Cache-Control':'max-age=3600'})
    except RuntimeError:raise HTTPException(404)

STARTUP_DIR=Path(os.environ.get('APPDATA',Path.home()/'AppData'/'Roaming'))/'Microsoft'/'Windows'/'Start Menu'/'Programs'/'Startup'
STARTUP_NAME='PeriodClips motor.lnk'
LEGACY_STARTUP=('ClipStudio motor.lnk',)   # names used before the PeriodClips rename

@app.get('/api/autostart')
def autostart():return {'on':any((STARTUP_DIR/n).is_file() for n in (STARTUP_NAME,*LEGACY_STARTUP))}

@app.post('/api/autostart')
def set_autostart(body:Watch):
    """Start the local engine (no window, no browser) when Windows signs in, so the
    installed app opens straight into a working dashboard."""
    link=STARTUP_DIR/STARTUP_NAME
    if body.on:
        STARTUP_DIR.mkdir(parents=True,exist_ok=True)
        engine=ROOT/'PeriodClips motor.vbs'
        script=(f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{link}');"
                f"$s.TargetPath='{Path(os.environ.get('SystemRoot','C:/Windows'))/'System32'/'wscript.exe'}';"
                f"$s.Arguments='\"{engine}\"';$s.WorkingDirectory='{ROOT}';"
                f"$s.IconLocation='{ROOT/'periodclips.ico'}';$s.Description='Motor local de PeriodClips';$s.Save()")
        winproc.run(['powershell','-NoProfile','-NonInteractive','-Command',script],capture_output=True,timeout=30,check=True)
    else:link.unlink(missing_ok=True)
    for name in LEGACY_STARTUP:(STARTUP_DIR/name).unlink(missing_ok=True)
    return autostart()

@app.delete('/api/clip/{cid}')
def remove_clip(cid:str):
    if not re.fullmatch('[a-f0-9]{32}',cid): raise HTTPException(404)
    with db() as c:r=c.execute('SELECT * FROM moments WHERE id=?',(cid,)).fetchone()
    if not r: raise HTTPException(404,'Clip no encontrado')
    if not r['kept']:
        state=prefs.load(PREFS_PATH)
        state=prefs.record(state,r['beat'],r['framing'],(r['end'] or 0)-(r['start'] or 0),False)
        prefs.save(PREFS_PATH,state)
    if not r['kept']:discover_api.feedback(cid,'delete')   # reads the sidecar, so before deleting it
    target=DATA/r['path']
    for suffix in ('.mp4','.ass','.json','.jpg'): target.with_suffix(suffix).unlink(missing_ok=True)
    with db() as c:c.execute('DELETE FROM moments WHERE id=?',(cid,))
    draft_editor.forget(_sys.modules[__name__],cid)
    event(r['session_id'],'clip','Clip eliminado manualmente')
    return {'ok':True}
@app.post('/api/retry/{sid}')
def retry(sid:str):
    session(sid)
    with db() as c:c.execute("UPDATE chunks SET status='pending',error=NULL WHERE session_id=? AND status='error'",(sid,))
    old=threads.get((sid,'analysis'))
    if old is None or not old.is_alive():
        t=threading.Thread(target=analyzer,args=(sid,),daemon=True);threads[(sid,'analysis')]=t;t.start()
    return {'ok':True}
class Mark(BaseModel):
    attempt:int
    fragment:str
    within:float

@app.post('/api/mark/{sid}',status_code=202)
def mark(sid:str,body:Mark):
    state=session(sid)
    tag=review_lane.FRAG.fullmatch(body.fragment)
    if state['status']!='recording' or state['attempt']!=body.attempt or not tag or int(tag[1])!=body.attempt:
        raise HTTPException(409,'La señal cambió. Prueba con un punto de la vista previa actual.')
    folder=LIVE/sid
    try:
        init,items=review_lane.parse_playlist((folder/'live.m3u8').read_text(encoding='utf-8'),body.attempt)
        chosen,anchor=review_lane.marker_window(items,int(tag[2]),body.within)
        if not init:raise ValueError
    except (OSError,ValueError):raise HTTPException(409,'Ese punto ya no está disponible; vuelve al vivo y prueba otra vez.')
    with REVIEW_LOCK:
        state=session(sid)
        if state['attempt']!=body.attempt or state['status']!='recording':raise HTTPException(409,'La señal cambió.')
        with db() as c:
            if c.execute("SELECT COUNT(*) FROM review_leads WHERE kind='manual' AND status='preparing'").fetchone()[0]>=2:
                raise HTTPException(409,'Hay dos marcas preparándose. Espera a que termine una.')
        fragment=next((row for row in items if row[2]==body.fragment),None)
        wall=chunk_wall_start(folder/body.fragment,fragment[1])+body.within if fragment else None
        ident=add_review(sid,'manual','Marca manual desde el fotograma de la vista previa.',anchor,wall_at=wall)
        staging=REVIEW_ROOT/f'{ident}.source.mp4'
        try:
            with staging.open('wb') as f:
                for name in [init]+[row[2] for row in chosen]:
                    with (folder/name).open('rb') as part:shutil.copyfileobj(part,f)
        except OSError:
            staging.unlink(missing_ok=True)
            with db() as c:c.execute('DELETE FROM review_leads WHERE id=?',(ident,))
            raise HTTPException(409,'Cambió la ventana de video antes de conservar la marca. Inténtalo de nuevo.')
    threading.Thread(target=preserve_mark,args=(ident,sid,body.attempt,staging,chosen,anchor),daemon=True).start()
    return {'id':ident}

@app.get('/api/review/{ident}/video')
def review_video(ident:str):
    if not re.fullmatch('[a-f0-9]{32}',ident):raise HTTPException(404)
    with db() as c:row=c.execute("SELECT 1 FROM review_leads WHERE id=? AND status='ready'",(ident,)).fetchone()
    path=review_file(ident)
    if not row or not path.is_file():raise HTTPException(404)
    return FileResponse(path,media_type='video/mp4')

def editorial_evaluation(c, s):
    sid=s['id']
    result={key:dict(good=0,context=0,reject=0) for key in ('suggested','marked')}
    for row in c.execute("SELECT CASE WHEN kind='manual' THEN 'marked' ELSE 'suggested' END AS bucket,verdict,count(*) AS n FROM lead_feedback WHERE session_id=? GROUP BY bucket,verdict",(sid,)):
        result[row['bucket']][row['verdict']]=row['n']
    result['coverage']=dict(found=0,missed=0,unchecked=0)
    for row in c.execute("SELECT coalesce(coverage,'unchecked') AS result,count(*) AS n FROM lead_feedback WHERE session_id=? AND kind='manual' AND verdict='good' GROUP BY result",(sid,)):
        result['coverage'][row['result']]=row['n']
    result['analyzed_seconds']=round(c.execute("SELECT coalesce(sum(duration),0) FROM chunks WHERE session_id=? AND status IN ('done','deleted')",(sid,)).fetchone()[0],1)
    result['unrated_ready']=c.execute("SELECT count(*) FROM review_leads l WHERE l.session_id=? AND l.status='ready' AND NOT EXISTS (SELECT 1 FROM lead_feedback f WHERE f.lead_id=l.id)",(sid,)).fetchone()[0]
    first=c.execute("SELECT min(judged) FROM lead_feedback WHERE session_id=? AND verdict='good'",(sid,)).fetchone()[0]
    result['seconds_to_first_good_rating']=round(max(0,first-s['created'])) if first is not None else None
    return result

class LeadFeedback(BaseModel):
    verdict:Literal['good','context','reject']
    coverage:Literal['found','missed']|None=None

@app.put('/api/review/{ident}/feedback')
def rate_review(ident:str, body:LeadFeedback):
    with REVIEW_LOCK, db() as c:
        lead=c.execute('SELECT * FROM review_leads WHERE id=?',(ident,)).fetchone()
        if lead is None:raise HTTPException(404,'Fragmento no disponible.')
        if lead['status']!='ready':raise HTTPException(409,'Espera a que el fragmento esté listo.')
        if body.coverage and (lead['kind']!='manual' or body.verdict!='good'):
            raise HTTPException(422,'Solo las marcas valoradas como buenas pueden compararse con las sugerencias.')
        c.execute('''INSERT INTO lead_feedback(lead_id,session_id,kind,verdict,lead_created,anchor,duration,reason,judged,coverage,wall_at)
                     VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(lead_id) DO UPDATE SET verdict=excluded.verdict,coverage=excluded.coverage,
                     judged=CASE WHEN lead_feedback.verdict=excluded.verdict THEN lead_feedback.judged ELSE excluded.judged END''',
                  (ident,lead['session_id'],lead['kind'],body.verdict,lead['created'],lead['anchor'],lead['duration'],lead['reason'],time.time(),body.coverage,lead['wall_at']))
    return {'verdict':body.verdict,'coverage':body.coverage}

class ReviewEdit(BaseModel):
    start:float
    end:float
    title:str=''
    cuts:list[tuple[float,float]]|None=None
    framing:list[Literal['wide']|float]|None=None
    captions:list[dict]|None=None

REVIEW_EXPORT_LOCK=threading.Lock()

def render_vertical(prepare, *, title, sid, length, sidecar_extra, start_chunk, reason, failure, captions=None, framing=None):
    """Render one human-chosen range as a captioned 9:16 draft for review.

    prepare(workspace) runs inside the export lock and returns (source, start)
    for a stable private copy of the footage. Audio, video and captions are
    trimmed against one shared origin so the cut cannot shift lip sync.
    """
    import tempfile
    title=' '.join(title.split())
    if len(title)>60:raise HTTPException(422,'El título admite hasta 60 caracteres.')
    if not REVIEW_EXPORT_LOCK.acquire(blocking=False):raise HTTPException(409,'Ya se está preparando otro clip.')
    cid=uuid.uuid4().hex
    dest=clips_dir()/f'{cid}.mp4'
    subtitle=dest.with_suffix('.ass'); sidecar=dest.with_suffix('.json')
    completed=False
    try:
        with tempfile.TemporaryDirectory(prefix='edit-',dir=REVIEW_ROOT) as work:
            workspace=Path(work)
            source,start=prepare(workspace)
            end=start+length
            source_session=session(sid)
            audio=workspace/'selection.wav'
            asr_filter=f'atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-{start:.3f}/TB,aresample=16000:first_pts=0'
            command([FFMPEG,'-v','error','-y','-i',str(source),'-map','0:a:0','-af',asr_filter,'-ac','1',str(audio)],timeout=60)
            # An editor's corrected captions replace ASR; the audio is still checked above.
            speech=captions if captions is not None else transcribe(audio,source_session.get('language') or 'auto')
            label=source_session['url'].split('://',1)[-1][:80]
            subtitle.write_text(caption_ass_timed(speech,length,label,title=title),encoding='utf-8')
            # Keep all source picture visible; a chosen moment may depend on any part of the frame.
            plan=[dict(start=start,end=end,mode='wide',rect=(0,0,0,0))]
            if framing:
                sw,sh=frame_size(source); cw=min(sw,int(sh*9/16)//2*2)
                plan=[]
                for a,b,f in framing:
                    if f=='wide':plan.append(dict(start=start+a,end=start+b,mode='wide',rect=(0,0,0,0)))
                    else:
                        x=int(max(0,min(sw-cw,float(f)*sw-cw/2)))//2*2
                        plan.append(dict(start=start+a,end=start+b,mode='crop',rect=(x,0,cw,sh)))
            graph,_=reframe.ffmpeg_graph(plan,subtitle.name,preserve_timeline=len(plan)==1)
            temp=workspace/'vertical.mp4'
            command([FFMPEG,'-v','error','-y','-filter_complex_threads','2','-i',str(source),'-filter_complex',graph,'-map','[vout]','-map','[ac]',
                     '-fps_mode','passthrough','-c:v','libx264','-threads','2','-preset','veryfast','-crf','23','-c:a','aac','-movflags','+faststart',str(temp)],cwd=dest.parent,timeout=300)
            actual=probe(temp)
            if abs(actual-length)>.3:raise RuntimeError('La duración renderizada no coincide con la selección.')
            transcript=' '.join(s['text'] for s in speech)
            record=review_record(source_session['url'],bool(speech))
            record.update(clip_id=cid,transcript=transcript,edit={'duration':actual,'cuts':1},**sidecar_extra)
            record.setdefault('manual_edit',{})['title']=title
            record['captions_source']='editor' if captions is not None else 'asr'
            sidecar.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
            temp.replace(dest)
            with db() as c:
                c.execute('INSERT INTO moments(id,session_id,created,path,start_chunk,start,end,score,text,reason,framing) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                          (cid,sid,time.time(),clip_ref(dest),start_chunk,start,end,None,transcript,reason,'wide'))
            completed=True
            return {'id':cid}
    except HTTPException:raise
    except Exception as exc:
        raise HTTPException(500,failure) from exc
    finally:
        try:
            if not completed:
                for path in (dest,subtitle,sidecar):path.unlink(missing_ok=True)
        finally:
            REVIEW_EXPORT_LOCK.release()

@app.post('/api/review/{ident}/clip',status_code=201)
def export_review(ident:str, body:ReviewEdit):
    if not re.fullmatch('[a-f0-9]{32}',ident):raise HTTPException(404)
    with db() as c:lead=c.execute("SELECT * FROM review_leads WHERE id=? AND status='ready'",(ident,)).fetchone()
    if not lead:raise HTTPException(404,'Fragmento no disponible.')
    if not 0<=body.start<body.end<=lead['duration'] or body.end-body.start<1.999999:
        raise HTTPException(422,'Selecciona al menos 2 segundos dentro del fragmento.')
    def prepare(workspace):
        source=workspace/'source.mp4'
        with REVIEW_LOCK:
            original=review_file(ident)
            if not original.is_file():raise HTTPException(404,'Fragmento no disponible.')
            shutil.copyfile(original,source)
        return source,body.start
    return render_vertical(prepare,title=body.title,sid=lead['session_id'],length=body.end-body.start,
        sidecar_extra={'manual_edit':{'review_id':ident,'kind':lead['kind'],'start':body.start,'end':body.end}},
        start_chunk=f'review:{ident}',reason='Edición manual · revisar antes de publicar',
        failure='No se pudo crear el clip. El fragmento original no se modificó.')

@app.delete('/api/review/{ident}')
def discard_review(ident:str):
    if not re.fullmatch('[a-f0-9]{32}',ident):raise HTTPException(404)
    with REVIEW_LOCK, db() as c:
        row=c.execute('SELECT status FROM review_leads WHERE id=?',(ident,)).fetchone()
        if not row:raise HTTPException(404)
        if row['status']=='preparing':raise HTTPException(409,'El recorte todavía se está preparando.')
        for suffix in ('.mp4','.source.mp4','.jpg'):review_file(ident,suffix).unlink(missing_ok=True)
        c.execute('DELETE FROM review_leads WHERE id=?',(ident,))
    return {'ok':True}

class BatchRequest(BaseModel):
    minutes:int=60

@app.post('/api/batch/{sid}',status_code=201)
def start_batch(sid:str,body:BatchRequest):
    if session(sid)['status'] not in ACTIVE:raise HTTPException(409,'La captura no está activa.')
    return {'id':create_batch(sid,body.minutes)}

def batch_id(bid):
    if not re.fullmatch('[a-f0-9]{32}',bid):raise HTTPException(404)
    return bid

@app.get('/api/batch/{bid}')
def get_batch(bid:str):
    batch_id(bid)
    return write_batch_docs(bid)

@app.get('/api/batch/{bid}/transcript')
def batch_transcript(bid:str):
    from fastapi.responses import PlainTextResponse
    batch_id(bid)
    return PlainTextResponse(review_batch.transcript_md(write_batch_docs(bid)),media_type='text/markdown; charset=utf-8')

@app.post('/api/batch/{bid}/finish')
def close_batch(bid:str):
    batch_id(bid); finish_batch(bid,'cerrado a mano'); return get_batch(bid)

@app.delete('/api/batch/{bid}')
def delete_batch(bid:str):
    batch_id(bid)
    with BATCH_LOCK, db() as c:
        if not c.execute('SELECT 1 FROM batches WHERE id=?',(bid,)).fetchone():raise HTTPException(404)
        shutil.rmtree(batch_dir(bid),ignore_errors=True)
        c.execute('DELETE FROM batch_chunks WHERE batch_id=?',(bid,)); c.execute('DELETE FROM batches WHERE id=?',(bid,))
    return {'ok':True}

@app.post('/api/batch/{bid}/draft',status_code=201)
def draft_from_batch(bid:str, body:ReviewEdit):
    m=get_batch(bid)
    cuts=[(float(a),float(b)) for a,b in body.cuts] if body.cuts else [(body.start,body.end)]
    if any(b-a<0.5 for a,b in cuts) or any(n[0]<p[1] for p,n in zip(cuts,cuts[1:])):
        raise HTTPException(422,'Los tramos deben ir en orden, sin solaparse, y durar al menos medio segundo.')
    length=sum(b-a for a,b in cuts)
    if not 2<=length<=180:raise HTTPException(422,'Elige entre 2 y 180 segundos.')
    picked=review_batch.span(m['chunks'],cuts[0][0],cuts[-1][1])
    if picked is None:raise HTTPException(422,'Ese tramo no está completo en el lote o cruza una reconexión.')
    origin=picked[0]['batch_start']
    framing=None
    if body.framing is not None:
        if len(body.framing)!=len(cuts) or any(f!='wide' and not 0<=f<=1 for f in body.framing):
            raise HTTPException(422,'framing necesita un valor por tramo: "wide" o la posición horizontal 0–1 del recorte.')
        framing=[];t=0.0
        for (a,b),f in zip(cuts,body.framing):framing.append((t,t+b-a,f));t+=b-a
    captions=None
    if body.captions is not None:
        try:captions=[{'start':float(c['start']),'end':float(c['end']),'text':' '.join(str(c['text']).split())} for c in body.captions]
        except (KeyError,TypeError,ValueError):raise HTTPException(422,'Cada subtítulo necesita start, end y text.')
        if any(not 0<=c['start']<c['end']<=length+0.05 or not 0<len(c['text'])<=200 for c in captions):
            raise HTTPException(422,'Los subtítulos deben caber dentro del clip final y tener texto.')
    def prepare(workspace):
        listing=workspace/'join.txt'; joined=workspace/'joined.ts'
        listing.write_text('\n'.join("file '"+(batch_dir(bid)/c['file']).as_posix()+"'" for c in picked),encoding='utf-8')
        command([FFMPEG,'-v','error','-y','-f','concat','-safe','0','-i',str(listing),'-map','0:v:0','-map','0:a:0','-c','copy',str(joined)],timeout=120)
        if len(cuts)==1:return joined,cuts[0][0]-origin
        # Remove dead air: each kept range is trimmed as one audio+video pair, so
        # the concat filter restarts both tracks together at every cut.
        parts=[];pairs=''
        for i,(a,b) in enumerate(cuts):
            a-=origin;b-=origin
            parts.append(f'[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}];[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]')
            pairs+=f'[v{i}][a{i}]'
        edited=workspace/'edited.mp4'
        command([FFMPEG,'-v','error','-y','-i',str(joined),'-filter_complex',';'.join(parts)+f';{pairs}concat=n={len(cuts)}:v=1:a=1[v][a]',
                 '-map','[v]','-map','[a]','-c:v','libx264','-preset','veryfast','-crf','16','-c:a','aac','-b:a','192k',str(edited)],timeout=300)
        return edited,0.0
    record={'batch_id':bid,'start':cuts[0][0],'end':cuts[-1][1]}
    if body.cuts:record['cuts']=[list(c) for c in cuts]
    if body.framing is not None:record['framing']=list(body.framing)
    return render_vertical(prepare,title=body.title,sid=m['source']['session_id'],length=length,captions=captions,framing=framing,
        sidecar_extra={'batch_draft':record},
        start_chunk=picked[0]['file'],reason='Borrador desde lote · revisar antes de publicar',
        failure='No se pudo crear el borrador. El lote no se modificó.')

@app.get('/live/{sid}/{name}')
def live(sid:str,name:str):
    ok=(name=='live.m3u8' or name=='init.mp4'
        or re.fullmatch(r'preview_\d{3}_\d{6}\.(ts|m4s)',name))
    if not re.fullmatch('[a-f0-9]{32}',sid) or not ok:raise HTTPException(404)
    p=LIVE/sid/name
    if not p.exists():raise HTTPException(404)
    if name.endswith('.m3u8'): media='application/vnd.apple.mpegurl'
    elif name.endswith('.m4s'): media='video/iso.segment'
    elif name.endswith('.mp4'): media='video/mp4'
    else: media='video/mp2t'
    return FileResponse(p,media_type=media,headers={'Cache-Control':'no-store'})

import sys as _sys, discover_api
discover_api.setup(_sys.modules[__name__])
import draft_editor
draft_editor.setup(_sys.modules[__name__])
import social_publish
social_publish.setup(_sys.modules[__name__])
import clip_storage
clip_storage.setup(_sys.modules[__name__])
import channels,atelier,director
channels.setup(_sys.modules[__name__])
atelier.setup(_sys.modules[__name__])
director.setup(_sys.modules[__name__])
import autopilot
autopilot.setup(_sys.modules[__name__])

if __name__=='__main__':
    import socket, sys, threading, webbrowser, uvicorn
    port=int(os.environ.get('CLIP_PORT','8765'))
    url=f'http://127.0.0.1:{port}'
    want_open='--open' in sys.argv or os.environ.get('CLIP_OPEN')=='1'
    if '--log' in sys.argv:
        try:
            log=(DATA/'clip-studio.log').open('a',encoding='utf-8',buffering=1)
            sys.stdout=log; sys.stderr=log
            print(f'--- start {time.strftime("%Y-%m-%d %H:%M:%S")} pid={os.getpid()}')
        except Exception:
            pass
    # A second instance used to start threads before failing to bind, leaving two
    # FFmpeg writers on one playlist.
    sock=socket.socket()
    try:
        sock.bind(('127.0.0.1',port))
    except OSError:
        print(f'PeriodClips ya está corriendo en {url}')
        if want_open: webbrowser.open(url)
        sys.exit(0)
    finally:
        sock.close()
    if want_open:
        threading.Timer(2.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app,host='127.0.0.1',port=port)
