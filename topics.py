"""Pick a stretch of talk that stands on its own: one topic, a clear opening, a finished ending.

Used by the automatic clipper on top of the loudness peaks. Loudness says *where* something
happened; this decides where the moment starts and ends, so a clip does not begin mid-thought
or run from one conversation into the next. Pure text and timing, Spanish and English.
"""
import re
from collections import Counter

END = re.compile(r'[.?!…]["»)]*$')
STOP = set("""a al algo ahora ahi alli and ante aqui are as asi aun be because but como con cual cuando de del desde do donde e el ella ellos en entonces era es esa ese eso esta este
esto estoy fue ha hay he i in is it la las le les lo los mas me mi mis muy my ni no nos not o of on or para pero por porque pues que se si sin so sobre son su sus tambien te that the they this to tu tú
un una uno va was we ya yo you your bueno mira eh ok okay entonces vamos ser está esta solo todo todos""".split())
# Openings that only make sense with what came before.
DANGLING = re.compile(r"^(?:y|e|o|pero|porque|que|entonces|así que|asi que|también|tambien|por eso|además|ademas|o sea|and|but|because|so|or|which|then|also|that's why)\b", re.I)
STRONG = re.compile(r"^(?:¿|por qué|por que|cómo|como es que|qué|quién|cuánto|nunca|jamás|la verdad|te voy a|les voy a|lo que|nadie|why|how|what|who|never|nobody|the truth|here's|let me tell)", re.I)


def norm(w):
    w = re.sub(r"[^\wáéíóúüñ]", '', w.lower())
    w = w.translate(str.maketrans('áéíóúü', 'aeiouu'))
    return re.sub(r'(?:es|s)$', '', w) if len(w) > 4 else w


def sentences(words, pause=0.7, longest=14.0):
    """Group timed words [{w,s,e}] into sentences; long unpunctuated runs split at their biggest pause."""
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        last = i + 1 == len(words)
        gap = 0 if last else words[i + 1]['s'] - w['e']
        if last or END.search(w['w']) or gap > pause or (w['e'] - cur[0]['s'] > longest and gap > 0.22):
            text = ' '.join(x['w'] for x in cur)
            out.append({'s': cur[0]['s'], 'e': cur[-1]['e'], 'text': text, 'n': len(cur), 'ended': bool(END.search(w['w'])), 'gap': gap,
                        'bag': Counter(b for b in map(norm, text.split()) if len(b) > 2 and b not in STOP)})
            cur = []
    return out


def similar(a, b):
    if not a or not b: return 0.0
    dot = sum(v * b[k] for k, v in a.items())
    return dot / ((sum(v * v for v in a.values()) * sum(v * v for v in b.values())) ** 0.5)


def shifts(sents, width=3):
    """How strongly the topic changes before each sentence, 0..1 (0 for the first)."""
    out = [0.0]
    for i in range(1, len(sents)):
        left = sum((x['bag'] for x in sents[max(0, i - width):i]), Counter()); right = sum((x['bag'] for x in sents[i:i + width]), Counter())
        thin = min(sum(left.values()), sum(right.values())) < 4          # too few words to judge
        drop = 0.0 if thin else 1 - min(1.0, similar(left, right) * 3)
        out.append(min(1.0, 0.75 * drop + 0.25 * min(1.0, sents[i - 1]['gap'] / 2.0)))
    return out


def choose(words, peak, lo, hi):
    """Best (start, end, quote, score) of whole sentences around the peak, or None."""
    if len(words) < 8: return None
    sents = sentences(words); change = shifts(sents); best = None
    for i, a in enumerate(sents):
        if a['s'] > peak - 1: break
        for j in range(i, len(sents)):
            b = sents[j]; length = b['e'] - a['s']
            if length > hi: break
            if length < lo or b['e'] < peak + 0.8: continue
            inside = sents[i:j + 1]
            score = 0.0
            score += 0.9 if STRONG.search(a['text']) else 0.0
            score -= 1.0 if DANGLING.search(a['text']) else 0.0
            score += 0.5 * change[i]                                       # starts where a topic starts
            score += 0.5 * (change[j + 1] if j + 1 < len(sents) else 0.3)   # and stops where it stops
            score -= 1.3 * max(change[i + 1:j + 1], default=0.0)            # without crossing into another
            score += 0.6 if b['ended'] else -0.4
            score -= 0.5 if b['text'].rstrip().endswith('?') else 0.0        # an unanswered question is not an ending
            score -= 0.25 * sum(max(0.0, x['gap'] - 1.2) for x in inside[:-1])   # dead air
            score += 0.5 * min(1.0, sum(x['n'] for x in inside) / length / 2.6)  # words per second
            score -= 0.4 if inside[0]['n'] < 3 else 0.0
            if best is None or score > best[0]: best = (score, i, j)
    if best is None: return None
    score, i, j = best
    return max(0.0, sents[i]['s'] - 0.12), sents[j]['e'] + 0.35, ' '.join(x['text'] for x in sents[i:j + 1]), round(score, 3)
