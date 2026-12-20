from __future__ import annotations
import json, os, subprocess, sys
from pathlib import Path
from typing import Any


def run_command(args, timeout=None):
    p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def ffprobe_path() -> str:
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).parent / ("ffprobe.exe" if os.name == "nt" else "ffprobe"))
        candidates.append(Path(sys._MEIPASS) / ("ffprobe.exe" if os.name == "nt" else "ffprobe"))
    candidates.append(Path("ffprobe"))
    for c in candidates:
        if c.name == "ffprobe" or c.exists():
            return str(c)
    return "ffprobe"


def ffmpeg_path() -> str:
    # Packaged executable keeps ffmpeg in the application root; dev builds use PATH.
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).parent / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"))
        candidates.append(Path(sys._MEIPASS) / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"))
    candidates.append(Path("ffmpeg"))
    for c in candidates:
        if c.name == "ffmpeg" or c.exists():
            return str(c)
    return "ffmpeg"


def atomic_json_save(path: Path, data: Any):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def ms_to_time(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{milli:03d}"


def srt_time(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{milli:03d}"
