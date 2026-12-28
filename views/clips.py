import os
import time
from tkinter import messagebox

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
        self.hotkey = t.entry(row, "Alt+F10", width=132)
        self.hotkey.insert(0, app.settings.get("hotkey", "alt+f10").upper())
        self.hotkey.grid(row=0, column=3)
        t.button(row, "Задать", self.bind_key, "soft", width=78).grid(row=0, column=4, padx=(8, 0))
        t.label(card, "H.264 NVENC   •   1080p   •   60 FPS   •   P4   •   Звук системы (WASAPI)",
                "small", t.MUTED).grid(row=4, column=0, sticky="w", padx=16, pady=(0, 14))
        row = self.row(card, 5, col=2)
        self.record = t.button(row, "Запустить буфер", self.toggle, symbol="record", width=183)
        self.record.grid(row=0, column=0)
        self.save_btn = t.button(row, "Сохранить повтор", self.save, "outline", width=174)
        self.save_btn.grid(row=0, column=1, padx=10)
        t.label(row, "Запись продолжится в трее", "small", t.MUTED).grid(row=0, column=2, sticky="e")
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
                     lambda _: self.sync(), self.sync)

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
        self.indicator.configure(text=f"●   Запись   {self.replay.buffered} / {self.replay.seconds} с")
        self.timer = self.after(500, self.update_timer)

    def set_duration(self, value):
        self.app.persist(seconds=int(value.split()[0]))

    def bind_key(self):
        key = self.hotkey.get().strip().lower().replace(" ", "")
        if key == self.app.settings.get("hotkey", "alt+f10"):
            return self.app.note("Сочетание уже используется для сохранения")
        if set(key.split("+")) == {"ctrl", "shift", "b"}:
            return self.app.error("Ctrl+Shift+B используется бустером")
        try:
            self.app.tray.bind("save", key)
            self.app.persist(hotkey=key)
            self.app.note("Сохранение повтора — " + key.upper())
        except Exception as error:
            self.app.error(error)

    def toggle(self):
        if self.replay.active:
            self.app.job("replay", "Остановка записи…", self.replay.stop, lambda _: self.sync())
        else:
            def failed(message):
                self.app.call(self.failed, message)
            self.replay.start(int(self.length.get().split()[0]), failed)
            self.sync()
            self.app.note("Идёт запись основного экрана и системного звука")

    def failed(self, message):
        self.after(150, self.sync)
        self.app.error(message)

    def save(self):
        if not self.replay.active:
            self.app.note("Сначала включите буфер на вкладке «Клиппер (NVENC)»", notify=True)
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
            t.label(self.table, f"Запустите буфер и нажмите {self.hotkey.get()} во время игры.",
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
