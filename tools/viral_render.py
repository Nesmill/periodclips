"""Viral 9:16 renderer: speaker-following crop, x1.17 speed, word-timed captions,
"aura" punch-ins and a brand overlay.

usage: viral_render.py <key> [<key> ...]      keys from a local debate_drafts.py (CLIPS, B)
Writes data/auto_clips/<new id>.mp4 + sidecar and registers the clip (unapproved).
"""
import json, math, re, shutil, sqlite3, subprocess, sys, tempfile, time, uuid, difflib, unicodedata
from pathlib import Path
import numpy as np, cv2

ROOT = Path.home() / 'clip-studio'
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(Path(__file__).parent))
import reframe

SPEED = 1.17
OUT_W, OUT_H, FPS = 1080, 1920, 30
import branding_config
BRAND = branding_config.brand()
CREDIT = {}          # batch id -> on-screen source credit (filled from your local debate_drafts.py)
FONT = 'Arial Black'

# Phrases that get the "aura" treatment (punch-in, grade, +AURA pop), per clip.
AURA = {
    'A': ['caemos todos', 'verme destruido'],
    'B': ['nueva comunicación', 'rompimos las puertas, rompimos las ventanas'],
    'C': ['Ninguna. Ninguna.', 'con cárcel o con la muerte', 'seguir hacia adelante'],
    'D': ['dónde pasar dignamente mi vejez', 'ya no tiene oportunidad'],
}


def run(args, **kw):
    return subprocess.run(args, check=True, creationflags=0x08000000, **kw)


