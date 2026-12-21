"""Speaker-aware vertical reframing from local face/motion analysis.

No cloud services. Produces a cut list of 9:16 crops: close on whoever is
talking, a two-shot when two people sit together, and the whole stage when the
action is spread out (so a group scene is never cropped into nonsense).
"""
import math, subprocess, tempfile, shutil
import proc
from pathlib import Path

ASPECT = 9 / 16
OUT_W, OUT_H = 720, 1280
CAM_H = 520
GAME_Y = 110
CAM_Y = 600
# 'stack': facecam band on top, gameplay below (room above for a hook line,
# below for captions).
STACK_CAM_Y = 150
STACK_GAME_Y = 690
MODEL = Path(__file__).with_name('models') / 'face_detection_yunet_2023mar.onnx'


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def crop_rect(targets, W, H):
    """9:16 rect around the target faces, kept inside the source frame."""
    x0 = min(t[0] for t in targets); x1 = max(t[0] + t[2] for t in targets)
    y0 = min(t[1] for t in targets); y1 = max(t[1] + t[3] for t in targets)
    face_h = max(t[3] for t in targets)
    cluster_w, cluster_h = x1 - x0, y1 - y0
    ch = max(face_h * 3.3, 0.40 * H, cluster_h * 1.6)
    cw = max(ch * ASPECT, cluster_w * 1.3, 0.26 * W)
    ch = cw / ASPECT
    if ch > H:                     # cannot fit: take full height, crop width to 9:16
        ch = H; cw = ch * ASPECT
    cw = min(cw, W); ch = min(cw / ASPECT, H)
    cx = (x0 + x1) / 2; cy = y0 + (y1 - y0) * 0.40
    x = int(_clamp(round(cx - cw / 2), 0, W - cw))
    y = int(_clamp(round(cy - ch * 0.40), 0, H - ch))
    w = int(min(round(cw), W - x)); h = int(min(round(ch), H - y))
    return (x - x % 2, y - y % 2, w - w % 2, h - h % 2)


def overlay_cam(faces, W, H):
    """Detect a streamer facecam: one small face hugging a corner of the frame.

    A game stream is mostly gameplay with a talking head parked in a corner; crop
    around that face and the clip becomes a giant blurry forehead. Recognising the
    layout lets the edit keep the game visible instead.
    """
    if not faces:
        return None

    def is_cam(f):
        x, y, w, h = f['box']
        cx, cy = x + w / 2, y + h / 2
        small = 0.075 * H <= h <= 0.30 * H and w <= 0.28 * W
        edge = cx < 0.30 * W or cx > 0.70 * W or cy < 0.30 * H or cy > 0.70 * H
        return small and edge

    cands = [f for f in faces if is_cam(f)]
    if not cands:
        return None
    cand = min(cands, key=lambda f: f['box'][3])
    # The game itself has faces (characters, NPCs). A facecam is the small one
    # parked near an edge while the bigger face plays the scene.
    others = [f for f in faces if f is not cand]
    if others and max(o['box'][3] for o in others) < 1.2 * cand['box'][3]:
        return None
    return [int(v) for v in cand['box']]


def cam_rect(box, W, H):
    """Frame the facecam itself (its 1.5 box), not the face inside it."""
    x, y, w, h = box
    ch = min(H, h * 2.4)
    cw = min(W, ch * 1.5)
    ch = cw / 1.5
    cx, cy = x + w / 2, y + h * 0.55
    rx = int(_clamp(round(cx - cw / 2), 0, W - cw))
    ry = int(_clamp(round(cy - ch / 2), 0, H - ch))
    return (rx - rx % 2, ry - ry % 2, int(cw) - int(cw) % 2, int(ch) - int(ch) % 2)


def game_rect(cam, W, H):
    """Largest 16:9 window of the gameplay that leaves the facecam out."""
    aspect = 16 / 9
    cx, cy = cam[0] + cam[2] / 2, cam[1] + cam[3] / 2
    if cx < W * 0.5:
        x0, avail_w = cam[0] + cam[2], W - (cam[0] + cam[2])
    elif cx > W * 0.5:
        x0, avail_w = 0, cam[0]
    else:
        x0, avail_w = 0, W
    if avail_w < 0.45 * W:                     # cam eats most of the width: keep full frame
        x0, avail_w = 0, W
    w = min(avail_w, H * aspect)
    h = w / aspect
    y = _clamp((H - h) / 2, 0, H - h)
    return (int(x0) - int(x0) % 2, int(y) - int(y) % 2, int(w) - int(w) % 2, int(h) - int(h) % 2)


