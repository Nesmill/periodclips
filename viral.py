"""Turn one discovered item into a reviewable 9:16 clip.

download -> loudest instant becomes a 2-3 s cold open -> transcript -> framing
chosen per clip by the reframer (facecam on top of the gameplay when a stream
has a facecam; a close crop for a talking head; the whole stage for groups) ->
bold hook at the top, captions under the game, creator credit at the foot.
"""
import json, shutil, time
from pathlib import Path

import numpy as np

import discover, editorial, hype, proc, reframe, storyboard, clip_quality

YTDLP = shutil.which('yt-dlp'); FFMPEG = shutil.which('ffmpeg'); PROBE = shutil.which('ffprobe')
MAX_BODY = 58.0


def _run(args, timeout, cwd=None):
    p = proc.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout, cwd=cwd)
    if p.returncode:
        raise RuntimeError((p.stderr or '').strip()[-300:] or 'falló ' + Path(args[0]).name)
    return p


def duration_of(path):
    p = _run([PROBE, '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', str(path)], 30)
    return float(p.stdout.strip())


def download(item, workdir):
    out = Path(workdir) / 'source.mp4'
    fmt = 'bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*[height<=1080]+ba/b'
    args = [YTDLP, '--no-warnings', '--no-playlist', '-f', fmt, '--merge-output-format', 'mp4', '-o', str(out)]
    window = item.get('window')
    if window:
        args += ['--download-sections', f"*{window['start']:.2f}-{window['end']:.2f}", '--force-keyframes-at-cuts']
    _run(args + [item['url']], 600)
    if not out.is_file():
        raise RuntimeError('No se descargó el video.')
    return out


def stack_overlays(segments):
    """Streams with a facecam: facecam band on top, gameplay below, for the whole clip."""
    out = []
    for s in segments:
        s = dict(s)
        if s.get('mode') == 'overlay':
            s['layout'] = 'stack'; s['zoom'] = 1.0
        out.append(s)
    return out


def slice_plan(segments, a, b):
    """Framing segments of the source timeline restricted to [a, b]."""
    out = []
    for s in segments:
        lo, hi = max(a, s['start']), min(b, s['end'])
        if hi - lo > 0.04:
            out.append(dict(s, start=lo, end=hi))
    return out or [{'start': a, 'end': b, 'mode': 'wide', 'rect': (0, 0, 0, 0), 'zoom': 1.0}]


def choose_hook(item, curve, duration):
    window = item.get('window')
    if window:
        # Replay evidence wins over a loud passage elsewhere in the selection.
        t = window['peak'] - window['start']
        if duration >= 8 and 3 <= t <= duration - 1:
            return {'start': round(t - 1.2, 2), 'end': round(min(duration, t + 1.6), 2),
                    'peak': round(t, 2), 'strength': window.get('strength'), 'signal': 'audience_replay'}
        return None
    hook = discover.pick_hook(curve, hype.HOP, duration)
    return dict(hook, signal='audio_peak') if hook else None


def choose_framing(src, body):
    # Existing vertical footage needs no new crop or duplicate blurred backdrop.
    p = _run([PROBE, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
              'stream=width,height', '-of', 'json', str(src)], 30)
    v = json.loads(p.stdout)['streams'][0]
    w, h = v['width'], v['height']
    if 0.54 <= w / h <= 0.59:
        return [{'start': 0.0, 'end': body, 'mode': 'native', 'rect': (0, 0, w, h), 'zoom': 1.0}]
    return stack_overlays(reframe.plan(src, 0.0, body).get('segments') or [])


def snap_edges(start,end,speech,duration):
    words=[w for row in speech for w in row.get('words',[]) if w['end']>w['start']]
    # Repeat to cover overlapping timings without walking through adjacent words.
    while True:
        a=min([start]+[w['start'] for w in words if w['start']<start<w['end']])
        b=max([end]+[w['end'] for w in words if w['start']<end<w['end']])
        if (a,b)==(start,end):break
        start,end=a,b
    return max(0.,start),min(duration,end)


