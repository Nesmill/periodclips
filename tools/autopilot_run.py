"""Automatic clip for one closed 2-hour window (run by autopilot.py, one at a time).

usage: autopilot_run.py <batch_id> [--dry]
  --dry : pick + render only (no approve, no publish, no deletion)

1. Loudness/flux peaks over the window (hype.peaks per minute) with speech around them.
2. Word-level ASR on the best few, snapped to whole sentences, 12-17 s of source (10-15 s at x1.17).
3. Render full-bleed 1080x1920 9:16 (speaker-following crop, never letterboxed or stretched).
4. clip_check SHIP -> approve -> publish to the routed accounts (game / DR).
5. No usable moment -> the raw window is deleted to free space.
"""
import json, re, shutil, sqlite3, subprocess, sys, tempfile, time, traceback, uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(Path(__file__).parent), str(ROOT)]
import httpx
import studio, hype, autopilot, topics
import viral_render as V
import clip_check

BASE = 'http://127.0.0.1:8765'
HDR = {'Origin': BASE}
LO, HI = 35.0, 52.0     # source seconds -> 30-45 s after x1.17 (longer clips)
JUNK = re.compile(r'amara|subtítulos|subtitulos|suscríbete|suscribete|♪|gracias por ver', re.I)
END = re.compile(r'[.?!…]$')
autopilot.studio = studio
CFG = autopilot.settings()


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


def window(bid, **f):
    autopilot.set_window(bid, **f)


def clean_title(t):
    t = re.sub(r'\s\d{4}-\d{2}-\d{2} \d{2}:\d{2}$', '', t or '')
    t = re.sub(r'[^\w\s¿?¡!.,:()|·\-áéíóúñÁÉÍÓÚÑ#]', '', t).strip(' |-')
    return re.sub(r'\s+', ' ', t)[:70]


def kind_of(src):
    text = f"{src.get('title') or ''} {src.get('channel') or ''}".lower()
    return 'game' if any(w in text for w in CFG['game_words']) else 'other'


def load(bid):
    folder = studio.batch_dir(bid)
    m = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    chunks = [dict(file=str(folder / c['file']), start=c['batch_start'], duration=c['duration']) for c in m['chunks']]
    return m, chunks


def build_source(chunks, a, b, work, name='src'):
    picked = [c for c in chunks if c['start'] < b and c['start'] + c['duration'] > a]
    origin = picked[0]['start']
    lst = work / f'{name}.txt'
    lst.write_text('\n'.join(f"file '{Path(c['file']).as_posix()}'" for c in picked), encoding='utf-8')
    joined = work / f'{name}.ts'
    V.run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(lst), '-map', '0:v:0', '-map', '0:a:0', '-c', 'copy', str(joined)])
    out = work / f'{name}.mkv'
    V.run(['ffmpeg', '-v', 'error', '-y', '-ss', f'{a - origin:.3f}', '-i', str(joined), '-t', f'{b - a:.3f}',
           '-vf', 'scale=1920:1080', '-r', '30', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '14', '-c:a', 'pcm_s16le', str(out)])
    joined.unlink(missing_ok=True)
    return out, picked[0]['file']


