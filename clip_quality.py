"""Conservative offline editorial proposals, not predicted platform performance."""
import re


from editorial import normalized
from hype import score_window
from storyboard import build_cuts, total

FILLER = r'^(?:yo chat|hey chat|what s up|welcome back|thanks for|thank you for|like i said|and that s why|anyway|as i said|como dije|saludos|gracias por|bienvenidos|como les dije|bueno pues)\b'
GAME_OPEN = r'^(?:watch me|i bet i can|i can|no way i miss|mira como|apuesto que puedo|puedo)\b|\b(?:comes down to|final lap|last round|match point|ultima vuelta|ultima ronda|punto de partido)\b'
GAME_END = r'\b(?:i fell|i died|i missed|i crashed|i landed|i won|i clutched|me cai|me mori|falle|choque|lo logre|gane)\b'
ADVICE_OPEN = r'^(?:stop|never|the biggest lie about|the biggest mistake|deja de|nunca|el mayor error|la mayor mentira sobre)\b'
ADVICE_END = r'^(?:instead|the fix is|the trick is|that s why|en cambio|la solucion es|el truco es|por eso)\b'
FORMATS = (
    # Opening and payoff cues nominate a window; shared topic and structure are checked separately.
    ('Practical Steps', 'Educational', r'^(?:\d+|two|three|four|dos|tres|cuatro) (?:steps|rules|ways|pasos|reglas|formas)\b', r'\b(?:finally|last step|por ultimo|para terminar)\b'),
    ('Question / Answer', 'Educational', r'^(?:why|how (?:do|does|can|did|should)|what (?:causes|makes)|por que|como (?:se|puedo|funciona)|que causa)\b', r'\b(?:because|the reason is|works by|se debe a|la razon es|porque|funciona al)\b'),
    ('Reveal / Surprise', 'Livestream', r'^(?:everyone thinks|most people think|nobody tells you|todo el mundo cree|la gente cree|nadie te dice)\b', r'\b(?:the truth is|the real reason|in reality|la verdad es|la verdadera razon|en realidad)\b'),
    ('Debate / Counterpoint', 'Livestream', r'^(?:i disagree with|i don t agree with|my unpopular opinion|no estoy de acuerdo con|mi opinion impopular)\b', r'\b(?:my point is|the problem is|here s why|mi punto es|el problema es|por eso)\b'),
    ('Story / Twist', 'Entertainment', r'^(?:the time i|i once|i thought|the day i|una vez|yo pensaba|el dia que)\b', r'\b(?:it turned out|turns out|i didn t realize|resulta que|resulto que|no me di cuenta)\b'),
    ('Joke / Punchline', 'Entertainment', r'^(?:i tried to|i asked for|my plan was|intente|pedi|mi plan era)\b', r'\b(?:the punchline is|joke s on me|el remate es|la broma me salio)\b'),
)
STOP = set('watch me i bet can this that these those with into your from just like the and then have enough going again what when will would only over than never biggest mistake about instead doing porque sobre cuando este esta esto como puedo mira para pero hacer mucho quiero tienes tiene donde apuesto nunca mayor error solucion entonces'.split())


def _anchors(text):
    return {w for w in normalized(text).split() if len(w)>3 and w not in STOP}


def stamp(sec):
    ms=round(sec*1000)
    h,ms=divmod(ms,3600000); m,ms=divmod(ms,60000); s,ms=divmod(ms,1000)
    return f'{h:02d}:{m:02d}:{s:02d}.{ms:03d}'


