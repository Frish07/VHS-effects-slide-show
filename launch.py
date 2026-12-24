import os
import sys
import tempfile
import traceback
from pathlib import Path

from vhs_editor.portable import configure_frozen_tk, verify_bundled_tk


def smoke_test(report):
    """Test packaged UI, bundled Tcl/Tk, sound, renderer and FFmpeg on Windows."""
    import subprocess
    import tkinter as tk

    from PIL import Image
    from vhs_editor.app import Editor
    from vhs_editor.media import export_video, ffmpeg

    report = Path(report)
    root = tk.Tk()
    root.withdraw()
    try:
        version = verify_bundled_tk(root)
        app = Editor(root)
        root.update_idletasks()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for i, color in enumerate(("darkred", "steelblue")):
                Image.new("RGB", (380, 240), color).save(d / f"{i}.jpg")
            app.add_paths([d / "0.jpg", d / "1.jpg"])
            app.project.settings.format = "1280×720  (16:9)"
            app.project.settings.fps = 24
            for slide in app.project.slides:
                slide.seconds = .5
            app.refresh()
            app.draw_preview()
            out = d / "smoke.mp4"
            export_video(app.project, out)
            if out.stat().st_size < 1000:
                raise RuntimeError("Missing MP4 data")
            r = subprocess.run([ffmpeg(), "-v", "error", "-i", str(out), "-map", "0:v", "-map", "0:a", "-f", "null", "-"],
                               capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode:
                raise RuntimeError(r.stderr.decode(errors="replace"))
        report.write_text(f"OK: {version}; bundled Tcl/Tk, editor, two-photo transition, bundled sound, H.264/AAC MP4 decode", encoding="utf-8")
    finally:
        root.destroy()


def run():
    configure_frozen_tk()
    from vhs_editor.app import run as run_app
    run_app()


def report_startup_error(exc):
    """No dependency on Tk itself: preserve startup diagnostics if Tk fails."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        raise exc
    import ctypes
    path = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "VHS Effects Slide Show" / "startup-error.txt"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(traceback.format_exc(), encoding="utf-8")
        details = f"\n\nЖурнал ошибки: {path}"
    except OSError:
        details = ""
    ctypes.windll.user32.MessageBoxW(None, f"Не удалось запустить приложение:\n{exc}{details}", "VHS Effects Slide Show", 0x10)
    raise SystemExit(1)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--smoke-test":
        try:
            configure_frozen_tk()
            smoke_test(sys.argv[2])
        except Exception:
            Path(sys.argv[2]).write_text(traceback.format_exc(), encoding="utf-8")
            raise SystemExit(1)
    else:
        try:
            run()
        except Exception as exc:
            report_startup_error(exc)
