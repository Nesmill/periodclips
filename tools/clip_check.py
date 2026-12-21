"""SHIP / FIX checker for finished short clips (rules in CLIP_RULES.md).

usage: clip_check.py <clip_id> [<clip_id> ...]     (ids under the clips folder)
Prints one verdict line per clip plus the reasons. Exit code 1 if any clip needs FIX.
"""
import json, re, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio

MAX_SINGLE, MAX_COMPARE, MIN_LEN = 16.5, 32.0, 7.0
MAX_AUTO = 46.5    # automatic live clips: 30-45 s 


def probe(f):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,width,height,r_frame_rate:format=duration',
                        '-of', 'json', str(f)], capture_output=True, text=True)
    return json.loads(r.stdout)


def loudness(f):
    r = subprocess.run(['ffmpeg', '-hide_banner', '-i', str(f), '-af', 'ebur128', '-f', 'null', '-'], capture_output=True, text=True)
    m = re.findall(r'I:\s+(-?[\d.]+) LUFS', r.stderr)
    return float(m[-1]) if m else None


def dark_share(f, dur):
    r = subprocess.run(['ffmpeg', '-hide_banner', '-i', str(f), '-vf', 'blackdetect=d=0.3:pic_th=0.92:pix_th=0.08', '-an', '-f', 'null', '-'],
                       capture_output=True, text=True)
    black = sum(float(x) for x in re.findall(r'black_duration:([\d.]+)', r.stderr))
    return black / dur if dur else 0


def dim_share(f):
    # Share of sampled frames whose middle (game) band is very dark even if not pure black.
    r = subprocess.run(['ffmpeg', '-hide_banner', '-i', str(f), '-vf', 'fps=2,crop=iw:ih*0.42:0:ih*0.3,signalstats,metadata=print:key=lavfi.signalstats.YAVG',
                        '-an', '-f', 'null', '-'], capture_output=True, text=True)
    vals = [float(x) for x in re.findall(r'YAVG=([\d.]+)', r.stderr)]
    return sum(v < 45 for v in vals) / len(vals) if vals else 0


def check(cid):
    f = studio.clips_dir() / f'{cid}.mp4'
    side = json.loads(f.with_suffix('.json').read_text(encoding='utf-8')) if f.with_suffix('.json').exists() else {}
    fix, note = [], []
    p = probe(f)
    v = next((s for s in p['streams'] if s['codec_type'] == 'video'), None)
    dur = float(p['format']['duration'])
    if not v or (v['width'], v['height']) != (1080, 1920): fix.append('not 1080x1920')
    if v and v.get('sample_aspect_ratio') not in (None, 'N/A', '1:1', '0:1'): fix.append(f"non-square pixels ({v['sample_aspect_ratio']}): not true 9:16")
    if not any(s['codec_type'] == 'audio' for s in p['streams']): fix.append('no audio')
    style = (side.get('edit') or {}).get('style')
    if style in ('broadcast-context', 'autopilot-panel'): fix.append('letterboxed 16:9 panel: re-render full-bleed 9:16')
    limit = MAX_COMPARE if style == 'comparison' else MAX_AUTO if (style or '').startswith('autopilot') else MAX_SINGLE
    if dur > limit: fix.append(f'too long: {dur:.1f}s (max {limit:.0f}s{" for comparisons" if limit == MAX_COMPARE else ", one moment per clip"})')
    if dur < MIN_LEN: fix.append(f'too short: {dur:.1f}s')
    fw = side.get('first_word_at')
    if fw is None and side.get('subtitles'): note.append('first word time unknown')
    elif fw is not None and fw > 0.6: fix.append(f'dead air at start: first word at {fw:.2f}s (max 0.6s)')
    lu = loudness(f)
    if lu is None or not -16.5 <= lu <= -11.5: fix.append(f'loudness {lu} LUFS (want -14 ±2)')
    dk = dark_share(f, dur)
    if dk > 0.15: fix.append(f'too dark: {dk:.0%} of the clip is black')
    dm = dim_share(f)
    if dm > 0.4: fix.append(f'too dark to read: {dm:.0%} of the frames are very dim')
    if not side.get('original_element'): fix.append('no original element (comparison, verdict or translation)')
    if not (side.get('post_caption') or '').strip(): fix.append('no post caption')
    if 'Fuente' not in side.get('post_caption', '') and 'Source' not in side.get('post_caption', ''): fix.append('caption does not credit the source')
    return ('FIX' if fix else 'SHIP'), dur, lu, fix + note


if __name__ == '__main__':
    bad = 0
    for cid in sys.argv[1:]:
        verdict, dur, lu, why = check(cid)
        bad += verdict == 'FIX'
        print(f'{verdict:4} {cid[:8]} {dur:5.1f}s {lu} LUFS' + ('' if not why else '  · ' + ' | '.join(why)))
    sys.exit(1 if bad else 0)