def choose_mode(faces, speaking, W, H=1080):
    """-> (mode, target boxes). wide = show the whole frame instead of guessing."""
    if not faces:
        return 'wide', []
    cam = overlay_cam(faces, W, H)
    if cam:
        # Keep both the game and the streamer instead of filling the frame with a
        # corner webcam.
        return 'overlay', [cam]
    by_id = {f['id']: f for f in faces}
    biggest = max(f['box'][3] for f in faces)
    if biggest < 0.085 * H:
        return 'wide', []          # faces too small: a zoom would only be mush
    # A detected speaker wins even in a group scene: cut to whoever is talking.
    if speaking is not None and speaking in by_id and by_id[speaking]['box'][3] >= 0.085 * H:
        main = by_id[speaking]
        others = sorted((f for f in faces if f['id'] != speaking),
                        key=lambda f: abs((f['box'][0] + f['box'][2] / 2) - (main['box'][0] + main['box'][2] / 2)))
        pair = None
        for o in others:
            span = abs((o['box'][0] + o['box'][2] / 2) - (main['box'][0] + main['box'][2] / 2))
            similar = 0.65 <= (o['box'][3] / max(1, main['box'][3])) <= 1.6
            # A 9:16 frame can only hold ~31% of a 16:9 width: if the two are too
            # far apart, a "two shot" would slice both faces off.
            union_w = max(main['box'][0] + main['box'][2], o['box'][0] + o['box'][2]) - min(main['box'][0], o['box'][0])
            fits = union_w * 1.25 <= H * ASPECT
            if span <= 0.30 * W and similar and fits:
                pair = o; break
        if pair is not None:
            return 'duo', [main['box'], pair['box']]
        return 'solo', [main['box']]
    spread = max(f['box'][0] for f in faces) - min(f['box'][0] for f in faces)
    if len(faces) >= 3 and spread > 0.5 * W:
        return 'wide', []          # nobody clearly talking: keep the whole stage
    xs = [f['box'][0] + f['box'][2] / 2 for f in faces]
    spread = max(xs) - min(xs)
    if len(faces) >= 3 and spread > 0.5 * W:
        return 'wide', []
    if len(faces) == 1:
        return 'solo', [faces[0]['box']]
    union = (max(f['box'][0] + f['box'][2] for f in faces)
             - min(f['box'][0] for f in faces))
    if union * 1.25 <= H * ASPECT and len(faces) <= 3:
        return 'duo', [f['box'] for f in faces]
    return 'wide', []


def build_segments(frames, duration, W, H, min_hold=1.2):
    """Turn sampled frames into contiguous framing segments covering the clip."""
    frames = sorted(frames, key=lambda f: f['t'])
    raw = []
    for i, fr in enumerate(frames):
        t0 = max(0.0, fr['t'])
        t1 = duration if i == len(frames) - 1 else min(duration, frames[i + 1]['t'])
        if t1 - t0 <= 0:
            continue
        mode, targets = choose_mode(fr['faces'], fr.get('speaking'), W, H)
        extra = {}
        if mode == 'overlay':
            cam = cam_rect(targets[0], W, H)
            rect = cam
            extra = {'cam': cam, 'game': game_rect(cam, W, H)}
        else:
            rect = crop_rect(targets, W, H) if mode != 'wide' else (0, 0, W, H)
        key = (mode, rect)
        if raw and raw[-1]['mode'] == mode and raw[-1]['rect'] == rect:
            raw[-1]['end'] = t1
        else:
            raw.append(dict({'start': t0, 'end': t1, 'mode': mode, 'rect': rect}, **extra))
    if not raw:
        return [{'start': 0.0, 'end': duration, 'mode': 'wide', 'rect': (0, 0, W, H)}]
    # Merge micro-cuts into the previous shot so framing does not flicker.
    merged = []
    for seg in raw:
        if merged and seg['end'] - seg['start'] < min_hold:
            merged[-1]['end'] = seg['end']
        else:
            merged.append(dict(seg))
    if len(merged) > 1 and merged[0]['end'] - merged[0]['start'] < min_hold:
        merged[0]['end'] = merged[1]['start'] = merged[1]['start']
        merged.pop(0)
    merged[0]['start'] = 0.0; merged[-1]['end'] = duration
    for a, b in zip(merged, merged[1:]):
        b['start'] = a['end']
    # Coalesce near-identical crops so a couple of pixels of detection jitter
    # does not become a visible cut.
    stable = []
    tol = max(8, int(0.02 * W))
    for seg in merged:
        if stable and seg['mode'] == stable[-1]['mode'] and all(
                abs(seg['rect'][i] - stable[-1]['rect'][i]) <= tol for i in range(4)):
            stable[-1]['end'] = seg['end']
        else:
            stable.append(seg)
    stable[0]['start'] = 0.0; stable[-1]['end'] = duration
    for a, b in zip(stable, stable[1:]):
        b['start'] = a['end']
    return stable


