"""Game-specific controls with one shared performance panel."""
import os
import time
from pathlib import Path
from tkinter import BooleanVar, filedialog, messagebox

import customtkinter as ctk

import theme as t
from modules.booster import background_allowed
from modules.common import read_json
from modules.cs2_gsi import CFG, export_gsi
from modules.game_profiles import (CLIENTS, Game, active_config, autoexec, backup_configs,
                                    battle_times, export_config, steam_folder, video_summary)
from .base import Page, clear, short
from .map_cache import MapCachePanel
from .performance_report import show_report


def checked(parent, name, var, fn):
    control = t.check(parent, var, fn)
    control.configure(text=name, font=t.font(), text_color=t.TEXT, width=140)
    return control


class GamePage(Page):
    def __init__(self, app, kind):
        super().__init__(app)
        self.kind = kind
        self.service = app.sessions
        self.service.views[kind] = self
        self.folder = self.service.folder
        self.stats = {}
        self.last_status = None
        self.options = {}
        self.sections = {}
        self.tabs = {}
        self.current_section = None
        bar = t.frame(self.content)
        bar.grid(row=0, column=0, padx=t.GUTTER, sticky="ew", pady=(0, 16))
        bar.grid_columnconfigure(1, weight=1)
        tabs = t.frame(bar, fg_color=t.RAIL, corner_radius=t.RADIUS, border_width=1, border_color=t.BORDER)
        tabs.grid(row=0, column=0, sticky="w")
        items = self.section_items()
        for i, (key, name, symbol) in enumerate(items):
            self.tabs[key] = t.button(tabs, name, lambda k=key: self.section(k), "quiet", symbol,
                                      width=112 if key == "maps" else 126 if key == "battles" else 96,
                                      height=33, font=t.font("small", True))
            self.tabs[key].grid(row=0, column=i, padx=(4 if not i else 1, 4 if i == len(items)-1 else 1), pady=4)
            group = self.sections[key] = t.frame(self.content)
            group.grid_columnconfigure(0, weight=1)
        self.badge = t.Badge(bar, width=122, height=28)
        self.badge.grid(row=0, column=2, padx=(4, 7))
        t.button(bar, "Папка игры", self.choose, "outline", "folder", width=119, height=34,
                 font=t.font("small", True)).grid(row=0, column=3)
        self.build_sections()
        self.section(items[0][0])
        self.refresh()

    def section_items(self):
        items = [("maps", "Карты и SSD", "map"), ("monitor", "Монитор", "pulse")]
        if self.kind == "wot":
            items.append(("battles", "Бои и повторы", "history"))
        else:
            items.extend([("clips", "Клипы", "video"), ("config", "Конфиги", "sliders")])
        return items

    def build_sections(self):
        self.card_container = self.sections["maps"]
        self.cache_panel = MapCachePanel(self)
        self.picker = self.cache_panel.picker
        self.card_container = self.sections["monitor"]
        if self.kind == "cs2" and hasattr(self.app, "mouse_panel"):
            self.app.mouse_panel(self)
        self.performance()
        if self.kind == "wot":
            self.card_container = self.sections["battles"]
            self.battle_panel()
        else:
            self.card_container = self.sections["clips"]
            self.clip_panel()
            self.card_container = self.sections["config"]
            self.graphics_panel()
            self.editor_panel()
        self.bind("<Configure>", self.resize_maps, add="+")

    def resize_maps(self, event):
        self.picker.resize(event.height / self._get_widget_scaling() < 605)

    def section(self, key):
        if key == self.current_section:
            return
        self.stop_motion()
        previous = self.current_section
        if previous:
            self.sections[previous].grid_remove()
            self.tabs[previous].configure(fg_color=t.RAIL, text_color=t.MUTED, border_width=0)
        self.sections[key].grid(row=1, column=0, sticky="ew")
        self.tabs[key].configure(fg_color=t.SUBTLE, text_color=t.TEXT,
                                 border_color=t.PRIMARY, border_width=t.SELECTED_WIDTH)
        self.current_section = key
        self.scroll_top()

    def show_cache(self):
        self.cache_panel.refresh()

    def cache_action(self):
        self.cache_panel.action()

    @property
    def game(self):
        return self.service.games.get(self.kind)

    def refresh(self):
        game = self.game
        self.location.configure(text=short(game.root, 66) if game else "Укажите корневую папку игры")
        if self.app.pages.get(self.app.current) is self:
            self.app.caption()
        self.history()
        self.status()
        self.show_cache()
        if not game:
            return
        if self.kind == "wot":
            self.read_battles()
        else:
            def show(result):
                if game == self.game:
                    info, hint = result
                    self.graphics.configure(text=info)
                    self.recommendation.configure(text=hint)
            self.app.job("video-info", "Чтение графики CS2…", lambda: video_summary(game), show)

    def choose(self):
        root = filedialog.askdirectory(parent=self.app, mustexist=True, title="Корневая папка игры")
        if not root:
            return
        root = Path(root)
        if not (root / CLIENTS[self.kind]).is_file() and not (
                self.kind == "rust" and (root / "output_log.txt").is_file()):
            return self.app.error(f"В выбранной папке не найден {CLIENTS[self.kind]}")
        if self.kind in self.service.pids:
            return self.app.error("Перед сменой папки закройте игру")
        if self.kind == "rust" and {"storage", "rust-read", "rust-warm", "rust-assets", "rust-profile"}.intersection(self.app.jobs):
            return self.app.note("Дождитесь завершения операции с файлами Rust")
        userdata = active_config(steam_folder()) if self.kind == "cs2" else None
        self.app.persist(**{self.kind + "_root": str(root)})
        self.service.discovered({self.kind: Game(self.kind, root, userdata)})

    def performance(self):
        card, head = self.card("Производительность", "pulse")
        self.location = t.label(card, "", "small", t.MUTED)
        self.location.grid(row=1, column=0, sticky="w", padx=16, pady=(0, 9))
        metrics = self.row(card, 2)
        for i, (key, name) in enumerate([("fps", "Средний FPS"), ("low", "1% low"),
                                         ("ms", "Кадр, мс"), ("temp", "GPU, °C")]):
            metrics.grid_columnconfigure(i, weight=1, uniform="metric")
            cell = t.frame(metrics)
            cell.grid(row=0, column=i, sticky="ew", padx=(0, 8 if i < 3 else 0))
            t.label(cell, name, "small", t.MUTED).grid(row=0, column=0, sticky="w", padx=12, pady=(6, 0))
            self.stats[key] = t.label(cell, "—", "number", t.TEXT, height=31)
            self.stats[key].grid(row=1, column=0, sticky="w", padx=12, pady=(0, 5))
        self.load = t.label(card, "", "small", t.MUTED, wraplength=620, justify="left")
        self.load.grid(row=3, column=0, padx=16, sticky="w", pady=(0, 9))
        row = self.row(card, 4, col=2)
        self.watch = t.button(row, "Монитор FPS", self.toggle_monitor, "outline", width=135)
        self.watch.grid(row=0, column=0, padx=(0, 8))
        self.measure = t.button(row, "Замерить 30 с", self.measure_now, width=144)
        self.measure.grid(row=0, column=1)
        self.measure_note = t.label(row, "", "small", t.MUTED)
        self.measure_note.grid(row=0, column=2, sticky="e")
        row = self.row(card, 5, col=2)
        for i, (name, option) in enumerate([("Автобустер", "boost"), ("Автозамер при запуске", "measure")]):
            var = self.options[option] = BooleanVar(value=self.service.option(self.kind, option))
            checked(row, name, var, lambda opt=option: self.change(opt)).grid(
                row=0, column=i, sticky="w", padx=(0, 16))
        self.boost_status = t.label(row, "", "small", t.TEXT)
        self.boost_status.grid(row=0, column=2, sticky="e")
        profile = self.row(card, 6, (0, 10), col=1)
        var = self.options["priority_only"] = BooleanVar(value=self.service.option(self.kind, "priority_only"))
        self.priority_check = checked(profile, "Только приоритет", var, lambda: self.change("priority_only"))
        self.priority_check.grid(row=0, column=0, padx=(0, 14), sticky="w")
        self.profile_note = t.label(profile, "", "small", t.MUTED, wraplength=405, justify="left")
        self.profile_note.grid(row=0, column=1, sticky="w")
        self.background_panel()
        report, header = self.card("Разбор замеров", "history")
        t.label(header, "Последние 20", "small", t.MUTED).grid(row=0, column=2)
        self.results = self.row(report, 1, (0, 14))

    def background_panel(self):
        card, head = self.card("Фоновые приложения", "sliders")
        t.button(head, "Добавить .exe", self.pick_background, "outline", width=135).grid(row=0, column=2)
        t.label(card, "Включите «Автобустер» и добавьте приложения. При следующем старте игры их приоритет CPU "
                "снизится до минимума. После выхода приоритеты вернутся. Steam и Discord исключены.",
                "small", t.MUTED, wraplength=610, justify="left").grid(row=1, column=0, padx=16, sticky="w")
        self.background_rows = self.row(card, 2, (10, 8))
        self.render_background()
        options = self.row(card, 3, (0, 5), col=2)
        for i, (key, title) in enumerate([("low_gpu", "Минимум для GPU"), ("trim_ram", "Освобождать ОЗУ")]):
            var = self.options[key] = BooleanVar(value=self.service.option(self.kind, key))
            check = checked(options, title, var, lambda name=key: self.change(name))
            check.grid(row=0, column=i, sticky="w", padx=(0, 18))
            if key == "trim_ram":
                self.trim_check = check
        self.trim_check.configure(state="disabled" if self.options["priority_only"].get() else "normal")
        t.label(card, "GPU — если поддерживает драйвер. При остатке менее 4 ГБ ОЗУ Windows сможет выгрузить "
                "часть памяти этих программ. При возврате к ним возможна задержка.",
                "small", t.MUTED, wraplength=610, justify="left").grid(row=4, column=0, padx=16, pady=(0, 12), sticky="w")

    def background_paths(self):
        return {Path(p) for p in self.app.settings.get(self.kind + "_background", []) if background_allowed(p)}

    def pick_background(self):
        exe = filedialog.askopenfilename(parent=self.app, title="Выберите фоновое приложение",
                                         filetypes=[("Приложение Windows", "*.exe")])
        if not exe:
            return
        if not background_allowed(exe):
            return self.app.note("Это приложение нельзя добавить в фон")
        self.save_background(self.background_paths() | {Path(exe)})

    def save_background(self, paths):
        self.app.persist(**{self.kind + "_background": [str(p) for p in sorted(paths)]})
        self.render_background()

    def render_background(self):
        clear(self.background_rows)
        paths = self.background_paths()
        if not paths:
            t.label(self.background_rows, "Приложения не выбраны", "small", t.MUTED).grid(row=0, column=0, sticky="w")
        for i, path in enumerate(sorted(paths)):
            t.label(self.background_rows, short(path, 60), "small", wraplength=428, justify="left").grid(
                row=i, column=0, sticky="w")
            t.button(self.background_rows, "Убрать", lambda p=path: self.save_background(paths - {p}),
                     "outline", width=85).grid(row=i, column=1, sticky="e", pady=2)

    def change(self, option):
        value = self.options[option].get()
        self.app.persist(**{self.kind + "_" + option: value})
        if option == "priority_only":
            self.trim_check.configure(state="disabled" if value else "normal")
        if option == "boost":
            self.service.suppressed.discard(self.kind)
            self.service.boost_sync()
        elif option == "measure" and value and self.kind in self.service.pids:
            self.measure_now()
        self.status()

    def toggle_monitor(self):
        monitor = self.service.monitors.get(self.kind)
        if monitor and not monitor.overlay_only:
            if monitor.overlay.corner:
                monitor.measure.clear()
                monitor.overlay_only = True
                self.service.samples.pop(self.kind, None)
            else:
                self.service.stop_monitor(self.kind)
        else:
            self.service.start_monitor(self.kind)
        self.status()

    def measure_now(self):
        self.service.start_monitor(self.kind, measure=True)
        self.status()

    def history(self):
        history = read_json(self.folder / self.kind / "measurements.json", [])
        show_report(self.results, history)

    def status(self):
        running = self.kind in self.service.pids
        monitor = self.service.monitors.get(self.kind)
        if monitor and monitor.overlay_only:
            monitor = None
        measuring = monitor and monitor.measure.is_set()
        data = self.service.samples.get(self.kind, {})
        priority_only = self.options["priority_only"].get()
        boosting = self.service.boost_snapshot(self.kind)[0]
        state = (running, monitor, bool(measuring), data, boosting, priority_only, bool(self.service.gsi),
                 self.app.replay.active, "gsi" in self.app.jobs, time.monotonic() - self.service.last_packet <= 12)
        if state == self.last_status:
            return
        self.last_status = state
        self.badge.configure(text="●  Игра запущена" if running else "Игра закрыта")
        for key, label in self.stats.items():
            label.configure(text=str(data.get(key, "—")))
        self.watch.configure(text="Остановить" if monitor else "Монитор FPS",
                             state="normal" if monitor or running else "disabled")
        self.measure.configure(text="Идёт замер…" if measuring else "Замерить 30 с",
                               state="normal" if running and not measuring else "disabled",
                               fg_color=t.PRIMARY if running and not measuring else t.BORDER)
        self.measure_note.configure(text=f"{data.get('seconds', 0)} из 30 с" if measuring else
                                    "Запустите игру для замера" if not running else "PresentMon")
        self.boost_status.configure(text={"priority": "Приоритет повышен", "boost": "Ускорение включено",
                                          "mixed": "Переключение…", "partial": "Частично"}.get(boosting, ""))
        editable = "normal" if boosting == "off" else "disabled"
        if self.priority_check.cget("state") != editable:
            self.priority_check.configure(state=editable)
        profile = ("Меняется только приоритет игры и фона. Питание и память без изменений."
                   if priority_only else "Автобустер повысит приоритет и сменит схему питания до выхода из игры.")
        if self.profile_note.cget("text") != profile:
            self.profile_note.configure(text=profile)
        if data:
            def metric(name, key, unit):
                if self.kind == "rust" and key + "_gb" in data:
                    used, total = data[key + "_gb"]
                    return f"{name} {used:g} / {total:g} ГБ"
                return f"{name} {data[key]}{unit}"
            line = "   •   ".join(metric(name, key, unit) for name, key, unit in [
                ("Ядро CPU", "cpu", "%"), ("GPU", "gpu", "%"), ("VRAM", "vram", "%"),
                ("ОЗУ", "ram", "%"), ("Чтение", "read", " МБ/с")] if key in data)
        else:
            line = ("Ожидание кадров…" if monitor else
                    "Диагностика рывков по нагрузке CPU, GPU, памяти и дисков")
        self.load.configure(text=line)
        if self.kind == "cs2":
            armed = bool(self.service.gsi)
            self.arm.configure(text="Отключить" if armed else "Включить автоклипы",
                               state="disabled" if "gsi" in self.app.jobs else "normal")
            if not armed:
                status = "Автоклипы выключены"
            elif not running:
                status = "Ожидание CS2"
            elif time.monotonic() - self.service.last_packet > 12:
                status = "Ожидание событий GSI"
            else:
                status = "GSI подключён"
            if armed and running:
                status += "   •   " + ("Идёт запись" if self.app.replay.active else "Запустите буфер")
            self.gsi_status.configure(text=status)

    def clip_panel(self):
        card, header = self.card("Автоклипы убийств", "video")
        self.arm = t.button(header, "Включить автоклипы", self.arm_clips, width=182)
        self.arm.grid(row=0, column=2)
        row = self.row(card, 1)
        self.gsi_status = t.label(row, bold=True)
        self.gsi_status.grid(row=0, column=0, sticky="w")
        t.button(row, "Экспорт GSI", self.export_events, "outline", "download", width=142).grid(row=0, column=1)
        t.label(card, "Записываются основной экран и системный звук через NVENC или AMF. Нужен файл GSI в game\\csgo\\cfg.",
                "small", t.MUTED, wraplength=620, justify="left").grid(row=2, column=0, padx=16, pady=(0, 12), sticky="w")

    def export_events(self):
        def done(result):
            path, _ = result
            os.startfile(path.parent)
            target = self.game.cfg if self.game else "game\\csgo\\cfg"
            messagebox.showinfo("Подключение CS2", f"Скопируйте только {CFG} в\n{target}\n"
                                "и перезапустите CS2. Затем включите автоклипы.", parent=self.app)
        self.app.job("gsi-export", "Экспорт GSI…", lambda: export_gsi(self.folder), done)

    def arm_clips(self):
        if not self.service.gsi:
            if not self.game or not (self.game.cfg / CFG).is_file():
                return self.app.error("Сначала экспортируйте GSI и подключите файл в папке CS2.")
        self.service.toggle_clips()
        self.status()

    def graphics_panel(self):
        card, header = self.card("Графика · RTX 3050 6 ГБ", "monitor")
        t.button(header, "Перечитать", self.refresh, "outline", width=123).grid(row=0, column=2)
        self.graphics = t.label(card, "Укажите путь к игре", bold=True)
        self.graphics.grid(row=1, column=0, padx=16, sticky="w")
        self.recommendation = t.label(card, "", "small", t.MUTED, wraplength=620, justify="left")
        self.recommendation.grid(row=2, column=0, padx=16, sticky="w", pady=(4, 12))

    def backup(self):
        game = self.game
        if not game:
            return self.app.error("Сначала укажите папку игры")

        def done(result):
            path, count = result
            self.app.note(f"Создана резервная копия. Файлов: {count}")
            os.startfile(path)
        self.app.job("profile-backup", "Копирование конфигов…",
                     lambda: backup_configs(game, self.folder), done)

    def editor_panel(self):
        card, header = self.card("Конфиги и прицел", "folder")
        t.button(header, "Резервная копия", self.backup, "outline", width=156).grid(row=0, column=2)
        row = self.row(card, 1)
        self.profile = t.entry(row, "Имя профиля")
        self.profile.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        t.button(row, "Создать autoexec.cfg", self.write_cfg, width=190).grid(row=0, column=1)
        row = self.row(card, 2, col=3)
        self.cross = []
        for column, (name, default) in enumerate([("Длина", "2"), ("Зазор", "-2"), ("Толщина", "0.5")]):
            t.label(row, name, "small", t.MUTED).grid(row=0, column=column, sticky="w")
            field = t.entry(row, width=88)
            field.insert(0, default)
            field.grid(row=1, column=column, sticky="w", padx=(0, 10))
            self.cross.append(field)
        self.colors = ["Красный", "Зелёный", "Жёлтый", "Синий", "Голубой"]
        self.color = t.combo(row, self.colors, width=130)
        self.color.set("Зелёный")
        t.label(row, "Цвет", "small", t.MUTED).grid(row=0, column=3, sticky="w")
        self.color.grid(row=1, column=3, sticky="w")
        self.dot = BooleanVar(value=False)
        checked(row, "Точка в центре", self.dot, None).grid(row=1, column=4, padx=(8, 0))
        t.label(card, "Бинды по одному на строку, например  mouse4 +voicerecord  или  f +lookatweapon",
                "small", t.MUTED).grid(row=3, column=0, padx=16, sticky="w")
        self.bindings = ctk.CTkTextbox(card, height=80, fg_color=t.SUBTLE, text_color=t.TEXT,
                                       font=t.font(), border_width=1, border_color=t.BORDER)
        self.bindings.grid(row=4, column=0, sticky="ew", padx=16, pady=(4, 12))

    def write_cfg(self):
        name = self.profile.get().strip()
        content = autoexec(self.bindings.get("1.0", "end"), *(e.get() for e in self.cross),
                           self.colors.index(self.color.get()), self.dot.get())
        def done(path):
            self.app.note("Профиль сохранён в NexaPC")
            os.startfile(path.parent)
        self.app.job("export", "Создание профиля…", lambda: export_config(self.folder, name, content), done)

    def battle_panel(self):
        card, header = self.card("Время входа в бой", "history")
        t.button(header, "Обновить", self.read_battles, "outline", width=110).grid(row=0, column=2)
        self.battles = self.row(card, 1)
        card, header = self.card("Повторы и настройки", "folder")
        t.button(header, "Резервная копия", self.backup, "outline", width=156).grid(row=0, column=2)
        row = self.row(card, 1)
        self.replays = t.label(row, "Папка повторов", "small", t.MUTED)
        self.replays.grid(row=0, column=0, sticky="w")
        t.button(row, "Открыть повторы", self.open_replays, "soft", "folder", width=169).grid(row=0, column=1)

    def open_replays(self):
        if self.game and (self.game.root / "replays").is_dir():
            os.startfile(self.game.root / "replays")
        else:
            self.app.note("Папка replays не найдена")

    def read_battles(self):
        game = self.game
        if not game:
            return
        def scan():
            return battle_times(game.root / "game.log"), list((game.root / "replays").glob("*.wotreplay"))
        def done(result):
            if self.game != game:
                return self.read_battles()
            rows, replays = result
            self.replays.configure(text=f"Сохранено повторов: {len(replays)}")
            clear(self.battles)
            if not rows:
                t.label(self.battles, "В game.log пока нет завершённых загрузок", color=t.MUTED
                        ).grid(row=0, column=0, sticky="w")
            for i, (date, kind, seconds) in enumerate(rows):
                t.label(self.battles, f"{date:%d.%m.%Y   %H:%M:%S}", color=t.MUTED).grid(
                    row=i, column=0, sticky="w", pady=3)
                t.label(self.battles, kind).grid(row=i, column=1, padx=24)
                bar = t.progress(self.battles)
                bar.configure(width=150)
                bar.set(min(1, seconds / max(x[2] for x in rows)))
                bar.grid(row=i, column=2, padx=14)
                t.label(self.battles, f"{seconds:.2f} с", bold=True, width=80, anchor="e").grid(row=i, column=3)
        self.app.job("battle-log", "Чтение журнала WoT…", scan, done)


class CS2Page(GamePage):
    def __init__(self, app):
        super().__init__(app, "cs2")


class TanksPage(GamePage):
    def __init__(self, app):
        super().__init__(app, "wot")
