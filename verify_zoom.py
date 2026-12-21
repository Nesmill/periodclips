"""Proves the speaker crop actually zooms: synthetic close-up from real frame."""
import json, subprocess, tempfile, shutil
from pathlib import Path
import cv2, reframe

src =Path(__import__('sys').argv[1])   # any recorded segment (.ts) with speech and a face
work = Path(tempfile.mkdtemp(prefix='reframe-close-'))
cap = cv2.VideoCapture(str(src)); cap.set(cv2.CAP_PROP_POS_MSEC, 2000); ok, frame = cap.read(); cap.release()
assert ok
h, w = frame.shape[:2]
det = cv2.FaceDetectorYN.create(str(reframe.MODEL), '', (960, int(h * 960 / w)), 0.55, 0.3, 5000)
_, faces = det.detect(cv2.resize(frame, (960, int(h * 960 / w))))
assert faces is not None and len(faces), 'no faces in fixture frame'
big = max(faces, key=lambda f: f[3])
x, y, fw, fh = [int(v * w / 960) for v in big[:4]]
print('face in source', x, y, fw, fh)
# Build a close-up plate: person's head/upper body enlarged to fill 1920x1080.
cx, cy = x + fw // 2, y + fh // 2
half_w, half_h = max(fw, 300), max(int(fh * 2.2), 420)
crop = frame[max(0, cy - half_h):cy + half_h, max(0, cx - half_w):cx + half_w]
plate = cv2.resize(crop, (1920, 1080))
plate_path = work / 'plate.png'; cv2.imwrite(str(plate_path), plate)
close = work / 'close.mp4'
subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-loop', '1', '-i', str(plate_path),
                '-f', 'lavfi', '-i', 'sine=frequency=300', '-t', '6', '-r', '25',
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(close)], check=True)
p = reframe.plan(close, 0, 6)
print('plan mode', p['mode'], 'source', p['width'], p['height'])
for s in p['segments']:
    print(' ', round(s['start'], 2), round(s['end'], 2), s['mode'], s['rect'])
ass = work / 'c.ass'; ass.write_text('[Script Info]\nScriptType: v4.00+\nPlayResX: 720\nPlayResY: 1280\n', encoding='utf-8')
graph, _ = reframe.ffmpeg_graph(p['segments'], ass.name)
out = work / 'out.mp4'
r = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(close),
                    '-filter_complex', graph, '-map', '[vout]', '-map', '0:a:0?',
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-c:a', 'aac', str(out)],
                   capture_output=True, text=True, cwd=work)
assert r.returncode == 0, r.stderr[-800:]
probe = json.loads(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=width,height,codec_type:format=duration', '-of', 'json', str(out)], capture_output=True, text=True).stdout)
print('output', probe)
subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-ss', '2', '-i', str(out), '-frames:v', '1', str(work / 'frame.png')], check=True)
print('FRAME', work / 'frame.png')
print('PLAN_JSON', json.dumps(p['segments']))