def peaks(m, chunks):
    """Best moments spread over the whole window.

    hype.peaks normalises per chunk (every chunk has a ~1.0 peak), so scores are not
    comparable across chunks. Rank by score plus how much people talk around it,
    keep at most one candidate per 8-minute stretch so the hour is sampled evenly.
    """
    speech = m.get('transcript') or []
    found = []
    for c in chunks:
        try:
            for p in hype.peaks(c['file'], limit=3, floor=0.45):
                found.append((p['score'], c['start'] + p['t']))
        except Exception as e:
            log('peaks failed', c['file'], e)
    ranked = []
    for score, t in found:
        talk = sum(len(s.get('text', '')) for s in speech if t - 14 <= s.get('start', -99) <= t + 6 and not JUNK.search(s.get('text', '')))
        if talk >= 40:
            ranked.append((score + min(talk, 400) / 800, t))
    out, used = [], set()
    for value, t in sorted(ranked, reverse=True):
        bucket = int(t // 600)
        if bucket in used:
            continue
        used.add(bucket); out.append((value, t))
        if len(out) >= 6:
            break
    return out


def whisper():
    from faster_whisper import WhisperModel
    return WhisperModel('small', device='cpu', compute_type='int8', cpu_threads=3)


def words_of(model, media, lang):
    wav = media.with_suffix('.wav')
    V.run(['ffmpeg', '-v', 'error', '-y', '-i', str(media), '-vn', '-ac', '1', '-ar', '16000', str(wav)])
    segs, _ = model.transcribe(str(wav), language=lang, word_timestamps=True, condition_on_previous_text=False)
    wav.unlink(missing_ok=True)
    return [{'w': w.word.strip(), 's': float(w.start), 'e': float(w.end)} for s in segs for w in s.words if w.word.strip()]


def choose(words, peak, lo=LO, hi=HI):
    """One topic with a clean opening and ending; falls back to the longest whole-sentence span."""
    best = topics.choose(words, peak, lo, hi)
    if best:
        return best
    old = choose_by_length(words, peak, lo, hi)
    return (*old, -1.0) if old else None


def choose_by_length(words, peak, lo=LO, hi=HI):
    """Whole-sentence span containing the peak, lo..hi seconds long, starting on a word."""
    if len(words) < 8:
        return None
    starts = [i for i, w in enumerate(words) if w['s'] <= peak - 1.0 and (i == 0 or END.search(words[i - 1]['w']) or w['s'] - words[i - 1]['e'] > 0.45)]
    starts = [i for i in starts if peak - words[i]['s'] <= hi - 2] or [i for i, w in enumerate(words) if peak - hi + 3 <= w['s'] <= peak - 1][:1]
    best = None
    for i in starts:
        for j in range(i + 1, len(words)):
            length = words[j]['e'] - words[i]['s']
            if length > hi: break
            closes = END.search(words[j]['w']) or j + 1 == len(words) or words[j + 1]['s'] - words[j]['e'] > 0.45
            if length >= lo and closes and words[j]['e'] >= peak + 0.8:
                cand = (j - i, i, j)
                if not best or cand > best: best = cand
                break
    if not best:
        return None
    _, i, j = best
    return max(0.0, words[i]['s'] - 0.12), words[j]['e'] + 0.35, ' '.join(w['w'] for w in words[i:j + 1])


def sung(words):
    """Lyrics/chants repeat lines: a concert or music bed is not a clip (licensed music)."""
    toks = [re.sub(r'\W', '', w['w'].lower()) for w in words]
    toks = [t for t in toks if t]
    if len(toks) < 12:
        return True
    grams = [' '.join(toks[i:i + 3]) for i in range(len(toks) - 2)]
    most = max(grams.count(g) for g in set(grams))
    long = len(toks) >= 60                     # 30-45 s of talk repeats words naturally
    return len(set(toks)) / len(toks) < (0.45 if long else 0.6) or most >= (5 if long else 3)


def faces_share(media):
    frames, _, _ = V.analyze(media)
    return sum(1 for f in frames if f['faces']) / max(1, len(frames))


def brightness(media):
    r = subprocess.run(['ffmpeg', '-hide_banner', '-i', str(media), '-vf', 'fps=1,signalstats,metadata=print:key=lavfi.signalstats.YAVG', '-an', '-f', 'null', '-'],
                       capture_output=True, text=True, creationflags=0x08000000)
    v = [float(x) for x in re.findall(r'YAVG=([\d.]+)', r.stderr)]
    return sum(v) / len(v) if v else 0


def render(kind, hook, label, words, wins, src, out, credit):
    """Always a full-bleed 9:16 crop following the speaker; never a letterboxed panel."""
    import fullbleed
    fullbleed.render(src, words, hook, credit, out, wins=())   # no punch-in zooms: calm framing
    if not fullbleed.is_916(out):
        raise RuntimeError('render is not 1080x1920 square-pixel')
    return 'fullbleed'


def tags_for(kind, src):
    import branding_config
    return branding_config.hashtags(kind, f"{src.get('title') or ''} {src.get('channel') or ''}")


def register(bid, m, kind, lang, out, words, quote, first_file, caption, layout):
    src = m['source']; cid = out.stem
    dur = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(out)],
                               capture_output=True, text=True, creationflags=0x08000000).stdout)
    side = {
        'source_url': src['url'], 'subtitles': True, 'timing': 'ASR-word', 'originality_verified': False,
        'auto_publish': True, 'autopilot': {'batch_id': bid, 'kind': kind, 'layout': layout},
        'status': 'autopilot', 'clip_id': cid, 'transcript': quote, 'language': lang,
        'edit': {'duration': round(dur, 2), 'speed': V.SPEED, 'style': 'autopilot-' + layout},
        'manual_edit': {'title': quote[:90]}, 'captions_source': 'asr', 'brand': V.BRAND,
        'post_caption': caption, 'first_word_at': round(words[0]['s'] / V.SPEED, 2) if words else None,
        'original_element': 'live-context',
    }
    out.with_suffix('.json').write_text(json.dumps(side, ensure_ascii=False, indent=2), encoding='utf-8')
    with studio.db() as c:
        c.execute('INSERT INTO moments(id,session_id,created,path,start_chunk,start,end,text,reason,framing,beat) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                  (cid, src['session_id'], time.time(), studio.clip_ref(out), Path(first_file).name, 0, round(dur, 2), quote,
                   'Automático cada 2 h · publicado sin revisión', 'solo', 'viral'))
    return cid


