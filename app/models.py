from dataclasses import dataclass, asdict
from pathlib import Path

@dataclass
class Clip:
    path: str
    name: str
    duration_ms: int = 0
    width: int = 0
    height: int = 0
    fps: float = 0.0

    def to_dict(self): return asdict(self)

@dataclass
class TimelineItem:
    path: str
    name: str
    in_ms: int = 0
    out_ms: int = 0
    source_duration_ms: int = 0
    repeat: bool = False
    repeat_count: int = 0

    @property
    def duration_ms(self):
        return max(0, self.out_ms - self.in_ms)

    def to_dict(self): return asdict(self)
