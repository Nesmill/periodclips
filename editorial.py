"""Editorial accessibility and traceability, not duplicate-detection evasion."""
import re, textwrap, unicodedata

def normalized(text):
    s=''.join(c for c in unicodedata.normalize('NFD',text.lower()) if unicodedata.category(c)!='Mn')
    return ' '.join(re.findall(r'\w+',s))

def duplicate_text(a,b):
    a=normalized(a);b=normalized(b)
    if a==b:return bool(a)
    # Word shingles reduce false matches caused by common show vocabulary.
    def shingles(t):
        w=t.split();return {tuple(w[i:i+3]) for i in range(max(0,len(w)-2))}
    x=shingles(a);y=shingles(b)
    return bool(x and y) and len(x&y)/max(1,min(len(x),len(y)))>.82

def clean_ass(text):
    # Never interpret subtitle text or source labels as ASS override markup.
    return ' '.join(str(text).replace('\\','/').replace('{','(').replace('}',')').split())

def stamp(seconds):
    cs=max(0,round(seconds*100));h,rem=divmod(cs,360000);m,rem=divmod(rem,6000);s,cs=divmod(rem,100)
    return f'{h}:{m:02d}:{s:02d}.{cs:02d}'

def _header():
    return '''[Script Info]
ScriptType: v4.00+
PlayResX: 720
PlayResY: 1280
WrapStyle: 0
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,Segoe UI,43,&H00FFFFFF,&H00FFFFFF,&H0012160E,&H90000000,-1,0,0,0,100,100,0,0,1,3,1,2,48,48,150,1
Style: Source,Segoe UI,23,&H00D9EABF,&H00FFFFFF,&H0012160E,&H90000000,0,0,0,0,100,100,0,0,1,2,0,8,36,36,64,1
Style: Hook,Segoe UI,41,&H00FFFFFF,&H00FFFFFF,&H0012160E,&HB012160E,-1,0,0,0,100,100,0,0,3,10,0,8,56,56,108,1
Style: Top,Segoe UI Black,50,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,5,2,8,40,40,34,1
Style: Below,Segoe UI,44,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,4,1,2,40,40,62,1
Style: Credit,Segoe UI,22,&H00E6F0EA,&H00FFFFFF,&H00000000,&H90000000,0,0,0,0,100,100,0,0,1,2,0,2,30,30,16,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
'''


def caption_ass_timed(items, duration, source, *, title=None):
    """items are already in the finished clip's timeline."""
    events = [f'Dialogue: 0,{stamp(0)},{stamp(duration)},Source,,0,0,0,,PeriodClips · Fuente: {clean_ass(source)}']
    if title:
        banner = '\\N'.join(textwrap.wrap(clean_ass(title), width=24))
        events.append(f'Dialogue: 2,{stamp(0)},{stamp(min(2.5,duration))},Hook,,0,0,0,,{banner}')
    for seg in items:
        lo, hi = max(0.0, float(seg['start'])), min(duration, float(seg['end']))
        if hi <= lo:
            continue
        lines = textwrap.wrap(clean_ass(seg['text']), width=31, break_long_words=False, break_on_hyphens=False)
        groups = ['\\N'.join(lines[i:i + 2]) for i in range(0, len(lines), 2)]
        for i, text in enumerate(groups):
            a = lo + (hi - lo) * i / len(groups); b = lo + (hi - lo) * (i + 1) / len(groups)
            events.append(f'Dialogue: 1,{stamp(a)},{stamp(b)},Caption,,0,0,0,,{text}')
    return _header() + '\n'.join(events) + '\n'


def caption_ass(speech,start,end,source):
    items = [{'start': max(start, float(s['start'])) - start, 'end': min(end, float(s['end'])) - start, 'text': s['text']}
             for s in speech if min(end, s['end']) - max(start, s['start']) > 0.05]
    return caption_ass_timed(items, end - start, source)

def review_record(source_url,subtitles):
    return {'source_url':source_url,'subtitles':bool(subtitles),'timing':'ASR-segment-based','originality_verified':False,'auto_publish':False,'status':'needs_editorial_review','note':'Subtitles, framing and credits do not establish originality, rights or monetization eligibility. Add meaningful original context/analysis; verify the transcript.','cosmetic_evasion':False}


def word_events(words, duration):
    rows=[]
    chunks=[]
    for w in words:
        text=clean_ass(w['text'])
        a,b=max(0.,float(w['start'])),min(duration,float(w['end']))
        if not text or b-a<.01:
            continue
        if not chunks or len(chunks[-1])>=5 or a-chunks[-1][-1][1]>.45 or sum(len(x[2])+1 for x in chunks[-1])+len(text)>48:
            chunks.append([])
        chunks[-1].append((a,b,text))
    for chunk in chunks:
        for i,(lo,hi,_) in enumerate(chunk):
            if i+1<len(chunk):hi=min(hi,chunk[i+1][0])
            if hi-lo<.01:continue
            line=' '.join(r'{\1c&H95E241&}'+word+r'{\1c&HFFFFFF&}' if j==i else word for j,(_,_,word) in enumerate(chunk))
            rows.append(f'Dialogue: 1,{stamp(lo)},{stamp(hi)},Below,,0,0,0,,{line}')
    return rows


def caption_ass_viral(items, duration, credit, hook):
    """Viral layout: bold hook held at the top for the whole clip, spoken
    captions in the band under the gameplay, the creator credited at the foot."""
    events = [f'Dialogue: 0,{stamp(0)},{stamp(duration)},Credit,,0,0,0,,{clean_ass(credit)}']
    if hook:
        banner = '\\N'.join(textwrap.wrap(clean_ass(hook).upper(), width=22)[:2])
        events.append(f'Dialogue: 3,{stamp(0)},{stamp(duration)},Top,,0,0,0,,{banner}')
    for seg in items:
        if seg.get('words'):
            events.extend(word_events(seg['words'],duration))
            continue
        lo, hi = max(0.0, float(seg['start'])), min(duration, float(seg['end']))
        if hi <= lo:
            continue
        lines = textwrap.wrap(clean_ass(seg['text']), width=28, break_long_words=False, break_on_hyphens=False)
        groups = ['\\N'.join(lines[i:i + 2]) for i in range(0, len(lines), 2)]
        for i, text in enumerate(groups):
            a = lo + (hi - lo) * i / len(groups); b = lo + (hi - lo) * (i + 1) / len(groups)
            events.append(f'Dialogue: 1,{stamp(a)},{stamp(b)},Below,,0,0,0,,{text}')
    return _header() + '\n'.join(events) + '\n'
