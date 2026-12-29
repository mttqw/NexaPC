import time
from pathlib import Path
from tkinter import BooleanVar, filedialog, messagebox

import theme as t
from modules.common import size_text
from .base import Page, clear, short


class BoostPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.selected = set()
        self.tasks = []
        self.loaded = 0
        mode, header = self.card("Режим ускорения", "boost")
        t.Badge(header, "Ctrl + Shift + B", width=120).grid(row=0, column=2)
        row = self.row(mode, 1)
        self.mode = t.label(row, bold=True)
        self.mode.grid(row=0, column=0, sticky="w")
        self.mode_info = t.label(row, "", "small", t.MUTED)
        self.mode_info.grid(row=1, column=0, sticky="w")
        self.toggle = t.button(row, "", app.toggle_boost, width=215)
        self.toggle.grid(row=0, column=1, rowspan=2, padx=(8, 0))
        self.standby = t.check(row, app.clear_standby,
                               lambda: app.persist(clear_standby=app.clear_standby.get()))
        self.standby.configure(text="Очищать Standby List при включении", font=t.font(),
                               text_color=t.TEXT, width=295)
        self.standby.grid(row=2, column=0, sticky="w", pady=(8, 0))
        if hasattr(app, "set_quiet"):
            self.quiet = BooleanVar(value=app.settings.get("quiet_match", False))
            toggle = t.check(row, self.quiet, lambda: app.set_quiet(self.quiet.get()))
            toggle.configure(text="Тихий матч", font=t.font(), text_color=t.TEXT, width=180)
            toggle.grid(row=3, column=0, sticky="w", pady=(8, 0))
            t.label(row, "Во время игры откладывает автопроверки и снижает частоту опроса датчиков.",
                    "small", t.MUTED).grid(row=4, column=0, columnspan=2, sticky="w")
        t.rule(mode, 2)
        row = self.row(mode, 3, (10, 10))
        t.label(row, "Автоускорение при запуске игр", bold=True).grid(row=0, column=0, sticky="w")
        t.button(row, "Добавить .exe", self.add_game, "outline", "plus", width=149).grid(row=0, column=1)
        self.game_list = self.row(mode, 4, (0, 8))
        self.games()
        if hasattr(app, "mouse_panel"):
            app.mouse_panel(self)
        monitor, header = self.card("Монитор процессов", "monitor")
        t.button(header, "Обновить", self.refresh, "outline", width=114).grid(row=0, column=2)
        t.label(monitor, "Топ-10 по ОЗУ. Отмеченные процессы будут приостановлены на время ускорения.",
                "small", t.MUTED).grid(row=1, column=0, padx=16, pady=(0, 10), sticky="w")
        t.rule(monitor, 2)
        self.table = self.row(monitor, 3, (5, 10), col=1)
        self.sync()

    def sync(self):
        active = self.app.booster.active
        self.standby.configure(state="disabled" if active else "normal")
        priority = self.app.booster.state.get("mode") == "priority"
        self.mode_info.configure(text="Только приоритет игры   •   Питание и кэш без изменений" if priority else
                               "Схема питания  •  Высокий приоритет запущенной игры")
        self.mode.configure(text="Ускорение включено" if active else "Обычный режим",
                            text_color=t.TEXT)
        self.toggle.configure(text="Восстановить обычный режим" if active else "Включить ускорение",
                              fg_color=t.PRIMARY)
        self.refresh()

    def opened(self):
        if not self.app.isolated and time.monotonic() - self.loaded > 5:
            self.after_idle(self.refresh)

    def games(self):
        clear(self.game_list)
        if not self.app.settings.get("executables"):
            t.label(self.game_list, "Добавьте .exe игры и запустите её перед включением ускорения.",
                    "small", t.MUTED).grid(row=0, column=0, sticky="w")
        for i, path in enumerate(self.app.settings.get("executables", [])):
            t.label(self.game_list, short(path, 66), "small", t.MUTED).grid(row=i, column=0, sticky="w")
            t.button(self.game_list, "Убрать", lambda p=path: self.remove_game(p),
                     "quiet", width=90, height=28).grid(row=i, column=1)

    def add_game(self):
        exe = filedialog.askopenfilename(parent=self.app, initialdir="F:\\", filetypes=[("Игры", "*.exe")])
        if exe and Path(exe).suffix.lower() == ".exe":
            games = self.app.settings.get("executables", [])
            if str(Path(exe)) not in games:
                self.app.persist(executables=games + [str(Path(exe))])
                self.games()

    def remove_game(self, path):
        self.app.persist(executables=[p for p in self.app.settings["executables"] if p != path])
        self.games()

    def refresh(self):
        if not self.app.isolated:
            self.app.job("processes", "Получение списка процессов…",
                         self.app.booster.api.tasks, self.render)
        else:
            self.render(self.tasks)

    def render(self, tasks):
        self.loaded = time.monotonic()
        clear(self.table)
        keep = {(p.pid, p.created) for p in self.selected}
        self.tasks = tasks[:10]
        self.selected = {p for p in self.tasks if (p.pid, p.created) in keep}
        if not self.tasks:
            t.label(self.table, "Нет доступных процессов", color=t.MUTED).grid(
                row=0, column=1, pady=12, sticky="w")
            return
        active = self.app.booster.active
        for i, p in enumerate(self.tasks):
            var = BooleanVar(value=p in self.selected)
            def change(task=p, v=var):
                if v.get():
                    self.selected.add(task)
                else:
                    self.selected.discard(task)
            t.check(self.table, var, change, state="disabled" if active else "normal").grid(
                row=i, column=0, padx=(0, 8))
            t.label(self.table, short(p.name, 31), bold=True).grid(row=i, column=1, sticky="w")
            t.label(self.table, f"PID {p.pid}", "small", t.MUTED).grid(row=i, column=2, sticky="w", padx=18)
            t.label(self.table, size_text(p.rss)).grid(row=i, column=3, sticky="e", padx=14)
            t.button(self.table, "Завершить", lambda task=p: self.terminate(task),
                     "quiet", width=105, height=29, text_color=t.ERROR,
                     state="disabled" if active else "normal").grid(row=i, column=4, pady=3)

    def terminate(self, task):
        if messagebox.askyesno("Завершить процесс?",
                               f"{task.name}   •   PID {task.pid}\nНесохранённые данные могут быть потеряны.",
                               parent=self.app, default="no"):
            self.app.job("processes", "Завершение процесса…",
                         lambda: self.app.booster.api.terminate(task), lambda _: self.refresh())