def select(speech, duration, *, fresh_after=0, curve=None):
    """Return an editorial decision document; abstain without a supported arc."""
    items=sorted((s for s in speech if 0<=s['start']<s['end']<=duration and s['text'].strip()),key=lambda s:s['start'])
    ranked=[]
    for i, first in enumerate(items):
        opening=first['text'].strip(); a=first['start']; lead=normalized(opening)
        if re.search(FILLER,lead) or not _anchors(opening): continue
        gaming=bool(re.search(GAME_OPEN,lead))
        advice=bool(re.search(ADVICE_OPEN,lead))
        formats=[(name,kind,payoff) for name,kind,pattern,payoff in FORMATS
                 if re.search(pattern,lead) and (name!='Question / Answer' or opening.endswith('?'))]
        if gaming: formats.append(('Gaming', 'Gaming', GAME_END))
        if advice: formats.append(('Counter-Intuitive Advice', 'Educational', ADVICE_END))
        if not formats: continue
        for j in range(i+2,len(items)):
            last=items[j]; b=last['end']; closing=last['text'].strip(); close=normalized(closing)
            if b-a>58: break
            if b<=fresh_after or last['start']<first['end'] or not re.search(r'[.!?…]$',closing) or closing.endswith(('...','…','?')): continue
            middle=items[i+1:j]
            if any(re.search(FILLER,normalized(s['text'])) for s in middle): continue
            topic=_anchors(opening) & _anchors(closing)
            if not topic or not any(topic & _anchors(s['text']) for s in middle): continue
            matches=[(name,kind) for name,kind,payoff in formats if re.search(payoff,close)]
            if not matches: continue
            trigger,outcome=matches[0]
            if trigger=='Practical Steps':
                # A partial list isn't a payoff. Verify each promised intermediate step.
                words=lead.split(); n={'two':2,'three':3,'four':4,'dos':2,'tres':3,'cuatro':4}.get(words[0],int(words[0]) if words[0].isdigit() else 0)
                numbered=[r'\b(?:first|primero|primer paso|step 1|paso 1)\b',r'\b(?:second|segundo|step 2|paso 2)\b',r'\b(?:third|tercero|tercer paso|step 3|paso 3)\b']
                remaining=' '.join(normalized(s['text']) for s in middle)
                positions=[re.search(p,remaining) for p in numbered[:n-1]]
                if not 2<=n<=4 or not all(positions) or any(a.start()>=b.start() for a,b in zip(positions,positions[1:])): continue
            group=items[i:j+1]; cuts=build_cuts(group,a,b,max_pause=5)
            seconds=total(cuts)
            if not 12<=seconds<=58: continue
            audio=score_window(curve,a,b,origin=fresh_after) if curve is not None else {'hook':0}
            scores=dict(hook_strength=9.0 if audio['hook']>=0.6 else 8.5,standalone_clarity=8.5,
                        pacing_escalation=8.5 if len(cuts)==1 else 8.0,engagement_trigger=8.0)
            score=round(sum(scores.values())/len(scores),2)
            if score<8: continue
            teaser=10<=last['start']-a<=20 and 2<=b-last['start']<=3
            title=' '.join(opening.split()[:5])
            if trigger=='Gaming':
                trigger='Instant Karma / Fail' if re.search(r'\b(?:fell|died|missed|crashed|cai|mori|falle|choque)\b',close) else 'Clutch / Payoff'
            ranked.append((score,seconds,outcome,dict(clip_id=1,viral_score=score,trigger_type=trigger,
                on_screen_title_hook=title,editing_style_hint='Keep the game visible; cut on the payoff' if outcome=='Gaming' else 'Clean subtitle focus',
                hook_extraction_teaser=dict(use_teaser=teaser,teaser_start=stamp(last['start']) if teaser else None,
                    teaser_end=stamp(b) if teaser else None,teaser_quote=closing if teaser else None),
                segments=[dict(start=stamp(lo),end=stamp(hi)) for lo,hi in cuts],estimated_duration_seconds=round(seconds,3),
                scores=scores,opening_line=opening,closing_line=closing,
                editor_reasoning='The opening sets an expectation and the ending delivers an outcome on the same topic. Verify the transcript, context and payoff against the footage before sharing.')))
            break
    if not ranked: return {'detected_content_type':'Livestream','clips':[]}
    _,_,kind,clip=max(ranked,key=lambda r:(r[0],-r[1]))
    return {'detected_content_type':kind,'clips':[clip]}


def seconds(timestamp):
    h,m,s=timestamp.split(':')
    return int(h)*3600+int(m)*60+float(s)