def drop_clip(cid):
    with studio.db() as c:
        c.execute('DELETE FROM moments WHERE id=?', (cid,))
    for f in studio.clips_dir().glob(cid + '.*'):
        f.unlink(missing_ok=True)


def publish(cid, kind, caption, title):
    results = []
    with httpx.Client(timeout=320) as http:
        r = http.post(f'{BASE}/api/clip/{cid}/keep', headers=HDR, json={})
        if r.status_code >= 400:
            return [('keep', f'error {r.status_code}')]
        for dest in CFG['routes'].get(kind, []):
            body = {'provider': dest['provider'], 'account_id': dest['account_id'], 'caption': caption, 'title': title[:100],
                    'mode': CFG['mode'], 'confirmed': True}
            if 'tiktok' in dest.get('label', '').lower():
                body['tiktok'] = CFG['tiktok']
            try:
                r = http.post(f'{BASE}/api/clip/{cid}/social', headers=HDR, json=body)
                results.append((dest['label'], 'ok' if r.status_code < 300 else f"error {r.status_code}: {r.text[:160]}"))
                if r.status_code == 422 and 'no está disponible' in r.text:
                    autopilot.queue_retry(cid, dest, body, r.text)      # account disconnected: send when it's back
                    results[-1] = (dest['label'], 'en cola (cuenta desconectada, se reintenta al reconectar)')
            except Exception as e:
                # A timeout may still have created the post: never resend automatically.
                results.append((dest['label'], f'sin confirmar: {e!r}'[:200]))
    return results


