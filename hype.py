"""Find the moments where something actually happens, from the audio itself.

Viral short-form lives on spikes: a scream, a laugh, a hype drop, a slam. Those
are measurable — loudness jumping above the local baseline plus spectral change —
so the picker can cut around real peaks instead of trusting keywords alone.
"""
import math
import shutil
import subprocess

import numpy as np

import proc

SR = 16000
HOP = 0.1          # 10 envelopes per second


def envelope(path, start=0.0, duration=None):
    """Per-0.1 s loudness (dBFS) and spectral flux of one media file."""
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        return np.zeros(2, dtype=np.float32), np.zeros(2, dtype=np.float32)
    cmd = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-ss', f'{start:.3f}']
    if duration:
        cmd += ['-t', f'{duration:.3f}']
    cmd += ['-i', str(path), '-vn', '-ac', '1', '-ar', str(SR), '-f', 's16le', '-']
    p = proc.run(cmd, capture_output=True, timeout=300)
    raw = np.frombuffer(p.stdout, dtype=np.int16)
    if raw.size < SR // 10:
        return np.zeros(2, dtype=np.float32), np.zeros(2, dtype=np.float32)
    win = int(SR * HOP)
    n = raw.size // win
    x = raw[:n * win].astype(np.float32).reshape(n, win) / 32768.0
    rms = np.sqrt(np.mean(x ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-9)
    # Spectral flux on the same hop, so a scream (broadband) beats a steady tone.
    spec = np.abs(np.fft.rfft(x * np.hanning(win), axis=1)) + 1e-9
    flux = np.zeros(n, dtype=np.float32)
    if n > 1:
        diff = np.diff(spec, axis=0)
        flux[1:] = np.mean(np.clip(diff, 0, None), axis=1) / (np.mean(spec, axis=1)[1:] + 1e-9)
    return db.astype(np.float32), flux.astype(np.float32)


def _rolling_median(a, window=300):
    """Median over a ~30 s window, so a long loud section does not hide spikes."""
    if a.size == 0:
        return a
    w = max(5, min(window, a.size))
    pad = w // 2
    padded = np.pad(a, (pad, pad), mode='edge')
    return np.array([np.median(padded[i:i + w]) for i in range(a.size)], dtype=np.float32)


def hype_curve(db, flux):
    """0..1 excitement score per hop: loudness above the local floor + change."""
    if db.size == 0:
        return np.zeros(0, dtype=np.float32)
    base = _rolling_median(db)
    above = np.clip((db - base) / 18.0, 0, 1.2)          # +18 dB over the local floor = max
    change = np.clip(flux / (np.percentile(flux, 90) + 1e-9), 0, 1.0)
    smooth = np.convolve(above, np.ones(5) / 5, mode='same')
    return np.clip(0.78 * smooth + 0.32 * change, 0, 1.0)


def peaks(path, start=0.0, duration=None, min_gap=6.0, limit=8, floor=0.42):
    """Times (seconds into the file, offset by `start`) worth cutting around."""
    db, flux = envelope(path, start, duration)
    curve = hype_curve(db, flux)
    if curve.size < 5:
        return []
    order = np.argsort(curve)[::-1]
    picked = []
    for idx in order:
        if float(curve[idx]) < floor:
            break
        t = float(idx) * HOP
        if all(abs(t - p['t']) >= min_gap for p in picked):
            picked.append({'t': t, 'score': round(float(curve[idx]), 3)})
        if len(picked) >= limit:
            break
    return sorted(picked, key=lambda p: p['t'])


def window_around(t, duration, lead=7.0, tail=5.0, shortest=12.0, longest=34.0):
    """One clip window centred on a peak, kept inside the file."""
    start = max(0.0, t - lead)
    end = min(duration, max(t + tail, start + shortest))
    if end - start > longest:
        start = max(0.0, end - longest)
    return {'start': round(start, 2), 'end': round(end, 2), 'peak': round(t, 2)}


def score_window(curve, start, end, hook_seconds=3.0, *, origin=0.0):
    """Score an edit-window range using a curve starting at `origin`."""
    start, end = start-origin, end-origin
    def index(t):
        return max(0, min(curve.size, math.ceil(t / HOP - 1e-8)))
    a, b = index(start), index(end)
    seg = curve[a:b]
    if seg.size == 0:
        return {'peak': 0.0, 'hook': 0.0, 'mean': 0.0}
    hook = curve[a:min(b,index(start + hook_seconds))]
    return {'peak': round(float(seg.max()), 3),
            'hook': round(float(hook.max()) if hook.size else 0.0, 3),
            'mean': round(float(seg.mean()), 3)}
