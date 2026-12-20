from __future__ import annotations
from pathlib import Path
from .config import LIBRARY_FILE
from .models import Clip
from .utils import atomic_json_save, load_json
from .media import probe_clip

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts"}

class ClipLibrary:
    def __init__(self):
        self.clips = [Clip(**x) for x in load_json(LIBRARY_FILE, []) if Path(x.get("path", "")).exists()]

    def save(self): atomic_json_save(LIBRARY_FILE, [c.to_dict() for c in self.clips])

    def add_files(self, paths):
        existing = {str(Path(c.path).resolve()).lower() for c in self.clips}
        added=[]
        for p in paths:
            p=str(Path(p).resolve())
            if Path(p).suffix.lower() not in VIDEO_EXTS or p.lower() in existing: continue
            clip=probe_clip(p); self.clips.append(clip); added.append(clip)
        self.save(); return added

    def remove(self, clip):
        self.clips=[c for c in self.clips if c.path != clip.path]; self.save()