def main(bid, dry=False):
    m, chunks = load(bid)
    src = m['source']; kind = kind_of(src)
    lang = src.get('language') if src.get('language') in ('es', 'en', 'pt') else 'es'
    title = clean_title(src.get('title') or src.get('channel') or '')
    credit = f"{src.get('channel') or 'creador original'} · en vivo"
    window(bid, kind=kind)
    log('window', bid, kind, lang, title, len(chunks), 'chunks')
    cands = peaks(m, chunks)
    log('peaks', cands)
    model = whisper()
    shortlist = []
    with tempfile.TemporaryDirectory(prefix='autopilot-', dir=Path(__file__).parent) as td:
        work = Path(td)
        for k, (score, t) in enumerate(cands):
            a = max(0.0, t - (HI - 4)); b = t + 14
            try:
                media, _ = build_source(chunks, a, b, work, f'probe{k}')
            except Exception as e:
                log('probe failed', t, e); continue
            words = words_of(model, media, lang)
            pick = choose(words, t - a)
            if not pick:
                log('no sentence span at', round(t), ' '.join(w['w'] for w in words)[:120]); media.unlink(missing_ok=True); continue
            s0, s1, quote, whole = pick
            if JUNK.search(quote) or len(quote.split()) < 10:
                log('rejected text', quote[:100]); media.unlink(missing_ok=True); continue
            near = [w for w in words if s0 - 4 <= w['s'] <= s1 + 4]
            if sung(near):
                log('music/chant, skipped', quote[:80]); media.unlink(missing_ok=True); continue
            light = brightness(media)
            faced = faces_share(media)
            media.unlink(missing_ok=True)
            if light < 40:
                log('too dark', round(light)); continue
            if faced < 0.35:
                log('no speaker on camera (crowd/stage), skipped', round(faced, 2)); continue
            value = 0.6 * score + 0.5 * whole             # a complete thought beats a louder fragment
            shortlist.append((value, a + s0, a + s1, quote, t))
            log('candidate', round(value, 3), round(a + s0, 1), round(a + s1, 1), quote[:100])
        if not shortlist:
            window(bid, status='empty', note='No hubo un momento publicable en esta ventana.')
            if not dry:
                autopilot.remove_raw(bid)
                studio.event(src['session_id'], 'review', 'Automático: ventana sin momento publicable; se borró para liberar espacio')
            log('empty'); return
        for value, s0, s1, quote, peak in sorted(shortlist, reverse=True):
            source, first = build_source(chunks, s0, s1, work, 'final')
            words = words_of(model, source, lang)
            if not words:
                continue
            if words[0]['s'] > 0.4:                  # ASR on the short cut hears speech later: start on the word
                s0 += words[0]['s'] - 0.12
                source, first = build_source(chunks, s0, s1, work, 'final')
                words = words_of(model, source, lang)
                if not words:
                    continue
            p = peak - s0
            wins = [(max(0, p - 0.3), p + 0.9)]
            cid = uuid.uuid4().hex
            out = studio.clips_dir() / f'{cid}.mp4'
            hook = title if len(title) <= 44 else title[:44].rsplit(' ', 1)[0] + '…'
            layout = render(kind, hook, title, words, wins, source, out, credit)
            quote = ' '.join(w['w'] for w in words)
            label = 'Fuente' if lang == 'es' else 'Source'
            caption = f"«{quote}»\n\n🎥 {label}: {src.get('channel') or ''} · {title} (en vivo)\n\n{tags_for(kind, src)}"
            register(bid, m, kind, lang, out, words, quote, first, caption, layout)
            side_p = out.with_suffix('.json'); side = json.loads(side_p.read_text(encoding='utf-8'))
            side['source_span'] = {'batch_id': bid, 'start': round(s0, 2), 'end': round(s1, 2)}
            side_p.write_text(json.dumps(side, ensure_ascii=False, indent=2), encoding='utf-8')
            try:
                import thumbnail
                _, phrase = thumbnail.for_clip(cid, source=source, quote=quote)
                log('cover', phrase)
            except Exception as e:
                log('cover failed (posting without it)', repr(e)[:200])
            verdict, dur, lu, why = clip_check.check(cid)
            log('check', cid, verdict, round(dur, 1), lu, why)
            if verdict != 'SHIP':
                drop_clip(cid); continue
            window(bid, clip_id=cid, note=f'Clip listo ({layout}): {quote[:80]}')
            if dry:
                window(bid, status='ready_draft'); log('dry: rendered', cid); return
            res = publish(cid, kind, caption, quote)
            ok = sum(1 for _, r in res if r == 'ok')
            status = 'published' if ok == len(res) else ('partial' if ok else 'error')
            note = ' · '.join(f'{d}: {r}' for d, r in res)
            window(bid, status=status, note=note[:900])
            studio.event(src['session_id'], 'review', f'Automático: clip publicado ({ok}/{len(res)}) · {quote[:60]}')
            log('published', res); return
        window(bid, status='empty', note='Los candidatos no pasaron la revisión de calidad.')
        if not dry:
            autopilot.remove_raw(bid)
        log('no candidate passed checks')


if __name__ == '__main__':
    bid = sys.argv[1]
    try:
        main(bid, '--dry' in sys.argv)
    except Exception:
        traceback.print_exc()
        try: window(bid, status='error', note=traceback.format_exc()[-400:])
        except Exception: pass
