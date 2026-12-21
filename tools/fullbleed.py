"""Full-bleed 9:16 render for broadcast/talk footage (no letterboxed 16:9 panel).

The frame is always a real 9:16 crop of the source that follows the speaker
(face tracking, snapping on camera cuts), scaled to 1080x1920 with square pixels.
Nothing is ever stretched/distorted: wide shots are cropped, not squeezed.
"""
import subprocess
from pathlib import Path

import viral_render as V


def wrap(text, width=24):
    lines, cur = [], ''
    for w in text.split():
        if cur and len(cur) + 1 + len(w) > width: lines.append(cur); cur = w
        else: cur = (cur + ' ' + w).strip()
    return lines + ([cur] if cur else [])


def verdict_events(text, label, start, end, y=1080):
    # Our own take on the moment: a short card at the end (rule 3: add something of your own).
    box = '{\\an5\\pos(540,%d)\\fad(150,0)\\bord22\\3c&H00111111&\\1c&H00FFFFFF&\\fs44\\t(0,160,\\fscx104\\fscy104)\\t(160,300,\\fscx100\\fscy100)}' % y
    body = '\\N'.join(V.esc(l) for l in wrap(text))
    return (f'Dialogue: 6,{V.ass_time(start)},{V.ass_time(end)},Hook,,0,0,0,,{box}{{\\1c&H0000D7FF&}}{V.esc(label)}\\N{{\\1c&H00FFFFFF&\\fs66}}{body}\n')




def graded(src, grade, work):
    if not grade:
        return src
    out = Path(work) / (Path(src).stem + '_graded.mkv')
    V.run(['ffmpeg', '-v', 'error', '-y', '-i', str(src), '-vf', grade, '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '14',
           '-c:a', 'copy', str(out)])
    return out


def detect_cuts(src):
    """Hard camera cuts. The histogram test in V.analyze misses cuts between
    cameras in the same studio (same colours), so compare tiny grayscale
    thumbnails: a cut is a jump far above the recent frame-to-frame change."""
    import cv2, numpy as np
    cap = cv2.VideoCapture(str(src)); prev = None; diffs = []; cuts = []; i = 0
    while True:
        ok, fr = cap.read()
        if not ok: break
        g = cv2.resize(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY), (64, 36), interpolation=cv2.INTER_AREA).astype(np.float32)
        if prev is not None:
            d = float(np.abs(g - prev).mean())
            recent = sorted(diffs[-15:]) or [0.0]
            base = recent[len(recent) // 2]
            if d > 14 and d > 3.5 * base + 4 and (not cuts or i - cuts[-1] > 8):
                cuts.append(i)
            diffs.append(d)
        prev = g; i += 1
    cap.release()
    return cuts


def steady_path(frames, raw, W, H):
    """Calm camera: static per shot when possible, otherwise hold-and-glide.

    - Each camera cut (shot) gets its own framing; within a shot the crop stays
      still unless the speaker sits clearly away from the current framing for
      about a second.
    - Moves are eased in/out over ~0.8 s and then held at least 2 s.
    - Vertical position never moves (full-height crop).
    """
    n = len(raw)
    if not n:
        return raw
    fps = V.FPS
    crop_w = H * 9 / 16
    lo, hi = crop_w / 2, W - crop_w / 2
    clamp = lambda x: min(max(x, lo), hi)
    median = lambda v: sorted(v)[len(v) // 2]
    starts = [0] + [i for i, f in enumerate(frames[:n]) if f.get('cut') and i > 0]
    out = [None] * n
    for a, b in zip(starts, starts[1:] + [n]):
        xs = sorted(x for x, _ in raw[a:b])
        spread = xs[int((len(xs) - 1) * 0.9)] - xs[int((len(xs) - 1) * 0.1)]
        if spread <= crop_w * 0.30:
            for i in range(a, b):
                out[i] = (clamp(median(xs)), H / 2)
            continue
        look, glide, hold = int(1.2 * fps), int(1.0 * fps), int(3.0 * fps)
        pos = clamp(median([x for x, _ in raw[a:min(b, a + look)]]))
        i, held = a, 0
        while i < b:
            want = clamp(median([x for x, _ in raw[i:min(b, i + look)]]))
            if held >= hold and abs(want - pos) > crop_w * 0.30 and b - i > glide:
                start = pos
                for k in range(glide):
                    u = (k + 1) / glide
                    out[i + k] = (start + (want - start) * u * u * (3 - 2 * u), H / 2)   # smoothstep
                pos, i, held = want, i + glide, 0
                continue
            out[i] = (pos, H / 2)
            i += 1; held += 1
    return out


def motion_report(path, fps=None):
    """Average and max horizontal crop speed (px/s) and number of moving seconds."""
    fps = fps or V.FPS
    d = [abs(path[i][0] - path[i - 1][0]) * fps for i in range(1, len(path))]
    return {'avg': round(sum(d) / max(1, len(d)), 1), 'max': round(max(d or [0]), 1),
            'moving_s': round(sum(1 for x in d if x > 5) / fps, 2)}


def render(src, words, hook, credit, out, verdict=None, verdict_label='EN CONTEXTO', wins=(), grade=None, work=None, lang='es'):
    src = graded(src, grade, work or Path(out).parent)
    frames, W, H = V.analyze(src)
    for i in detect_cuts(src):
        if i < len(frames):
            frames[i]['cut'] = True       # camera_path then re-picks the speaker per shot
    path = steady_path(frames, V.camera_path(frames, W, H), W, H)
    dur = len(frames) / V.FPS
    ass = V.build_ass({'title': hook}, words, list(wins), dur, credit)
    if lang != 'es':
        ass = ass.replace('Fuente: ', 'Source: ')
    if verdict:
        end = dur / V.SPEED
        ass += verdict_events(verdict, verdict_label, max(0, end - 3.3), end)
    V.render('fullbleed', {}, src, path, list(wins), ass, Path(out))
    Path(out).with_suffix('.ass').unlink(missing_ok=True)
    return dur


def is_916(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height,sample_aspect_ratio',
                        '-of', 'csv=p=0', str(path)], capture_output=True, text=True, creationflags=0x08000000).stdout.strip().split(',')
    return len(r) >= 2 and r[0] == '1080' and r[1] == '1920' and (len(r) < 3 or r[2] in ('1:1', 'N/A'))
