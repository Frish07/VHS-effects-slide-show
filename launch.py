import sys
import tempfile
from pathlib import Path

from PIL import Image

from vhs_editor.app import Editor, run
from vhs_editor.media import export_video, ffmpeg


def smoke_test(report):
    """Test packaged UI, bundled asset, renderer and FFmpeg on real Windows."""
    import subprocess
    import tkinter as tk
    report = Path(report)
    root = tk.Tk()
    root.withdraw()
    try:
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
        report.write_text("OK: editor, two-photo transition, bundled sound, H.264/AAC MP4 decode", encoding="utf-8")
    finally:
        root.destroy()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--smoke-test":
        try:
            smoke_test(sys.argv[2])
        except Exception:
            import traceback
            Path(sys.argv[2]).write_text(traceback.format_exc(), encoding="utf-8")
            raise SystemExit(1)
    else:
        run()
