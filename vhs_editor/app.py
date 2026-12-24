from __future__ import annotations

import math
import queue
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk, ImageOps

from .media import RATE, clip_for_length, export_video, sound_samples, write_wav
from .project import FORMATS, PRESETS, TRANSITIONS, Project, Sequence, Slide
from .render import Renderer

BG, PANEL, FIELD, BORDER = "#101219", "#191d27", "#242a37", "#343b4a"
TEXT, MUTED, ACCENT, GREEN = "#e7ebf3", "#9aa4b6", "#9475ff", "#6ae5b3"
IMAGE_TYPES = [("Изображения", "*.png *.jpg *.jpeg *.webp *.bmp *.tiff *.tif *.gif"), ("Все файлы", "*.*")]
FONT = ("Segoe UI", 10)


def timestamp(seconds):
    m, s = divmod(max(0, seconds), 60)
    return f"{int(m):02}:{s:05.2f}"


class Editor:
    def __init__(self, root):
        self.root = root
        root.title("VHS Effects Slide Show")
        root.geometry("1320x820")
        root.minsize(1000, 670)
        root.configure(bg=BG)
        root.option_add("*Font", FONT)
        self.project = Project()
        self.path = None
        self.dirty = False
        self.selection = -1
        self.frame = 0
        self.playing = False
        self._tick_id = None
        self._draw_id = None
        self._renderer = None
        self._renderer_key = None
        self._photo = None
        self._thumbs = {}
        self._syncing = False
        self._drag = None
        self._preview_tmp = None
        self._preview_sounds = {}
        self._export_cancel = None
        self._style()
        self._build()
        self._sync_settings()
        self.refresh()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Control-s>", lambda e: self.save())
        root.bind("<Control-o>", lambda e: self.open())
        root.bind("<Control-i>", lambda e: self.add_files())
        root.bind("<space>", self._key_play)

    def _style(self):
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure(".", background=PANEL, foreground=TEXT, fieldbackground=FIELD, bordercolor=BORDER,
                     lightcolor=BORDER, darkcolor=BORDER, font=FONT)
        st.configure("TButton", background=FIELD, padding=(9, 6), borderwidth=0)
        st.map("TButton", background=[("active", BORDER), ("disabled", PANEL)], foreground=[("disabled", MUTED)])
        st.configure("Accent.TButton", background=ACCENT, foreground="#10101b", font=("Segoe UI", 10, "bold"), padding=(12, 8))
        st.map("Accent.TButton", background=[("active", "#b39fff")])
        st.configure("TEntry", padding=4)
        st.configure("TCombobox", padding=4, arrowsize=14)
        st.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", TEXT)], selectbackground=[("readonly", FIELD)])
        st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=36, borderwidth=0)
        st.configure("Treeview.Heading", background=FIELD, foreground=MUTED, relief="flat", padding=5)
        st.map("Treeview", background=[("selected", "#4b3b76")], foreground=[("selected", "#ffffff")])
        st.configure("Horizontal.TProgressbar", troughcolor=FIELD, background=ACCENT, bordercolor=FIELD)
        st.configure("TCheckbutton", background=PANEL, foreground=TEXT)
        st.map("TCheckbutton", background=[("active", PANEL)])
        self.root.option_add("*TCombobox*Listbox.background", FIELD)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#4b3b76")

    @staticmethod
    def label(parent, text="", color=TEXT, size=10, bold=False, bg=PANEL, **kw):
        return tk.Label(parent, text=text, bg=bg, fg=color, font=("Segoe UI", size, "bold" if bold else "normal"), **kw)

    @staticmethod
    def button(parent, text, cmd, accent=False, **kw):
        return ttk.Button(parent, text=text, command=cmd, style="Accent.TButton" if accent else "TButton", **kw)

    def _build(self):
        top = tk.Frame(self.root, bg=BG, padx=14, pady=10)
        top.pack(fill="x")
        brand = tk.Frame(top, bg=BG)
        brand.pack(side="left", padx=(0, 20))
        self.label(brand, "VHS", ACCENT, 21, True, BG).pack(side="left")
        self.label(brand, "  SLIDE SHOW", TEXT, 12, True, BG).pack(side="left")
        for t, f in [("Новый", self.new), ("Открыть", self.open), ("Сохранить", self.save)]:
            self.button(top, t, f).pack(side="left", padx=3)
        self.button(top, "Экспорт MP4", self.export, True).pack(side="right")
        self.status = tk.StringVar(value="Готов к работе")
        self.label(top, color=MUTED, bg=BG, textvariable=self.status).pack(side="right", padx=12)

        main = tk.Frame(self.root, bg=BG, padx=12)
        main.pack(fill="both", expand=True)
        main.grid_rowconfigure(0, weight=1)
        main.grid_columnconfigure(1, weight=1)
        left = tk.Frame(main, bg=PANEL, padx=10, pady=10, width=290)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left.grid_propagate(False)
        left.pack_propagate(False)
        self.label(left, "Фотографии", size=13, bold=True).pack(anchor="w", pady=(1, 10))
        row = tk.Frame(left, bg=PANEL)
        row.pack(fill="x")
        self.button(row, "+ Добавить", self.add_files, True).pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.button(row, "Папка", self.add_folder).pack(side="left")
        self.tree = ttk.Treeview(left, columns=("name", "duration"), show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="№")
        self.tree.heading("name", text="Файл")
        self.tree.heading("duration", text="сек.")
        self.tree.column("#0", width=43, stretch=False, anchor="center")
        self.tree.column("name", width=144, stretch=True)
        self.tree.column("duration", width=50, stretch=False, anchor="center")
        self.tree.pack(fill="both", expand=True, pady=10)
        self.tree.bind("<<TreeviewSelect>>", self._tree_select)
        self.tree.bind("<Double-1>", lambda e: self.play_toggle())
        row = tk.Frame(left, bg=PANEL)
        row.pack(fill="x")
        for name, cmd in [("↑", lambda: self.move(-1)), ("↓", lambda: self.move(1)), ("Копия", self.duplicate), ("Удалить", self.delete)]:
            self.button(row, name, cmd).pack(side="left", padx=2, expand=True, fill="x")
        self.label(left, "Длительность выбранного кадра", MUTED, 9).pack(anchor="w", pady=(14, 4))
        row = tk.Frame(left, bg=PANEL)
        row.pack(fill="x")
        self.duration = tk.StringVar(value="3.0")
        entry = ttk.Entry(row, textvariable=self.duration, width=8)
        entry.pack(side="left")
        entry.bind("<Return>", lambda e: self.apply_duration())
        self.button(row, "Применить", self.apply_duration).pack(side="left", padx=5)
        self.button(left, "Установить всем", lambda: self.apply_duration(True)).pack(anchor="w", pady=(7, 0))

        center = tk.Frame(main, bg=PANEL, padx=10, pady=10)
        center.grid(row=0, column=1, sticky="nsew", padx=(0, 8))
        row = tk.Frame(center, bg=PANEL)
        row.pack(fill="x")
        self.label(row, "Предпросмотр", size=13, bold=True).pack(side="left")
        self.res_label = self.label(row, "1080p", MUTED, 9)
        self.res_label.pack(side="right")
        self.preview = tk.Canvas(center, bg="#080a10", highlightthickness=0, width=480, height=280)
        self.preview.pack(fill="both", expand=True, pady=9)
        self.preview.bind("<Configure>", lambda e: self.request_draw())
        row = tk.Frame(center, bg=PANEL)
        row.pack(fill="x")
        self.button(row, "◀", lambda: self.seek(self.frame - 1)).pack(side="left")
        self.play_btn = self.button(row, "▶  Играть", self.play_toggle, True)
        self.play_btn.pack(side="left", padx=5)
        self.button(row, "▶|", lambda: self.seek(self.frame + 1)).pack(side="left")
        self.time_label = self.label(row, "00:00.00 / 00:00.00", MUTED, 11)
        self.time_label.pack(side="left", padx=10)
        self.label(row, "LIVE VHS", GREEN, 9, True).pack(side="right")

        right = tk.Frame(main, bg=PANEL, width=300)
        right.grid(row=0, column=2, sticky="nsew")
        right.grid_propagate(False)
        right.pack_propagate(False)
        # Scrollable inspector to keep every setting reachable on compact displays.
        scroll = tk.Scrollbar(right, orient="vertical", bg=FIELD, relief="flat")
        scroll.pack(side="right", fill="y")
        inspector_canvas = tk.Canvas(right, bg=PANEL, highlightthickness=0, yscrollcommand=scroll.set)
        inspector_canvas.pack(side="left", fill="both", expand=True)
        scroll.configure(command=inspector_canvas.yview)
        inspector = tk.Frame(inspector_canvas, bg=PANEL, padx=12, pady=10)
        win = inspector_canvas.create_window(0, 0, window=inspector, anchor="nw")
        inspector.bind("<Configure>", lambda e: inspector_canvas.configure(scrollregion=inspector_canvas.bbox("all")))
        inspector_canvas.bind("<Configure>", lambda e: inspector_canvas.itemconfigure(win, width=e.width))

        self.label(inspector, "Эффекты", size=13, bold=True).pack(anchor="w")
        self.preset = tk.StringVar(value="VHS Classic")
        p = ttk.Combobox(inspector, values=list(PRESETS), textvariable=self.preset, state="readonly")
        p.pack(fill="x", pady=(8, 8))
        p.bind("<<ComboboxSelected>>", self.apply_preset)
        self.sliders = {}
        for key, title in [("intensity", "Интенсивность VHS"), ("noise", "Зерно и помехи"),
                           ("darkness", "Затемнение"), ("tracking", "Сбой синхронизации"),
                           ("chroma", "Цветовые искажения"), ("scanlines", "Строки развёртки")]:
            self._slider(inspector, key, title, 0, 100, 1)
        self._section(inspector, "Переход и звук")
        self.transition_var = tk.StringVar()
        self._combo(inspector, self.transition_var, list(TRANSITIONS), self._settings_changed)
        self._slider(inspector, "transition_seconds", "Длительность перехода, сек.", .1, 1.2, .05)
        self.sound_var = tk.BooleanVar()
        ttk.Checkbutton(inspector, text="Звук на каждом стыке", variable=self.sound_var, command=self._settings_changed).pack(anchor="w")
        self._slider(inspector, "volume", "Громкость", 0, 100, 1)
        self.sound_label = self.label(inspector, "Встроенный: переключение ТВ", MUTED, 9, wraplength=225, justify="left")
        self.sound_label.pack(anchor="w", pady=(3, 5))
        row = tk.Frame(inspector, bg=PANEL)
        row.pack(fill="x")
        self.button(row, "Свой звук", self.choose_sound).pack(side="left", padx=(0, 4))
        self.button(row, "Сброс", self.reset_sound).pack(side="left")
        self._section(inspector, "Видео")
        self.format_var, self.fps_var, self.fit_var = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.label(inspector, "Размер кадра", MUTED, 9).pack(anchor="w")
        self._combo(inspector, self.format_var, list(FORMATS), self._settings_changed)
        self.label(inspector, "FPS", MUTED, 9).pack(anchor="w", pady=(6, 0))
        self._combo(inspector, self.fps_var, ["24", "25", "30", "60"], self._settings_changed)
        self.label(inspector, "Заполнение", MUTED, 9).pack(anchor="w", pady=(6, 0))
        self._combo(inspector, self.fit_var, ["Заполнить", "Вписать"], self._settings_changed)

        bottom = tk.Frame(self.root, bg=PANEL, padx=14, pady=10)
        bottom.pack(fill="x", padx=12, pady=(8, 10))
        row = tk.Frame(bottom, bg=PANEL)
        row.pack(fill="x")
        self.label(row, "Таймлайн", size=13, bold=True).pack(side="left")
        self.label(row, "Перетащи стык, чтобы изменить длительность  •  нажми, чтобы перейти", MUTED, 9).pack(side="left", padx=13)
        self.total_label = self.label(row, "0 фото", MUTED, 9)
        self.total_label.pack(side="right")
        self.zoom = tk.DoubleVar(value=55)
        self.label(row, "Масштаб", MUTED, 9).pack(side="right", padx=(8, 2))
        tk.Scale(row, variable=self.zoom, from_=12, to=180, orient="horizontal", showvalue=False,
                 bg=PANEL, fg=TEXT, troughcolor=FIELD, highlightthickness=0, length=95,
                 command=lambda _: self.draw_timeline()).pack(side="right")
        self.timeline = tk.Canvas(bottom, height=110, bg="#10131b", highlightthickness=0)
        self.timeline.pack(fill="x", pady=(8, 0))
        scrollx = ttk.Scrollbar(bottom, orient="horizontal", command=self.timeline.xview)
        scrollx.pack(fill="x")
        self.timeline.configure(xscrollcommand=scrollx.set)
        self.timeline.bind("<Configure>", lambda e: self.draw_timeline())
        self.timeline.bind("<Button-1>", self._timeline_press)
        self.timeline.bind("<B1-Motion>", self._timeline_drag)
        self.timeline.bind("<ButtonRelease-1>", self._timeline_release)

    def _section(self, parent, title):
        tk.Frame(parent, bg=BORDER, height=1).pack(fill="x", pady=(12, 9))
        self.label(parent, title, size=11, bold=True).pack(anchor="w", pady=(0, 6))

    def _combo(self, parent, var, values, callback):
        c = ttk.Combobox(parent, values=values, textvariable=var, state="readonly")
        c.pack(fill="x", pady=2)
        c.bind("<<ComboboxSelected>>", callback)

    def _slider(self, parent, key, title, lo, hi, step):
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x")
        self.label(row, title, MUTED, 9).pack(side="left")
        var = tk.DoubleVar()
        number = self.label(row, "", TEXT, 9)
        number.pack(side="right")
        self.sliders[key] = (var, number)
        tk.Scale(parent, variable=var, from_=lo, to=hi, resolution=step, orient="horizontal",
                 showvalue=False, sliderlength=13, width=8, highlightthickness=0, bg=PANEL,
                 activebackground=ACCENT, troughcolor=FIELD, relief="flat",
                 command=lambda _: self._slider_changed(key)).pack(fill="x", pady=(0, 5))

    def _slider_changed(self, key):
        var, label = self.sliders[key]
        val = var.get()
        label.configure(text=f"{val:.2f}" if key == "transition_seconds" else f"{val:.0f}")
        if self._syncing:
            return
        if getattr(self.project.settings, key) != val:
            setattr(self.project.settings, key, val)
            if key in PRESETS["VHS Classic"]:
                self.preset.set("Особый")
            self._changed()

    def _sync_settings(self):
        s = self.project.settings
        self._syncing = True
        try:
            self.preset.set(next((name for name, values in PRESETS.items() if all(getattr(s, k) == v for k,v in values.items())), "Особый"))
            for key, (var, label) in self.sliders.items():
                val = getattr(s, key)
                var.set(val)
                label.configure(text=f"{val:.2f}" if key == "transition_seconds" else f"{val:.0f}")
            self.transition_var.set(next(k for k, v in TRANSITIONS.items() if v == s.transition))
            self.sound_var.set(s.sound_enabled)
            self.format_var.set(s.format)
            self.fps_var.set(str(s.fps))
            self.fit_var.set("Заполнить" if s.fit == "cover" else "Вписать")
            self.sound_label.configure(text=Path(s.sound_path).name if s.sound_path else "Встроенный: переключение ТВ")
        finally:
            self._syncing = False

    def _settings_changed(self, event=None):
        if self._syncing:
            return
        s = self.project.settings
        seconds = self.frame / s.fps
        s.transition = TRANSITIONS[self.transition_var.get()]
        s.sound_enabled = self.sound_var.get()
        s.format = self.format_var.get()
        s.fps = int(self.fps_var.get())
        s.fit = "cover" if self.fit_var.get() == "Заполнить" else "contain"
        self.frame = round(seconds * s.fps)
        self._changed()

    def apply_preset(self, event=None):
        for key, val in PRESETS[self.preset.get()].items():
            setattr(self.project.settings, key, val)
        self._sync_settings()
        self._changed()

    def choose_sound(self):
        path = filedialog.askopenfilename(filetypes=[("Аудиофайлы", "*.wav *.mp3 *.ogg *.opus *.m4a *.flac *.aac"), ("Все файлы", "*.*")])
        if path:
            s = self.project.settings
            old = s.sound_path
            try:
                s.sound_path = path
                trial = self.project.clone().settings
                trial.sound_enabled, trial.volume, trial.transition = True, 100, "channel"
                sound_samples(trial)
            except Exception as e:
                s.sound_path = old
                messagebox.showerror("Звук", str(e))
                return
            self._sync_settings()
            self._changed()

    def reset_sound(self):
        self.project.settings.sound_path = ""
        self._sync_settings()
        self._changed()

    def _changed(self):
        self.stop()
        self.dirty = True
        self._renderer = None
        self.frame = max(0, min(self.frame, max(0, Sequence(self.project).total - 1)))
        self.draw_timeline()
        self.request_draw()
        self._title()

    def _title(self):
        name = self.path.name if self.path else "Новый проект"
        self.root.title(f"{name}{' *' if self.dirty else ''} — VHS Effects Slide Show")

    def refresh(self):
        self._syncing = True
        try:
            self.tree.delete(*self.tree.get_children())
            for i, s in enumerate(self.project.slides):
                self.tree.insert("", "end", iid=str(i), text=f"{i + 1:02}", values=(Path(s.path).name, f"{s.seconds:.2f}"))
            if self.project.slides:
                self.selection = min(max(self.selection, 0), len(self.project.slides) - 1)
                self.tree.selection_set(str(self.selection))
                self.tree.see(str(self.selection))
                self.duration.set(f"{self.project.slides[self.selection].seconds:.2f}")
            else:
                self.selection = -1
            self.frame = max(0, min(self.frame, max(0, Sequence(self.project).total - 1)))
        finally:
            self._syncing = False
        self._renderer = None
        self.draw_timeline()
        self.request_draw()
        self._title()

    def add_files(self):
        files = filedialog.askopenfilenames(filetypes=IMAGE_TYPES)
        self.add_paths(files)

    def add_folder(self):
        d = filedialog.askdirectory()
        if d:
            paths = [p for p in Path(d).iterdir() if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}]
            self.add_paths(sorted(paths, key=lambda p: p.name.casefold()))

    def add_paths(self, paths):
        self.stop()
        first = len(self.project.slides)
        errors = []
        for p in paths:
            try:
                with Image.open(p) as im:
                    im.verify()
                self.project.slides.append(Slide(str(Path(p).resolve())))
            except Exception:
                errors.append(Path(p).name)
        if len(self.project.slides) > first:
            self.selection = first
            self.frame = Sequence(self.project).starts[first]
            self.dirty = True
            self.refresh()
        if errors:
            messagebox.showwarning("Пропущенные файлы", ", ".join(errors[:12]))

    def _tree_select(self, event=None):
        if self._syncing:
            return
        ids = self.tree.selection()
        if not ids:
            return
        i = int(ids[0])
        if i != self.selection:
            self.select(i, True)

    def select(self, i, seek=False):
        if not 0 <= i < len(self.project.slides):
            return
        self.selection = i
        self.tree.selection_set(str(i))
        self.tree.see(str(i))
        self.duration.set(f"{self.project.slides[i].seconds:.2f}")
        if seek:
            self.seek(Sequence(self.project).starts[i])
        else:
            self.draw_timeline()

    def move(self, delta):
        i, j = self.selection, self.selection + delta
        if 0 <= i < len(self.project.slides) and 0 <= j < len(self.project.slides):
            self.stop()
            self.project.slides[i], self.project.slides[j] = self.project.slides[j], self.project.slides[i]
            self.selection = j
            self.frame = Sequence(self.project).starts[j]
            self.dirty = True
            self.refresh()

    def duplicate(self):
        i = self.selection
        if i >= 0:
            self.stop()
            a = self.project.slides[i]
            self.project.slides.insert(i + 1, Slide(a.path, a.seconds))
            self.selection = i + 1
            self.frame = Sequence(self.project).starts[i + 1]
            self.dirty = True
            self.refresh()

    def delete(self):
        if self.selection >= 0:
            self.stop()
            self.project.slides.pop(self.selection)
            self.selection = min(self.selection, len(self.project.slides) - 1)
            self.frame = Sequence(self.project).starts[max(0, self.selection)]
            self.dirty = True
            self.refresh()

    def apply_duration(self, all_slides=False):
        if self.selection < 0:
            return
        try:
            v = float(self.duration.get().replace(",", "."))
            if not math.isfinite(v) or not .25 <= v <= 600:
                raise ValueError()
        except ValueError:
            messagebox.showwarning("Длительность", "Введи число от 0,25 до 600 секунд.")
            return
        self.stop()
        for item in self.project.slides if all_slides else [self.project.slides[self.selection]]:
            item.seconds = v
        self.frame = Sequence(self.project).starts[self.selection]
        self.dirty = True
        self.refresh()

    def _timeline_x(self, frame):
        return 12 + frame / self.project.settings.fps * self.zoom.get()

    def _timeline_frame(self, x):
        return round(max(0, x - 12) / self.zoom.get() * self.project.settings.fps)

    def draw_timeline(self):
        c = self.timeline
        c.delete("all")
        seq = Sequence(self.project)
        width = max(c.winfo_width(), self._timeline_x(seq.total) + 24)
        c.configure(scrollregion=(0, 0, width, 110))
        if not seq.total:
            c.create_text(18, 54, anchor="w", text="Добавь фотографии — здесь появится монтажная дорожка.", fill=MUTED, font=FONT)
        else:
            zoom = self.zoom.get()
            step = 1 if zoom >= 45 else 5
            # Only draw ticks within the visible area for very long projects.
            maxsec = seq.total / seq.fps
            step = max(step, math.ceil(maxsec / 1500))
            for t in range(0, math.ceil(maxsec) + 1, step):
                x = 12 + t * zoom
                c.create_line(x, 21, x, 29, fill=BORDER)
                c.create_text(x + 2, 11, anchor="w", text=f"{t//60}:{t%60:02}", fill=MUTED, font=("Segoe UI", 8))
            for i, s in enumerate(self.project.slides):
                x1, x2 = self._timeline_x(seq.starts[i]), self._timeline_x(seq.starts[i + 1])
                color = "#4c3b75" if i == self.selection else "#303a52"
                c.create_rectangle(x1 + 1, 32, x2 - 1, 85, fill=color, outline=ACCENT if i == self.selection else BORDER, width=2)
                if x2 - x1 > 52:
                    thumb = self._thumbnail(s.path)
                    if thumb:
                        c.create_image(x1 + 5, 58, image=thumb, anchor="w")
                    if x2 - x1 > 70:
                        name = Path(s.path).stem
                        maxlen = int((x2 - x1 - 58) / 7)
                        if maxlen > 2:
                            c.create_text(x1 + 53, 48, text=name[:maxlen], anchor="w", fill=TEXT, font=("Segoe UI", 9))
                            c.create_text(x1 + 53, 70, text=f"{s.seconds:.2f}s", anchor="w", fill=MUTED, font=("Segoe UI", 8))
                n = seq.transition_length(i)
                if n:
                    end = self._timeline_x(seq.starts[i] + n)
                    c.create_rectangle(x1 + 1, 87, end, 98, fill=ACCENT, outline="")
                    c.create_line(x1, 28, x1, 101, fill=GREEN, width=2)
                    if self.project.settings.sound_enabled:
                        c.create_text(x1+3, 92, text="♪", fill=TEXT, anchor="w", font=("Segoe UI", 8))
                c.create_line(x2, 32, x2, 85, fill=MUTED, width=2)
            x = self._timeline_x(self.frame)
            c.create_line(x, 23, x, 108, fill="#ffffff", width=2, tags="playhead")
            c.create_polygon(x - 5, 22, x + 5, 22, x, 29, fill="#ffffff", tags="playhead")
        self.total_label.configure(text=f"{len(self.project.slides)} фото  •  {timestamp(seq.total / seq.fps)}")
        self._update_time()

    def _thumbnail(self, path):
        if path not in self._thumbs:
            try:
                with Image.open(path) as im:
                    thumb = ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (43, 42))
                self._thumbs[path] = ImageTk.PhotoImage(thumb)
            except Exception:
                return None
        return self._thumbs[path]

    def _timeline_press(self, event):
        seq = Sequence(self.project)
        if not seq.total:
            return
        self.stop()
        x = self.timeline.canvasx(event.x)
        # Boundary resize applies only to the clip lane.
        if 31 <= event.y <= 85:
            for i, end in enumerate(seq.starts[1:]):
                if abs(x - self._timeline_x(end)) <= 6:
                    self._drag = (i, seq.starts[i], self.project.slides[i].seconds)
                    self.select(i)
                    return
        frame = min(seq.total - 1, self._timeline_frame(x))
        self.select(seq.locate(frame)[0])
        self.seek(frame)

    def _timeline_drag(self, event):
        if self._drag:
            i, start, original = self._drag
            frame = self._timeline_frame(self.timeline.canvasx(event.x))
            self.project.slides[i].seconds = min(600, max(.25, (frame - start) / self.project.settings.fps))
            self.duration.set(f"{self.project.slides[i].seconds:.2f}")
            self.frame = min(Sequence(self.project).total - 1, max(0, frame - 1))
            self._renderer = None
            self.draw_timeline()
            self.request_draw()
        else:
            self.seek(self._timeline_frame(self.timeline.canvasx(event.x)))

    def _timeline_release(self, event):
        if self._drag:
            self._drag = None
            self.dirty = True
            self.refresh()

    def _update_time(self):
        seq = Sequence(self.project)
        self.time_label.configure(text=f"{timestamp(self.frame / seq.fps)} / {timestamp(seq.total / seq.fps)}")
        w, h = self.project.settings.size
        self.res_label.configure(text=f"{w} × {h}  •  {seq.fps} FPS")

    def seek(self, frame):
        self.stop()
        seq = Sequence(self.project)
        self.frame = min(max(0, seq.total - 1), max(0, int(frame)))
        self.draw_timeline()
        self.request_draw()

    def request_draw(self):
        if self._draw_id is None:
            self._draw_id = self.root.after_idle(self.draw_preview)

    def draw_preview(self):
        self._draw_id = None
        c = self.preview
        cw, ch = max(2, c.winfo_width()), max(2, c.winfo_height())
        c.delete("all")
        if not self.project.slides:
            c.create_text(cw / 2, ch / 2 - 12, text="VHS", fill=ACCENT, font=("Segoe UI", 36, "bold"))
            c.create_text(cw / 2, ch / 2 + 34, text="Добавь фотографии для начала монтажа", fill=MUTED, font=("Segoe UI", 11))
            return
        w, h = self.project.settings.size
        scale = min((cw - 8) / w, (ch - 8) / h, .75)
        size = (max(2, int(w * scale)), max(2, int(h * scale)))
        try:
            if self._renderer is None or self._renderer_key != size:
                self._renderer = Renderer(self.project, size)
                self._renderer_key = size
            self._photo = ImageTk.PhotoImage(self._renderer.frame(self.frame))
            c.create_image(cw / 2, ch / 2, image=self._photo)
        except Exception as e:
            self.stop()
            c.create_text(cw / 2, ch / 2, text="Не удалось показать файл:\n" + str(e)[:190], fill="#ff808b", width=cw - 30, justify="center")

    def _key_play(self, event):
        if event.widget.winfo_class() not in ("TEntry", "Entry", "TCombobox"):
            self.play_toggle()
            return "break"

    def _prepare_preview_sound(self):
        self._clear_preview_sound()
        try:
            import winsound
        except ImportError:
            return
        try:
            samples = sound_samples(self.project.settings)
            if not len(samples):
                return
            self._preview_tmp = tempfile.TemporaryDirectory(prefix="vhs-preview-")
            seq = Sequence(self.project)
            for i in range(1, len(self.project.slides)):
                n = round(seq.transition_length(i) * RATE / seq.fps)
                if n > 0 and n not in self._preview_sounds:
                    path = Path(self._preview_tmp.name) / f"{n}.wav"
                    write_wav(path, clip_for_length(samples, n))
                    self._preview_sounds[n] = str(path)
        except Exception as e:
            self.status.set("Предпросмотр звука недоступен: " + str(e)[:50])

    def _clear_preview_sound(self):
        try:
            import winsound
            winsound.PlaySound(None, 0)
        except (ImportError, RuntimeError):
            pass
        if self._preview_tmp:
            try:
                self._preview_tmp.cleanup()
            except OSError:
                pass
            self._preview_tmp = None
        self._preview_sounds.clear()

    def play_toggle(self):
        if self.playing:
            self.stop()
            return
        seq = Sequence(self.project)
        if not seq.total:
            return
        if self.frame >= seq.total - 1:
            self.frame = 0
        self._prepare_preview_sound()
        self.playing = True
        self.play_btn.configure(text="Ⅱ  Пауза")
        self._play_start_frame = self.frame
        self._play_start_time = time.monotonic()
        self._last_frame = self.frame - 1
        self._tick()

    def _tick(self):
        self._tick_id = None
        if not self.playing:
            return
        seq = Sequence(self.project)
        self.frame = min(seq.total - 1, self._play_start_frame + int((time.monotonic() - self._play_start_time) * seq.fps))
        for i, boundary in enumerate(seq.cuts, 1):
            if self._last_frame < boundary <= self.frame:
                path = self._preview_sounds.get(round(seq.transition_length(i) * RATE / seq.fps))
                if path:
                    try:
                        import winsound
                        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
                    except (ImportError, RuntimeError):
                        pass
        self._last_frame = self.frame
        self.timeline.delete("playhead")
        x = self._timeline_x(self.frame)
        self.timeline.create_line(x, 23, x, 108, fill="#ffffff", width=2, tags="playhead")
        self.timeline.create_polygon(x - 5, 22, x + 5, 22, x, 29, fill="#ffffff", tags="playhead")
        self._update_time()
        self.draw_preview()
        if not self.playing:
            return
        if self.frame >= seq.total - 1:
            self.stop()
            return
        self._tick_id = self.root.after(max(8, round(1000 / seq.fps * .75)), self._tick)

    def stop(self):
        if self._tick_id is not None:
            self.root.after_cancel(self._tick_id)
            self._tick_id = None
        if self.playing:
            self.playing = False
            self.play_btn.configure(text="▶  Играть")
            self._clear_preview_sound()

    def save(self):
        if not self.path:
            path = filedialog.asksaveasfilename(defaultextension=".vhs.json", filetypes=[("VHS проект", "*.vhs.json")])
            if not path:
                return False
            self.path = Path(path)
        try:
            self.project.save(self.path)
            self.dirty = False
            self._title()
            self.status.set("Проект сохранён")
            return True
        except Exception as e:
            messagebox.showerror("Сохранение", str(e))
            return False

    def _confirm(self):
        if not self.dirty:
            return True
        answer = messagebox.askyesnocancel("Проект изменён", "Сохранить изменения?")
        return False if answer is None else self.save() if answer else True

    def open(self):
        if not self._confirm():
            return
        path = filedialog.askopenfilename(filetypes=[("VHS проект", "*.vhs.json *.json")])
        if not path:
            return
        try:
            project = Project.load(path)
        except Exception as e:
            messagebox.showerror("Открытие", str(e))
            return
        self.stop()
        self.project, self.path, self.dirty = project, Path(path), False
        self.frame, self.selection = 0, 0
        self._thumbs.clear()
        self._sync_settings()
        self.refresh()

    def new(self):
        if not self._confirm():
            return
        self.stop()
        self.project, self.path, self.dirty = Project(), None, False
        self.frame, self.selection = 0, -1
        self._thumbs.clear()
        self._sync_settings()
        self.refresh()

    def export(self):
        if not self.project.slides:
            messagebox.showinfo("Экспорт", "Сначала добавь фотографии.")
            return
        self.stop()
        path = filedialog.asksaveasfilename(defaultextension=".mp4", filetypes=[("MP4 видео", "*.mp4")], initialfile="VHS-slideshow.mp4")
        if not path:
            return
        project = self.project.clone()
        cancel = threading.Event()
        self._export_cancel = cancel
        updates = queue.Queue()
        dialog = tk.Toplevel(self.root)
        dialog.title("Экспорт MP4")
        dialog.configure(bg=PANEL, padx=22, pady=20)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.grab_set()
        self.label(dialog, "Рендеринг VHS-слайдшоу", size=13, bold=True).pack(anchor="w", pady=(0, 8))
        state = self.label(dialog, "Подготовка кадров и звука…", MUTED)
        state.pack(anchor="w")
        bar = ttk.Progressbar(dialog, length=360, maximum=100, mode="determinate")
        bar.pack(fill="x", pady=12)
        def request_cancel():
            cancel.set()
            state.configure(text="Отмена…")
        self.button(dialog, "Отмена", request_cancel).pack(anchor="e")
        dialog.protocol("WM_DELETE_WINDOW", request_cancel)
        def task():
            try:
                export_video(project, path, lambda value: updates.put(("progress", value)), cancel)
                updates.put(("done", None))
            except InterruptedError:
                updates.put(("cancelled", None))
            except Exception as e:
                updates.put(("error", str(e)))
        def poll():
            try:
                while True:
                    kind, value = updates.get_nowait()
                    if kind == "progress":
                        bar["value"] = value * 100
                        if not cancel.is_set():
                            state.configure(text=f"Экспорт {value * 100:.0f}%")
                    else:
                        self._export_cancel = None
                        dialog.destroy()
                        if kind == "done":
                            self.status.set("MP4 сохранён")
                            messagebox.showinfo("Готово", f"Видео сохранено:\n{path}")
                        elif kind == "error":
                            messagebox.showerror("Ошибка экспорта", value)
                        else:
                            self.status.set("Экспорт отменён")
                        return
            except queue.Empty:
                pass
            self.root.after(100, poll)
        threading.Thread(target=task, daemon=True).start()
        poll()

    def close(self):
        if self._export_cancel:
            self._export_cancel.set()
            return
        if self._confirm():
            self.stop()
            self._clear_preview_sound()
            self.root.destroy()


def run():
    root = tk.Tk()
    Editor(root)
    root.mainloop()
