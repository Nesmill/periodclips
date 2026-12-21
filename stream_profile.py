"""Local source profiles and review-only signals for unscripted house shows."""
import re
from collections import Counter

from editorial import normalized
from hype import score_window

PROFILES = {
    'reality': ('Reality de convivencia', 'Busca resultados, retos, revelaciones y cambios en una conversación.'),
    'gaming': ('Gameplay', 'Busca jugadas narradas, resultados y reacciones.'),
    'general': ('General', 'Busca un gancho y un remate que se entiendan por sí solos.'),
}
TITLE_REALITY = r'\b(?:la mansion vip|la casa de los famosos|gran hermano|big brother|reality (?:show|de convivencia))\b'
TITLE_GAME = r'\b(?:grand theft auto|gta ?[456v]+|fortnite|minecraft|valorant|warzone|gameplay)\b'
HOUSE = r'\b(?:galas?|nomin(?:ad[oa]s?|acion(?:es)?|ar)|eliminacion(?:es)?|confesionario|placa de nominados)\b'
VOTE = r'\b(?:vot(?:acion(?:es)?|os?|a|an|amos|ar)|participantes?|salvacion|publico)\b'


def detect(title, speech):
    """Classify the current source; language alone is never a genre signal."""
    source = normalized(title or '')
    transcript = ' '.join(normalized(s['text']) for s in speech)
    kind, basis = 'general', 'default'
    if re.search(TITLE_REALITY, source):
        kind,basis='reality','title'
    elif re.search(TITLE_GAME, source):
        kind,basis='gaming','title'
    elif len(re.findall(HOUSE,transcript))>=2 and re.search(VOTE,transcript):
        kind,basis='reality','transcript'
    label,focus=PROFILES[kind]
    return dict(kind=kind,label=label,focus=focus,basis=basis)


OUTCOME = r'\b(?:(?:(?:el|la) )?(?:eliminad[oa]|ganador[ar]?|salvad[oa]|nominad[oa]) (?:de (?:esta noche|hoy) )?es|(?:queda|quedo) (?:eliminad[oa]|salvad[oa]|nominad[oa])|se confirma la salida de)\b'
CONTEST = r'\b(?:reto|prueba|equipo|competencia|puntos|gala|dinamica)\b'
CHALLENGE = r'\b(?:gano|ganamos|perdio|perdimos|empato|ganador|ganadora)\b'
APOLOGY = r'\b(?:te pido disculpas|te pido perdon|perdoname|me disculpo)\b'
REPAIR = r'\b(?:acepto (?:tu|tus|las) disculpas|te perdono|estamos bien|queda arreglado|hagamos las paces)\b'
AGREE = r'\b(?:trato hecho|cerramos el trato|tenemos un trato|queda acordado)\b'
STAKE = r'\b(?:acuerdo|trato|alianza|equipo|votacion|promesa|regla|mentiste|molesto|molesta)\b'
REVEAL = r'\b(?:la verdad es que|les tengo que contar|les tengo que confesar|resulta que)\b'
REACTION = r'\b(?:no me lo esperaba|no lo puedo creer|no puede ser|en serio|lo logramos|como que|que sorpresa|me estas diciendo)\b'
UNCERTAIN = r'\b(?:creo que|puede ser|a lo mejor|tal vez|quien|si acaso|supongo|ojala)\b'
GENERIC = set('esta este esto todo todos todas habia dicho dices dije tiene tengo para porque pero como cuando puede pueden noche vamos suelo hacer verdad acuerdo molesto molesta quedo queda respeta equipo sabemos queria estaba pesos dolares dijo aqui ahora'.split())


def _anchors(text):
    return {w for w in text.split() if len(w)>=4 and w not in GENERIC}


def reality_lead(speech,duration,*,fresh_after=0,curve=None):
    """Find setup + consequence, keeping continuity. Output is never an approval."""
    items=sorted((s for s in speech if 0<=s['start']<s['end']<=duration+.1 and len(normalized(s['text']).split())>=2),key=lambda s:s['start'])
    words=[normalized(s['text']) for s in items]
    ranked=[]
    for i,(item,line) in enumerate(zip(items,words)):
        end=item['end']; at=item['start']; literal=item['text'].strip()
        if end<=fresh_after or literal.endswith(('?','…','...')) or '¿' in literal or re.search(UNCERTAIN,line):continue
        prior=[k for k in range(max(0,i-12),i) if 0<=at-items[k]['end']<=16]
        following=[k for k in range(i+1,min(i+9,len(items))) if 0<=items[k]['start']-end<=7]
        if not prior:continue
        setup=' '.join(words[k] for k in prior); response=' '.join(words[k] for k in following)
        if len(_anchors(setup) | set(re.findall(STAKE,setup)))<3 or max(Counter(words[k] for k in prior).values())>=4:continue
        common=_anchors(setup)&_anchors(line)
        if re.search(OUTCOME,line) and re.search(HOUSE+'|'+VOTE,setup):
            label,reason,rank='Resultado o anuncio','La conversación anticipa un resultado y después se escucha un anuncio concreto.',5
        elif re.search(APOLOGY,line) and re.search(REPAIR,response) and re.search(STAKE,setup) and (common or set(re.findall(STAKE,setup)) & set(re.findall(STAKE,line))):
            label,reason,rank='Disculpa o reconciliación','Hay un desacuerdo, una disculpa y una respuesta a la disculpa.',5
        elif re.search(AGREE,line) and re.search(STAKE,setup) and following:
            label,reason,rank='Acuerdo o alianza','La conversación llega a un acuerdo explícito; verifica quiénes participan.',4
        elif re.search(CHALLENGE,line) and re.search(CONTEST,line) and re.search(CONTEST,setup) and common and re.search(REACTION,response):
            label,reason,rank='Desenlace de un reto','Se escucha el resultado de un reto y una reacción cercana.',4
        elif re.search(REVEAL,line) and common and re.search(REACTION,response):
            label,reason,rank='Revelación y reacción','La conversación cambia con una revelación y alguien reacciona después.',3
        else:continue
        relevant=[k for k in prior if _anchors(words[k])&_anchors(line) or re.search(HOUSE+'|'+VOTE+'|'+STAKE,words[k])]
        start=max(fresh_after-18,0,items[(relevant or prior)[0]]['start']-.3,at-15)
        finish=min(duration,max(end+1,at+5,items[following[0]]['end']+.3 if following else 0))
        if finish-start<12: start=max(0,finish-12)
        if not 11.99<=finish-start<=32:continue
        audio=score_window(curve,at,end+2,origin=fresh_after)['peak'] if curve is not None else 0
        ranked.append((rank,audio,at,dict(label=label,reason=reason,start=start,end=finish,at=at)))
    return max(ranked,key=lambda x:x[:3])[3] if ranked else None
