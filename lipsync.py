"""Estimate the audio/video offset of a live stream from its content.

Manifests lie: the two HLS playlists can report the same media sequence and the
same PROGRAM-DATE-TIME while their packet timestamps differ, and the gap is not
constant between connections. What actually matters is mouth movement versus
speech, so this measures a face-cropped motion envelope against a speech-band
audio envelope and returns the lag that lines them up.
"""
import subprocess
from pathlib import Path

import cv2
import numpy as np

import proc

FPS = 25
SR = 8000
FACE_MODEL = Path(__file__).resolve().parent / 'models' / 'face_detection_yunet_2023mar.onnx'


def audio_env(path):
    p = proc.run(['ffmpeg', '-v', 'error', '-i', str(path), '-vn', '-ac', '1', '-ar', str(SR),
                        '-af', 'highpass=f=120,lowpass=f=3800,aresample=async=1:first_pts=0',
                        '-f', 'f32le', '-'], capture_output=True)
    a = np.frombuffer(p.stdout, dtype=np.float32)
    if a.size == 0:
        return np.zeros(FPS * 2, dtype=np.float32)
    win = SR // FPS
    n = len(a) // win
    return np.abs(a[:n * win]).reshape(n, win).mean(axis=1)


def motion_env(path):
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS) or FPS
    detector = None
    if FACE_MODEL.exists():
        try:
            detector = cv2.FaceDetectorYN.create(str(FACE_MODEL), '', (320, 320), 0.6, 0.3, 5000)
        except Exception:
            detector = None
    prev = None
    buckets = {}
    idx = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        h, w = frame.shape[:2]
        box = None
        small = cv2.resize(frame, (320, 320))
        if detector is not None:
            detector.setInputSize((320, 320))
            _, faces = detector.detect(small)
            if faces is not None and len(faces):
                best = max(faces, key=lambda f: f[2] * f[3])
                x, y, fw, fh = best[:4]
                box = (int(x / 320 * w), int(y / 320 * h), int(fw / 320 * w), int(fh / 320 * h))
        if box is None:
            box = (int(w * 0.3), int(h * 0.15), int(w * 0.4), int(h * 0.5))
        mx, my = box[0], box[1] + int(box[3] * 0.5)
        mw, mh = box[2], max(4, int(box[3] * 0.5))
        mouth = cv2.cvtColor(frame[my:my + mh, mx:mx + mw], cv2.COLOR_BGR2GRAY)
        mouth = cv2.resize(mouth, (64, 32)).astype(np.float32)
        if prev is not None:
            # Video runs at 30/60 fps; fold frames into 25 Hz buckets so the two
            # envelopes share a time base.
            bucket = int(idx / fps * FPS)
            buckets.setdefault(bucket, []).append(float(np.abs(mouth - prev).mean()))
        prev = mouth
        idx += 1
    cap.release()
    if not buckets:
        return np.zeros(FPS * 2, dtype=np.float32)
    last = max(buckets)
    return np.array([float(np.mean(buckets.get(i, [0.0]))) for i in range(last + 1)], dtype=np.float32)


def estimate(video_path, audio_path, max_lag=2.5):
    a = audio_env(audio_path)
    m = motion_env(video_path)
    n = min(len(a), len(m))
    if n < FPS * 4:
        return None
    a, m = a[:n], m[:n]
    a = (a - a.mean()) / (a.std() + 1e-9)
    m = (m - m.mean()) / (m.std() + 1e-9)
    lim = int(max_lag * FPS)
    best, best_lag, curve = -9e9, 0, []
    for lag in range(-lim, lim + 1):
        x, y = (a[lag:], m[:n - lag]) if lag > 0 else (a[:n + lag], m[-lag:])
        if len(x) < FPS * 2:
            continue
        c = float(np.dot(x, y) / len(x))
        curve.append((c, lag))
        if c > best:
            best, best_lag = c, lag
    return {'seconds': round(best_lag / FPS, 2), 'score': round(best, 3), 'samples': n}


if __name__ == '__main__':
    import sys
    for i in range(0, len(sys.argv) - 1, 2):
        print(sys.argv[i], estimate(sys.argv[i], sys.argv[i + 1]))
