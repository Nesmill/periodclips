"""What is happening in this minute: conflict, laughter, a reveal, a question.

Local heuristics on the transcript plus cheap audio features. It labels a clip
so the system (and the editor) know what kind of moment it is — not a claim that
the moment will perform on a platform.
"""
import json, re, shutil, subprocess
import proc

CONFLICT = ['no es verdad', 'mentira', 'tu dijiste', 'no me digas', 'callate', 'deja eso',
            'que tu dices', 'problema', 'pelea', 'coño', 'carajo', 'me estas', 'no joda',
            'por que tu', 'tu me', 'respeta', 'basta']
REVEAL = ['te voy a decir', 'nadie sabe', 'secreto', 'por primera vez', 'les voy a contar',
          'la verdad es', 'resulta que', 'les tengo', 'van a ver', 'no te imaginas']
LAUGH = ['jaja', 'jeje', 'risas', 'se rie', 'muerto de risa', '😂']


def _norm(s):
    s = s.lower()
    s = re.sub(r'[áàä]', 'a', s); s = re.sub(r'[éèë]', 'e', s)
    s = re.sub(r'[íìï]', 'i', s); s = re.sub(r'[óòö]', 'o', s); s = re.sub(r'[úùü]', 'u', s)
    return s


def _count(text, cues):
    return sum(1 for c in cues if c in text)


def audio_features(path, start, duration, sr=16000):
    """RMS / peak / zero-crossing / spectral flux + flatness, without extra deps."""
    import numpy as np
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        return {'rms_db': -30.0, 'peak_db': -12.0, 'zcr': 0.05, 'flux': 0.2, 'flat': [1.0, 1.0]}
    p = proc.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-ss', str(start), '-t', str(duration),
                        '-i', str(path), '-vn', '-ac', '1', '-ar', str(sr), '-f', 's16le', '-'],
                       capture_output=True, timeout=180)
    if not p.stdout:
        return {'rms_db': -30.0, 'peak_db': -12.0, 'zcr': 0.05, 'flux': 0.2, 'flat': [1.0, 1.0]}
    x = np.frombuffer(p.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(x ** 2)) + 1e-9)
    peak = float(np.max(np.abs(x)) + 1e-9)
    zcr = float(np.mean(np.abs(np.diff(np.sign(x))) > 0))
    win, hop = 1024, 512
    frames = [x[i:i + win] for i in range(0, max(0, len(x) - win), hop)][:600]
    flux, flat = [], []
    prev = None
    for fr in frames:
        mag = np.abs(np.fft.rfft(fr * np.hanning(len(fr)))) + 1e-9
        if prev is not None:
            d = np.diff(mag)
            flux.append(float(np.mean(np.clip(d, 0, None)) / (np.mean(mag) + 1e-9)))
        prev = mag
        flat.append(float(np.exp(np.mean(np.log(mag))) / np.mean(mag)))
    return {'rms_db': 20 * np.log10(rms), 'peak_db': 20 * np.log10(peak), 'zcr': zcr,
            'flux': float(np.mean(flux)) if flux else 0.2,
            'flat': [round(f, 3) for f in flat[:4]] or [1.0]}


def classify(speech, feats):
    text = _norm(' '.join(s['text'] for s in speech))
    energy = float(max(0.0, min(1.0, (float(feats.get('rms_db', -30)) + 40) / 30)))   # -40 dB → 0, -10 dB → 1
    loud = float(max(0.0, min(1.0, (float(feats.get('peak_db', -12)) + 20) / 18)))
    flux = float(max(0.0, min(1.0, float(feats.get('flux', 0.2)) / 1.2)))
    laugh_hits, conflict_hits = _count(text, LAUGH), _count(text, CONFLICT)
    reveal_hits = _count(text, REVEAL)
    exclaim = text.count('!')
    question = text.count('?')

    scores = {
        'risa': min(1.0, 0.75 * bool(laugh_hits) + 0.25 * energy),
        'pelea': min(1.0, 0.42 * min(1, conflict_hits / 2) + 0.22 * min(1, exclaim / 2)
                     + 0.22 * energy + 0.14 * flux),
        'revelacion': min(1.0, 0.55 * min(1, reveal_hits / 2) + 0.25 * energy + 0.20 * loud),
        'pregunta': min(0.6, 0.35 * bool(question) + 0.15 * energy + 0.10 * loud),
        'calma': max(0.0, 0.55 * (1 - energy) + 0.25 * (1 - flux) + 0.2 * (1 if not question else 0)),
    }
    order = ['pelea', 'risa', 'revelacion', 'pregunta', 'calma']
    dominant = max(order, key=lambda k: (scores[k], -order.index(k)))
    worth = dominant in ('pelea', 'risa', 'revelacion') and scores[dominant] >= 0.45
    return {'dominant': dominant, 'scores': {k: round(float(v), 3) for k, v in scores.items()},
            'worth_clipping': bool(worth), 'features': {k: (round(float(v), 3) if isinstance(v, (int, float)) else v)
                                                        for k, v in feats.items() if k != 'flat'}}


LABEL = {'pelea': 'Pelea', 'risa': 'Risa', 'revelacion': 'Revelación', 'pregunta': 'Pregunta', 'calma': 'Tranquilo'}
