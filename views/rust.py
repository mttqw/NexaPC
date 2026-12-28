"""Rust page. All diagnostics work without running the game."""
from datetime import datetime
from time import time
from tkinter import BooleanVar

import theme as t
from modules import rust_assets, rust_monitor
from modules.rust_log import duration, summary
from .base import clear, short
from .game_hub import GamePage
from .rust_cache import RustCachePanel
from .rust_servers import Servers


class RustPage(GamePage):
    def __init__(self, app):
        self.installed = False
        self.saved_rows = None
        self.badge_state = None
        super().__init__(app, "rust")

    def section_items(self):
        return [("startup", "Загрузка", "history"), ("monitor", "FPS", "pulse"),
                ("cache", "SSD и ОЗУ", "ssd"), ("servers", "Серверы", "server")]

    def build_sections(self):
        self.card_container = self.sections["startup"]
        self.startup_panel()
        self.card_container = self.sections["monitor"]
        self.performance()
        self.card_container = self.sections["cache"]
        self.cache_panel = RustCachePanel(self)
        self.card_container = self.sections["servers"]
        self.servers = Servers(self)

    def startup_panel(self):
        card, head = self.card("Загрузка Rust", "rust")
        t.button(head, "Обновить", self.refresh, "outline", "refresh", width=121).grid(row=0, column=2, padx=8)
        self.cache_link = t.button(head, "Перенос на SSD", lambda: self.section("cache"), "primary", "ssd", width=164)
        self.cache_link.grid(row=0, column=3)
        metrics = self.row(card, 1)
        self.times = []
        for i, name in enumerate(("Bootstrap", "Bootstrap Config", "Вход на сервер")):
            metrics.grid_columnconfigure(i, weight=1, uniform="times")
            box = t.frame(metrics)
            box.grid(row=0, column=i, sticky="ew", padx=(0, 8 if i < 2 else 0))
            t.label(box, name, "small", t.MUTED).grid(row=0, column=0, sticky="w", padx=13, pady=(7, 0))
            value = t.label(box, "—", "number", t.TEXT, height=32)
            value.grid(row=1, column=0, sticky="w", padx=13, pady=(0, 7))
            self.times.append(value)
        self.share = t.progress(card)
        self.share.grid(row=2, column=0, sticky="ew", padx=16)
        self.share.set(0)
        self.analysis = self.line(card, 3, "Здесь появится разбор журнала запуска Rust.", t.TEXT, True)
        self.details = self.line(card, 4)
        self.trace = self.line(card, 5, rust_monitor.trace_text(None))
        self.trace.grid_configure(pady=(7, 12))
        t.rule(card, 6)
        self.next_step = self.line(card, 7, color=t.TEXT)
        self.next_step.grid_configure(pady=(9, 12))
        row = self.row(card, 8, (0, 13), col=1)
        self.launch_timer = BooleanVar(value=self.service.option("rust", "launch_timer"))
        self.timer_switch = t.switch(row, "Замерять при запуске", self.launch_timer, self.toggle_timer)
        self.timer_switch.configure(state="normal", width=190)
        self.timer_switch.grid(row=0, column=0, sticky="w")
        self.timer_note = t.label(row, "", "small", t.MUTED, wraplength=390, justify="left")
        self.timer_note.grid(row=0, column=1, sticky="e")
        self.timer_idle()
        card, head = self.card("История загрузок", "history")
        self.delta = t.label(head, "", "small", t.TEXT, True)
        self.delta.grid(row=0, column=2)
        self.loads = self.row(card, 1)
        self.show_history([])
        card, head = self.card("Файлы и память", "shield")
        self.inspect = t.button(head, "Проверить", self.check, "outline", "scan", width=124)
        self.inspect.grid(row=0, column=2)
        self.config_line = self.line(card, 1, "Проверка конфигов, кэша и файла подкачки без изменения настроек.")
        self.config_line.grid_configure(pady=0)
        self.page_line = self.line(card, 2)
        row = self.row(card, 3, (8, 13), col=1)
        self.copy = t.button(row, "Скопировать конфиги и бинды", self.backup, "soft", "folder", width=249)
        self.copy.grid(row=0, column=0)
        t.label(row, "Копия в папке NexaPC", "small", t.MUTED).grid(row=0, column=1, sticky="e")

    @staticmethod
    def line(card, index, text="", color=t.MUTED, bold=False):
        line = t.label(card, text, "body" if bold else "small", color, bold, wraplength=628, justify="left")
        line.grid(row=index, column=0, sticky="ew", padx=16, pady=(6, 0))
        return line

    def timer_idle(self):
        self.timer_note.configure(text="Жду запуска Rust. NexaPC можно свернуть в трей."
                                  if self.launch_timer.get() else "От запуска RustClient.exe до главного меню.")

    def toggle_timer(self):
        self.app.persist(rust_launch_timer=self.launch_timer.get())
        self.timer_idle()
        if self.game and not self.cache_panel.recording:
            self.refresh()

    def timer_report(self, game, pid, update):
        if self.launch_timer.get() and self.service.pids.get("rust") == pid:
            self.show_report(game, update)

    def refresh(self):
        if self.cache_panel.recording:
            return self.app.note("Идёт замер чтений Rust")
        game = self.game
        self.installed = False
        self.history()
        self.location.configure(text=short(game.root, 66) if game else "Укажите папку Rust")
        if self.app.pages.get(self.app.current) is self:
            self.app.caption()
        self.copy.configure(state="normal" if game else "disabled")
        self.status()
        self.show_cache()
        if not game:
            self.analysis.configure(text="Выберите папку Rust. Для диагностики достаточно файла output_log.txt.")
            self.details.configure(text="Если Rust установлен, нажмите «Папка игры» и выберите папку с RustClient.exe.")
            return
        timed = self.launch_timer.get()
        pid = self.service.pids.get("rust") if timed else None

        def read():
            return self.service.rust.poll(game, pid, force=True, timed=timed)

        self.app.job("rust-read", "Чтение журнала Rust…", read, lambda result: self.show_report(game, result))

    def show_report(self, game, update):
        if not update or game != self.game or self.app.exiting:
            return
        report, rows, current, installed = update
        changed = self.installed != installed
        self.installed = installed
        self.status()
        if changed:
            self.show_cache()
        if self.launch_timer.get():
            if report.client_started is not None and report.menu is None:
                elapsed = duration(max(0, time() - report.client_started))
                stage = ("Bootstrap Config" if report.config_start and not report.config_end else
                         "Loading Menu Prefabs" if report.prefabs_start and not report.prefabs_end else "Запуск Rust")
                self.timer_note.configure(text=f"{stage}  •  {elapsed}")
            elif report.launch is not None:
                self.timer_note.configure(text=f"От запуска до меню   {duration(report.launch)}")
            else:
                self.timer_idle()
        latest = report.last_join
        config = report.elapsed() if current else report.config
        times = report.menu, config, latest["seconds"] if latest else None
        for label, seconds in zip(self.times, times):
            label.configure(text=duration(seconds))
        self.share.set(min(1, (report.config or 0) / report.menu) if report.menu else 0)
        self.analysis.configure(text="Идёт Bootstrap Config. Собираем показатели…" if current else summary(report))
        if current:
            self.trace.configure(text=rust_monitor.trace_text(current))
            self.details.configure(text="Нагрузка за время этапа обновляется каждые две секунды.")
            return
        notes = []
        if not installed:
            notes.append("Сохранённый журнал. Клиент Rust в этой папке отсутствует.")
        if latest:
            stage = "до конца прогрева шейдеров" if latest["warmup"] else "до готовности клиента"
            world = f"   •   Создание мира {duration(latest['world'])}" if latest["world"] is not None else ""
            notes.append(f"Время входа {stage}{world}")
        if report.pending:
            notes.append("Последнее подключение ещё не завершено по журналу.")
        if report.bad_commands or report.shaders:
            notes.append(f"Во время Config   •   Неизвестных команд {report.bad_commands}   •   "
                         f"Предупреждений шейдеров {report.shaders}")
        self.details.configure(text="\n".join(notes) or "Время берётся из output_log.txt.")
        sample = next((row["counters"] for row in rows if report.start and row["start"] == report.start.isoformat()), None)
        self.trace.configure(text=rust_monitor.trace_text(sample) if sample or self.launch_timer.get() else
                             "Включите замер, чтобы записать полное время запуска и нагрузку во время Config.")
        self.show_history(rows)

    def show_history(self, rows):
        if rows == self.saved_rows:
            return
        self.saved_rows = rows
        clear(self.loads)
        delta, diff = "", 0
        if len(rows) > 1:
            timed = [row["launch"] for row in rows if row.get("launch")]
            if len(timed) >= 2 and rows[-1].get("launch"):
                diff = timed[-1] - timed[-2]
                delta = f"От запуска   {diff:+.1f} с к прошлому замеру"
            else:
                diff = rows[-1]["menu"] - rows[-2]["menu"]
                delta = f"Bootstrap   {diff:+.1f} с к прошлому запуску"
        self.delta.configure(text=delta, text_color=t.TEXT if delta and diff < 0 else t.MUTED)
        if not rows:
            t.label(self.loads, "После завершённого запуска здесь появятся время и сравнение.",
                    "small", t.MUTED).grid(row=0, column=0, sticky="w")
            return
        values = [("Дата", "От запуска", "Bootstrap", "Prefabs", "Config", "Вход")]
        for row in reversed(rows[-5:]):
            stamp = datetime.fromisoformat(row["start"]).astimezone().strftime("%d.%m.%Y   %H:%M")
            last = row["joins"][-1]["seconds"] if row["joins"] else None
            values.append((stamp, duration(row.get("launch")), duration(row["menu"]),
                           duration(row.get("prefabs")), duration(row["config"]), duration(last)))
        for i, row in enumerate(values):
            for j, text in enumerate(row):
                self.loads.grid_columnconfigure(j, weight=1)
                t.label(self.loads, text, "small" if i == 0 else "body", t.MUTED if not i else t.TEXT,
                        bold=(i == 1)).grid(row=i, column=j, sticky="e" if j else "w", pady=1)

    def check(self):
        game = self.game

        def audit():
            config = "Папка Rust не выбрана"
            cache = ""
            if game:
                config = rust_assets.configs(game.root)
                store = self.app.game_cache
                record = next((r for p, r in store.records().items() if str(game.root).lower() == p.lower()), None)
                cache = rust_assets.check_cache(game.root, store.cache, record)
            return config, f"Подкачка   {rust_monitor.pagefile(game.root.drive if game else None)}   •   {cache}".rstrip(" •")

        def done(result):
            if game == self.game:
                self.config_line.configure(text=result[0])
                self.page_line.configure(text=result[1])
        self.app.job("rust-check", "Проверка файлов и памяти…", audit, done)

    def status(self):
        super().status()
        running = self.kind in self.service.pids
        state = (self.installed, running, self.game)
        if self.badge_state != state:
            self.badge_state = state
            self.cache_panel.controls()
            self.servers.controls()
        if not running:
            text = "Игра закрыта" if self.installed else "Только журнал" if self.game else "Нет клиента"
            if self.badge.cget("text") != text:
                self.badge.configure(text=text)
