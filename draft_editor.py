"""Non-destructive local editing of discovery drafts."""
import json
from html import escape
import re
import shutil
import threading
import time
import uuid
from typing import Literal

from fastapi import HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

import discover
import viral
import storyboard

LOCK = threading.Lock()


class Revision(BaseModel):
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, le=60, allow_inf_nan=False)
    title: str = Field(max_length=60)
    teaser: bool = True
    clean_audio: bool = False
    framing_mode: Literal['auto','wide'] = 'auto'
    captions: list[str] = Field(max_length=300)


def paths(studio, cid):
    src = studio.media_path('draft_sources', f'{cid}.mp4')
    return src, src.with_suffix('.json')


def available(studio, cid):
    return all(p.is_file() for p in paths(studio, cid))


def forget(studio, cid):
    for p in paths(studio, cid):
        p.unlink(missing_ok=True)


def save_source(studio, cid, original, plan):
    source, metadata = paths(studio, cid)
    source.parent.mkdir(exist_ok=True)
    try:
        if viral.duration_of(original) <= 60 and original.stat().st_size <= 120 * 1024 * 1024:
            shutil.copyfile(original, source)
        else:
            studio.command([studio.FFMPEG, '-v', 'error', '-y', '-i', str(original), '-t', str(plan['duration']),
                            '-map', '0:v:0', '-map', '0:a:0', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
                            '-c:a', 'aac', '-movflags', '+faststart', str(source)], timeout=180)
        metadata.write_text(json.dumps(plan, ensure_ascii=False), encoding='utf-8')
    except Exception:
        forget(studio, cid)
        raise


def srt_time(seconds):
    ms=round(max(0.,seconds)*1000)
    h,ms=divmod(ms,3600000); m,ms=divmod(ms,60000); sec,ms=divmod(ms,1000)
    return f'{h:02d}:{m:02d}:{sec:02d},{ms:03d}'


def setup(studio):
    app = studio.app

    def load(cid):
        if not re.fullmatch('[a-f0-9]{32}', cid):
            raise HTTPException(404)
        with studio.db() as c:
            row = c.execute('SELECT * FROM moments WHERE id=?', (cid,)).fetchone()
        if not row or not available(studio, cid):
            raise HTTPException(404, 'Este borrador no tiene material original guardado.')
        src, metadata = paths(studio, cid)
        plan = json.loads(metadata.read_text(encoding='utf-8'))
        side = json.loads((studio.DATA / row['path']).with_suffix('.json').read_text(encoding='utf-8'))
        return row, src, plan, side

    @app.get('/api/clip/{cid}/draft')
    def get_draft(cid: str):
        _, _, plan, side = load(cid)
        return {**plan, 'title':side['viral']['hook_text'], 'teaser':plan.get('teaser', bool(plan.get('hook')))}

    @app.get('/api/clip/{cid}/draft/source')
    def draft_source(cid: str):
        _, src, _, _ = load(cid)
        return FileResponse(src, media_type='video/mp4', headers={'Cache-Control':'no-store'})

    @app.get('/api/clip/{cid}/subtitles.srt')
    def export_subtitles(cid: str):
        _, _, plan, side = load(cid)
        cues=storyboard.remap(plan['speech'],side['viral']['cuts'])
        rows=[]
        for cue in cues:
            text=' '.join(cue['text'].split())
            if text:
                rows.append(f"{len(rows)+1}\n{srt_time(cue['start'])} --> {srt_time(cue['end'])}\n{escape(text, quote=False)}\n")
        return PlainTextResponse('\n'.join(rows),headers={'Content-Disposition':f'attachment; filename="periodclips-{cid[:8]}.srt"'})

    @app.post('/api/clip/{cid}/draft', status_code=201)
    def revise(cid: str, body: Revision):
        if not LOCK.acquire(blocking=False):
            raise HTTPException(409, 'Ya se está renderizando una versión.')
        try:
            row, src, plan, side = load(cid)
            if not 0 <= body.start < body.end <= plan['duration'] or body.end-body.start < 2:
                raise HTTPException(422, 'Elige al menos dos segundos dentro del material guardado.')
            if len(body.captions) != len(plan['speech']) or any(len(t)>360 for t in body.captions):
                raise HTTPException(422, 'Mantén las filas de subtítulos y usa hasta 360 caracteres por fila.')
            speech = [dict(s, text=' '.join(text.split())) for s,text in zip(plan['speech'],body.captions)]
            for old,new in zip(plan['speech'],speech):
                if old['text'] != new['text']:
                    words=new.get('words',[])
                    tokens=new['text'].split()
                    if len(tokens)==len(words):new['words']=[dict(w,text=t) for w,t in zip(words,tokens)]
                    else:new.pop('words',None)
            start,end=viral.snap_edges(body.start,body.end,plan['speech'],plan['duration'])
            hook=plan.get('hook')
            active=hook if body.teaser and hook and start <= hook['start'] < hook['end'] <= end else None
            cuts=([(active['start'],active['end'])] if active else [])+[(start,end)]
            new_id=uuid.uuid4().hex
            dest=studio.clips_dir()/f'{new_id}.mp4'
            new_src,meta=paths(studio,new_id)
            committed=False
            try:
                # Snapshot the clean source before rendering so deletion of the parent cannot invalidate this revision.
                try:
                    new_src.hardlink_to(src)
                except OSError:
                    shutil.copyfile(src,new_src)
                v=side['viral']; title=' '.join(body.title.split())
                framing=plan.get('framing') or [] if body.framing_mode=='auto' else []
                actual, layout=viral.render(new_src,dest,framing,speech,cuts,v.get('credit',''),title,clean_audio=body.clean_audio)
                transcript=' '.join(s['text'] for s in speech if s['text'] and s['end']>start and s['start']<end)
                updated={**v,'hook_text':title,'cuts':cuts,'hook':active,'duration':actual,'layout':layout,
                         'clean_audio':body.clean_audio,'transcript':transcript,'post_caption':discover.post_caption(v['item'],title)}
                side.update(clip_id=new_id,revision_of=cid,viral=updated,transcript=transcript,
                            edit={'duration':actual,'cuts':len(cuts)},auto_publish=False,status='needs_editorial_review',
                            subtitles=bool(transcript),captions_source='editor')
                dest.with_suffix('.json').write_text(json.dumps(side,ensure_ascii=False,indent=2),encoding='utf-8')
                meta.write_text(json.dumps({**plan,'speech':speech,'start':start,'end':end,'teaser':bool(active),'clean_audio':body.clean_audio,'framing_mode':body.framing_mode},ensure_ascii=False),encoding='utf-8')
                with studio.db() as c:
                    c.execute('INSERT INTO moments(id,session_id,created,path,start_chunk,start,end,text,reason,framing,beat) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                      (new_id,row['session_id'],time.time(),studio.clip_ref(dest),row['start_chunk'],0,actual,transcript,'Versión editada · revisar antes de publicar',layout,'viral'))
                committed=True
                return {'id':new_id}
            except Exception as exc:
                raise HTTPException(500,'No se pudo crear la versión. El borrador original no cambió.') from exc
            finally:
                if not committed:
                    for p in (new_src,meta,dest,dest.with_suffix('.json'),dest.with_suffix('.ass')):
                        p.unlink(missing_ok=True)
        finally:
            LOCK.release()