def ffmpeg_graph(segments, ass_name, W=OUT_W, H=OUT_H, fps=30, *, preserve_timeline=False):
    """One filter graph: per-shot framing, phone size, blurred fill, subtitles.

    A shot may carry a `zoom` target: the camera pushes in slowly while that
    person is talking, instead of jumping to a fixed crop.
    """
    if preserve_timeline and len(segments) != 1:
        raise ValueError('A shared trim origin is supported for a single cut')
    parts, labels, alabels = [], [], []
    for i, seg in enumerate(segments):
        x, y, w, h = seg['rect']
        start,end = seg['start'],seg['end']
        origin = f'{start:.3f}/TB' if preserve_timeline else 'STARTPTS'
        head = f'[0:v]trim=start={start:.3f}:end={end:.3f},setpts=PTS-{origin}'
        # The manual cut uses the same trim origin for both tracks, not each
        # track's first sample; this preserves the review fragment's alignment.
        audio_label = 'ac' if preserve_timeline else f'a{i}'
        parts.append(f'[0:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-{origin}[{audio_label}]')
        alabels.append(f'[a{i}]')
        zoom = float(seg.get('zoom') or 1.0)
        if seg['mode'] == 'native':
            parts.append(f'{head},scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2,'
                         f'pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1[v{i}]')
        elif seg['mode'] == 'wide' or w <= 0 or h <= 0:
            # Group/wide scene: keep everyone visible, fill the sides with the
            # same shot blurred instead of hard black bars.
            parts.append(f'{head},split[wb{i}][wf{i}]')
            parts.append(f'[wb{i}]scale={W}:{H}:force_original_aspect_ratio=increase,'
                         f'crop={W}:{H},gblur=sigma=26,eq=brightness=-0.10[wbx{i}]')
            parts.append(f'[wf{i}]scale={W}:{H}:force_original_aspect_ratio=decrease[wfx{i}]')
            parts.append(f'[wbx{i}][wfx{i}]overlay=(W-w)/2:(H-h)/2,setsar=1[v{i}]')
        elif seg['mode'] == 'overlay':
            cam = seg.get('cam') or seg['rect']
            gx, gy, gw, gh = seg.get('game') or (0, 0, w, h)
            layout = seg.get('layout', 'split')
            if layout == 'stack':
                parts.append(f'{head},split=3[b{i}][g{i}][c{i}]')
                parts.append(f'[b{i}]crop={gw}:{gh}:{gx}:{gy},scale={W}:{H}:force_original_aspect_ratio=increase,'
                             f'crop={W}:{H},gblur=sigma=26,eq=brightness=-0.18[bg{i}]')
                parts.append(f'[g{i}]crop={gw}:{gh}:{gx}:{gy},scale={W}:-2[gv{i}]')
                parts.append(f'[c{i}]crop={cam[2]}:{cam[3]}:{cam[0]}:{cam[1]},'
                             f'scale={W}:{CAM_H}:force_original_aspect_ratio=increase:flags=lanczos,'
                             f'crop={W}:{CAM_H},setsar=1[cv{i}]')
                parts.append(f'[bg{i}][cv{i}]overlay=0:y={STACK_CAM_Y}:shortest=1[b1{i}]')
                parts.append(f'[b1{i}][gv{i}]overlay=0:{STACK_GAME_Y}:shortest=1,setsar=1[v{i}]')
            elif layout == 'game':
                # Full-frame gameplay: 16:9 letterboxed over a blurred fill keeps the
                # game readable instead of slicing it into a narrow 9:16 column.
                parts.append(f'{head},split=2[gb{i}][gf{i}]')
                parts.append(f'[gb{i}]crop={gw}:{gh}:{gx}:{gy},scale={W}:{H}:force_original_aspect_ratio=increase,'
                             f'crop={W}:{H},gblur=sigma=26,eq=brightness=-0.12[gbx{i}]')
                parts.append(f'[gf{i}]crop={gw}:{gh}:{gx}:{gy},scale={W}:-2[gfx{i}]')
                parts.append(f'[gbx{i}][gfx{i}]overlay=0:(H-h)/2,setsar=1[v{i}]')
            else:
                parts.append(f'{head},split=3[b{i}][g{i}][c{i}]')
                parts.append(f'[b{i}]crop={gw}:{gh}:{gx}:{gy},scale={W}:{H}:force_original_aspect_ratio=increase,'
                             f'crop={W}:{H},gblur=sigma=26,eq=brightness=-0.12[bg{i}]')
                parts.append(f'[g{i}]crop={gw}:{gh}:{gx}:{gy},scale={W}:-2[gv{i}]')
                parts.append(f'[c{i}]crop={cam[2]}:{cam[3]}:{cam[0]}:{cam[1]},'
                             f'scale={W}:{CAM_H}:force_original_aspect_ratio=increase:flags=lanczos,'
                             f'crop={W}:{CAM_H},setsar=1[cv{i}]')
                parts.append(f'[bg{i}][gv{i}]overlay=0:{GAME_Y}:shortest=1[b1{i}]')
                # The cam band slides in from the right on the first third of a
                # second, so the cut feels edited rather than pasted.
                slide = max(0.01, min(0.35, (seg['end'] - seg['start']) / 3))
                parts.append(f"[b1{i}][cv{i}]overlay=x='if(lt(t,{slide:.2f}),{W}*(1-t/{slide:.2f}),0)':"
                             f'y={CAM_Y}:shortest=1,setsar=1[v{i}]')
        elif zoom > 1.001:
            dur = max(0.4, seg['end'] - seg['start'])
            rate = (zoom - 1.0) / dur
            # Push-in via a per-frame scale (zoompan under-delivered the factor
            # and stalled with d=1), then a fixed phone crop biased to faces.
            parts.append(f'{head},crop={w}:{h}:{x}:{y},'
                         f"scale=w='trunc({W}*(1+{rate:.5f}*t)/2)*2':h='trunc({H}*(1+{rate:.5f}*t)/2)*2':eval=frame,"
                         f'crop={W}:{H}:(iw-{W})/2:(ih-{H})*0.42,setsar=1[v{i}]')
        else:
            parts.append(f'{head},crop={w}:{h}:{x}:{y},scale={W}:{H},setsar=1[v{i}]')
        labels.append(f'[v{i}]')
    graph = ';'.join(parts)
    if preserve_timeline:
        return graph + f';[v0]ass=filename={ass_name},format=yuv420p[vout]', ('vout', 'ac')
    graph += f';{"".join(labels)}concat=n={len(segments)}:v=1:a=0[vc]'
    graph += f';{"".join(alabels)}concat=n={len(segments)}:v=0:a=1[ac]'
    graph += f';[vc]ass=filename={ass_name},format=yuv420p[vout]'
    return graph, ('vout', 'ac')


