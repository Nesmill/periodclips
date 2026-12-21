"""Check a batch draft against its source: audio lag and picture lag per cut.

For each probe point in the final clip, decode ~1.5 s of audio from the draft and
from the batch source at the mapped time and cross-correlate; then compare the
draft frame against source frames at -200..+200 ms around the mapped time.
Both lags should be ~0, which means the edit kept lip sync and cut accurately.
"""
import json, sys, pathlib, subprocess
import numpy as np, cv2

ROOT = pathlib.Path(__file__).resolve().parent
spec = json.loads(pathlib.Path(sys.argv[1]).read_text())
bid = sys.argv[2]
draft = ROOT / 'data' / 'auto_clips' / f"{spec['id']}.mp4"
batch = ROOT / 'data' / 'batches' / bid
manifest = json.loads((batch / 'manifest.json').read_text(encoding='utf-8'))
framing = spec.get('framing')
NO_WINDOW = 0x08000000


def run(args):
    return subprocess.run(args, capture_output=True, check=True, creationflags=NO_WINDOW).stdout


def locate(t):
    """A seekable copy of the source minutes around batch time t, and t's offset in it.

    Input-side seeking straight into a TS minute can return no or undecodable frames
    near its edges, so neighbours are joined and decoding starts a few seconds early.
    """
    chunks = manifest['chunks']
    i = max(k for k, c in enumerate(chunks) if c['batch_start'] <= t)
    near = chunks[max(0, i - 1):i + 2]
    listing = ROOT / 'data' / f'verify-{near[0]["file"]}.txt'
    listing.write_text('\n'.join(f"file '{(batch / c['file']).as_posix()}'" for c in near), encoding='utf-8')
    return listing, t - near[0]['batch_start']


def src_args(path):
    return ['-f', 'concat', '-safe', '0', '-i', str(path)] if path.suffix == '.txt' else ['-i', str(path)]


def audio(path, at, dur=1.5):
    pre = max(0.0, at - 3)
    raw = run(['ffmpeg', '-v', 'error', '-ss', f'{pre:.3f}'] + src_args(path) + ['-ss', f'{at - pre:.3f}', '-t', f'{dur}', '-map', '0:a:0', '-ac', '1', '-ar', '8000', '-f', 's16le', '-'])
    return np.frombuffer(raw, np.int16).astype(np.float32)


def frames(path, at, n, size, crop=None):
    vf = (f'crop={crop},' if crop else '') + f'scale={size[0]}:{size[1]},format=gray'
    pre = max(0.0, at - 3)
    raw = run(['ffmpeg', '-v', 'error', '-ss', f'{pre:.3f}'] + src_args(path) + ['-ss', f'{max(0, at - pre):.3f}', '-frames:v', str(n), '-vf', vf, '-f', 'rawvideo', '-'])
    return np.frombuffer(raw, np.uint8).reshape(-1, size[1], size[0]).astype(np.float32)


def lag(a, b):
    n = min(len(a), len(b)); a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    corr = np.correlate(a, np.pad(b, (400, 400)), 'valid')
    k = int(np.argmax(corr)); score = corr[k] / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9)
    return (400 - k) / 8000, float(score)   # >0: draft audio is late vs source


offset = 0.0
for i, (a, b) in enumerate(spec['cuts']):
    mode = framing[i] if framing else 'wide'
    for frac in (0.3, 0.7):
        t_clip = offset + (b - a) * frac
        src, at = locate(a + (b - a) * frac)
        al, score = lag(audio(draft, t_clip), audio(src, at))
        # picture: compare the draft frame with source frames around the mapped time
        if mode == 'wide':
            band = (720, 405); ref = frames(draft, t_clip, 1, band, crop=f'720:405:0:{(1280 - 405) // 2}')[0]
            cands = frames(src, at - 0.2, 25, band)
        else:
            cw = 1080 * 9 // 16 // 2 * 2; x = int(max(0, min(1920 - cw, float(mode) * 1920 - cw / 2))) // 2 * 2
            ref = frames(draft, t_clip, 1, (180, 320))[0]
            cands = frames(src, at - 0.2, 25, (180, 320), crop=f'{cw}:1080:{x}:0')
        errs = [float(np.mean(np.abs(ref - c))) for c in cands]
        best = int(np.argmin(errs))
        vlag = round(best / 60 - 0.2, 3)   # >0: draft picture shows a later source frame
        print(f'cut {i} {mode!s:>4} t={t_clip:5.2f}s  audio lag {al*1000:+.0f} ms (corr {score:.2f})  '
              f'video lag {vlag*1000:+.0f} ms (err {errs[best]:.1f} vs median {np.median(errs):.1f})')
    offset += b - a
