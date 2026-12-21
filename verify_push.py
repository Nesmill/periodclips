"""Proof that a speaking shot now pushes in over its duration."""
import json, subprocess, tempfile
from pathlib import Path
import cv2, reframe

src =Path(__import__('sys').argv[1])   # any recorded segment (.ts) with speech and a face
work = Path(tempfile.mkdtemp(prefix='push-in-'))
cap = cv2.VideoCapture(str(src)); cap.set(cv2.CAP_PROP_POS_MSEC, 2000); ok, frame = cap.read(); cap.release()
h, w = frame.shape[:2]
det = cv2.FaceDetectorYN.create(str(reframe.MODEL), '', (960, int(h * 960 / w)), 0.55, 0.3, 5000)
_, faces = det.detect(cv2.resize(frame, (960, int(h * 960 / w))))
big = max(faces, key=lambda f: f[3]); x, y, fw, fh = [int(v * w / 960) for v in big[:4]]
cx, cy = x + fw // 2, y + fh // 2
half_w, half_h = max(fw, 300), max(int(fh * 2.2), 420)
plate = cv2.resize(frame[max(0, cy - half_h):cy + half_h, max(0, cx - half_w):cx + half_w], (1920, 1080))
cv2.imwrite(str(work / 'plate.png'), plate)
close = work / 'close.mp4'
subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-loop', '1', '-i', str(work / 'plate.png'),
                '-f', 'lavfi', '-i', 'sine=frequency=300', '-t', '7', '-r', '30', '-c:v', 'libx264',
                '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(close)], check=True)
p = reframe.plan(close, 0, 7)
print('shots', [(round(s['start'], 1), round(s['end'], 1), s['mode'], s['zoom']) for s in p['segments']])
(work / 'c.ass').write_text('[Script Info]\nScriptType: v4.00+\nPlayResX: 720\nPlayResY: 1280\n', encoding='utf-8')
graph, _ = reframe.ffmpeg_graph(p['segments'], 'c.ass', fps=30)
out = work / 'out.mp4'
r = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(close), '-filter_complex', graph,
                    '-map', '[vout]', '-map', '0:a:0?', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-c:a', 'aac', str(out)],
                   capture_output=True, text=True, cwd=work)
assert r.returncode == 0, r.stderr[-800:]
probe = json.loads(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=codec_type,width,height', '-of', 'json', str(out)], capture_output=True, text=True).stdout)
print('output', probe['format']['duration'], probe['streams'])
for label, t in (('first', 0.1), ('last', 6.8)):
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-ss', str(t), '-i', str(out), '-frames:v', '1', str(work / f'{label}.png')], check=True)
print('FRAMES', work / 'first.png', work / 'last.png')
print('ZOOM', json.dumps([s.get('zoom') for s in p['segments']]))
