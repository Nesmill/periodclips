"""Compare audio offsets -2/0/+2 s on the same live stream and see which measures
closest to zero. Uses fresh URLs per capture so the links stay valid."""
import tempfile
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autoclips  # noqa: E402
import measure_sync  # noqa: E402

WORK = (Path(tempfile.gettempdir()) / 'offset_test')
WORK.mkdir(parents=True, exist_ok=True)
URL = 'https://www.youtube.com/watch?v=qSyo5d-dVzA'
FF = shutil.which('ffmpeg')


def urls():
    out = subprocess.run(['yt-dlp', '--no-playlist', '-f',
                          'bestvideo[vcodec^=avc1][protocol^=m3u8]+bestaudio[protocol^=m3u8]/best',
                          '--dump-single-json', URL], capture_output=True, text=True).stdout
    j = json.loads(out)
    return [f['url'] for f in j.get('requested_formats', [j])]


for label, offset in (('off0', 0.0), ('off2', 2.0)):
    folder = WORK / label
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir()
    u = urls()
    measured = autoclips.av_offset(u)
    cmd = autoclips.capture_command(u, folder, 0, offset=offset)
    p = subprocess.Popen(cmd, cwd=str(folder), stdin=subprocess.PIPE,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(50)
    try:
        p.stdin.write(b'q\n')
        p.stdin.flush()
    except Exception:
        pass
    p.wait(timeout=25)
    chunks = sorted(folder.glob('a000_*.ts'))
    result = measure_sync.measure(str(chunks[0])) if chunks else None
    print(f'{label}: medido={measured} resultado={result}')
