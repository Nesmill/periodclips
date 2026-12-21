"""Prove that no console window is created by the app or its children.

Enumerates visible top-level windows and their class names, so a console window
(class ConsoleWindowClass) or cmd shell shows up explicitly instead of relying on
the user noticing it.
"""
import ctypes, json, subprocess, sys, time, urllib.request
from ctypes import wintypes

user32 = ctypes.windll.user32
EnumWindows = user32.EnumWindows
GetClassName = user32.GetClassNameW
GetWindowText = user32.GetWindowTextW
IsWindowVisible = user32.IsWindowVisible
GetWindowThreadProcessId = user32.GetWindowThreadProcessId

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
CONSOLES = {'ConsoleWindowClass', 'PseudoConsoleWindow', 'CASCADIA_HOSTING_WINDOW_CLASS'}


def visible_windows():
    found = []

    def cb(hwnd, _):
        if IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            cls = ctypes.create_unicode_buffer(256)
            GetWindowText(hwnd, buf, 256)
            GetClassName(hwnd, cls, 256)
            pid = wintypes.DWORD()
            GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if buf.value:
                found.append({'pid': pid.value, 'title': buf.value, 'cls': cls.value})
        return True

    EnumWindows(WNDENUMPROC(cb), 0)
    return found


def consoles(windows):
    return [w for w in windows if w['cls'] in CONSOLES]


def studio_pids():
    out = subprocess.run(['powershell', '-NoProfile', '-Command',
                          "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*studio.py*' -and $_.Name -like 'python*' } | Select-Object -ExpandProperty ProcessId"],
                         capture_output=True, text=True).stdout
    return {int(x) for x in out.split() if x.strip().isdigit()}


def main():
    base = consoles(visible_windows())
    print('consolas visibles antes:', json.dumps(base, ensure_ascii=False))
    pids = studio_pids()
    print('procesos de la app:', sorted(pids))
    print('consolas de la app:', [w for w in base if w['pid'] in pids])
    body = json.dumps({'url': 'https://www.youtube.com/watch?v=DxgDeW-gIcU'}).encode()
    req = urllib.request.Request('http://127.0.0.1:8765/api/start', data=body, headers={'Content-Type': 'application/json'})
    print('start:', json.load(urllib.request.urlopen(req, timeout=20)).get('session', {}).get('status'))
    time.sleep(25)
    after = consoles(visible_windows())
    new = [w for w in after if w not in base]
    print('consolas nuevas tras grabar:', json.dumps(new, ensure_ascii=False))
    st = json.load(urllib.request.urlopen('http://127.0.0.1:8765/api/status', timeout=10))['session']
    print('estado:', st['status'], 'preview:', bool(st['preview']))
    bad = [w for w in new if w['cls'] in CONSOLES]
    print('RESULTADO:', 'FALLA — ventana de consola visible' if bad else 'OK — ninguna ventana de consola')


if __name__ == '__main__':
    main()
