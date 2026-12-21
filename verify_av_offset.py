"""Reproduce YouTube's split timelines and prove the capture keeps A/V in sync.

The audio source starts at 2.0 s of media time while the video starts at 0, which
is what yt-dlp returns for separate HLS renditions. A naive mux plays the sound
2 s early; capture_command must compensate.
"""
import tempfile
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autoclips  # noqa: E402
import measure_sync  # noqa: E402

WORK = (Path(tempfile.gettempdir()) / 'sync_case')
WORK.mkdir(parents=True, exist_ok=True)
FPS, SR, DUR = 25, 8000, 20
EVENTS = [0.7, 2.3, 3.1, 5.9, 7.4, 9.2, 10.6, 12.9, 14.2, 16.8, 18.4]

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

(WORK / 'v.raw').write_bytes(frames.tobytes())
(WORK / 'a.raw').write_bytes(audio.tobytes())

video = WORK / 'video_src.mp4'
sound = WORK / 'audio_src.m4a'
subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray',
                '-s', '64x36', '-r', str(FPS), '-i', str(WORK / 'v.raw'),
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-g', '50', str(video)], check=True)
subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'f32le', '-ar', str(SR), '-ac', '1',
                '-i', str(WORK / 'a.raw'), '-c:a', 'aac', '-output_ts_offset', '2.0', str(sound)], check=True)

for label, audio_path in (('video', video), ('audio', sound)):
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=start_time',
                          '-of', 'default=nw=1:nk=1', str(audio_path)], capture_output=True, text=True).stdout.strip()
    print(f'{label} start_time={out}')

print('offset detectado:', autoclips.av_offset([str(video), str(sound)]))

for label, offset in (('sin corrección', 0.0), ('con corrección', None)):
    folder = WORK / label.replace(' ', '_')
    folder.mkdir(exist_ok=True)
    for f in folder.glob('*'):
        f.unlink()
    cmd = autoclips.capture_command([str(video), str(sound)], folder, 0, offset=offset)
    subprocess.run(cmd, cwd=str(folder), capture_output=True, timeout=180)
    chunks = sorted(folder.glob('a000_*.ts'))
    if not chunks:
        print(label, 'sin segmentos'); continue
    result = measure_sync.measure(str(chunks[0]))
    print(f'{label}: {result}')
