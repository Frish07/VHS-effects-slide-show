from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
from PIL import Image, ImageOps

from .project import Sequence

RESAMPLE = Image.Resampling.BILINEAR


class Renderer:
    """Procedural analog-video simulation at tape resolution, then upscale."""
    def __init__(self, project, size=None):
        self.project = project
        self.seq = Sequence(project)
        self.output_size = size or project.settings.size
        w, h = self.output_size
        scale = min(1.0, 720 / max(w, h))
        self.w = max(2, round(w * scale))
        self.h = max(2, round(h * scale))
        self.x = np.arange(self.w)[None, :]
        self.y = np.arange(self.h)[:, None]
        xx = (self.x / max(1, self.w - 1) - .5) * 2
        yy = (self.y / max(1, self.h - 1) - .5) * 2
        self.vignette = np.clip((xx * xx + yy * yy) / 2, 0, 1) ** 1.1
        self._get = lru_cache(maxsize=5)(self._load)

    def _load(self, path):
        with Image.open(path) as source:
            im = ImageOps.exif_transpose(source)
            im.thumbnail((4096, 4096), Image.Resampling.LANCZOS)
            im = im.convert("RGBA")
            im = Image.alpha_composite(Image.new("RGBA", im.size, (8, 10, 14, 255)), im).convert("RGB")
            if self.project.settings.fit == "cover":
                im = ImageOps.fit(im, (self.w, self.h), method=RESAMPLE)
            else:
                im = ImageOps.pad(im, (self.w, self.h), method=RESAMPLE, color=(8, 10, 14))
            return np.asarray(im, dtype=np.uint8)

    def frame(self, frame):
        s = self.project.settings
        i, local, phase = self.seq.locate(frame)
        rng = np.random.default_rng(int(frame) + 45123)
        src = self._get(self.project.slides[i].path)
        a = src.astype(np.float32)
        h, w = self.h, self.w
        t = frame / self.seq.fps
        intensity = s.intensity / 100
        noise = s.noise / 100 * intensity
        tracking = s.tracking / 100 * intensity
        chroma = s.chroma / 100 * intensity
        scan = s.scanlines / 100 * intensity
        darkness = s.darkness / 100
        if intensity:
            luma = a @ np.array([.299, .587, .114], dtype=np.float32)
            a = a * (1 - .25 * intensity) + luma[..., None] * (.25 * intensity)
            a = (a - 128) * (1 - .12 * intensity) + 128
            a[..., 0] *= 1 + .045 * intensity
            a[..., 2] *= 1 - .055 * intensity
            # A drifting analog tracking band, plus occasional horizontal tearing.
            line = int((.72 + .28 * math.sin(t * .69)) * (h - 1))
            shifts = np.sin(self.y[:, 0] * .10 + t * 9) * (1 + w * .009) * tracking
            if tracking > 0:
                band = np.exp(-((self.y[:, 0] - line) / max(2, h * .035)) ** 2)
                shifts += band * rng.uniform(-w * .035, w * .035) * tracking
                if rng.random() < tracking * .18:
                    y0 = rng.integers(0, h)
                    shifts[y0:min(h, y0 + max(1, h // 22))] += rng.uniform(-w * .08, w * .08) * tracking
            indices = np.clip(self.x + shifts.astype(int)[:, None], 0, w - 1)
            a = a[self.y, indices]
            offset = round(w * .009 * chroma)
            if offset:
                a[..., 0] = a[..., 0][:, np.clip(np.arange(w) - offset, 0, w - 1)]
                a[..., 2] = a[..., 2][:, np.clip(np.arange(w) + offset, 0, w - 1)]
            if scan:
                a[1::2] *= 1 - .47 * scan
                a *= 1 - (np.sin(self.y * .075 + t * 5) + 1)[..., None] * .045 * scan
            if noise:
                a += rng.normal(0, 37 * noise, size=(h, w, 1)).astype(np.float32)
                a += rng.normal(0, 9 * noise, size=(h, 1, 1)).astype(np.float32)
                if rng.random() < noise * .65:
                    ypos = int(rng.integers(0, h))
                    a[ypos:ypos + 1] += 65 * noise
            a *= 1 - intensity * (.05 + .025 * math.sin(t * 7))
        if darkness:
            a *= (1 - darkness * .48) * (1 - self.vignette[..., None] * darkness * .7)
        if phase is not None:
            # Switch exactly on the cut. Decay from signal loss back to the new photo.
            strength = (1 - phase) ** 1.65
            prev = self._get(self.project.slides[i - 1].path)
            if s.transition == "blackout":
                a *= 1 - .96 * strength
            else:
                row_shift = rng.integers(-max(1, int(w * .12 * strength)), max(2, int(w * .12 * strength) + 1), size=(h, 1))
                if s.transition == "channel":
                    a = a * (1 - .40 * strength) + prev * (.40 * strength)
                    static = rng.integers(12, 244, size=(h, w, 1), dtype=np.uint8).astype(np.float32)
                    a = a * (1 - .84 * strength) + static * (.84 * strength)
                    a *= 1 - (self.y % 4 == 0)[..., None] * .45 * strength
                else:
                    # Chunked strips displaced in opposite directions and previous-photo echoes.
                    for y in range(0, h, max(2, h // 14)):
                        if rng.random() < strength * .64:
                            end = min(h, y + max(2, h // 24))
                            a[y:end] = prev[y:end] * strength + a[y:end] * (1 - strength)
                    a[..., 0] = np.roll(a[..., 0], round(w * .035 * strength), axis=1)
                    a[..., 2] = np.roll(a[..., 2], -round(w * .035 * strength), axis=1)
                    a += rng.normal(0, 50 * strength, size=(h, w, 1)).astype(np.float32)
                a = a[self.y, np.clip(self.x + row_shift, 0, w - 1)]
        out = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
        if out.size != self.output_size:
            out = out.resize(self.output_size, RESAMPLE)
        return out
