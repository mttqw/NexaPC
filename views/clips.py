import os
import time
from pathlib import Path
import ctypes
from tkinter import messagebox, BooleanVar, filedialog
from modules.tray_hotkeys import pressed_shortcut, KEYS, check_conflict, overlay_key

import theme as t
from modules import clipper
from modules.common import size_text
from .base import Page, clear, short


class ClipsPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.replay = app.replay
        self.bin = self.replay.exe.parent
        self.timer = None
        self.clips = {}
        self.loaded = None
        self.offered = False
        card, header = self.card("Мгновенный повтор", "video")
        self.indicator = t.Badge(header, width=152)
        self.indicator.grid(row=0, column=2)
        self.setup_box = self.row(card, 1)
        self.setup_text = t.label(self.setup_box, "Для записи и обрезки нужен FFmpeg", color=t.MUTED)
        self.setup_text.grid(row=0, column=0, sticky="w")
        self.install_btn = t.button(self.setup_box, "Установить FFmpeg", self.install,
                                    "outline", "download", width=192)
        self.install_btn.grid(row=0, column=1)
        self.bar = t.progress(self.setup_box)
        self.bar.set(0)
        self.bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self.bar.grid_remove()
        t.rule(card, 2)
        row = self.row(card, 3, (14, 10), col=2)
        t.label(row, "Длина повтора", bold=True).grid(row=0, column=0, sticky="w")
        self.length = t.combo(row, ["30 с", "60 с", "120 с"], self.set_duration, 102)
        self.length.set(str(app.settings.get("seconds", 60)) + " с")
        self.length.grid(row=0, column=1, padx=12)
        t.label(row, "Горячая клавиша", color=t.MUTED).grid(row=0, column=2, sticky="e", padx=10)
        self.capturing = False
        self.hotkey = t.button(row, self.current_key(), self.bind_key, "outline", width=158)
        self.hotkey.grid(row=0, column=3)
        self.change = t.button(row, "Задать", self.bind_key, "soft", width=95)
        self.change.grid(row=0, column=4, padx=(8, 0))
        row = self.row(card, 4, (0, 14), col=2)
        t.label(row, "Качество записи", bold=True).grid(row=0, column=0)
        profile = app.settings.get("clip_profile")
        resolution, fps = (profile if profile in clipper.PROFILES else clipper.DEFAULT).split(" / ")
        self.quality = t.combo(row, list(clipper.RESOLUTIONS), self.set_quality, 105)
        self.quality.set(resolution)
        self.quality.grid(row=0, column=1, padx=12)
        self.fps = t.combo(row, ["30 FPS", "60 FPS", "120 FPS"], self.set_quality, 112)
        self.fps.set(fps)
        self.fps.grid(row=0, column=2, sticky="w")
        self.hdr = BooleanVar(value=app.settings.get("clip_hdr", False))
        self.hdr_switch = t.check(row, self.hdr, lambda: app.persist(clip_hdr=self.hdr.get()))
        self.hdr_switch.configure(text="HDR → SDR", font=t.font(), text_color=t.TEXT, width=112)
        self.hdr_switch.grid(row=0, column=3)
        self.warning = t.label(card, "", "small", t.MUTED)
        self.warning.grid(row=7, column=0, sticky="ew", padx=16, pady=(0,12))
        self.quality_hint()
        row = self.row(card, 5, (0, 14), col=2)
        t.label(row, "Кодировщик", bold=True).grid(row=0, column=0)
        self.encoder = t.combo(row, list(clipper.ENCODERS.values()), self.set_encoder, 168)
        self.encoder.set(clipper.ENCODERS.get(app.settings.get("clip_encoder"), "Авто"))
        self.encoder.grid(row=0, column=1, padx=12)
        self.codec = t.label(row, "H.264  ·  NVENC / AMF", "small", t.MUTED)
        self.codec.grid(row=0, column=2, sticky="e")
        row = self.row(card, 6, col=2)
        self.record = t.button(row, "Запустить буфер", self.toggle, symbol="record", width=183)
        self.record.grid(row=0, column=0)
        self.save_btn = t.button(row, "Сохранить повтор", self.save, "outline", width=174)
        self.save_btn.grid(row=0, column=1, padx=10)
        self.snap = t.button(row, "Снимок HDR · 3 с", self.screenshot, "outline", width=166)
        self.snap.grid(row=0, column=2, sticky="e")
        auto, header = self.card("Автозапуск буфера", "video")
        t.button(header, "Добавить .exe", self.add_exe, "outline", "plus", width=149).grid(row=0,column=2)
        row = self.row(auto, 1, (0,10))
        self.options = {}
        for i, (key, name) in enumerate([("cs2","Counter-Strike 2"), ("wot","World of Tanks"),
                                         ("rust","Rust"), ("pubg","PUBG")]):
            var = self.options[key] = BooleanVar(value=key in app.settings.get("clip_games", []))
            control = t.check(row, var, self.choose_games)
            row.grid_columnconfigure(i, weight=1, uniform="replay_games")
            control.configure(text=name, font=t.font(), text_color=t.TEXT, width=1)
            control.grid(row=0, column=i, sticky="ew", padx=(0,8))
        self.exes = self.row(auto, 2, (0,4))
        self.show_exes()
        t.label(auto, "Запись экрана и звука до выхода из последней выбранной игры. Ручной буфер останется включён.",
                "small", t.MUTED).grid(row=3,column=0,sticky="ew",padx=16,pady=(0,14))
        library, header = self.card("Сохранённые клипы", "folder")
        t.button(header, "Обновить", self.refresh, "quiet", width=99).grid(row=0, column=2)
        t.button(header, "Открыть папку", self.open_folder, "outline", "folder", width=158).grid(
            row=0, column=3)
        self.editor = self.row(library, 1, (0, 0), col=4)
        t.rule(library, 2)
        self.table = self.row(library, 3, (8, 14))
        self.sync()

    def opened(self):
        if not self.app.isolated and (self.loaded is None or time.monotonic() - self.loaded > 15):
            self.after_idle(self.refresh)
        if not self.offered and not self.app.isolated:
            self.offered = True
            self.after(150, self.offer)

    def ready(self):
        return self.replay.exe.is_file() and (self.bin / "ffprobe.exe").is_file()

    def offer(self):
        if self.app.current != 3:
            self.offered = False
            return
        self.sync()
        if self.ready() or "ffmpeg" in self.app.jobs:
            return
        source = ("Рядом с приложением уже есть архив. Установить его в bin?"
                  if clipper.CACHE.is_file() else "Скачать статическую сборку с gyan.dev (около 113 МБ)?")
        if messagebox.askyesno("Установить FFmpeg 9.1?", source + "\n\nПеред установкой проверим SHA-256.",
                               parent=self.app):
            self.install()

    def install(self):
        self.bar.grid()
        self.install_btn.configure(state="disabled")
        self.bar.set(0)
        self.setup_text.configure(text="Проверка и установка FFmpeg…")
        def progress(value):
            self.app.call(self.bar.set, value)
        self.app.job("ffmpeg", "Установка FFmpeg 9.1…",
                     lambda: clipper.install(progress, self.bin),
                     self.installed, self.sync)

    def installed(self, _):
        self.sync()
        self.app.sessions.replay_requested.clear()
        self.app.sessions.sync_replay()

    def choose_games(self):
        self.app.persist(clip_games=[k for k,v in self.options.items() if v.get()])
        self.app.sessions.sync_replay()

    def add_exe(self):
        path = filedialog.askopenfilename(parent=self.app, filetypes=[("Игры", "*.exe")])
        if path and Path(path).suffix.lower() == ".exe":
            self.set_exes([*self.app.settings.get("clip_exes", []), path])

    def set_exes(self, paths):
        self.app.persist(clip_exes=[str(p) for p in dict.fromkeys(map(Path,paths))])
        self.show_exes()
        self.app.sessions.sync_replay()

    def show_exes(self):
        clear(self.exes)
        paths = self.app.settings.get("clip_exes", [])
        for i, path in enumerate(paths):
            t.label(self.exes, short(path, 65), "small", t.MUTED).grid(row=i,column=0,sticky="w")
            t.button(self.exes, "Убрать", lambda p=path: self.set_exes([v for v in paths if v!=p]),
                     "quiet", width=94).grid(row=i,column=1)

    def screenshot(self):
        self.app.job("hdr-shot", "Снимок основного экрана через 3 секунды", self.replay.screenshot,
                     lambda path: self.app.note("Сохранено в " + str(path)))

    def profile(self):
        return self.quality.get() + " / " + self.fps.get()

    def set_encoder(self, label):
        key = next(k for k,v in clipper.ENCODERS.items() if v == label)
        self.app.persist(clip_encoder=key)

    def set_quality(self, _):
        self.app.persist(clip_profile=self.profile())
        self.quality_hint()

    def quality_hint(self):
        self.warning.configure(text=(
            "4K / 120 FPS — тестовый режим. Возможны пропуски кадров. На Full HD картинка масштабируется."
            if self.profile() == "4K / 120 FPS" else
            "HDR → SDR и снимок HDR используйте только при включённом HDR в Windows."))

    def sync(self):
        active, ready = self.replay.active, self.ready()
        if "ffmpeg" not in self.app.jobs:
            self.bar.grid_remove()
        if ready:
            self.setup_box.grid_remove()
        else:
            self.setup_box.grid()
            self.install_btn.configure(state="normal")
            self.setup_text.configure(text="Для записи и обрезки нужен FFmpeg")
        self.indicator.configure(text="●   Идёт запись" if active else "Буфер выключен")
        self.record.configure(text="Остановить буфер" if active else "Запустить буфер",
                              fg_color=t.DANGER_BG if active else t.PRIMARY if ready else t.BORDER,
                              text_color=t.WHITE if active else t.ON_PRIMARY,
                              image=t.icon("record", t.WHITE if active else t.ON_PRIMARY, 16),
                              hover_color=t.DANGER_HOVER if active else t.HOVER,
                              state="normal" if ready or active else "disabled")
        self.save_btn.configure(state="normal" if active else "disabled")
        self.snap.configure(state="normal" if ready else "disabled")
        self.codec.configure(text="H.264  ·  NVENC / AMF")
        for control in (self.encoder, self.quality, self.fps, self.hdr_switch):
            control.configure(state="disabled" if active else "normal")
        self.length.configure(state="disabled" if active else "normal")

        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        if active:
            self.update_timer()

    def update_timer(self):
        if not self.replay.active:
            self.timer = None
            self.sync()
            return
        name = clipper.ENCODERS.get(self.replay.encoder)
        self.codec.configure(text="H.264  ·  " + name if name else "Проверка кодировщика…")
        self.indicator.configure(text=f"●   Запись   {self.replay.buffered} / {self.replay.seconds} с")
        self.timer = self.after(500, self.update_timer)

    def set_duration(self, value):
        self.app.persist(seconds=int(value.split()[0]))

    def current_key(self):
        return self.app.settings.get("hotkey", "alt+f10").upper()

    def bind_key(self):
        if self.capturing:
            self.after_cancel(self.key_timer)
            return self.finish_key("cancel")
        self.capturing = True
        self.pending_key = None
        self.hotkey.configure(text="Клавиша или комбо…")
        self.change.configure(text="Отмена")
        self.until = time.monotonic() + 10
        self.key_timer = self.after(25, self.read_key)

    def read_key(self):
        hwnd = getattr(t, "window", None)
        if (self.app.current != getattr(self, "capture_index", 3) or time.monotonic() >= self.until or
                (hwnd and ctypes.windll.user32.GetForegroundWindow() != hwnd)):
            return self.finish_key("cancel")
        if self.pending_key:
            vk = KEYS[self.pending_key.split("+")[-1]]
            if not ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000:
                return self.finish_key(self.pending_key)
        else:
            key = pressed_shortcut()
            if key == "cancel":
                return self.finish_key(key)
            if key:
                self.pending_key = key
                self.hotkey.configure(text=key.upper())
        self.key_timer = self.after(25, self.read_key)

    def finish_key(self, key):
        self.capturing = False
        self.change.configure(text="Задать")
        try:
            if key != "cancel":
                check_conflict(key, overlay_key(self.app.settings))
                self.app.tray.bind("save", key)
                self.app.persist(hotkey=key)
                self.app.note("Сохранение повтора — " + key.upper(), notify=True)
        except Exception as error:
            self.app.error(error)
        self.hotkey.configure(text=self.current_key())

    def toggle(self):
        if "replay" in self.app.jobs:
            return
        if self.replay.active:
            self.app.job("replay", "Остановка записи…", self.replay.stop, lambda _: self.sync())
        else:
            def failed(message):
                self.app.call(self.failed, message)
            self.replay.start(int(self.length.get().split()[0]), failed, self.profile(), self.hdr.get(),
                              self.app.settings.get("clip_encoder", "auto"))
            self.sync()
            self.app.note("Идёт запись основного экрана и системного звука")

    def failed(self, message):
        self.after(150, self.sync)
        self.app.error(message)

    def save(self):
        if not self.replay.active:
            self.app.note("Сначала включите буфер на вкладке «Клиппер»", notify=True)
            return
        self.app.job("save", "Сохранение повтора…", self.replay.save, self.saved)

    def saved(self, path):
        self.refresh()
        self.app.note("Сохранено в " + str(path), notify=True)

    def open_folder(self):
        self.replay.clips.mkdir(parents=True, exist_ok=True)
        os.startfile(self.replay.clips)

    def refresh(self):
        def scan():
            files = [(p.stat().st_mtime, p, p.stat().st_size)
                     for p in self.replay.clips.glob("*.mp4") if p.is_file()]
            return sorted(files, reverse=True)
        self.app.job("clips", "Обновление библиотеки…", scan, self.render)

    def render(self, files):
        clips = {p: size for _, p, size in files}
        same = self.loaded is not None and list(clips.items()) == list(self.clips.items())
        self.loaded = time.monotonic()
        if same:
            return
        clear(self.table)
        self.clips = clips
        if not files:
            t.label(self.table, "Пока нет клипов", bold=True).grid(row=0, column=0, pady=(14, 4))
            t.label(self.table, f"Запустите буфер и нажмите {self.current_key()} во время игры.",
                    color=t.MUTED).grid(row=1, column=0, pady=(0, 16))
        else:
            self.page_number = 0
            self.list_page()

    def list_page(self):
        clear(self.table)
        start = self.page_number * 10
        for i, (path, size) in enumerate(list(self.clips.items())[start:start+10]):
            t.label(self.table, short(path.name, 40)).grid(row=i, column=0, sticky="w", pady=8)
            t.label(self.table, size_text(size), "small", t.MUTED).grid(row=i, column=1, padx=10)
            t.button(self.table, "Обрезать", lambda p=path: self.edit(p), "soft", height=30,
                     state="normal" if self.ready() else "disabled").grid(row=i, column=2, pady=3)
        if len(self.clips) > 10:
            nav = t.frame(self.table)
            nav.grid(row=11, column=0, columnspan=3, sticky="e", pady=6)
            def go(n):
                self.page_number += n
                self.list_page()
            if start:
                t.button(nav, "Назад", lambda: go(-1), "quiet").grid(row=0, column=0)
            if start + 10 < len(self.clips):
                t.button(nav, "Далее", lambda: go(1), "quiet").grid(row=0, column=1)

    def edit(self, path):
        self.app.job("probe", "Чтение длительности…",
                     lambda: clipper.duration(path, self.bin),
                     lambda seconds: self.show_editor(path, seconds))

    def show_editor(self, path, seconds):
        clear(self.editor)
        self.editor.grid()
        t.label(self.editor, f"{short(path.name, 42)}   •   {seconds:.2f} с", bold=True).grid(
            row=0, column=0, columnspan=4, sticky="w")
        t.button(self.editor, "", self.editor.grid_remove, "quiet", "close", width=34).grid(
            row=0, column=4, sticky="e")
        fields = []
        for i, (name, value) in enumerate([("Начало, с", "0"), ("Конец, с", f"{seconds:.2f}")]):
            t.label(self.editor, name, color=t.MUTED).grid(row=1, column=i*2, sticky="w", padx=(0, 8))
            item = t.entry(self.editor, width=95)
            item.insert(0, value)
            item.grid(row=1, column=i*2+1, padx=(0, 15))
            fields.append(item)
        def cut():
            try:
                start, end = [float(e.get().replace(",", ".")) for e in fields]
            except ValueError:
                return self.app.error("Укажите время в секундах")
            self.app.job("trim", "Обрезка без перекодирования…",
                         lambda: clipper.trim(path, start, end, self.bin), self.saved)
        t.button(self.editor, "Сохранить копию", cut, width=164).grid(row=1, column=4, sticky="e")
        t.label(self.editor, "Без перекодирования. Начало может сместиться к предыдущему ключевому кадру.",
                "small", t.MUTED).grid(row=2, column=0, columnspan=5, sticky="w", pady=(8, 12))