def snap_hook(hook,speech,duration):
    if not hook:return None
    a,b=snap_edges(hook['start'],hook['end'],speech,duration)
    return dict(hook,start=a,end=b) if b-a<=4 and a>=1 else None


def choose_cuts(hook, body_end):
    return ([(hook['start'], hook['end'])] if hook else []) + [(0.0, body_end)]


def build(item, workdir, dest, *, transcribe, language='auto'):
    """Render dest (mp4) + dest.ass; returns the sidecar details. Raises on failure."""
    work = Path(workdir)
    src = download(item, work)
    total = duration_of(src)
    body = min(total, MAX_BODY)
    if body < 4:
        raise RuntimeError('El clip es demasiado corto.')
    db, flux = hype.envelope(src, 0.0, body)
    curve = hype.hype_curve(db, flux)
    hook = choose_hook(item, curve, body)
    wav = work / 'speech.wav'
    _run([FFMPEG, '-v', 'error', '-y', '-i', str(src), '-t', f'{body:.3f}', '-vn', '-ac', '1', '-ar', '16000', str(wav)], 120)
    speech = transcribe(wav, language)
    if not item.get('window'):
        proposal=clip_quality.select(speech,body,curve=curve)['clips']
        if proposal:
            payoff=proposal[0]['hook_extraction_teaser']
            if payoff['use_teaser']:
                a,b=clip_quality.seconds(payoff['teaser_start']),clip_quality.seconds(payoff['teaser_end'])
                hook={'start':a,'end':b,'peak':(a+b)/2,'signal':'transcript_payoff'}
    hook = snap_hook(hook,speech,body)
    text = discover.hook_text(item, speech, hook['peak'] if hook else None)
    cuts = choose_cuts(hook, body)
    segments = choose_framing(src, body)
    who = discover.credit(item)
    actual, layout = render(src,dest,segments,speech,cuts,who,text)
    return {'hook': hook, 'hook_text': text, 'cuts': cuts, 'duration': actual, 'speech': speech,
            'transcript': ' '.join(s['text'] for s in speech), 'layout': layout, 'credit': who,
            'post_caption': discover.post_caption(item, text), 'source_seconds': round(total, 2), 'draft_plan':{'duration':body,'framing':segments,'start':0,'end':body,'hook':hook}}


def render(src,dest,segments,speech,cuts,credit,title, *, clean_audio=False):
    draw = []
    for a, b in cuts:
        draw += slice_plan(segments, a, b)
    out_len = sum(b - a for a, b in cuts)
    ass = Path(dest).with_suffix('.ass')
    ass.write_text(editorial.caption_ass_viral(storyboard.remap(speech, cuts), out_len, credit, title), encoding='utf-8')
    graph, _ = reframe.ffmpeg_graph(draw, ass.name)
    audio='ac'
    if clean_audio:
        graph+=';[ac]highpass=f=70,afftdn=nr=6:nf=-42,alimiter=limit=0.95:latency=1[clean]'
        audio='clean'
    # The ASS filter takes a bare file name, so render from the clip folder.
    _run([FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-filter_complex_threads', '2', '-i', str(src),
          '-filter_complex', graph, '-map', '[vout]', '-map', f'[{audio}]', '-c:v', 'libx264', '-threads', '2', '-preset', 'veryfast',
          '-crf', '22', '-c:a', 'aac', '-movflags', '+faststart', Path(dest).name], 900, cwd=str(Path(dest).parent))
    actual = duration_of(dest)
    if abs(actual - out_len) > 0.6:
        raise RuntimeError('La duración renderizada no coincide con el montaje.')
    layouts = sorted({(d.get('layout') if d['mode'] == 'overlay' else d['mode']) or d['mode'] for d in draw})
    return actual, '+'.join(layouts)
