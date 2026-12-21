"""Turn a transcript window into an edit: sentence-safe bounds, jump cuts over
dead air, and captions remapped to the finished timeline.

Deliberately conservative: cuts only ever remove pauses inside one continuous
window. Nothing is reordered, so the clip cannot end up saying something the
speaker did not say in that order.
"""

def snap_bounds(speech, start, end, back=2.5, forward=2.5):
    """Start on a sentence, end on a sentence — never mid-phrase."""
    seg_start = None
    for s in speech:
        if s['start'] <= start < s['end']:
            seg_start = s['start']; break
    if seg_start is not None and start - seg_start <= back:
        start = seg_start
    seg_end = None
    for s in speech:
        if s['start'] < end <= s['end']:
            seg_end = s['end']; break
    if seg_end is not None and seg_end - end <= forward:
        end = seg_end
    return float(start), float(end)


def build_cuts(speech, start, end, max_pause=1.2, keep_pause=0.3):
    """Keep the speech, drop the long silences. Each gap becomes a jump cut."""
    spans = []
    for s in speech:
        lo, hi = max(start, s['start']), min(end, s['end'])
        if hi - lo > 0.05:
            spans.append((lo, hi))
    if not spans:
        return [(float(start), float(end))]
    spans.sort()
    cuts = []
    cur_start, cur_end = spans[0]
    for lo, hi in spans[1:]:
        if lo - cur_end > max_pause:
            cuts.append((cur_start, min(end, cur_end + keep_pause / 2)))
            cur_start = max(start, lo - keep_pause / 2)
        cur_end = max(cur_end, hi)
    cuts.append((cur_start, min(end, cur_end + keep_pause / 2)))
    # Merge pieces that ended up touching and clamp monotonicity.
    merged = []
    for a, b in cuts:
        if merged and a - merged[-1][1] < 0.05:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return [(round(a, 3), round(b, 3)) for a, b in merged if b - a > 0.4]


def remap(speech, cuts):
    """Caption items in output time after the cuts are joined."""
    items, offset = [], 0.0
    for a, b in cuts:
        for s in speech:
            lo, hi = max(a, s['start']), min(b, s['end'])
            if hi - lo <= 0.05:
                continue
            row={'start': offset + (lo - a), 'end': offset + (hi - a), 'text': s['text']}
            words=[]
            for w in s.get('words',[]):
                x,y=max(lo,w['start']),min(hi,w['end'])
                if y-x>=.01 and w['text'].strip():
                    words.append({'start':offset+x-a,'end':offset+y-a,'text':w['text']})
            if words:row['words']=words
            items.append(row)
        offset += b - a
    return items


def parse_silences(log):
    """Read ffmpeg silencedetect output into [(start, end)] in seconds."""
    import re
    out, start = [], None
    for line in log.splitlines():
        m = re.search(r'silence_start:\s*([0-9.]+)', line)
        if m:
            start = float(m.group(1)); continue
        m = re.search(r'silence_end:\s*([0-9.]+)', line)
        if m and start is not None:
            out.append((start, float(m.group(1)))); start = None
    return out


def cuts_around_silences(duration, silences, pad=0.2, min_pause=0.6, min_keep=1.2):
    """Keep everything except pauses longer than min_pause (with a little air)."""
    keep, cursor = [], 0.0
    for s, e in sorted(silences):
        if e - s < min_pause:
            continue
        head, tail = max(cursor, s + pad), min(duration, e - pad)
        if head > cursor:
            keep.append((cursor, head))
        cursor = max(cursor, tail)
    if cursor < duration:
        keep.append((cursor, duration))
    merged = []
    for a, b in keep:
        if merged and a - merged[-1][1] < 0.05:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    # A shot under min_keep reads as a flicker: absorb it into its neighbour.
    stable = []
    for a, b in merged:
        if b - a < min_keep:
            if stable:
                stable[-1] = (stable[-1][0], b)
            elif merged.index((a, b)) < len(merged) - 1:
                continue          # leading sliver: start after it instead
            else:
                stable.append((a, b))
        elif stable and a - stable[-1][1] < 0.05:
            stable[-1] = (stable[-1][0], b)
        else:
            stable.append((a, b))
    clean = [(round(a, 3), round(b, 3)) for a, b in stable if b - a > 0.5]
    return clean or [(0.0, round(duration, 3))]


def detect_silences(video, start, duration, noise='-34dB', min_silence=0.6):
    """Local audio pause detection (transcript gaps are unreliable: ASR merges speech)."""
    import shutil
    import proc, subprocess
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        return []
    p = proc.run([ffmpeg, '-hide_banner', '-nostats', '-ss', str(start), '-t', str(duration), '-i', str(video),
                        '-af', f'silencedetect=noise={noise}:d={min_silence}', '-f', 'null', '-'],
                       capture_output=True, text=True, timeout=180)
    return parse_silences(p.stderr)


def total(cuts):
    return sum(b - a for a, b in cuts)
