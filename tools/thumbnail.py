"""Cover image (thumbnail) for a short: the people in the scene cut out over a
blurred version of the same scene, plus a short phrase they actually said.

usage: thumbnail.py <clip_id> [source_video]     -> data/auto_clips/<id>.cover.jpg

- Frame: sampled across the video, the one with the most / biggest, sharpest faces.
- People: background removed with rembg (birefnet-portrait, falls back to
  u2net_human_seg), white outline + soft shadow, anchored to the bottom.
- Text: a verbatim 1-5 word phrase from the clip transcript (never invented),
  inside the 3:4 safe area Instagram shows on the profile grid.
"""
import json, re, sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(Path(__file__).parent)]

W, H = 1080, 1920
GRID_TOP, GRID_BOTTOM = 240, 1680         # Instagram profile grid shows this 3:4 band of a 9:16 cover
SAFE_TOP, SAFE_BOTTOM = GRID_TOP + 100, GRID_BOTTOM - 10
FONTS = [r'C:\Windows\Fonts\impact.ttf', r'C:\Windows\Fonts\seguibl.ttf', r'C:\Windows\Fonts\arialbd.ttf']
YELLOW, CYAN = (255, 225, 60), (113, 214, 246)
FILLER = {'eh', 'ah', 'este', 'pues', 'bueno', 'o', 'y', 'e', 'que', 'mira', 'oye', 'ok', 'okay', 'um', 'uh', 'so', 'and',
          'like', 'the', 'a', 'de', 'la', 'el', 'en', 'del', 'con', 'por', 'para', 'pero', 'but', 'of', 'to', 'mi', 'tu', 'su'}
LEAD = {'eh', 'ah', 'pues', 'bueno', 'y', 'e', 'o', 'mira', 'oye', 'ok', 'okay', 'um', 'uh', 'so', 'and', 'like', 'pero', 'but'}
_session = None


def session():
    global _session
    if _session is None:
        from rembg import new_session
        for name in ('birefnet-portrait', 'u2net_human_seg'):
            try:
                _session = new_session(name); break
            except Exception:
                continue
    return _session


# ---------------- phrase ----------------
def pick_phrase(text):
    """A short verbatim phrase from what was said: prefer a complete clause of
    2-6 words (questions/exclamations first); never a clipped question."""
    text = re.sub(r'\s+', ' ', (text or '').replace('«', '').replace('»', '')).strip()
    if not text:
        return ''
    clauses = [c.strip() for c in re.split(r'(?<=[.?!…])\s+|,\s+|;\s+', text) if c.strip(' ,;:-.')]
    cands = []
    for c in clauses:
        words = c.split()
        while words and re.sub(r'\W', '', words[0].lower()) in LEAD:   # only interjections, keep 'lo', 'yo'...
            words = words[1:]
        if not words:
            continue
        complete = len(words)
        for n in range(min(8, complete), 0, -1):
            if n < complete and n > 6:
                continue
            w = words[:n]
            if n < complete and re.sub(r'\W', '', w[-1].lower()) in FILLER:
                continue                       # do not end on 'de', 'la', 'que'...
            cand = ' '.join(w).strip(' ,;:')
            if n < complete:
                cand = cand.rstrip('?!').lstrip('¿¡')   # clipped: no half question marks
            core = [x for x in w if re.sub(r'\W', '', x.lower()) not in FILLER]
            if not core or len(cand) > 44 or ':' in cand:
                continue
            score = 0.0
            if n == complete:
                score += 4
                score += 2 if re.search(r'[?!]', c) else 0
            first = re.sub(r'\W', '', w[0].lower())
            score += 1 if first in ('yo', 'tú', 'tu', 'i', 'you', 'nadie', 'nunca', 'todos') else 0
            score -= {1: 2.5, 2: 0.6}.get(n, 0) + max(0, n - 5) * 0.6
            score += min(0.8 * sum(1 for x in w[1:] if x[:1].isupper()), 1.6)   # names: Soberano, Edeeste...
            score += min(sum(len(re.sub(r'\W', '', x)) for x in core) / 9, 2)
            cands.append((score, cand))
    if not cands:
        return ''
    best = max(cands)[1].strip(' .,;:')
    spanish = '¿' in text or len(re.findall(r'\b(que|de|el|la|los|es|yo|tú|por)\b', text.lower())) >= 3
    if best.endswith('?') and not best.startswith('¿') and spanish:
        best = '¿' + best
    if best.endswith('!') and not best.startswith('¡') and '¡' in text:
        best = '¡' + best
    return best.upper()


