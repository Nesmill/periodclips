"""Build a non-periodic A/V test clip (flashes + beeps) and validate measure_sync."""
import tempfile
import subprocess
from pathlib import Path

import numpy as np

WORK = (Path(tempfile.gettempdir()))
FPS, SR, DUR = 25, 8000, 12
EVENTS = [0.7, 2.3, 3.1, 5.9, 7.4, 9.2, 10.6]

audio = np.zeros(int(SR * DUR), dtype=np.float32)
burst = (0.8 * np.sin(2 * np.pi * 880 * np.arange(int(SR * 0.05)) / SR)).astype(np.float32)
for t in EVENTS:
    i = int(t * SR)
    audio[i:i + len(burst)] += burst

frames = np.zeros((DUR * FPS, 36, 64), dtype=np.uint8)
for t in EVENTS:
    for k in range(2):
        i = int(t * FPS) + k
        if i < len(frames):
            frames[i, :, :] = 255

video_raw = WORK / 'sync_video.raw'
video_raw.write_bytes(frames.tobytes())
audio_raw = WORK / 'sync_audio.raw'
audio_raw.write_bytes(audio.tobytes())

ref = WORK / 'sync_ref2.mp4'
subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y',
                '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', '64x36', '-r', str(FPS), '-i', str(video_raw),
                '-f', 'f32le', '-ar', str(SR), '-ac', '1', '-i', str(audio_raw),
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(ref)], check=True)

for name, off in (('ahead', -0.5), ('late', 0.5)):
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(ref),
                    '-itsoffset', str(off), '-i', str(ref), '-map', '0:v', '-map', '1:a',
                    '-c', 'copy', str(WORK / f'sync_{name}2.mp4')], check=True)

import measure_sync as ms
for p in (ref, WORK / 'sync_ahead2.mp4', WORK / 'sync_late2.mp4'):
    print(p.name, ms.measure(str(p)))