# ---------------- source ----------------
def build_source(bid, cuts, work):
    folder = ROOT / 'data' / 'batches' / bid
    m = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    a0, b1 = cuts[0][0], cuts[-1][1]
    picked = [c for c in m['chunks'] if c['batch_start'] < b1 and c['batch_start'] + c['duration'] > a0]
    origin = picked[0]['batch_start']
    lst = work / 'join.txt'
    lst.write_text('\n'.join(f"file '{(folder / c['file']).as_posix()}'" for c in picked), encoding='utf-8')
    joined = work / 'joined.ts'
    run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(lst), '-map', '0:v:0', '-map', '0:a:0', '-c', 'copy', str(joined)])
    parts, pairs = [], ''
    for i, (a, b) in enumerate(cuts):
        a -= origin; b -= origin
        parts.append(f'[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}];[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]')
        pairs += f'[v{i}][a{i}]'
    src = work / 'src.mp4'
    run(['ffmpeg', '-v', 'error', '-y', '-i', str(joined), '-filter_complex', ';'.join(parts) + f';{pairs}concat=n={len(cuts)}:v=1:a=1[v][a]',
         '-map', '[v]', '-map', '[a]', '-r', str(FPS), '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '14', '-c:a', 'pcm_s16le', str(work / 'src.mkv')])
    return work / 'src.mkv'


# ---------------- speaker-following camera ----------------
def analyze(src):
    cap = cv2.VideoCapture(str(src))
    W, H = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    sw = 640; sc = sw / W; sh = int(round(H * sc))
    det = cv2.FaceDetectorYN.create(str(reframe.MODEL), '', (sw, sh), 0.6, 0.3, 5000)
    frames = []; prev = None; prev_hist = None; tracks = {}; nid = 0; i = 0
    while True:
        ok, fr = cap.read()
        if not ok: break
        small = cv2.resize(fr, (sw, sh), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [32, 32], [0, 180, 0, 256]); cv2.normalize(hist, hist)
        cut = prev_hist is not None and cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL) < 0.55
        prev_hist = hist
        t = i / FPS
        if cut: tracks = {}; prev = None
        _, found = det.detect(small)
        boxes = [tuple(int(v) for v in f[:4]) for f in ([] if found is None else found) if f[3] >= 0.06 * sh]
        tracks = {k: v for k, v in tracks.items() if t - v['seen'] <= 0.5}
        g = 0.0 if prev is None else reframe._mouth_score(prev, small, (0, 0, sw, sh))
        faces = []
        for bx, ident in zip(boxes, reframe.associate_faces(tracks.values(), boxes, t)):
            score = 0.0
            if ident is None: nid += 1; ident = nid
            elif prev is not None: score = max(0.0, reframe._mouth_score(prev, small, bx) - 0.65 * g)
            tracks[ident] = {'id': ident, 'box': bx, 'seen': t}
            x, y, w, h = bx
            faces.append({'id': ident, 'cx': (x + w / 2) / sc, 'cy': (y + h / 2) / sc, 'h': h / sc, 'score': score})
        frames.append({'t': t, 'cut': cut, 'faces': faces})
        prev = small; i += 1
    cap.release()
    return frames, W, H


def camera_path(frames, W, H):
    """Per-frame crop centre (x, face y): follow whoever is talking, snap on shot cuts."""
    n = len(frames); crop_w = H * 9 / 16
    # shots
    shot_starts = [0] + [i for i, f in enumerate(frames) if f['cut'] and i > 0]
    bounds = list(zip(shot_starts, shot_starts[1:] + [n]))
    target = [None] * n
    for a, b in bounds:
        ids = {}
        for f in frames[a:b]:
            for fc in f['faces']: ids.setdefault(fc['id'], []).append(fc)
        # Smoothed talking score per track (0.6 s window).
        win = int(0.6 * FPS)
        speaker = None; hold_until = -1
        for i in range(a, b):
            present = {fc['id']: fc for fc in frames[i]['faces']}
            if not present:
                target[i] = target[i - 1] if i > a and target[i - 1] else None; continue
            if len(present) == 1:
                fc = next(iter(present.values())); speaker = fc['id']
            else:
                sm = {}
                for k in present:
                    vals = [fc['score'] for j in range(max(a, i - win), min(b, i + win // 2))
                            for fc in frames[j]['faces'] if fc['id'] == k]
                    sm[k] = sum(vals) / max(1, len(vals))
                top = max(sm, key=sm.get); rival = max([v for k, v in sm.items() if k != top] + [0.01])
                if (speaker not in present) or (i >= hold_until and top != speaker and sm[top] > 1.5 and sm[top] > 1.35 * rival):
                    speaker = top if (speaker not in present or sm[top] > 1.5) else max(present.values(), key=lambda f: f['h'])['id']
                    hold_until = i + int(0.9 * FPS)
            fc = present.get(speaker) or max(present.values(), key=lambda f: f['h'])
            target[i] = (fc['cx'], fc['cy'], fc['h'])
        # fill gaps inside the shot from nearest known target
        known = [i for i in range(a, b) if target[i]]
        for i in range(a, b):
            if not target[i]:
                target[i] = target[min(known, key=lambda k: abs(k - i))] if known else (W / 2, H * 0.4, 0)
    # smoothing: critically damped follow within a shot, snap at cuts
    path = []; x = y = None; cut_set = set(shot_starts)
    for i in range(n):
        tx, ty, _ = target[i]
        if i in cut_set or x is None: x, y = tx, ty
        else:
            x += (tx - x) * 0.16; y += (ty - y) * 0.10
        cx = min(max(x, crop_w / 2), W - crop_w / 2)
        path.append((cx, y))
    return path


# ---------------- words & captions ----------------
def norm(w):
    w = unicodedata.normalize('NFD', w.lower())
    return re.sub(r'[^a-z0-9ñ]', '', ''.join(c for c in w if unicodedata.category(c) != 'Mn'))


def asr_words(src, work):
    wav = work / 'a.wav'
    run(['ffmpeg', '-v', 'error', '-y', '-i', str(src), '-vn', '-ac', '1', '-ar', '16000', str(wav)])
    from faster_whisper import WhisperModel
    model = WhisperModel('small', device='cpu', compute_type='int8')
    segs, _ = model.transcribe(str(wav), language='es', word_timestamps=True)
    return [(w.word.strip(), w.start, w.end) for s in segs for w in s.words if w.word.strip()]


def to_clip_time(t, cuts):
    acc = 0.0
    for a, b in cuts:
        if a <= t <= b: return acc + t - a
        acc += b - a
    return None


def aligned_words(clip, asr):
    """Corrected words carrying ASR timings (difflib alignment, interpolate the gaps)."""
    words = []
    for a, b, text in clip['segs']:
        toks = text.split()
        ca, cb = to_clip_time(a, clip['cuts']), to_clip_time(b, clip['cuts'])
        for k, tok in enumerate(toks):   # fallback timing: spread over the segment
            words.append({'w': tok, 's': ca + (cb - ca) * k / len(toks), 'e': ca + (cb - ca) * (k + 1) / len(toks), 'seg': (ca, cb)})
    A = [norm(w['w']) for w in words]; Bn = [norm(w[0]) for w in asr]
    sm = difflib.SequenceMatcher(None, A, Bn, autojunk=False)
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            w = words[blk.a + k]; _, s, e = asr[blk.b + k]
            if w['seg'][0] - 0.8 <= s <= w['seg'][1] + 0.8: w['s'], w['e'], w['ok'] = s, e, True
    # interpolate unmatched words between matched neighbours
    for i, w in enumerate(words):
        if w.get('ok'): continue
        lo = next((words[j] for j in range(i - 1, -1, -1) if words[j].get('ok')), None)
        hi = next((words[j] for j in range(i + 1, len(words)) if words[j].get('ok')), None)
        if lo and hi and lo['e'] <= hi['s'] and hi['s'] - lo['e'] < 3:
            run_ = [x for x in words[words.index(lo) + 1:words.index(hi)]]
            span = (hi['s'] - lo['e']) / max(1, len(run_))
            k = run_.index(w); w['s'] = lo['e'] + span * k; w['e'] = w['s'] + span
    for a, b in zip(words, words[1:]):
        if b['s'] < a['s'] + 0.05: b['s'] = a['s'] + 0.05
        a['e'] = max(a['s'] + 0.08, min(a['e'], b['s']))
    return words


def ass_time(t):
    t = max(0, t); h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f'{h}:{m:02d}:{s:05.2f}'


def chunks(words, max_words=3, max_chars=18):
    out, cur = [], []
    for w in words:
        if cur and (len(cur) >= max_words or len(' '.join(x['w'] for x in cur + [w])) > max_chars or w['s'] - cur[-1]['e'] > 0.6):
            out.append(cur); cur = []
        cur.append(w)
        if re.search(r'[.?!,:…»]$', w['w']): out.append(cur); cur = []
    if cur: out.append(cur)
    return out


def esc(t):
    return t.replace('\\', '').replace('{', '(').replace('}', ')')


def build_ass(clip, words, aura_windows, duration, credit):
    sp = SPEED
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {OUT_W}
PlayResY: {OUT_H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{FONT},86,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,1,7,3,2,60,60,560,1
Style: Brand,Segoe UI Black,34,&H00FFFFFF,&H00FFFFFF,&H64000000,&H00000000,1,0,0,0,100,100,1,0,1,2.5,0,7,48,48,150,1
Style: Credit,Segoe UI,26,&H30FFFFFF,&H00FFFFFF,&H64000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,7,48,48,196,1
Style: Hook,{FONT},56,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,3,18,0,8,70,70,300,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    end = duration / sp
    ev.append(f'Dialogue: 5,{ass_time(0)},{ass_time(end)},Brand,,0,0,0,,{esc(BRAND)}')
    ev.append(f'Dialogue: 5,{ass_time(0)},{ass_time(end)},Credit,,0,0,0,,{esc("Fuente: " + credit)}')
    # Hook title for the first seconds, with a pop-in.
    ev.append(f'Dialogue: 4,{ass_time(0)},{ass_time(2.8)},Hook,,0,0,0,,{{\\q0\\fad(120,200)\\3c&H00FFFFFF&\\1c&H00111111&\\t(0,180,\\fscx106\\fscy106)\\t(180,320,\\fscx100\\fscy100)}}{esc(clip["title"])}')
    in_aura = lambda t: any(a <= t <= b for a, b in aura_windows)
    caps = []
    for group in chunks(words):
        g0 = group[0]['s']; g1 = group[-1]['e']
        for k, w in enumerate(group):
            s = w['s']; e = group[k + 1]['s'] if k + 1 < len(group) else max(g1, w['s'] + 0.25)
            v = next((VARIANTS[k2 % len(VARIANTS)] for k2, (wa, wb) in enumerate(aura_windows) if wa <= w['s'] <= wb), None)
            hl = '&H0000FFFF&' if v is None else v['ass']
            parts = []
            for j, x in enumerate(group):
                txt = esc(x['w'].upper())
                if j == k: parts.append(f'{{\\1c{hl}\\fscx112\\fscy112}}{txt}{{\\1c&H00FFFFFF&\\fscx100\\fscy100}}')
                else: parts.append(txt)
            pop = '\\t(0,90,\\fscx108\\fscy108)\\t(90,180,\\fscx100\\fscy100)' if k == 0 else ''
            caps.append([s, e, f'{{{pop}}}' + ' '.join(parts)])
    caps.sort(key=lambda c: c[0])
    for cur, nxt in zip(caps, caps[1:]):
        cur[1] = min(cur[1], nxt[0])          # never two caption lines on screen at once
    for cs, ce, txt in caps:
        if ce - cs >= 0.04:
            ev.append(f'Dialogue: 3,{ass_time(cs / sp)},{ass_time(ce / sp)},Cap,,0,0,0,,{txt}')
    return head + '\n'.join(ev) + '\n'


def aura_windows_for(key, words):
    wins = []
    for phrase in AURA.get(key, []):
        target = [norm(t) for t in phrase.split() if norm(t)]
        seq = [norm(w['w']) for w in words]
        for i in range(len(seq) - len(target) + 1):
            if seq[i:i + len(target)] == target:
                wins.append((words[i]['s'] - 0.05, words[i + len(target) - 1]['e'] + 0.25)); break
    return wins


# ---------------- render ----------------
# Each aura moment gets its own look, cycling through these.
VARIANTS = [
    {'name': 'violeta', 'tint': (255, 60, 190), 'ass': '&H00FF4FD8&', 'fx': 'shake'},
    {'name': 'azul eléctrico', 'tint': (255, 170, 20), 'ass': '&H00FFC81E&', 'fx': 'rgb'},
    {'name': 'oro', 'tint': (30, 170, 255), 'ass': '&H0028C8FF&', 'fx': 'flash'},
    {'name': 'rojo', 'tint': (40, 40, 255), 'ass': '&H004646FF&', 'fx': 'pulse'},
]


def ease(x):
    x = min(1, max(0, x)); return x * x * (3 - 2 * x)


def zoom_at(t, wins):
    z = 1.0
    for k, (a, b) in enumerate(wins):
        if a - 0.05 <= t <= b + 0.45:
            up = ease((t - (a - 0.05)) / 0.22); down = 1 - ease((t - b) / 0.45) if t > b else 1
            amt = 0.16
            if VARIANTS[k % len(VARIANTS)]['fx'] == 'pulse':     # double bounce on the beat of the line
                amt = 0.13 + 0.05 * abs(math.sin((t - a) * math.pi * 2.2))
            z = max(z, 1.0 + amt * up * down)
    return z


def active_variant(t, wins):
    for k, (a, b) in enumerate(wins):
        if a - 0.05 <= t <= b + 0.45:
            return k, a, b
    return None


def render(key, clip, src, path, wins, ass, out, music=None, music_at=0.0):
    cap = cv2.VideoCapture(str(src))
    W, H = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    base_w, base_h = H * 9 / 16, H
    ass_path = out.with_suffix('.ass'); ass_path.write_text(ass, encoding='utf-8')
    total = (int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) / FPS) / SPEED
    if music:
        # Very low bed under the voices, ducked further whenever someone speaks.
        music_in = ['-stream_loop', '-1', '-ss', f'{music_at:.2f}', '-i', str(music)]
        audio = (f'[1:a]atempo={SPEED},loudnorm=I=-15:TP=-2:LRA=11,asplit=2[sp][key];'
                 f'[2:a]aresample=48000,volume=0.10,afade=t=in:d=0.8,afade=t=out:st={max(0, total - 1.2):.2f}:d=1.2[mus];'
                 f'[mus][key]sidechaincompress=threshold=0.015:ratio=5:attack=30:release=500[duck];'
                 f'[sp][duck]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.89[a]')
    else:
        music_in = []
        audio = f'[1:a]atempo={SPEED},loudnorm=I=-14:TP=-1.5:LRA=11[a]'
    enc = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{OUT_W}x{OUT_H}', '-r', str(FPS), '-i', '-',
                            '-i', str(src), *music_in, '-filter_complex',
                            f'[0:v]setpts=PTS/{SPEED},ass=filename={ass_path.name},format=yuv420p[v];' + audio,
                            '-map', '[v]', '-map', '[a]', '-r', str(FPS), '-c:v', 'libx264', '-preset', 'medium', '-crf', '18',
                            '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-movflags', '+faststart', out.name],
                           stdin=subprocess.PIPE, cwd=str(out.parent), creationflags=0x08000000)
    yy, xx = np.mgrid[0:OUT_H, 0:OUT_W].astype(np.float32)
    vign = (((xx - OUT_W / 2) / (OUT_W * 0.7)) ** 2 + ((yy - OUT_H / 2) / (OUT_H * 0.62)) ** 2).clip(0, 1)[..., None]
    tint = np.array([255, 60, 190], np.float32)    # BGR purple-pink glow
    i = 0
    while True:
        ok, fr = cap.read()
        if not ok: break
        t = i / FPS
        cx, fy = path[min(i, len(path) - 1)]
        z = zoom_at(t, wins)
        cw, ch = base_w / z, base_h / z
        av = active_variant(t, wins)
        var = VARIANTS[av[0] % len(VARIANTS)] if av else None
        shake = (0, 0)
        if var and var['fx'] == 'shake' and z > 1.1:
            shake = (math.sin(t * 61) * 6, math.cos(t * 47) * 6)
        x0 = min(max(cx - cw / 2 + shake[0], 0), W - cw)
        y0 = min(max(fy - ch * 0.38 + shake[1], 0), H - ch) if z > 1.001 else 0
        crop = fr[int(y0):int(y0 + ch), int(x0):int(x0 + cw)]
        img = cv2.resize(crop, (OUT_W, OUT_H), interpolation=cv2.INTER_CUBIC)
        if var:
            _, wa, wb = av
            k = min(1.0, (z - 1) / 0.14) if z > 1 else 0.0
            if t > wb: k *= max(0.0, 1 - (t - wb) / 0.45)
            f = img.astype(np.float32)
            gray = f.mean(axis=2, keepdims=True)
            f = f * (1 - 0.30 * k) + gray * 0.30 * k
            f = (f - 128) * (1 + 0.18 * k) + 128
            tint = np.array(var['tint'], np.float32)
            f = f * (1 - 0.55 * k * vign) + tint * (0.38 * k * vign)
            if var['fx'] == 'flash':
                fl = max(0.0, 1 - (t - wa) / 0.18) * 0.55 if t >= wa else 0
                f = f + (255 - f) * fl
            img = f.clip(0, 255).astype(np.uint8)
            if var['fx'] == 'rgb' and k > 0.2:
                d = int(10 * k)
                b_, g_, r_ = cv2.split(img)
                img = cv2.merge([np.roll(b_, -d, axis=1), g_, np.roll(r_, d, axis=1)])
        enc.stdin.write(img.tobytes()); i += 1
    cap.release(); enc.stdin.close()
    if enc.wait() != 0: raise RuntimeError('encode failed')


def register(key, clip, out_path, words, duration, src_id):
    db = sqlite3.connect(ROOT / 'data' / 'auto.sqlite3')
    orig = db.execute('SELECT session_id,start_chunk FROM moments WHERE id=?', (src_id,)).fetchone()
    cid = out_path.stem
    transcript = ' '.join(w['w'] for w in words)
    side = json.loads((ROOT / 'data' / 'auto_clips' / f'{src_id}.json').read_text(encoding='utf-8'))
    side.update(clip_id=cid, revision_of=src_id, transcript=transcript, captions_source='editor',
                edit={'duration': round(duration / SPEED, 2), 'cuts': len(clip['cuts']), 'speed': SPEED, 'style': 'viral-speaker-follow'},
                manual_edit={'title': clip['title']}, brand=BRAND, status='needs_editorial_review', auto_publish=False)
    out_path.with_suffix('.json').write_text(json.dumps(side, ensure_ascii=False, indent=2), encoding='utf-8')
    with db:
        db.execute('INSERT INTO moments(id,session_id,created,path,start_chunk,start,end,text,reason,framing,beat) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   (cid, orig[0], time.time(), f'auto_clips/{cid}.mp4', orig[1], 0, round(duration / SPEED, 2), transcript,
                    'Versión viral (9:16 sigue al que habla, x1.17) · revisar antes de publicar', 'solo', 'viral'))
    db.close()
    return cid


