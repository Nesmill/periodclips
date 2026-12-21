"""End-to-end proof over HTTP with split HLS playlists, like YouTube's.

Serves two local playlists: the picture window starts at broadcast 0 s, the sound
window starts at 2 s (one segment later). capture_command must detect that via the
playlist start times and delay the audio so the result stays in sync.
"""
import tempfile
import functools
import http.server
import socket
import socketserver
import subprocess
import sys
import threading
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autoclips  # noqa: E402
import measure_sync  # noqa: E402

WORK = (Path(tempfile.gettempdir()) / 'sync_http')
WORK.mkdir(parents=True, exist_ok=True)
for f in WORK.glob('*'):
    f.unlink()
FPS, SR, DUR = 25, 8000, 20
EVENTS = [0.7, 2.3, 3.1, 5.9, 7.4, 9.2, 10.6, 12.9, 14.2, 16.8, 18.4]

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
(WORK / 'a.raw').write_bytes(audio.tobytes())

subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y',
                '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', '64x36', '-r', str(FPS), '-i', str(WORK / 'v.raw'),
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-g', str(FPS * 2), '-keyint_min', str(FPS * 2),
                '-sc_threshold', '0', '-f', 'hls', '-hls_time', '2', '-hls_list_size', '0',
                '-hls_segment_filename', str(WORK / 'vseg%03d.ts'), str(WORK / 'video.m3u8')], check=True)
subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y',
                '-f', 'f32le', '-ar', str(SR), '-ac', '1', '-i', str(WORK / 'a.raw'),
                '-c:a', 'aac', '-f', 'hls', '-hls_time', '2', '-hls_list_size', '0',
                '-hls_segment_filename', str(WORK / 'aseg%03d.ts'), str(WORK / 'audio.m3u8')], check=True)

# Drop the first audio segment from the playlist: its window now starts 2 s later.
lines = (WORK / 'audio.m3u8').read_text().splitlines()
out, skip = [], False
for line in lines:
    if line.startswith('#EXTINF'):
        skip = not skip if False else skip
    out.append(line)
kept, dropped = [], 0
for i, line in enumerate(lines):
    if line.strip().endswith('aseg000.ts'):
        continue
    kept.append(line)
kept = [l for l in kept if not l.strip().endswith('aseg000.ts')]
# remove one EXTINF + the segment it described
clean, waiting = [], False
for line in lines:
    if line.startswith('#EXTINF'):
        waiting = True
        pending = line
        continue
    if waiting and line.strip().endswith('aseg000.ts'):
        waiting = False
        continue
    if waiting:
        clean.append(pending)
        waiting = False
    clean.append(line)
(WORK / 'audio.m3u8').write_text('\n'.join(clean) + '\n')

port = 8731
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(WORK))
socketserver.TCPServer.allow_reuse_address = True
httpd = socketserver.TCPServer(('127.0.0.1', port), handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()

video_url = f'http://127.0.0.1:{port}/video.m3u8'
audio_url = f'http://127.0.0.1:{port}/audio.m3u8'
print('start video', autoclips.source_start(video_url), 'audio', autoclips.source_start(audio_url))
offset = autoclips.av_offset([video_url, audio_url])
print('offset detectado:', offset)

folder = WORK / 'out'
folder.mkdir(exist_ok=True)
for f in folder.glob('*'):
    f.unlink()
cmd = autoclips.capture_command([video_url, audio_url], folder, 0, offset=None)
subprocess.run(cmd, cwd=str(folder), capture_output=True, timeout=180)
chunks = sorted(folder.glob('a000_*.ts'))
print('resultado:', measure_sync.measure(str(chunks[0])) if chunks else 'sin segmentos')
httpd.shutdown()
