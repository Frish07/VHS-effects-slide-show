from __future__ import annotations

import bisect
import json
import math
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

FORMATS = {"1920×1080  (16:9)": (1920, 1080), "1280×720  (16:9)": (1280, 720),
           "1440×1080  (4:3)": (1440, 1080), "1080×1920  (9:16)": (1080, 1920),
           "1080×1080  (1:1)": (1080, 1080)}
TRANSITIONS = {"Телеканал": "channel", "Глитч": "glitch", "Затемнение": "blackout", "Без перехода": "none"}
PRESETS = {
    "VHS Classic": dict(intensity=68, noise=32, darkness=22, tracking=48, chroma=45, scanlines=38),
    "Lost Tape": dict(intensity=88, noise=55, darkness=43, tracking=75, chroma=65, scanlines=50),
    "Soft Analog": dict(intensity=40, noise=17, darkness=10, tracking=22, chroma=25, scanlines=18),
    "Broken Signal": dict(intensity=98, noise=74, darkness=30, tracking=96, chroma=88, scanlines=68),
    "Clean": dict(intensity=0, noise=0, darkness=0, tracking=0, chroma=0, scanlines=0),
}


def bounded(value, minimum, maximum, fallback):
    try:
        n = float(value)
        return min(maximum, max(minimum, n)) if math.isfinite(n) else fallback
    except (TypeError, ValueError):
        return fallback


@dataclass
class Slide:
    path: str
    seconds: float = 3.0


@dataclass
class Settings:
    intensity: float = 68
    noise: float = 32
    darkness: float = 22
    tracking: float = 48
    chroma: float = 45
    scanlines: float = 38
    transition: str = "channel"
    transition_seconds: float = 0.35
    volume: float = 65
    sound_enabled: bool = True
    sound_path: str = ""
    fit: str = "cover"
    format: str = "1920×1080  (16:9)"
    fps: int = 30

    @property
    def size(self):
        return FORMATS[self.format]


@dataclass
class Project:
    slides: list[Slide] = field(default_factory=list)
    settings: Settings = field(default_factory=Settings)

    def clone(self):
        return self.from_dict(asdict(self))

    @classmethod
    def from_dict(cls, data, root=None):
        def resolve(path):
            p = Path(path)
            return str((root / p).resolve() if root is not None and not p.is_absolute() else p)
        s = Settings()
        raw = data.get("settings", {})
        for key in ("intensity", "noise", "darkness", "tracking", "chroma", "scanlines", "volume"):
            setattr(s, key, bounded(raw.get(key), 0, 100, getattr(s, key)))
        s.transition_seconds = bounded(raw.get("transition_seconds"), 0.1, 1.2, 0.35)
        for key, values in (("transition", TRANSITIONS.values()), ("fit", ("cover", "contain")), ("format", FORMATS), ("fps", (24, 25, 30, 60))):
            if raw.get(key) in values:
                setattr(s, key, raw[key])
        s.sound_enabled = bool(raw.get("sound_enabled", True))
        if raw.get("sound_path"):
            s.sound_path = resolve(str(raw["sound_path"]))
        return cls([Slide(resolve(str(x["path"])), bounded(x.get("seconds"), 0.25, 600, 3.0))
                    for x in data.get("slides", [])], s)

    def save(self, path):
        path = Path(path)
        data = asdict(self)
        def relative(p):
            try:
                return os.path.relpath(Path(p).resolve(), path.parent.resolve())
            except ValueError:  # different Windows drive
                return str(Path(p).resolve())
        for s in data["slides"]:
            s["path"] = relative(s["path"])
        if data["settings"]["sound_path"]:
            data["settings"]["sound_path"] = relative(data["settings"]["sound_path"])
        data["version"] = 1
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path):
        p = Path(path)
        return cls.from_dict(json.loads(p.read_text(encoding="utf-8")), p.parent)


class Sequence:
    """One integer video-frame clock shared by the timeline, visuals and sound."""
    def __init__(self, project):
        self.fps = project.settings.fps
        self.starts = [0]
        for s in project.slides:
            self.starts.append(self.starts[-1] + max(1, round(s.seconds * self.fps)))
        self.total = self.starts[-1]
        self.transition_frames = max(1, round(project.settings.transition_seconds * self.fps))
        self.transition = project.settings.transition

    def locate(self, frame):
        if not self.total:
            raise ValueError("Добавь хотя бы одну фотографию.")
        frame = max(0, min(self.total - 1, int(frame)))
        i = bisect.bisect_right(self.starts, frame) - 1
        local = frame - self.starts[i]
        length = self.transition_length(i)
        phase = local / length if length and local < length else None
        return i, local, phase

    def transition_length(self, i):
        if i <= 0 or self.transition == "none":
            return 0
        return min(self.transition_frames, self.starts[i + 1] - self.starts[i])

    @property
    def cuts(self):
        return self.starts[1:-1]