def _mouth_score(prev, cur, box):
    """Cheap lip-motion proxy: how much the lower-face region changed."""
    import cv2
    x, y, w, h = box
    mx, my = int(x + w * 0.22), int(y + h * 0.60)
    mw, mh = max(6, int(w * 0.56)), max(4, int(h * 0.32))
    a, b = prev[my:my + mh, mx:mx + mw], cur[my:my + mh, mx:mx + mw]
    if a.size == 0 or b.size == 0 or a.shape != b.shape:
        return 0.0
    ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY); gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    return float(cv2.absdiff(ga, gb).mean())


def _extract(video, start, duration, sample_fps, width, tmp):
    """Decode only the sampled frames with FFmpeg (fast; no random seeking)."""
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        return []
    proc.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-y',
                    '-ss', f'{start:.3f}', '-t', f'{duration:.3f}', '-i', str(video),
                    '-vf', f'fps={sample_fps},scale={width}:-2', '-q:v', '2',
                    str(Path(tmp) / '%05d.jpg')], capture_output=True, timeout=180)
    return sorted(Path(tmp).glob('*.jpg'))


def associate_faces(tracks, boxes, now):
    """Match each detection and prior track at most once, best pair first."""
    pairs=[]
    for t in tracks:
        dt=now-t['seen']
        if not 0<=dt<=1.0:continue
        x,y,w,h=t['box']
        for i,(nx,ny,nw,nh) in enumerate(boxes):
            ratio=nh/max(1,h)
            if not .60<=ratio<=1.65:continue
            distance=math.hypot(nx+nw/2-x-w/2,ny+nh/2-y-h/2)
            gate=max(24.,.72*max(w,h,nw,nh))
            if distance<=gate:
                pairs.append((distance/gate+.26*abs(math.log(ratio))+.12*dt,t['id'],i))
    ids=[None]*len(boxes); used=set()
    for _,track,i in sorted(pairs):
        if ids[i] is None and track not in used:
            ids[i]=track; used.add(track)
    return ids


