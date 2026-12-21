"""Review-only scouting and player-linked HLS marks."""
import math
import re

import numpy as np
import proc

FRAG = re.compile(r'preview_(\d{3})_(\d{6})\.m4s')
INIT = re.compile(r'init(?:_\d{3})?\.mp4')
PRE, POST = 8.0, 10.0


def parse_playlist(text, attempt):
    init, items, duration = None, [], None
    for line in text.splitlines():
        if line.startswith('#EXT-X-MAP:'):
            m = re.fullmatch(r'#EXT-X-MAP:URI="([^"]+)"', line)
            init = m[1] if m and INIT.fullmatch(m[1]) else None
        elif line.startswith('#EXTINF:'):
            try:
                duration = float(line[8:].split(',')[0])
            except ValueError:
                duration = None
        elif line and not line.startswith('#'):
            m = FRAG.fullmatch(line)
            if m and int(m[1]) == attempt and duration is not None and 0 < duration <= 30:
                items.append((int(m[2]), duration, line))
            duration = None
    return init, items


def marker_window(items, sequence, within):
    index = next((i for i, row in enumerate(items) if row[0] == sequence), None)
    if index is None or not math.isfinite(within) or not 0 <= within <= items[index][1]+0.15:
        raise ValueError('Ese punto ya no está disponible en la vista previa.')
    lo = index
    offset = min(within, items[index][1])
    while lo and offset < PRE and items[lo-1][0]+1 == items[lo][0]:
        lo -= 1
        offset += items[lo][1]
    chosen, elapsed = [], 0.0
    for row in items[lo:]:
        if chosen and row[0] != chosen[-1][0]+1:
            break
        chosen.append(row)
        elapsed += row[1]
        if elapsed >= offset+POST: break
    return chosen, offset


def scout(frames, audio, *, profile='general'):
    """Nominate a lead only when sustained picture changes coincide with a peak."""
    if len(frames) < 26 or len(audio) < 120:
        return None
    delta = np.abs(np.diff(frames.astype(np.int16), axis=0)).mean(axis=(1,2))/255
    reality=profile=='reality'
    bar=max(.045 if reality else .035,float(np.median(delta))*(1.9 if reality else 1.65))
    best=None
    for i in range(16,len(delta)-16):
        window=delta[i-2:i+3]
        if np.count_nonzero(window>=bar)<(4 if reality else 3): continue
        t=(i+1)/2
        nearby=audio[max(0,int((t-1)*10)):int((t+2)*10)]
        if not nearby.size or np.count_nonzero(nearby>=(.80 if reality else .70))<(5 if reality else 3): continue
        score=float(np.mean(window))*(.5+float(np.max(nearby)))
        if best is None or score>best[0]:best=(score,t)
    return {'at':best[1]} if best else None


def scan(ffmpeg,path,audio,*,profile='general'):
    if audio is None:return None
    p=proc.run([ffmpeg,'-v','error','-threads','2','-i',str(path),'-vf','fps=2,scale=96:54,format=gray',
                '-an','-t','65','-c:v','rawvideo','-threads:v','1','-f','rawvideo','-'],capture_output=True,timeout=45,check=True)
    raw=np.frombuffer(p.stdout,dtype=np.uint8)
    return scout(raw.reshape(-1,54,96),audio,profile=profile)
