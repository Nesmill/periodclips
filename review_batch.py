"""Review batches: a preserved stretch of a live recording, documented so an
editor (human or AI) can look back over it, choose moments and draft clips.

Pure functions only. Times are seconds on the batch timeline, which is the
preserved archive minutes laid end to end. A reconnect leaves a gap in the
real broadcast; it is flagged and a draft may not cross it.
"""
import json

SPEECH_FORMAT = '[{start,end,text}] relative to each chunk'


def stamp(seconds):
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m:02d}:{s:02d}'


def timeline(chunks):
    """chunks: rows ordered by position with name, attempt, seq, duration, wall_start."""
    out, t, prev = [], 0.0, None
    for ch in chunks:
        gap = prev is not None and (ch['attempt'] != prev['attempt'] or ch['seq'] != prev['seq'] + 1)
        out.append({'file': ch['name'], 'batch_start': round(t, 3), 'duration': round(float(ch['duration']), 3),
                    'attempt': ch['attempt'], 'seq': ch['seq'], 'wall_start': ch['wall_start'], 'gap_before': gap})
        t += float(ch['duration'])
        prev = ch
    return out, round(t, 3)


def transcript(chunks, tl):
    lines = []
    for ch, place in zip(chunks, tl):
        for s in json.loads(ch['speech'] or '[]'):
            lines.append({'start': round(place['batch_start'] + float(s['start']), 2),
                          'end': round(place['batch_start'] + float(s['end']), 2), 'text': s['text'].strip()})
    return lines


def locate(tl, wall):
    """Approximate batch time for a wall-clock instant, or None outside the batch."""
    if wall is None:
        return None
    for slack in (0, 1.5):
        for c in tl:
            if c['wall_start'] is None:
                continue
            if c['wall_start'] - slack <= wall <= c['wall_start'] + c['duration'] + slack:
                inside = min(max(wall - c['wall_start'], 0), c['duration'])
                return round(c['batch_start'] + inside, 1)
    return None


def span(tl, start, end):
    """Chunks covering [start, end], or None if the range leaves the batch or crosses a gap."""
    if start < 0 or end <= start:
        return None
    picked = [c for c in tl if c['batch_start'] < end and c['batch_start'] + c['duration'] > start]
    if not picked or picked[0]['batch_start'] > start or picked[-1]['batch_start'] + picked[-1]['duration'] < end - 1e-6:
        return None
    if any(c['gap_before'] for c in picked[1:]):
        return None
    return picked


VERDICTS = {'good': 'buen momento', 'context': 'falta contexto', 'reject': 'no vale la pena'}
COVERAGE = {'found': 'el sistema también la señaló', 'missed': 'el sistema no la encontró'}
KINDS = {'manual': 'Marca manual', 'visual': 'Pista visual', 'story': 'Pista de conversación'}


def manifest(batch, session, source, chunks, leads, clips, base_url):
    tl, total = timeline(chunks)
    by_name = {c['file']: c for c in tl}
    moments = []
    for lead in leads:
        at = locate(tl, lead.get('wall_at'))
        if at is None:
            continue
        moments.append({'id': lead['id'], 'kind': lead['kind'], 'batch_time': at, 'reason': lead['reason'],
                        'verdict': lead.get('verdict'), 'coverage': lead.get('coverage'),
                        'review_video': f"{base_url}/api/review/{lead['id']}/video" if lead.get('status') == 'ready' else None})
    exported = []
    for clip in clips:
        chunk = by_name.get(clip['start_chunk'])
        if chunk is None:
            continue
        exported.append({'id': clip['id'], 'batch_start': round(chunk['batch_start'] + clip['start'], 1),
                         'batch_end': round(chunk['batch_start'] + clip['end'], 1), 'text': clip['text'], 'kept': bool(clip['kept'])})
    return {
        'batch_id': batch['id'], 'status': batch['status'], 'note': batch['note'] or '',
        'created': batch['created'], 'target_seconds': batch['target_seconds'], 'duration_seconds': total,
        'source': {'url': session['url'], 'title': source.get('title'), 'channel': source.get('channel'),
                   'language': session.get('language') or 'auto', 'session_id': session['id']},
        'chunks': tl,
        'transcript': transcript(chunks, tl),
        'moments': sorted(moments, key=lambda m: m['batch_time']),
        'automatic_clips': exported,
        'draft_endpoint': f"POST {base_url}/api/batch/{batch['id']}/draft",
        'timing_note': 'Batch times run over the preserved minutes laid end to end. Moment times are approximate (about 1-2 s). gap_before marks a reconnect: the broadcast continued while nothing was recorded.',
    }


