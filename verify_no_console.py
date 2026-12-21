"""Prove that opening from the shortcut and starting a recording creates no
visible console window."""
import ctypes, json, subprocess, time, urllib.request
from ctypes import wintypes

import psutil

u = ctypes.windll.user32
WND = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
CONSOLES = {'ConsoleWindowClass', 'CASCADIA_HOSTING_WINDOW_CLASS', 'PseudoConsoleWindow'}
BASE = 'http://127.0.0.1:8765'


def windows():
    out = []

    def cb(h, _):
        if u.IsWindowVisible(h):
            t, c = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(h, t, 256)
            u.GetClassNameW(h, c, 256)
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if t.value:
                out.append((pid.value, c.value, t.value))
        return True

    u.EnumWindows(WND(cb), 0)
    return [w for w in out if w[1] in CONSOLES]


def api(path, payload=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(payload or {}).encode(),
                                 headers={'Content-Type': 'application/json'})
    return json.load(urllib.request.urlopen(req, timeout=30))


def launch():
    subprocess.run(['powershell', '-NoProfile', '-Command',
                    "Start-Process (Join-Path ([Environment]::GetFolderPath('Desktop')) 'PeriodClips.lnk')"],
                   capture_output=True)


base = windows()
print('consolas visibles antes:', base)
try:
    api('/api/status')
    print('la app ya estaba abierta')
except Exception:
    launch()
    for _ in range(20):
        time.sleep(2)
        try:
            api('/api/status')
            print('abierta desde el acceso directo')
            break
        except Exception:
            continue
    else:
        raise SystemExit('la app no arrancó')

st = api('/api/status')['session']
if st.get('status') in ('recording', 'connecting', 'reconnecting'):
    api('/api/stop/' + st['id'])
    time.sleep(4)
print('start:', api('/api/start', {'url': 'https://www.youtube.com/watch?v=DxgDeW-gIcU'})['session']['status'])
samples = []
for _ in range(8):
    time.sleep(4)
    live = api('/api/status')['session']
    ff = [p.pid for p in psutil.process_iter(['pid', 'name'])
          if (p.info.get('name') or '').lower() in ('ffmpeg.exe', 'yt-dlp.exe')]
    samples.append((live['status'], len(ff)))
print('estados/ffmpeg:', samples)
new = [w for w in windows() if w not in base]
print('consolas nuevas:', new)
st = api('/api/status')['session']
print('estado final:', st['status'], 'preview:', bool(st['preview']))
print('RESULTADO:', 'FALLA — ventana de consola visible' if new else 'OK — ninguna ventana de consola')
