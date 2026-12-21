"""Prove the audio-delay correction: sources where the sound window starts 2 s
after the picture window (exactly what YouTube's separate HLS renditions do)."""
import tempfile
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autoclips  # noqa: E402
import measure_sync  # noqa: E402

WORK = (Path(tempfile.gettempdir()) / 'sync_case2')
WORK.mkdir(parents=True, exist_ok=True)
FPS, SR, DUR, LAG = 25, 8000, 22, 2.0
EVENTS = [0.7, 2.3, 3.1, 5.9, 7.4, 9.2, 10.6, 12.9, 14.2, 16.8, 18.4, 20.3]

frames = np.zeros((DUR * FPS, 36, 64), dtype=np.uint8)
for t in EVENTS:
    for k in range(2):
        i = int(t * FPS) + k
        if i < len(frames):
            frames[i, :, :] = 255
(WORK / 'v.raw').write_bytes(frames.tobytes())

audio = np.zeros(int(SR * DUR), dtype=np.float32)
burst = (0.8 * np.sin(2 * np.pi * 880 * np.arange(int(SR * 0.05)) / SR)).astype(np.float32)
for t in EVENTS:
    i = int(t * SR)
    audio[i:i + len(burst)] += burst
audio = audio[int(LAG * SR):]
(WORK / 'a.raw').write_bytes(audio.tobytes())

video, sound = WORK / 'video_src.mp4', WORK / 'audio_src.m4a'
subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray',
                '-s', '64x36', '-r', str(FPS), '-i', str(WORK / 'v.raw'),
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-g', '50', str(video)], check=True)
subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'f32le', '-ar', str(SR), '-ac', '1',
                '-i', str(WORK / 'a.raw'), '-c:a', 'aac', str(sound)], check=True)

v_text = '#EXTM3U\n#EXT-X-PROGRAM-DATE-TIME:2026-11-18T15:24:18.179+00:00\n'
a_text = '#EXTM3U\n#EXT-X-PROGRAM-DATE-TIME:2026-11-18T15:24:20.179+00:00\n'
print('PDT audio - video:', round(autoclips._pdtime(a_text) - autoclips._pdtime(v_text), 3), 's')

for label, offset in (('sin_correccion', 0.0), ('con_correccion', 2.0)):
    folder = WORK / label
    folder.mkdir(exist_ok=True)
    for f in folder.glob('*'):
        f.unlink()
    cmd = autoclips.capture_command([str(video), str(sound)], folder, 0, offset=offset)
    subprocess.run(cmd, cwd=str(folder), capture_output=True, timeout=180)
    chunks = sorted(folder.glob('a000_*.ts'))
    print(label + ':', measure_sync.measure(str(chunks[0])) if chunks else 'sin segmentos')
