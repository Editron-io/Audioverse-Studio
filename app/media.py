from __future__ import annotations
import json, os, re
from pathlib import Path
from .models import Clip
from .utils import ffmpeg_path, ffprobe_path, run_command


def probe(path: str) -> dict:
    code, out, err = run_command([
        ffprobe_path(), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path
    ])
    if code != 0:
        raise RuntimeError(err[-1200:])
    return json.loads(out)


def probe_clip(path: str) -> Clip:
    data = probe(path)
    fmt = data.get("format", {})
    duration_ms = int(round(float(fmt.get("duration", 0)) * 1000))
    width = height = 0; fps = 0.0
    for s in data.get("streams", []):
        if s.get("codec_type") == "video":
            width, height = int(s.get("width") or 0), int(s.get("height") or 0)
            rate = s.get("r_frame_rate", "0/1")
            try:
                a,b = map(int, rate.split('/')); fps = a/b if b else 0
            except Exception: pass
            break
    return Clip(path=path, name=Path(path).name, duration_ms=duration_ms, width=width, height=height, fps=fps)


def media_duration_ms(path: str) -> int:
    return probe_clip(path).duration_ms


def extract_audio(path: str, out: str):
    code, _, err = run_command([ffmpeg_path(), "-y", "-i", path, "-vn", "-c:a", "aac", "-b:a", "192k", out])
    if code: raise RuntimeError(err[-1500:])


def import_document(path: str) -> str:
    ext = Path(path).suffix.lower()
    if ext in {".txt", ".md", ".csv", ".rtf"}:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    if ext == ".pdf":
        try:
            import pdfplumber
            with pdfplumber.open(path) as pdf:
                return "\n\n".join((p.extract_text() or "") for p in pdf.pages)
        except Exception as e:
            raise RuntimeError(f"Could not read PDF: {e}")
    if ext == ".docx":
        try:
            from docx import Document
            doc = Document(path)
            return "\n\n".join(p.text for p in doc.paragraphs)
        except Exception as e:
            raise RuntimeError(f"Could not read DOCX: {e}")
    raise RuntimeError("Supported text sources: TXT, MD, CSV, RTF, PDF and DOCX.")
