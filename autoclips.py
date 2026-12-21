"""Local-only moment proposals, shared-feed preview, and conservative retention."""
import os, re, shutil, subprocess, unicodedata, time
from pathlib import Path
FFMPEG = shutil.which('ffmpeg')
FFPROBE = shutil.which('ffprobe')
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0


def source_start(url):
    """First media timestamp of a stream, or None when it cannot be read."""
    try:
        p = subprocess.run([FFPROBE, '-v', 'error', '-show_entries', 'format=start_time',
                            '-of', 'default=nw=1:nk=1', url],
                           capture_output=True, text=True, timeout=25, creationflags=NO_WINDOW)
        value = p.stdout.strip().splitlines()[-1]
        return float(value)
    except Exception:
        return None


def _pdtime(playlist_text):
    """First EXT-X-PROGRAM-DATE-TIME of an HLS playlist, in epoch seconds."""
    m = re.search(r'#EXT-X-PROGRAM-DATE-TIME:(\S+)', playlist_text or '')
    if not m:
        return None
    stamp = m.group(1).replace('Z', '+00:00')
    try:
        from datetime import datetime
        return datetime.fromisoformat(stamp).timestamp()
    except ValueError:
        return None


def _first_chunk(url, limit=8192):
    try:
        import urllib.request
        with urllib.request.urlopen(url, timeout=20) as r:
            return r.read(limit).decode('utf-8', 'ignore')
    except Exception:
        return ''


def pdt_offset(video_url, audio_url):
    """Seconds the audio rendition's window starts after the video's.

    Both renditions are live windows; their first PROGRAM-DATE-TIME is the moment
    each one begins. Rebasing both to zero makes the later one play early, so the
    difference is exactly the delay the audio needs.
    """
    v = _pdtime(_first_chunk(video_url))
    a = _pdtime(_first_chunk(audio_url))
    if v is None or a is None:
        return None
    return round(max(-20.0, min(20.0, a - v)), 3)


def av_offset(sources):
    """Seconds to delay the audio so it matches the picture.

    YouTube serves picture and sound as separate HLS playlists that describe the
    same broadcast with different timelines: for the very same media sequence the
    picture reports PTS 7760 while the sound reports 8222 — a 2 s gap. FFmpeg
    rebases each input to zero, which throws that gap away and makes the voice run
    two seconds ahead of the picture. The measured difference is the delay the
    sound needs; PROGRAM-DATE-TIME is only a fallback when probing fails.
    """
    if len(sources) != 2:
        return 0.0
    video, audio = source_start(sources[0]), source_start(sources[1])
    if video is not None and audio is not None:
        return round(max(-20.0, min(20.0, audio - video)), 3)
    exact = pdt_offset(sources[0], sources[1])
    return exact if exact is not None else 0.0


def prepare_capture_input(sources, protocols, folder):
    """Let one HLS demuxer read the alternate audio on the shared timeline."""
    from urllib.parse import urlsplit
    if len(sources)!=2 or len(protocols)!=2 or not all((p or '').startswith('m3u8') for p in protocols):
        return sources,None
    if any(any(ord(c)<33 or c in '\"\\' for c in url) or urlsplit(url).scheme not in ('http','https') or not urlsplit(url).hostname for url in sources):
        raise ValueError('URL de rendición HLS inválida')
    video,audio=sources
    manifest=(Path(folder)/'input-master.m3u8').resolve()
    manifest.write_text(f'#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Source",DEFAULT=YES,AUTOSELECT=YES,URI="{audio}"\n'
                        f'#EXT-X-STREAM-INF:BANDWIDTH=3000000,AUDIO="audio"\n{video}\n',encoding='utf-8')
    return [str(manifest)],manifest

# The live preview keeps the last 20 minutes so the viewer can rewind and fast-forward
# while the capture itself keeps recording at the live edge.
PREVIEW_REWIND_SECONDS=20*60

