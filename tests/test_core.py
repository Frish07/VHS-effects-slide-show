import os
import subprocess
import tempfile
import threading
import unittest
import wave
from pathlib import Path

import numpy as np
from PIL import Image

from vhs_editor.media import RATE, export_video, ffmpeg, soundtrack, sound_samples
from vhs_editor.project import Project, Sequence, Slide, PRESETS
from vhs_editor.render import Renderer


class CoreTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        for i, color in enumerate(((200, 30, 20), (10, 70, 190), (0, 130, 40))):
            Image.new("RGB", (480, 300), color).save(self.root / f"{i}.jpg")
        self.p = Project([Slide(str(self.root / f"{i}.jpg"), .5) for i in range(3)])
        self.p.settings.fps = 24
        self.p.settings.format = "1280×720  (16:9)"

    def tearDown(self):
        self.temp.cleanup()

    def test_frame_clock(self):
        seq = Sequence(self.p)
        self.assertEqual(seq.cuts, [12, 24])
        self.assertEqual(seq.total, 36)
        self.assertEqual(seq.locate(0), (0, 0, None))
        self.assertEqual(seq.locate(12), (1, 0, 0))
        self.assertEqual(seq.locate(35), (2, 11, None))
        self.p.settings.transition_seconds = 1.2
        self.assertEqual(Sequence(self.p).transition_length(2), 12)

    def test_deterministic_frames(self):
        r = Renderer(self.p, (320, 180))
        a, b = np.array(r.frame(9)), np.array(r.frame(9))
        self.assertEqual(a.shape, (180, 320, 3))
        self.assertTrue(np.array_equal(a,b))
        self.assertFalse(np.array_equal(a,np.array(r.frame(10))))

    def test_transitions(self):
        for style in ("channel", "glitch", "blackout", "none"):
            self.p.settings.transition = style
            r = Renderer(self.p, (320, 180))
            cut = np.array(r.frame(12)).astype(float)
            settled = np.array(r.frame(23)).astype(float)
            if style != "none":
                self.assertGreater(np.abs(cut-settled).mean(), 8)
            else:
                self.assertLess(np.abs(cut-settled).mean(), 18)

    def test_clean_and_darkness(self):
        for key, value in PRESETS["Clean"].items():
            setattr(self.p.settings, key, value)
        a = np.array(Renderer(self.p, (320,180)).frame(0))
        self.p.settings.darkness = 80
        b = np.array(Renderer(self.p, (320,180)).frame(0))
        self.assertGreater(a.mean(), b.mean() + 10)

    def test_sound_at_exact_cuts(self):
        path = self.root / "track.wav"
        soundtrack(self.p, path)
        with wave.open(str(path)) as f:
            self.assertEqual(f.getframerate(), RATE)
            a = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2")
        self.assertEqual(len(a), 3 * RATE // 2)
        self.assertFalse(np.any(a[:RATE//2]))
        self.assertGreater(abs(a[RATE//2:RATE//2+RATE//5]).max(), 100)
        self.assertGreater(abs(a[RATE:RATE+RATE//5]).max(), 100)
        self.assertFalse(np.any(a[int(.9 * RATE):RATE]))
        self.assertFalse(np.any(a[int(1.4*RATE):]))

    def test_muted_and_disabled(self):
        for mode in ("mute", "none"):
            self.p.settings.sound_enabled = mode != "mute"
            self.p.settings.transition = "none" if mode == "none" else "channel"
            path = self.root / f"{mode}.wav"
            soundtrack(self.p, path)
            with wave.open(str(path)) as f:
                self.assertFalse(any(f.readframes(f.getnframes())))

    def test_custom_clip(self):
        path = self.root / "sound.wav"
        self.p.settings.volume = 100
        soundtrack(self.p, path)
        # Reuse the bundled sound from a separately decoded file.
        from vhs_editor.media import ASSET
        baseline = sound_samples(self.p.settings)
        self.p.settings.sound_path = str(ASSET)
        custom = sound_samples(self.p.settings)
        self.assertTrue(np.array_equal(baseline, custom))

    def test_project_roundtrip(self):
        p = self.root / "montage.vhs.json"
        self.p.settings.darkness = 77
        self.p.save(p)
        restored = Project.load(p)
        self.assertEqual(len(restored.slides), len(self.p.slides))
        for original, loaded in zip(self.p.slides, restored.slides):
            self.assertTrue(Path(original.path).samefile(loaded.path))
            self.assertEqual(original.seconds, loaded.seconds)
        self.assertEqual(restored.settings, self.p.settings)

    def test_export_and_cancel(self):
        self.p.slides = self.p.slides[:2]
        out = self.root / "finished.mp4"
        export_video(self.p, out)
        self.assertGreater(out.stat().st_size, 1000)
        r = subprocess.run([ffmpeg(), "-v", "error", "-i", str(out), "-map", "0:v", "-map", "0:a", "-f", "null", "-"], capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr.decode(errors="replace"))
        r = subprocess.run([ffmpeg(), "-v", "error", "-i", str(out), "-map", "0:a", "-f", "s16le", "-ac", "1", "-ar", str(RATE), "pipe:1"], capture_output=True)
        self.assertEqual(r.returncode, 0)
        a = np.frombuffer(r.stdout, dtype="<i2")
        self.assertGreater(np.abs(a[RATE//2:RATE//2+RATE//5]).max(), 100)
        self.assertLess(np.abs(a[:RATE//3]).max(), 20)
        before = out.read_bytes()
        e = threading.Event()
        e.set()
        with self.assertRaises(InterruptedError):
            export_video(self.p, out, cancel=e)
        self.assertEqual(out.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