# ---------------- frame ----------------
def face_detector(w, h):
    import reframe
    return cv2.FaceDetectorYN.create(str(reframe.MODEL), '', (w, h), 0.6, 0.3, 5000)


def best_frame(video, samples=14):
    cap = cv2.VideoCapture(str(video))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
    best, best_score = None, -1
    det = None
    for k in range(samples):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(n * (0.08 + 0.84 * k / max(1, samples - 1))))
        ok, fr = cap.read()
        if not ok:
            continue
        sw = 640; sh = int(round(fr.shape[0] * sw / fr.shape[1]))
        small = cv2.resize(fr, (sw, sh))
        if det is None:
            det = face_detector(sw, sh)
        _, found = det.detect(small)
        faces = [] if found is None else [f for f in found if f[3] >= 0.07 * sh]
        sharp = cv2.Laplacian(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()
        light = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).mean()
        score = len(faces) * 3 + sum(f[3] / sh for f in faces) * 6 + min(sharp / 300, 2) - (2 if light < 45 else 0)
        if score > best_score:
            best, best_score = fr, score
    cap.release()
    if best is None:
        raise RuntimeError('no frame')
    return Image.fromarray(cv2.cvtColor(best, cv2.COLOR_BGR2RGB))


# ---------------- compose ----------------
def cover_fill(img, w, h):
    s = max(w / img.width, h / img.height)
    img = img.resize((int(img.width * s + 0.5), int(img.height * s + 0.5)), Image.LANCZOS)
    x = (img.width - w) // 2; y = (img.height - h) // 2
    return img.crop((x, y, x + w, y + h))


def cutout(frame):
    """People in the frame as a list of RGBA cut-outs (left to right)."""
    from rembg import remove
    rgba = remove(frame, session=session(), post_process_mask=True)
    a = np.array(rgba.split()[-1])
    a[a < 40] = 0
    n, lab, stats, _ = cv2.connectedComponentsWithStats((a > 0).astype(np.uint8), 8)
    people = []
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] < 0.008 * a.size:
            continue                                   # specks, hands of people off-frame
        x, y, w, h = stats[i, :4]
        alpha = np.where(lab[y:y + h, x:x + w] == i, a[y:y + h, x:x + w], 0).astype(np.uint8)
        piece = rgba.crop((x, y, x + w, y + h)).copy()
        piece.putalpha(Image.fromarray(alpha))
        people.append((x, piece))
    return [pc for _, pc in sorted(people, key=lambda t: t[0])]