def capture_command(sources, folder, attempt, offset=None, *, shared_hls=False):
    folder=Path(folder)
    # Audio is re-encoded (cheap) instead of copied: with -c copy the segment and
    # HLS muxers drop the audio packet that straddles each cut, losing ~25 ms per
    # segment, so the voice drifts ahead of the picture (~1 s per minute).
    # Video stays copied (no quality loss, cuts land on keyframes).
    acodec=['-c:a','aac','-b:a','160k','-ar','48000','-ac','2']
    if offset is None:
        offset=av_offset(sources)
    # -itsoffset is cancelled by the muxer when streams are rebased, so the shift
    # is baked into the samples instead: silence at the head, or a trim.
    if offset>0.05:
        ashift=['-af',f'adelay={int(round(offset*1000))}:all=1']
    elif offset<-0.05:
        ashift=['-af',f'atrim=start={abs(offset):.3f},asetpts=N/SR/TB']
    else:
        ashift=[]
    cmd=[FFMPEG,'-hide_banner','-loglevel','warning','-y','-rw_timeout','30000000']
    if shared_hls:cmd += ['-protocol_whitelist','file,http,https,tcp,tls,crypto']
    cmd += ['-i',sources[0]]
    if len(sources)==2:
        cmd += ['-rw_timeout','30000000','-i',sources[1]]
    maps=['-map','0:v:0','-map','1:a:0' if len(sources)==2 else '0:a:0' if shared_hls else '0:a:0?']
    cmd += maps+['-c:v','copy']+acodec+ashift+['-f','segment','-segment_time','60','-reset_timestamps','1',str(folder/f'a{attempt:03d}_%06d.ts')]
    # fMP4 preview (no TS transmuxing in the browser). init.mp4 is resolved
    # relative to the output, so FFmpeg must run with cwd=folder.
    cmd += maps+['-c:v','copy']+acodec+ashift+['-f','hls','-hls_time','2','-hls_list_size',str(PREVIEW_REWIND_SECONDS//2),'-hls_flags','delete_segments+omit_endlist+independent_segments+temp_file','-hls_segment_type','fmp4','-hls_fmp4_init_filename','init.mp4','-hls_segment_filename',str(folder/f'preview_{attempt:03d}_%06d.m4s'),str(folder/'live.m3u8')]
    return cmd


def prune_previews(folder, min_age=120):
    """Delete only stale preview files that the live playlist no longer lists.

    Never touch a segment still referenced by live.m3u8: FFmpeg reopens those and
    dies with 'cannot find the file' (observed as a reconnect loop). The fMP4
    init segment is kept for the life of the capture.
    """
    folder=Path(folder); pl=folder/'live.m3u8'
    referenced={'init.mp4'}
    try:
        for line in pl.read_text().splitlines():
            line=line.strip()
            if line.endswith('.ts') or line.endswith('.m4s'):
                referenced.add(line)
            elif line.startswith('#EXT-X-MAP'):
                referenced.update(re.findall(r'URI="([^"]+)"',line))
    except OSError:
        return 0
    now=time.time(); removed=0
    for f in folder.glob('preview_*'):
        if f.name in referenced: continue
        try:
            if now-f.stat().st_mtime > min_age:
                f.unlink(); removed+=1
        except OSError:
            pass
    return removed

def plain(s):
    return ''.join(c for c in unicodedata.normalize('NFD',s.lower()) if unicodedata.category(c)!='Mn')

def choose_candidate(speech, duration, curve=None):
    """Heuristic proposals, NOT a claim of semantic/viral quality. No cloud LLM.

    A keyword-only gate produced nothing on ordinary conversation, so scoring now
    rewards speech density, turn-taking, questions/exclamations and laughter. When
    nothing clears the bar it still returns the strongest window so the queue keeps
    moving and a human decides; a weak candidate is labelled as such.

    `curve` is the audio hype curve from hype.hype_curve: windows holding a real
    spike (scream, laugh, hype drop) outrank calm speech.
    """
    valid=[s for s in speech if str(s.get('text','')).strip() and s['end']>s['start']]
    if not valid: return None
    try:
        import hype as _hype
    except Exception:
        _hype = None
    hooks=['no es verdad','no puede ser','la verdad','que paso','por que','por qué','te voy a decir','no fue asi','eso de mi','que tu dices','mentira','increible','jajaja','risas','pero escucha','tu sabes','lo que paso','mira esto','oye','dime','a mi me','contigo','secreto','nadie sabe','en serio',
           'no way','are you serious','you know what','let me tell you','i am telling you','thats crazy','what happened','listen to me','for real','believe me','look at this','oh my god','bro','wait what','no chance','you wont believe']
    laughs=['jaja','jeje','risa','se rie','carcajada','haha','lol','lmao','laugh']
    def build(i, window=42):
        seg=valid[i]
        group=[s for s in valid[i:] if s['start'] < seg['start']+window and s['end'] <= seg['start']+52]
        text=' '.join(s['text'] for s in group).strip()
        words=text.split()
        if not words: return None
        span=max(s['end'] for s in group)-seg['start']
        spoken=sum(min(s['end'],seg['start']+window)-s['start'] for s in group)
        density=spoken/max(span,0.1)
        normalized=plain(text)
        hits=sum(1 for h in hooks if plain(h) in normalized)
        question=('?' in text) or ('¿' in text)
        exclaim='!' in text or '¡' in text
        laugh=any(plain(l) in normalized for l in laughs)
        turns=len(group)
        score=(hits*2+question+exclaim+laugh+min(3,len(words)//28)+(1 if density>0.75 else 0)
               +(1 if turns>=8 else 0))
        start=max(0,seg['start']-0.8); end=min(duration,max(s['end'] for s in group)+0.8,start+44)
        if end-start<10: return None
        audio={'peak':0.0,'hook':0.0,'mean':0.0}
        if curve is not None and _hype is not None:
            audio=_hype.score_window(curve,start,end)
            score=score+round(float(audio['peak'])*6)+(1 if audio['hook']>=0.6 else 0)
        peak_txt=''
        if audio['peak']>=0.5: peak_txt=f" · pico de audio {int(audio['peak']*100)}%"
        return {'start':start,'end':end,'score':score,'text':text,'words':len(words),'density':round(density,2),
                'hype':audio,
                'reason':f'{len(words)} palabras · densidad {int(density*100)}% · {hits} señales · {turns} intervenciones{peak_txt}; selección heurística, requiere revisión'}
    candidates=[c for c in (build(i) for i in range(len(valid))) if c]
    if not candidates: return None
    strong=[c for c in candidates if c['score']>=4 and c['words']>=20]
    if strong: return max(strong,key=lambda c:c['score'])
    weak=[c for c in candidates if c['words']>=25 and c['density']>=0.5]
    if weak:
        best=max(weak,key=lambda c:(c['score'],c['words']))
        best['reason']='candidato débil · '+best['reason']
        return best
    return None

def deletable_chunks(rows):
    """Only a contiguous successful prefix, retaining two context chunks.

    A failure anywhere blocks cleanup. The caller additionally gates rendering
    and pins files until exported clips are successfully probed.
    """
    present=[r for r in rows if r['status']!='deleted']
    if any(r['status']!='done' for r in present): return []
    return [r['name'] for r in present[:-2]]