def analyze(video, start, duration, sample_fps=3, width=960):
    """Sample frames, track faces, guess the speaker; return sampled frames."""
    import cv2
    probe = cv2.VideoCapture(str(video))
    W = int(probe.get(cv2.CAP_PROP_FRAME_WIDTH)); H = int(probe.get(cv2.CAP_PROP_FRAME_HEIGHT))
    probe.release()
    if not MODEL.exists() or W <= 0 or H <= 0:
        return [], W, H
    tmp = tempfile.mkdtemp(prefix='reframe-')
    try:
        shots = _extract(video, start, duration, sample_fps, width, tmp)
        if not shots:
            return [], W, H
        scale = width / W
        sh = int(round(H * scale))
        det = cv2.FaceDetectorYN.create(str(MODEL), '', (width, sh), 0.55, 0.3, 5000)
        tracks, frames = {}, []
        last_spoken=pending=None
        pending_n=next_id=0
        prev_small = None
        step = 1.0 / sample_fps
        for i, jpg in enumerate(shots):
            small = cv2.imread(str(jpg))
            if small is None:
                continue
            now=i*step
            global_move = 0.0 if prev_small is None else _mouth_score(prev_small, small, (0, 0, width, sh))
            _, found = det.detect(small)
            boxes=[tuple(int(v) for v in f[:4]) for f in ([] if found is None else found) if f[3]>=.055*sh]
            tracks={ident:t for ident,t in tracks.items() if now-t['seen']<=1.0}
            faces=[]
            for bx,ident in zip(boxes,associate_faces(tracks.values(),boxes,now)):
                prior=tracks.get(ident); score=0.0
                if ident is None:
                    next_id+=1; ident=next_id
                elif prior and now-prior['seen']<=step*1.5 and prev_small is not None:
                    score=max(0.0,_mouth_score(prev_small,small,bx)-.65*global_move)
                tracks[ident]={'id':ident,'box':bx,'seen':now}
                faces.append({'id':ident,'box':[int(v/scale) for v in bx],'score':score})
            speaking=None
            if faces:
                top=max(faces,key=lambda f:f['score'])
                rival=max([f['score'] for f in faces if f['id']!=top['id']]+[.01])
                if top['score']>=2.5 and (last_spoken==top['id'] or top['score']>=1.3*rival):
                    if pending==top['id']: pending_n+=1
                    else: pending,pending_n=top['id'],1
                    if last_spoken==top['id'] or pending_n>=2:
                        speaking=last_spoken=top['id']
                else:
                    pending,pending_n=None,0
            else:
                pending,pending_n=None,0
            if last_spoken not in tracks:last_spoken=None
            frames.append({'t':now,'faces':faces,'speaking':speaking})
            prev_small=small
        return frames, W, H
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def zoom_for(mode, duration):
    """How far the camera pushes in: only while a person is the subject."""
    if mode == 'solo':
        return 1.14 if duration >= 4 else 1.08
    if mode == 'duo':
        return 1.06
    return 1.0


def alternate_overlay(segs, piece=6.0, pattern=('split', 'split', 'game')):
    """Break long facecam shots into alternating bands and full gameplay.

    Staring at a corner webcam for half a minute is the thing that made the clips
    feel wrong; cutting back to the game (and back) keeps the action visible.
    """
    out = []
    flip = 0
    for s in segs:
        if s.get('mode') != 'overlay':
            out.append(s)
            continue
        dur = max(0.1, s['end'] - s['start'])
        n = max(1, int(round(dur / piece)))
        step = dur / n
        for k in range(n):
            start = s['start'] + k * step
            end = s['end'] if k == n - 1 else s['start'] + (k + 1) * step
            layout = pattern[flip % len(pattern)]
            flip += 1
            out.append(dict(s, start=start, end=end, layout=layout))
    return out


def plan(video, start, duration, min_hold=2.0, zoom=True):
    frames, W, H = analyze(video, start, duration)
    if not frames or W <= 0 or H <= 0:
        return {'mode': 'unavailable', 'width': W, 'height': H, 'segments': []}
    segs = build_segments(frames, duration, W, H, min_hold=min_hold)
    segs = alternate_overlay(segs)
    # Push in while someone is talking; hold the whole stage still when it is a
    # group/wide shot so the zoom always reads as following the person.
    for s in segs:
        s['zoom'] = zoom_for(s['mode'], s['end'] - s['start']) if zoom else 1.0
    modes = sorted({s['mode'] for s in segs})
    return {'mode': '+'.join(modes), 'width': W, 'height': H, 'segments': segs,
            'speakers': len({f['id'] for fr in frames for f in fr['faces']})}
