from tkinter import BooleanVar
import theme as t
from modules.fps_overlay import FIELDS, POSITIONS
from modules.tray_hotkeys import overlay_key, check_conflict
from .base import Page
from .clips import ClipsPage


class OverlayPage(Page):
    capture_index = 12
    bind_key = ClipsPage.bind_key
    read_key = ClipsPage.read_key

    def __init__(self, app):
        super().__init__(app)
        self.capturing = False
        card, header = self.card("Показать в активной игре", "pulse")
        row = self.row(card, 1, col=0)
        self.hotkey = t.label(row, overlay_key(app.settings).upper(), bold=True)
        self.hotkey.grid(row=0, column=0, sticky="w")
        self.change = t.button(row, "Задать", self.bind_key, "outline", width=120)
        self.change.grid(row=0, column=1, padx=(0, 12))
        self.position = t.combo(row, list(POSITIONS), self.place, 185)
        self.position.set(next((k for k,v in POSITIONS.items() if v == app.settings.get("overlay_corner")), "Слева сверху"))
        self.position.grid(row=0, column=2)
        self.hint(card, 2, "Нажмите в игре для показа или скрытия. Используйте оконный режим без рамки.")
        card, header = self.card("Показатели", "monitor")
        self.flags = {}
        names = ["FPS", "Время кадра", "Задержка вывода", "Пинг 1.1.1.1", "Температура GPU",
                 "Загрузка GPU", "Видеопамять", "Загрузка CPU", "ОЗУ"]
        for i,(key,name) in enumerate(zip(FIELDS,names)):
            if i%3 == 0:
                row = self.row(card, 1+i//3)
                for col in range(3):
                    row.grid_columnconfigure(col, weight=1, uniform="field")
            var = self.flags[key] = BooleanVar(value=key in app.settings.get("overlay_fields", ["fps"]))
            self.check(row, i%3, name, var, lambda k=key:self.choose(k))
        self.hint(card, 4, "Пинг до 1.1.1.1, не до сервера игры. Задержка вывода — от Present до показа кадра.")
        card, header = self.card("Автопоказ при запуске", "games")
        row = self.row(card, 1)
        self.games = {}
        for i,(kind,name) in enumerate([("cs2","CS2"),("wot","World of Tanks"),("rust","Rust"),("pubg","PUBG")]):
            row.grid_columnconfigure(i, weight=1, uniform="game")
            var = self.games[kind] = BooleanVar(value=bool(app.settings.get(kind+"_overlay")))
            self.check(row, i, name, var, lambda k=kind:self.auto(k), 143)
        self.hint(card, 2, "Для других игр используйте горячую клавишу. Требуется bin/PresentMon.exe 2.3.1 x64.")

    def hint(self, card, index, text):
        t.label(card, text, "small", t.MUTED, wraplength=650, justify="left").grid(
            row=index, column=0, sticky="w", padx=16, pady=(0,14))

    def check(self, row, col, name, var, callback, width=188):
        t.check(row,var,callback,text=name,width=width).grid(row=0,column=col,sticky="w")

    def place(self, name):
        self.app.persist(overlay_corner=POSITIONS[name])
        self.app.sessions.update_overlays()

    def choose(self, key):
        fields = [k for k,v in self.flags.items() if v.get()]
        if not fields:
            self.flags[key].set(True)
            return self.app.note("Оставьте хотя бы один показатель")
        self.app.persist(overlay_fields=fields)
        self.app.sessions.update_overlays()

    def auto(self, kind):
        self.app.sessions.set_overlay(kind, self.games[kind].get())

    def finish_key(self, key):
        self.capturing = False
        self.change.configure(text="Задать")
        try:
            if key != "cancel":
                check_conflict(key, self.app.settings.get("hotkey","alt+f10"))
                self.app.tray.bind("overlay", key)
                self.app.persist(overlay_key=key)
        except Exception as exc:
            self.app.error(str(exc))
        self.hotkey.configure(text=overlay_key(self.app.settings).upper())
