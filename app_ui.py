"""NexaPC Suite main window and the single UI-thread dispatch queue."""
import ctypes as ct
from ctypes import wintypes
import os
import logging
import queue
import shutil
import threading
from datetime import datetime
from tkinter import Text, messagebox

import customtkinter as ctk
import psutil
from PIL import ImageGrab, ImageTk

import theme as t
from modules import windows_startup
from modules.booster import Booster
from modules.clipper import Replay
from modules.common import DATA, read_json, save_json
from modules.mod_manager import Games
from modules.game_cache import GameCache
from modules.game_sessions import Sessions
from modules.symlink_tool import Mover
from modules.tray_hotkeys import Tray
from views.base import short
from views.rendering import WindowFrame, titlebar
from views.storage import Storage
from views.games import ModPage
from views.boost import BoostPage
from views.clips import ClipsPage
from views.game_hub import CS2Page, TanksPage
from views.rust import RustPage
from views.help_panel import HelpPanel

PAGES = [
    ("Очистка и SSD", "ssd", "Временные файлы, перенос папок и кэш игр", Storage),
    ("Менеджер модов", "mods", "Профили игр, наборы модов и восстановление оригиналов", ModPage),
    ("Игровой бустер", "boost", "Управление фоновыми процессами и приоритетом игр", BoostPage),
    ("Клиппер", "video", "Мгновенные повторы с системным звуком", ClipsPage),
    ("Counter-Strike 2", "cs2", "Карты, монитор FPS, клипы и конфиги", CS2Page),
    ("World of Tanks", "wot", "Карты, время входа в бой и повторы", TanksPage),
    ("Rust", "rust", "Запуск, подключение к серверу и производительность", RustPage),
]


# Windows can return zero DPI briefly when switching displays or unlocking.
_read_dpi = ctk.ScalingTracker.get_window_dpi_scaling


def _safe_dpi(tracker, window):
    return _read_dpi(window) or tracker.window_dpi_scaling_dict.get(window) or 1.0


ctk.ScalingTracker.get_window_dpi_scaling = classmethod(_safe_dpi)


