"""Measure the audio/video offset of a file by correlating loudness with motion.

Both signals are reduced to 25 Hz envelopes: audio RMS and frame-to-frame
difference. The lag that maximises their correlation is the A/V skew.
Positive lag = audio is AHEAD of the picture (the symptom reported).
"""
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

SR = 8000
FPS = 25


def audio_env(path, duration):
    p = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-vn', '-ac', '1', '-ar', str(SR),
                        '-af', 'aresample=async=1:first_pts=0', '-f', 'f32le', '-'], capture_output=True)
    a = np.frombuffer(p.stdout, dtype=np.float32)
    if a.size == 0:
        return np.zeros(FPS * 2, dtype=np.float32)
    win = SR // FPS
    n = min(len(a) // win, int(duration * FPS))
    return np.abs(a[:n * win]).reshape(n, win).mean(axis=1)


def motion_env(path, duration, width=64, height=36):
    p = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-an', '-vf',
                        f'fps={FPS},scale={width}:{height},format=gray', '-f', 'rawvideo', '-'],
                       capture_output=True)
    frame = width * height
    frames = len(p.stdout) // frame
    if frames < 3:
        return np.zeros(FPS * 2, dtype=np.float32)
    v = np.frombuffer(p.stdout[:frames * frame], dtype=np.uint8).reshape(frames, frame).astype(np.float32)
    d = np.abs(np.diff(v, axis=0)).mean(axis=1)
    return d


def measure(path, max_lag=2.0):
    dur = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                '-of', 'default=nw=1:nk=1', str(path)],
                               capture_output=True, text=True).stdout.strip() or 30)
    a = audio_env(path, dur)
    m = motion_env(path, dur)
    n = min(len(a), len(m))
    a, m = a[:n], m[:n]
    if n < FPS * 3:
        return None
    a = (a - a.mean()) / (a.std() + 1e-9)
    m = (m - m.mean()) / (m.std() + 1e-9)
    lim = int(max_lag * FPS)
    best, best_lag = -9e9, 0
    for lag in range(-lim, lim + 1):
        if lag >= 0:          # audio shifted later than motion
            x, y = a[lag:], m[:n - lag] if lag else m
        else:
            x, y = a[:n + lag], m[-lag:]
        if len(x) < FPS * 2:
            continue
        c = float(np.dot(x, y) / len(x))
        if c > best:
            best, best_lag = c, lag
    return {'seconds': round(best_lag / FPS, 3), 'ms': int(round(best_lag / FPS * 1000)),
            'score': round(best, 3), 'samples': n}


if __name__ == '__main__':
    for p in sys.argv[1:]:
        print(p, measure(p))