def bust(piece):
    """Frame each person around their face(s): head and torso, no huge empty
    limbs, so people lying back or pointing don't shrink everyone else."""
    w, h = piece.size
    rgb = cv2.cvtColor(np.array(piece.convert('RGB')), cv2.COLOR_RGB2BGR)
    sc = min(1.0, 900 / max(w, h))
    small = cv2.resize(rgb, (max(1, int(w * sc)), max(1, int(h * sc))))
    det = face_detector(small.shape[1], small.shape[0])
    _, found = det.detect(small)
    faces = [] if found is None else [f[:4] / sc for f in found if f[3] >= 12]
    if not faces:
        out = piece.crop((0, 0, w, min(h, int(w * 1.45))))
        out.info['face'] = False
        return out
    fx0 = min(f[0] for f in faces); fx1 = max(f[0] + f[2] for f in faces)
    fy0 = min(f[1] for f in faces); fy1 = max(f[1] + f[3] for f in faces)
    fh = max(f[3] for f in faces)
    box = (int(max(0, fx0 - 1.7 * fh)), int(max(0, fy0 - 0.9 * fh)),
           int(min(w, fx1 + 1.7 * fh)), int(min(h, fy1 + 5.0 * fh)))
    out = piece.crop(box)
    # soften the sides we cut through so the outline doesn't draw a straight wall
    a = np.array(out.split()[-1]).astype(np.float32)
    ramp = min(70, out.width // 6)
    if ramp > 2:
        g = np.linspace(0, 1, ramp)[None, :]
        if box[0] > 0: a[:, :ramp] *= g
        if box[2] < w: a[:, -ramp:] *= g[:, ::-1]
    out.putalpha(Image.fromarray(a.astype(np.uint8)))
    out.info['face'] = True
    return out


def arrange(people, max_w=W * 1.30, max_h=1200):
    """One group image: everyone the same height, side by side with overlap,
    the middle person in front. Edges may run off the frame (like a poster)."""
    overlap = 0.16 if len(people) > 1 else 0
    ht = max_h
    widths = [p.width * ht / p.height for p in people]
    total = sum(widths) * (1 - overlap) + widths[-1] * overlap
    if total > max_w:
        ht *= max_w / total
    sized = [p.resize((max(1, int(p.width * ht / p.height)), int(ht)), Image.LANCZOS) for p in people]
    total = int(sum(p.width for p in sized) * (1 - overlap) + sized[-1].width * overlap)
    group = Image.new('RGBA', (total, int(ht)), (0, 0, 0, 0))
    xs, x = [], 0
    for p in sized:
        xs.append(x); x += int(p.width * (1 - overlap))
    mid = (len(sized) - 1) / 2
    for i in sorted(range(len(sized)), key=lambda i: -abs(i - mid)):   # outer first, centre on top
        group.alpha_composite(sized[i], (xs[i], 0))
    return group


def outline(person, width=10):
    a = np.array(person.split()[-1])
    pad = width * 3
    big = np.pad(a, pad)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (width * 2 + 1, width * 2 + 1))
    ring = cv2.dilate((big > 60).astype(np.uint8) * 255, k)
    ring = cv2.GaussianBlur(ring, (3, 3), 0)
    canvas = Image.new('RGBA', (big.shape[1], big.shape[0]), (0, 0, 0, 0))
    shadow = Image.new('RGBA', canvas.size, (0, 0, 0, 0))
    sh_a = Image.fromarray(cv2.GaussianBlur(ring, (0, 0), 18)).point(lambda v: int(v * 0.7))
    shadow.paste((0, 0, 0, 255), (0, 14), sh_a)
    canvas.alpha_composite(shadow)
    canvas.paste((255, 255, 255, 255), (0, 0), Image.fromarray(ring))
    canvas.alpha_composite(person, (pad, pad))
    return canvas


def font(size):
    for f in FONTS:
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def wrap_lines(draw, text, fnt, max_w):
    words, lines, cur = text.split(), [], ''
    for w in words:
        t = (cur + ' ' + w).strip()
        if draw.textlength(t, font=fnt) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur); cur = w
    lines.append(cur)
    return lines