class App(ctk.CTk):
    def _windows_set_titlebar_color(self, color_mode):
        if hasattr(self, "chrome"):
            titlebar(self, color_mode)

    def __init__(self, data=DATA, *, isolated=False, start_hidden=False):
        settings_path = data / "settings.json"
        settings = read_json(settings_path, {})
        ctk.set_appearance_mode("Light" if settings.get("theme") == "light" else "Dark")
        super().__init__(fg_color=t.BG)
        self.withdraw()
        self.isolated = isolated
        t.icon.cache_clear()
        self.title("NexaPC Suite")
        self.minsize(990, 640)
        width = min(1140, int(self.winfo_screenwidth()/self._get_window_scaling()) - 40)
        height = min(820, int(self.winfo_screenheight()/self._get_window_scaling()) - 84)
        self.geometry(f"{max(990, width)}x{max(640, height)}")
        self.protocol("WM_DELETE_WINDOW", self.hide)
        self.after(300, self.set_icon)
        self.data = data
        self.settings_path = settings_path
        self.settings = settings
        self.events = queue.Queue()
        self.jobs = {}
        self.exiting = False
        self.mover = Mover(data)
        self.games = Games(data, data / 'F') if isolated else Games(data)
        self.game_cache = (GameCache(data, data / "D", data / "C/FastGameCache")
                           if isolated else GameCache(data))
        self.clear_standby = ctk.BooleanVar(value=self.settings.get("clear_standby", False))
        self.booster = Booster(data)
        self.replay = Replay(data / "clips", data / "bin") if isolated else Replay()
        self.tray = None if isolated else Tray(t.logo(), self.post)
        self.sessions = Sessions(self)
        self.pages = {}
        self.current = -1
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self.visible_page = None
        self.update_idletasks()  # create the real TkTopLevel HWND while still withdrawn
        self.chrome = WindowFrame(self)
        self.grid_columnconfigure(2, minsize=round(12 * self._get_window_scaling()))
        self.scrollbar = ctk.CTkScrollbar(self, command=self.scroll_command, width=12, fg_color=t.BG,
                                         button_color=t.EDGE, button_hover_color=t.MUTED)
        self.bind("<MouseWheel>", self.mouse_wheel, add="+")
        self.masthead()
        self.sidebar()
        self.header()
        self.footer()
        # Build once, but map only the visible page. Tk paints on the next idle turn.
        for index in range(len(PAGES)):
            self.page(index)
        self.help_panel = HelpPanel(self)
        self.update_idletasks()
        self.select(0)
        self.update_idletasks()
        self._windows_set_titlebar_color(ctk.get_appearance_mode())
        if not start_hidden:
            self.deiconify()
        self.after(60, self.dispatch)
        self.end_metrics = threading.Event()
        if not isolated:
            self.sessions.start()
            self.page(3).refresh()
            self.tray.start(self.settings.get("hotkey", "alt+f10"))
            if start_hidden:
                self.after(5000, self.ensure_tray)
            self.job("startup", "Проверка автозапуска…", windows_startup.enabled,
                     self.show_startup, lambda: self.show_startup(False))
            threading.Thread(target=self.metrics, daemon=True, name="Metrics").start()
            if self.booster.active:
                self.after(100, lambda: self.toggle_boost(restore=True))

    def masthead(self):
        bar = t.frame(self, height=60)
        bar.grid(row=0, column=0, columnspan=3, sticky="ew")
        bar.grid_propagate(False)
        bar.grid_columnconfigure(1, weight=1)
        bar.grid_rowconfigure(0, weight=1)
        self.glint = t.label(bar, image=t.header_arc(), width=570, height=60)
        self.glint.place(relx=0.54, rely=1, anchor="s")
        t.label(bar, "  NexaPC Suite", "brand", image=t.icon("brand", size=40), compound="left",
                height=42).grid(row=0, column=0, padx=(17, 0))
        if self.chrome.attached:
            for i, (name, action) in enumerate((("minimize", self.iconify), ("maximize", self.maximize),
                                                 ("close", self.hide))):
                button = t.button(bar, "", action, "quiet", image=t.icon(name, t.TEXT, 16),
                                  hover_color=t.DANGER_BG if name == "close" else t.TINT,
                                  width=40, height=32)
                button.grid(row=0, column=2+i, padx=(1, 12 if i == 2 else 1))
                if name == "maximize":
                    self.max_button = button
            self._zoomed = False
            self.bind("<Configure>", self._sync_maximize, add="+")

    def maximize(self):
        self.state("normal" if self.state() == "zoomed" else "zoomed")

    def _sync_maximize(self, event):
        if event.widget is self:
            zoomed = self.state() == "zoomed"
            if self._zoomed != zoomed:
                self._zoomed = zoomed
                self.max_button.configure(image=t.icon("restore" if zoomed else "maximize", t.TEXT, 16))

    def header(self):
        top = t.frame(self)
        top.grid(row=1, column=1, columnspan=2, sticky="ew", padx=20, pady=(12, 16))
        top.grid_columnconfigure(0, weight=1)
        self.heading = t.label(top, "", "page", height=32)
        self.heading.grid(row=0, column=0, sticky="w")
        self.subtitle = t.label(top, "", "small", t.MUTED, height=20)
        self.subtitle.grid(row=1, column=0, sticky="w")
        t.button(top, "Снимок  F8", self.screenshot, "outline", "camera",
                 font=t.font("small", True), width=105).grid(row=0, column=1, rowspan=2)
        self.help_open = False
        self.help_button = t.button(top, "Справка  F1", self.toggle_help, "outline", "help",
                                    font=t.font("small", True), width=113)
        self.help_button.grid(row=0, column=2, rowspan=2, padx=(8, 12))
        scheme = t.frame(top, fg_color=t.RAIL, corner_radius=9)
        scheme.grid(row=0, column=3, rowspan=2)
        self.theme_buttons = {}
        for i, (mode, symbol) in enumerate((("light", "sun"), ("dark", "moon"))):
            option = t.button(scheme, "", lambda m=mode: self.set_theme(m), "quiet",
                              image=t.icon(symbol, t.MUTED, 17), width=34, height=28)
            option.grid(row=0, column=i, padx=(3, 1) if not i else (1, 3), pady=3)
            self.theme_buttons[mode] = option
        self.update_theme_button()
        self.bind("<F8>", self.screenshot, add="+")
        self.bind("<F1>", lambda _: self.toggle_help(), add="+")
        self.bind("<Escape>", lambda _: self.close_help(), add="+")

    def footer(self):
        bottom = t.frame(self)
        bottom.grid(row=3, column=1, columnspan=2, padx=20, pady=(3, 6), sticky="ew")
        bottom.grid_rowconfigure(1, minsize=6)
        bottom.grid_columnconfigure(1, weight=1)
        self.dot = t.label(bottom, "●", "tiny", t.MUTED)
        self.dot.grid(row=0, column=0)
        self.status = t.label(bottom, "Готово к работе", "small", t.MUTED, wraplength=550, justify="left")
        self.status.grid(row=0, column=1, sticky="w", padx=7)
        t.label(bottom, "  Тестовый режим" if self.isolated else "  Администратор", "small",
                t.MUTED, image=t.icon("shield", t.MUTED, 15), compound="left").grid(row=0, column=3)
        self.busy = t.progress(bottom, height=3)
        self.busy.configure(mode="indeterminate")

    def update_theme_button(self):
        current = ctk.get_appearance_mode().lower()
        for mode, button in self.theme_buttons.items():
            active = mode == current
            if not active:
                self.theme_button = button
            button.configure(fg_color=t.SURFACE if active else t.RAIL,
                             image=t.icon("sun" if mode == "light" else "moon", t.TEXT if active else t.MUTED, 17))

    def set_theme(self, mode):
        if ctk.get_appearance_mode().lower() == mode:
            return
        self.persist(theme=mode)
        ctk.set_appearance_mode(mode)
        self.update_theme_button()

    def set_icon(self):
        self.logo_image = ImageTk.PhotoImage(t.logo(), master=self)
        self.iconphoto(True, self.logo_image)

    def sidebar(self):
        left = t.frame(self, fg_color=t.BG, width=214)
        left.grid(row=1, column=0, rowspan=3, sticky="nsw")
        left.grid_propagate(False)
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(10, weight=1)
        t.frame(left, fg_color=t.BORDER, bg_color=t.BORDER, width=1).grid(row=0, column=1, rowspan=14, sticky="ns")
        for row, title in ((1, "Инструменты"), (6, "Игры")):
            t.label(left, title, "small", t.MUTED, True, height=18).grid(
                row=row, column=0, padx=19, sticky="w", pady=(9 if row == 1 else 15, 4))
        self.nav = []
        self.nav_fonts = (t.font("nav"), t.font("nav", True))
        for i, (title, symbol, *_rest) in enumerate(PAGES):
            b = t.button(left, "  " + title, lambda n=i: self.select(n), "quiet",
                         anchor="w", height=36, corner_radius=18, font=self.nav_fonts[0],
                         border_spacing=6, text_color=t.MUTED, image=t.icon(symbol, t.MUTED, 18))
            b.grid(row=i+2+(i >= 4), column=0, padx=10, pady=1, sticky="ew")
            self.nav.append(b)
        widget = t.frame(left)
        widget.grid(row=11, column=0, padx=16, pady=(6, 10), sticky="ew")
        for column in (0, 1):
            widget.grid_columnconfigure(column, weight=1, uniform="half")
        t.rule(widget, 0, span=2, pad=0)
        t.label(widget, "Бустер", bold=True).grid(row=1, column=0, sticky="w", pady=(10, 8))
        self.boost_badge = t.Badge(widget, width=68, height=24)
        self.boost_badge.caption.configure(cursor="hand2")
        self.boost_badge.caption.bind("<Button-1>", lambda _: self.select(2))
        self.boost_badge.grid(row=1, column=1, sticky="e", pady=(10, 8))
        self.boost_badge.bind("<Button-1>", lambda _: self.select(2))
        self.update_boost_badge()
        self.gauges = []
        for i, name in enumerate(("C:  свободно", "F:  свободно", "ОЗУ", "CPU")):
            cell = t.frame(widget)
            cell.grid(row=min(i, 2)+2, column=int(i == 3), columnspan=2 if i < 2 else 1,
                      sticky="ew", padx=(6 if i == 3 else 0, 6 if i == 2 else 0), pady=(0, 8))
            cell.grid_columnconfigure(0, weight=1)
            t.label(cell, name, "small", t.MUTED, height=18).grid(row=0, column=0, sticky="w")
            val = t.label(cell, "—", "small", bold=True, height=18)
            val.grid(row=0, column=1, sticky="e")
            bar = t.progress(cell, height=4)
            bar.configure(width=32)
            bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
            bar.set(0)
            self.gauges.append((val, bar))
        t.rule(widget, 5, span=2, pad=0)
        self.auto_var = ctk.BooleanVar(value=False)
        self.auto = t.switch(left, "Автозапуск в трее", self.auto_var, self.toggle_startup)
        self.auto.configure(width=175)
        self.auto.grid(row=12, column=0, padx=16, sticky="w", pady=(0, 7))
        t.button(left, "Ярлык на рабочий стол", self.create_shortcut, "outline", "plus",
                 height=31, font=t.font("small", True)).grid(
            row=13, column=0, padx=15, pady=(0, 14), sticky="ew")

    def ensure_tray(self):
        if not self.tray.ready:
            self.deiconify()

    def show_startup(self, value):
        self.auto_var.set(value)
        self.auto.configure(state="normal")

    def toggle_startup(self):
        value = self.auto_var.get()
        self.auto.configure(state="disabled")
        self.job("startup", "Изменение автозапуска…", lambda: windows_startup.set_enabled(value),
                 self.show_startup, lambda: self.show_startup(not value))

    def create_shortcut(self):
        self.job("shortcut", "Создание ярлыка…", lambda: windows_startup.shortcut(t.logo()),
                 lambda _: self.note("Ярлык NexaPC Suite создан на рабочем столе"))

    def metrics(self):
        psutil.cpu_percent()
        while not self.end_metrics.is_set():
            values = []
            for drive in ("C:\\", "F:\\"):
                try:
                    usage = shutil.disk_usage(drive)
                    values.append((f"{usage.free/1024**3:.1f} ГБ", usage.free/usage.total))
                except OSError:
                    values.append(("—", 0))
            for percent in (psutil.virtual_memory().percent, psutil.cpu_percent()):
                values.append((f"{percent:.0f}%", percent/100))
            self.call(self.show_metrics, values)
            self.end_metrics.wait(2)

    def show_metrics(self, values):
        for i, ((value, bar), (text, ratio)) in enumerate(zip(self.gauges, values)):
            if value.cget("text") != text:
                value.configure(text=text)
            alert = ratio < 0.05 if i < 2 else ratio > 0.9
            color = t.DANGER_BG if alert and text != "—" else t.MUTED if i >= 2 else t.PRIMARY
            if bar.cget("progress_color") != color:
                bar.configure(progress_color=color)
            if bar.get() != ratio:
                bar.set(ratio)

    def page(self, index):
        if index not in self.pages:
            self.pages[index] = PAGES[index][3](self)
        return self.pages[index]

    def scroll_command(self, action, *args):
        if action == "scroll":
            self.visible_page.wheel(int(args[0]) * 32)
        elif action == "moveto":
            self.visible_page.yview_moveto(args[0])

    def mouse_wheel(self, event):
        if not event.delta or event.state & 1:
            return
        widget = event.widget
        while widget is not self.visible_page:
            if widget is None or isinstance(widget, Text):
                return
            widget = getattr(widget, "master", None)
        self.visible_page.wheel(-event.delta * 96 / 120)

    def _show_page(self, page):
        if self.visible_page is page:
            return
        if self.visible_page is not None:
            self.visible_page.stop_motion()
            self.focus_set()
            self.visible_page.grid_remove()
        self.visible_page = page
        page.grid(row=2, column=1, sticky="nsew")
        page.sync_scrollbar()

    def toggle_help(self):
        if self.help_open:
            return self.close_help()
        self.help_panel.show(self.current)
        self._show_page(self.help_panel)
        self.help_open = True
        self.help_button.configure(text="Закрыть  Esc", image=t.icon("close", t.TEXT, 16))

    def close_help(self):
        if self.help_open:
            self._show_page(self.pages[self.current])
            self.help_open = False
            self.help_button.configure(text="Справка  F1", image=t.icon("help", t.TEXT, 16))

    def caption(self):
        page = self.pages[self.current]
        game = getattr(page, "game", None)
        self.subtitle.configure(text=short(game.root, 49) if game else PAGES[self.current][2])

    def select(self, index):
        if self.current == index:
            return self.close_help()
        page = self.pages[index]
        previous, self.current = self.current, index
        self._show_page(page)
        self.close_help()
        self.heading.configure(text=PAGES[index][0])
        self.caption()
        for i in (previous, index):
            if i < 0:
                continue
            active = index == i
            ink = t.ON_PRIMARY if active else t.MUTED
            self.nav[i].configure(fg_color=t.PRIMARY if active else t.BG,
                                  hover_color=t.HOVER if active else t.SUBTLE, text_color=ink,
                                  image=t.icon(PAGES[i][1], ink, 18), font=self.nav_fonts[active])
        page.opened()

    def persist(self, **changes):
        self.settings.update(changes)
        save_json(self.settings_path, self.settings)

    def call(self, fn, *args):
        self.events.put((fn, args))

    def post(self, action, message=""):
        self.call(self.action, action, message)

    def action(self, action, message):
        if self.exiting:
            return
        if action == "open":
            if self.state() in ("withdrawn", "iconic"):
                self.deiconify()
            self.lift()
            self.focus_force()
        elif action == "snip":
            if self.window_active():
                self.after(300, self.snip_if_active)
        elif action == "exit":
            self.quit_app()
        elif action == "boost":
            self.toggle_boost()
        elif action == "save":
            self.page(3).save()
        elif action == "error":
            self.error(message)

    def dispatch(self):
        try:
            for _ in range(60):
                fn, args = self.events.get_nowait()
                fn(*args)
        except queue.Empty:
            pass
        finally:
            if self.winfo_exists():
                self.after(60, self.dispatch)

    def window_active(self):
        foreground = ct.WinDLL("user32").GetForegroundWindow
        foreground.restype = wintypes.HWND
        return self.state() in ("normal", "zoomed") and foreground() == int(str(self.wm_frame()), 0)

    def snip_if_active(self):
        # Let the user's usual screenshot tool take focus first.
        if not self.exiting and self.window_active():
            try:
                os.startfile("ms-screenclip:")
            except OSError:
                self.screenshot()

    def screenshot(self, event=None):
        if self.state() in ("withdrawn", "iconic") or "screenshot" in self.jobs:
            return
        hwnd = int(str(self.wm_frame()), 0)
        if not hwnd:
            return self.note("Окно недоступно для снимка", error=True)
        image = ImageGrab.grab(window=hwnd)
        path = self.data / "Screenshots" / datetime.now().strftime("NexaPC_%Y%m%d_%H%M%S_%f.png")

        def save():
            path.parent.mkdir(parents=True, exist_ok=True)
            image.save(path, compress_level=2)
            return path

        self.job("screenshot", "Сохраняю снимок…", save, lambda p: self.note(f"Снимок: {p}"))

    def note(self, text, error=False, notify=False):
        self.status.configure(text=short(str(text).replace("\n", " "), 80),
                              text_color=t.ERROR if error else t.MUTED)
        self.dot.configure(text_color=t.DANGER_BG if error else t.MUTED)
        if notify and self.tray and self.state() == "withdrawn":
            self.tray.notify(str(text)[:230])

    def error(self, text):
        self.note(text, True, True)
        if self.state() != "withdrawn":
            messagebox.showwarning("NexaPC Suite", str(text)[:1200], parent=self)

    def report_callback_exception(self, exc, value, tb):
        logging.error("UI failure", exc_info=(exc, value, tb))
        self.error(str(value))

    def job(self, key, message, work, done=None, failed=None):
        file_jobs = {"storage", "games", "rust-warm", "rust-profile"}
        if key in file_jobs and file_jobs.intersection(self.jobs):
            self.note("Дождитесь завершения операции с файлами")
            return
        if key in self.jobs or self.exiting and key != "shutdown":
            self.note("Операция уже выполняется")
            return
        self.jobs[key] = message
        self.note(message)
        if len(self.jobs) == 1:
            self.busy.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(3, 0))
            self.busy.start()

        def finish(success, value):
            self.jobs.pop(key, None)
            if not self.jobs:
                self.busy.stop()
                self.busy.grid_remove()
            self.note(next(iter(self.jobs.values()), "Готово"))
            if success:
                if done:
                    done(value)
            else:
                if failed:
                    failed()
                self.error(value)

        def perform():
            try:
                result = work()
            except Exception as error:
                logging.exception("Worker %s", key)
                self.call(finish, False, str(error) or type(error).__name__)
            else:
                self.call(finish, True, result)
        threading.Thread(target=perform, name="Nexa-" + key, daemon=True).start()

    def update_boost_badge(self):
        if "boost" in self.jobs:
            text = "…"
        elif not self.booster.active:
            text = "Выкл"
        elif self.booster.state.get("mode") == "partial":
            text = "Частично"
        else:
            text = "Вкл"
        self.boost_badge.configure(text=text, border_color=t.PRIMARY if self.booster.active else t.EDGE)

    def toggle_boost(self, restore=False, automatic=None):
        if "boost" in self.jobs:
            return
        if not restore and automatic is None:
            self.sessions.manual_override()
        if self.booster.active or restore:
            action = self.booster.restore
        else:
            selected = list(self.pages[2].selected) if 2 in self.pages and not automatic else []
            games = [str(automatic)] if automatic else list(self.settings.get("executables", []))
            clear = self.clear_standby.get()
            owner = self.sessions.auto_owner if automatic else None
            priority_only = bool(owner and self.sessions.option(owner[0], "priority_only"))
            options = {}
            if owner:
                kind = owner[0]
                options = dict(lowered=self.settings.get(kind + "_background", []),
                               low_gpu=self.sessions.option(kind, "low_gpu"),
                               trim_ram=self.sessions.option(kind, "trim_ram"))
            action = lambda: self.booster.start(selected, games, clear_standby=clear,
                                                priority_only=priority_only, **options)

        def complete(warnings):
            self.update_boost_badge()
            on = self.booster.active
            if 2 in self.pages:
                self.page(2).sync()
            if automatic and not on:
                self.sessions.auto_failed()
                message = "Автобустер не включён"
            elif on:
                message = {"priority": "Повышен приоритет игры", "partial": "Режим применён частично"}.get(
                    self.booster.state.get("mode"), "Ускорение включено")
            else:
                message = "Обычный режим восстановлен"
            self.note(message, notify=True)
            if warnings:
                self.error(warnings)
        def failed():
            self.update_boost_badge()
            if automatic:
                self.sessions.auto_failed()

        self.job("boost", "Переключение режима…", action, complete, failed)
        self.update_boost_badge()

    def destroy(self):
        self.visible_page.stop_motion()
        self.chrome.detach()
        super().destroy()
        t.font.cache_clear()
        t.header_arc.cache_clear()
        t.icon.cache_clear()

    def hide(self):
        self.visible_page.stop_motion()
        if self.tray and self.tray.ready:
            self.withdraw()
        else:
            self.quit_app()

    def quit_app(self):
        if self.exiting:
            return
        self.exiting = True
        self.visible_page.stop_motion()
        panel = self.page(6).cache_panel
        for operation in (panel.stopping, panel.recording):
            if operation:
                operation.set()
        self.finish_exit()

    def finish_exit(self):
        if self.jobs:
            self.note("Завершение текущих операций…")
            self.after(250, self.finish_exit)
            return

        def shutdown():
            self.sessions.shutdown()
            self.replay.stop()
            message = self.booster.restore()
            if message:
                raise RuntimeError(message)
            if self.tray:
                self.tray.stop()

        def closed(_):
            self.end_metrics.set()
            self.after_idle(self.destroy)

        def failed():
            self.exiting = False
            self.deiconify()
        self.job("shutdown", "Восстановление системы…", shutdown, closed, failed)