def transcript_md(m):
    src = m['source']
    rows = [f"# Lote de revisión {m['batch_id']}", '',
            f"Fuente: {src['title'] or src['url']}" + (f" · {src['channel']}" if src['channel'] else ''),
            f"Enlace: {src['url']}", f"Duración conservada: {stamp(m['duration_seconds'])} · estado: {m['status']}",
            '', 'Tiempos en el lote (mm:ss). Las marcas son aproximadas.', '']
    events = [(line['start'], 1, f"[{stamp(line['start'])}] {line['text']}") for line in m['transcript']]
    for mo in m['moments']:
        detail = [KINDS.get(mo['kind'], mo['kind'])]
        if mo['verdict']:
            detail.append(VERDICTS[mo['verdict']])
        if mo['coverage']:
            detail.append(COVERAGE[mo['coverage']])
        events.append((mo['batch_time'], 0, f"[{stamp(mo['batch_time'])}] ▶ {' · '.join(detail)} — {mo['reason']}"))
    for clip in m['automatic_clips']:
        events.append((clip['batch_start'], 0, f"[{stamp(clip['batch_start'])}] ■ Clip automático {clip['id'][:8]} hasta {stamp(clip['batch_end'])}"))
    for c in m['chunks']:
        if c['gap_before']:
            events.append((c['batch_start'], -1, f"[{stamp(c['batch_start'])}] ⚠ Reconexión: falta parte de la emisión"))
    rows += [text for _, _, text in sorted(events, key=lambda e: (e[0], e[1]))]
    if not m['transcript']:
        rows.append('(Sin voz reconocida en este lote; revisa la imagen.)')
    return '\n'.join(rows) + '\n'


def review_md(m):
    return f"""# Revisión editorial del lote {m['batch_id']}

Objetivo: encontrar los mejores momentos de este lote y dejarlos como borradores verticales para revisión humana. No publiques nada.

## Material
- `manifest.json`: fuente, minutos conservados (`chunks`), transcripción con tiempos, marcas, valoraciones y clips automáticos.
- `TRANSCRIPT.md`: la misma información en orden cronológico.
- Archivos `a###_######.ts`: el video original. `batch_start` indica dónde empieza cada archivo en el lote.

## Cómo elegir
1. Lee la transcripción completa y anota candidatos. Da prioridad a las marcas valoradas como «buen momento», sobre todo a las que el sistema no encontró.
2. Revisa la imagen de cada candidato, no solo el texto: un fallo, un gol o una reacción pueden no decirse en voz alta. Extrae fotogramas del archivo correspondiente con FFmpeg.
3. Acepta un momento solo si se entiende sin contexto previo, tiene un inicio claro y un remate, y dura entre 12 y 58 segundos. Evita cortes que crucen una reconexión.
4. Elimina duplicados y repeticiones del mismo tema. Mejor tres clips fuertes que diez flojos.

## Cómo terminar un borrador
`{m['draft_endpoint']}` con JSON `{{"start": segundos_del_lote, "end": segundos_del_lote, "title": "título corto y fiel"}}`.
El título aparece en pantalla al inicio (máximo 60 caracteres). No inventes lo que no ocurre en el video. El borrador aparece en **Revisión** de PeriodClips para aprobación humana.

Opcional en el mismo JSON:
- `"cuts": [[inicio, fin], ...]` en segundos del lote, en orden, para quitar tiempo muerto dentro de un mismo tramo sin reconexiones (`start`/`end` = primer inicio y último fin).
- `"framing": [...]` un valor por tramo: `"wide"` (todo el plano sobre fondo difuminado) o un número 0–1 con la posición horizontal de un recorte 9:16 a altura completa (0.5 = centro). Úsalo cuando una persona ocupa el centro y el plano ancho la deja pequeña.
- `"captions": [{{"start", "end", "text"}}]` en segundos del clip final, para corregir lo que la transcripción automática oyó mal. Sin este campo se transcribe solo. No subtitules lo que no se entiende.

## Informe
Para cada borrador: tiempo en el lote, por qué funciona, qué contexto incluye y cualquier duda. Para cada candidato descartado: el motivo.
"""