ORIGINAL = {}        # clip key -> original clip id (filled from your local debate_drafts.py)

MUSIC = None
MUSIC_AT = {'A': 6.0, 'B': 58.0, 'C': 60.0, 'D': 5.0}     # active-beat sections of the bed
ROTATE = {'A': 0, 'B': 2, 'C': 1, 'D': 3}

if __name__ == '__main__':
    args = sys.argv[1:]
    if args and args[0].startswith('--music='):
        MUSIC = Path(args.pop(0).split('=', 1)[1]).resolve()
    from debate_drafts import CLIPS, B as DEFAULT_BATCH   # your own local clip list, not shipped
    import debate_drafts as DD
    ORIGINAL.update(getattr(DD, 'ORIGINAL', {})); CREDIT.update(getattr(DD, 'CREDIT', {}))
    base_variants = list(VARIANTS)
    for key in args:
        r = ROTATE.get(key, 0); VARIANTS[:] = base_variants[r:] + base_variants[:r]
        clip = CLIPS[key]; bid = clip.get('bid', DEFAULT_BATCH)
        work = Path(tempfile.mkdtemp(prefix=f'viral-{key}-', dir=Path(__file__).parent))
        t0 = time.time()
        src = build_source(bid, clip['cuts'], work)
        frames, W, H = analyze(src)
        path = camera_path(frames, W, H)
        asr = asr_words(src, work)
        words = aligned_words(clip, asr)
        wins = aura_windows_for(key, words)
        duration = len(frames) / FPS
        ass = build_ass(clip, words, wins, duration, CREDIT.get(bid, 'fuente original'))
        cid = uuid.uuid4().hex
        out = ROOT / 'data' / 'auto_clips' / f'{cid}.mp4'
        render(key, clip, src, path, wins, ass, out, MUSIC, MUSIC_AT.get(key, 0.0))
        register(key, clip, out, words, duration, ORIGINAL.get(key))
        cuts = sum(f['cut'] for f in frames)
        matched = sum(1 for w in words if w.get('ok'))
        print(json.dumps({'key': key, 'id': cid, 'seconds': round(duration / SPEED, 2), 'shot_cuts': cuts,
                          'aura': [[round(a / SPEED, 2), round(b / SPEED, 2)] for a, b in wins],
                          'words_timed': f'{matched}/{len(words)}', 'took_s': round(time.time() - t0)}), flush=True)
        shutil.rmtree(work, ignore_errors=True)