def draw_phrase(img, phrase, top=SAFE_TOP, max_h=400):
    d = ImageDraw.Draw(img)
    for size in range(190, 70, -6):
        f = font(size)
        lines = wrap_lines(d, phrase, f, W - 110)
        lh = int(size * 1.02)
        if len(lines) <= 3 and lh * len(lines) <= max_h and all(d.textlength(l, font=f) <= W - 110 for l in lines):
            break
    y = top
    # longest word gets the yellow highlight, the rest is white
    key = max(phrase.split(), key=lambda w: len(re.sub(r'\W', '', w)))
    for i, line in enumerate(lines):
        x = (W - d.textlength(line, font=f)) / 2
        for word in line.split(' '):
            col = YELLOW if word == key else (255, 255, 255)
            d.text((x, y), word, font=f, fill=col, stroke_width=max(6, size // 14), stroke_fill=(0, 0, 0))
            x += d.textlength(word + ' ', font=f)
        y += lh
    return y


def make_cover(video, quote, out, brand=None):
    if brand is None:
        import branding_config
        brand = branding_config.cover_tag()
    frame = best_frame(video)
    bg = cover_fill(frame, W, H).filter(ImageFilter.GaussianBlur(26))
    bg = Image.eval(bg, lambda v: int(v * 0.55)).convert('RGBA')
    # brand-tinted gradient top and bottom so text and people pop
    grad = np.zeros((H, W, 4), np.uint8)
    t = np.linspace(0, 1, H)[:, None]
    alpha = (np.clip(1 - t / 0.42, 0, 1) * 170 + np.clip((t - 0.78) / 0.22, 0, 1) * 120).astype(np.uint8)
    grad[..., 0], grad[..., 1], grad[..., 2], grad[..., 3] = 8, 14, 26, alpha
    bg.alpha_composite(Image.fromarray(grad, 'RGBA'))
    pieces = [bust(p) for p in cutout(frame)]
    if any(p.info.get('face') for p in pieces):
        pieces = [p for p in pieces if p.info.get('face')]   # drop logos, hands, props without a face
    people = [outline(p) for p in pieces]
    text_bottom_room = SAFE_TOP + 400
    if people:
        group = arrange(people, max_h=H - text_bottom_room + 160)
        x = (W - group.width) // 2
        y = text_bottom_room - 150                      # right under the phrase, legs may run off the bottom
        if y + group.height < H:
            y = H - group.height                        # short group: sit on the bottom edge
        if x < 0:
            group = group.crop((-x, 0, -x + W, group.height)); x = 0
        group = group.crop((0, 0, group.width, min(group.height, H - y)))
        bg.alpha_composite(group, (x, y))
    else:
        sharp = cover_fill(frame, W, int(H * 0.62))
        bg.paste(sharp, (0, H - sharp.height))
    phrase = pick_phrase(quote)
    if phrase:
        draw_phrase(bg, phrase)
    d = ImageDraw.Draw(bg)
    f = font(34)
    tw = d.textlength(brand, font=f)
    top = GRID_TOP + 28                                  # brand tag inside the grid band too
    d.rounded_rectangle(((W - tw) / 2 - 22, top, (W + tw) / 2 + 22, top + 52), 26, fill=CYAN + (255,))
    d.text(((W - tw) / 2, top + 4), brand, font=f, fill=(8, 14, 26))
    img = bg.convert('RGB')
    img.save(out, 'JPEG', quality=90, optimize=True)
    # the same design as it appears on the profile grid / as a feed post (3:4)
    img.crop((0, GRID_TOP, W, GRID_BOTTOM)).save(Path(out).with_name(Path(out).name.replace('.cover.jpg', '.post.jpg')),
                                                'JPEG', quality=90, optimize=True)
    return phrase


def raw_source(span, work):
    """Caption-free 16:9 footage for a clip: {'batch_id', 'start', 'end'} on the raw batch."""
    import studio
    folder = studio.batch_dir(span['batch_id'])
    m = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    chunks = [dict(file=str(folder / c['file']), start=c['batch_start'], duration=c['duration']) for c in m['chunks']]
    a, b = span['start'], span['end']
    picked = [c for c in chunks if c['start'] < b and c['start'] + c['duration'] > a]
    lst = Path(work) / 'thumb_src.txt'
    lst.write_text('\n'.join(f"file '{Path(c['file']).as_posix()}'" for c in picked), encoding='utf-8')
    out = Path(work) / 'thumb_src.mp4'
    import subprocess
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-ss', f"{a - picked[0]['start']:.2f}", '-i', str(lst),
                    '-t', f'{b - a:.2f}', '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', str(out)],
                   check=True, creationflags=0x08000000)
    return out


def for_clip(cid, source=None, quote=None):
    import studio, tempfile
    clip = studio.clips_dir() / f'{cid}.mp4'
    side_p = clip.with_suffix('.json')
    side = json.loads(side_p.read_text(encoding='utf-8')) if side_p.exists() else {}
    quote = quote or side.get('transcript') or (side.get('manual_edit') or {}).get('title') or ''
    out = clip.with_name(f'{cid}.cover.jpg')
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as td:
        span = side.get('source_span')
        if source is None and span and studio.batch_dir(span['batch_id']).exists():
            source = raw_source(span, td)          # no burnt-in captions in the cutout
        phrase = make_cover(source or clip, quote, out)
    side.update(cover=out.name, cover_phrase=phrase)
    side_p.write_text(json.dumps(side, ensure_ascii=False, indent=2), encoding='utf-8')
    clip.with_suffix('.jpg').unlink(missing_ok=True)      # card poster cache is rebuilt from the cover
    return out, phrase


if __name__ == '__main__':
    out, phrase = for_clip(sys.argv[1], Path(sys.argv[2]) if len(sys.argv) > 2 else None)
    print(out, phrase)
