from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import wave
from pathlib import Path

import numpy as np

from .project import Sequence
from .render import Renderer

RATE = 48000
ASSET = Path(__file__).parent / "assets" / "channel-switch.wav"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def ffmpeg():
    # Ignore stale FFmpeg in PATH and IMAGEIO_FFMPEG_EXE when bundled.
    import glob
    try:
        import imageio_ffmpeg
        root = Path(imageio_ffmpeg.__file__).parent / "binaries"
        for p in sorted(root.glob("ffmpeg-*")):
            if p.is_file() and (sys.platform != "win32" or p.suffix.lower() == ".exe"):
                return str(p)
    except ImportError:
        pass
    if getattr(sys, "frozen", False):
        raise RuntimeError("Встроенный FFmpeg отсутствует. Распакуй весь архив заново.")
    p = shutil.which("ffmpeg")
    if p:
        return p
    raise RuntimeError("FFmpeg не найден. Установи зависимости из pyproject.toml.")


def sound_samples(settings):
    # The built-in clip is generated once, not synthesized on each transition.
    if not settings.sound_enabled or settings.volume <= 0 or settings.transition == "none":
        return np.zeros(0, dtype=np.int16)
    if settings.sound_path:
        r = subprocess.run([ffmpeg(), "-v", "error", "-i", settings.sound_path, "-t", "1.2",
                            "-vn", "-f", "s16le", "-ac", "1", "-ar", str(RATE), "pipe:1"],
                           capture_output=True, timeout=30, creationflags=NO_WINDOW)
        if r.returncode or not r.stdout:
            raise RuntimeError("Не удалось прочитать звук: " + r.stderr.decode(errors="replace")[-600:])
        data = np.frombuffer(r.stdout, dtype="<i2")
    else:
        with wave.open(str(ASSET), "rb") as f:
            if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (RATE, 1, 2):
                raise ValueError("Некорректный формат встроенного звука.")
            data = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2")
    return np.clip(data.astype(np.float32) * settings.volume / 100, -32768, 32767).astype("<i2")


def clip_for_length(samples, n):
    clip = samples[:max(0, n)].copy()
    fade = min(len(clip), RATE // 100)
    if fade:
        clip[-fade:] = (clip[-fade:] * np.linspace(1, 0, fade)).astype("<i2")
    return clip


def write_wav(path, samples):
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        w.writeframes(samples.astype("<i2").tobytes())


def soundtrack(project, path, cancelled=lambda: False):
    seq = Sequence(project)
    samples = sound_samples(project.settings)
    total = round(seq.total * RATE / seq.fps)
    cursor = 0
    silence = bytes(RATE * 2)
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        def write_silence(n):
            while n > 0:
                if cancelled():
                    raise InterruptedError("Экспорт отменён.")
                step = min(n, RATE)
                w.writeframesraw(silence[:step * 2])
                n -= step
        for i, cut in enumerate(seq.cuts, 1):
            if not len(samples):
                break
            if cancelled():
                raise InterruptedError("Экспорт отменён.")
            start = round(cut * RATE / seq.fps)
            end = min(total, round((cut + seq.transition_length(i)) * RATE / seq.fps))
            write_silence(start - cursor)
            clip = clip_for_length(samples, end - start)
            w.writeframesraw(clip.tobytes())
            cursor = start + len(clip)
        write_silence(total - cursor)


def export_video(project, destination, progress=lambda value: None, cancel=None):
    cancel = cancel or threading.Event()
    seq = Sequence(project)
    if not seq.total:
        raise ValueError("Добавь фотографии.")
    destination = Path(destination).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    for s in project.slides:
        if not Path(s.path).is_file():
            raise FileNotFoundError(s.path)
    if destination in [Path(s.path).resolve() for s in project.slides]:
        raise ValueError("Нельзя перезаписать исходную фотографию.")
    renderer = Renderer(project)
    w, h = project.settings.size
    with tempfile.TemporaryDirectory(prefix=".vhs-render-", dir=destination.parent) as temp:
        tmp = Path(temp)
        track = tmp / "audio.wav"
        out = tmp / "render.mp4"
        soundtrack(project, track, cancel.is_set)
        cmd = [ffmpeg(), "-y", "-v", "error", "-nostats", "-f", "rawvideo", "-pix_fmt", "rgb24",
               "-s", f"{w}x{h}", "-r", str(seq.fps), "-i", "pipe:0", "-i", str(track),
               "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
               "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
               "-t", f"{seq.total / seq.fps:.9f}", str(out)]
        with open(tmp / "ffmpeg.log", "w+b") as log:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=log, creationflags=NO_WINDOW)
            try:
                for frame in range(seq.total):
                    if cancel.is_set():
                        raise InterruptedError("Экспорт отменён.")
                    proc.stdin.write(renderer.frame(frame).tobytes())
                    if frame % max(1, seq.fps // 5) == 0:
                        progress(frame / seq.total)
                proc.stdin.close()
                while True:
                    if cancel.is_set():
                        raise InterruptedError("Экспорт отменён.")
                    try:
                        rc = proc.wait(timeout=.15)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                if rc or not out.is_file() or not out.stat().st_size:
                    log.seek(0)
                    raise RuntimeError("FFmpeg: " + log.read().decode(errors="replace")[-2000:])
                if cancel.is_set():
                    raise InterruptedError("Экспорт отменён.")
                os.replace(out, destination)
                progress(1.0)
            except BrokenPipeError as e:
                proc.kill() if proc.poll() is None else None
                proc.wait()
                log.seek(0)
                raise RuntimeError("FFmpeg: " + log.read().decode(errors="replace")[-2000:]) from e
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                if proc.stdin and not proc.stdin.closed:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
