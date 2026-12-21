"""Run child processes without flashing console windows on Windows.

The app launches from pythonw (no console), so every console child — yt-dlp,
ffmpeg, ffprobe — would otherwise allocate its own visible window and keep it
open for the life of the process.
"""
import os
import subprocess

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0


def run(args, **kwargs):
    kwargs.setdefault('creationflags', NO_WINDOW)
    return subprocess.run(args, **kwargs)


def popen(args, **kwargs):
    kwargs.setdefault('creationflags', NO_WINDOW)
    return subprocess.Popen(args, **kwargs)
