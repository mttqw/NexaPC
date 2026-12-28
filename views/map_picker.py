"""Shared CS2 / WoT map browser with persistent selections and a bounded tile grid."""
from tkinter import BooleanVar

import theme as t
from modules.common import size_text
from .base import short


def map_title(path):
    name = path.stem.lower()
    if name.startswith(("de_", "cs_", "ar_")):
        name = name[3:]
    return {"dust2": "Dust II", "cbble": "Cobblestone"}.get(name, name.replace("_", " ").title())


def variant(path):
    stem = path.stem.lower()
    for suffix, label in (("_scc", "SCC"), ("_ls26_1", "LS 26"), ("_ls26_2", "LS 26"),
                          ("_sm25", "SM 25"), ("_sm24", "SM 24"), ("_nom", "NOM")):
        if stem.endswith(suffix):
            return label
    return ""


def normalized(text):
    return text.casefold().replace("ё", "е").replace("_", " ").strip()


class MapPicker:
    def __init__(self, parent, changed, kind="cs2"):
        self.changed = changed
        self.kind = kind
        self.root = None
        self.files, self.names, self.modes = {}, {}, {}
        self.chosen, self.returns = set(), set()
        self.pictures = {}
        self.query, self.mode = "", "all"
        self.page = 0
        self.only_selected = False
        self.page_size = 9
        self.items = {}
        self.slots = []
        self.tabs = {}
        self.panel = t.frame(parent)
        self.panel.grid(row=1, column=0, sticky="ew", padx=t.PADX, pady=(0, 10))
        self.panel.grid_columnconfigure(0, weight=1)
        tools = t.frame(self.panel)
        tools.grid(row=0, column=0, sticky="ew")
        if self.kind == "wot":
            options = [("all", "На диске", 95), ("base", "Основные", 93),
                       ("special", "Особые", 80), ("ssd", "На SSD", 96)]
        else:
            options = [("all", "На диске", 84), ("2v2", "Напарники", 105),
                       ("competitive", "Соревновательный", 155), ("ssd", "На SSD", 90)]
        for i, (key, title, width) in enumerate(options):
            tab = t.button(tools, title, lambda k=key: self.set_mode(k), "quiet",
                           height=32, width=width, font=t.font("small", True))
            tab.grid(row=0, column=i, padx=(0, 3), sticky="w")
            self.tabs[key] = tab
        tools.grid_columnconfigure(len(options), weight=1)
        search_box = t.frame(tools, fg_color=t.SUBTLE, border_color=t.BORDER, border_width=1, corner_radius=10)
        search_box.grid(row=0, column=len(options), sticky="ew", padx=(10, 0))
        search_box.grid_columnconfigure(1, weight=1)
        t.label(search_box, image=t.icon("scan", t.MUTED, 16), width=17).grid(row=0, column=0, padx=(10, 3))
        self.search = t.entry(search_box, "Поиск карты", width=90)
        self.search.configure(height=28, border_width=0)
        self.search.grid(row=0, column=1, sticky="ew", pady=3, padx=(0, 6))
        self.search.bind("<KeyRelease>", lambda _: self.filter())
        self.search.bind("<<Paste>>", lambda _: self.panel.after_idle(self.filter))
        self.search.bind("<<Cut>>", lambda _: self.panel.after_idle(self.filter))
        self.tiles = t.frame(self.panel)
        self.tiles.grid(row=1, column=0, sticky="ew", pady=(8, 4))
        for i in range(3):
            self.tiles.grid_columnconfigure(i, weight=1, uniform="map")
        self.empty = t.label(self.tiles, "", color=t.MUTED, anchor="center", height=82)
        actions = t.frame(self.panel)
        actions.grid(row=2, column=0, sticky="ew", pady=(2, 1))
        actions.grid_columnconfigure(2, weight=1)
        self.all_button = t.button(actions, "Выбрать все", self.select_visible, "soft", width=145,
                                   font=t.font("small", True), height=30)
        self.all_button.grid(row=0, column=0, padx=(0, 4))
        self.clear_btn = t.button(actions, "Сбросить", self.reset, "quiet", width=92, height=30,
                                  font=t.font("small", True))
        self.clear_btn.grid(row=0, column=1)
        self.review = t.button(actions, "Выбранные", self.review_selection, "quiet", "check", width=140,
                               height=30, font=t.font("small", True))
        self.review.grid(row=0, column=2, sticky="w", padx=4)
        self.back = t.button(actions, "", lambda: self.turn(-1), "outline", "back", height=30, width=32)
        self.back.grid(row=0, column=3)
        self.position = t.label(actions, "", "small", t.MUTED, width=70, anchor="center")
        self.position.grid(row=0, column=4)
        self.next = t.button(actions, "", lambda: self.turn(1), "outline", "next", height=30, width=32)
        self.next.grid(row=0, column=5)
        self.panel.grid_remove()

    @property
    def returning(self):
        return self.mode == "ssd"

    @property
    def selected(self):
        return self.returns if self.returning else self.chosen

    def load(self, root, files, modes, names=None):
        if root != self.root:
            self.chosen.clear()
            self.returns.clear()
            if self.search.get():
                self.search.delete(0, "end")
            self.query, self.mode = "", "all"
            self.only_selected = False
            self.page = 0
            self.pictures.clear()
        self.root = root
        self.modes = modes
        cached = modes.get("ssd", set())
        self.chosen.intersection_update({p for p in files if p.stem not in cached and self.files.get(p) == files[p]})
        self.returns.intersection_update({p for p in files if p.stem in cached and self.files.get(p) == files[p]})
        if not self.selected:
            self.only_selected = False
        self.files = files
        self.names = names or {p: map_title(p) for p in files}
        self.tabs["all"].configure(text=f"Диск {root.drive}" if root.drive else "На диске")
        self.tabs["ssd"].configure(text=f"На SSD · {len(cached)}")
        self.panel.grid()
        self.render()

    def set_pictures(self, root, pictures):
        if root == self.root:
            self.pictures = {stem: t.thumbnail(image) for stem, image in pictures.items()}
            for path, (tile, *_rest) in self.items.items():
                self.show_art(tile, path)

    def title(self, path):
        tag = variant(path) if self.kind == "wot" else ""
        return self.names[path] + (f" · {tag}" if tag else "")

    def selection(self):
        return {p: self.files[p] for p in sorted(self.selected, key=self.title)}

    def matches(self):
        if self.only_selected:
            return sorted(self.selected, key=self.title)
        cached = self.modes.get("ssd", set())
        return sorted((p for p in self.files if (p.stem in cached) == self.returning
                       and (self.mode == "all" or p.stem.lower() in self.modes[self.mode])
                       and self.query in normalized(self.title(p) + " " + p.name)),
                      key=lambda p: (p.stem in self.modes.get("special", ()), normalized(self.title(p)), p))

    def set_mode(self, key):
        if key != self.mode or self.query or self.only_selected:
            self.only_selected = False
            self.mode = key
            if self.search.get():
                self.search.delete(0, "end")
            self.query = ""
            self.page = 0
            self.render()

    def filter(self):
        query = normalized(self.search.get())
        if query != self.query:
            self.only_selected = False
            self.query = query
            self.page = 0
            self.render()

    def review_selection(self):
        self.only_selected = not self.only_selected
        self.query = ""
        if self.search.get():
            self.search.delete(0, "end")
        self.page = 0
        self.render()

    def selection_controls(self):
        self.clear_btn.configure(state="normal" if self.selected else "disabled")
        if self.selected:
            self.review.configure(text="К списку" if self.only_selected else f"Выбранные ({len(self.selected)})",
                                  text_color=t.TEXT, fg_color=t.TINT if self.only_selected else t.SURFACE)
            self.review.grid()
        else:
            self.review.grid_remove()

    def select_visible(self):
        self.selected.update(self.matches())
        self.render()

    def reset(self):
        self.selected.clear()
        self.only_selected = False
        self.render()

    def turn(self, direction):
        self.page += direction
        self.render()

    def resize(self, compact):
        count = 6 if compact else 9
        if self.page_size != count:
            self.page = self.page * self.page_size // count
            self.page_size = count
            if self.root:
                self.render()

    def render(self):
        paths = self.matches()
        for key, tab in self.tabs.items():
            active = self.mode == key
            tab.configure(fg_color=t.SUBTLE if active else t.SURFACE,
                          border_color=t.PRIMARY, border_width=t.SELECTED_WIDTH if active else 0,
                          text_color=t.TEXT if active else t.MUTED)
        self.all_button.configure(text=f"Выбрать все ({len(paths)})",
                                  state="normal" if paths else "disabled")
        self.selection_controls()
        if self.only_selected:
            self.all_button.grid_remove()
        else:
            self.all_button.grid()
        if not paths:
            message = "По запросу ничего не найдено" if self.query else "Нет доступных карт"
            if self.returning and not self.query:
                message = "На SSD пока нет карт. Выберите их на исходном диске."
            self.empty.configure(text=message)
            self.empty.grid(row=0, column=0, columnspan=3, sticky="ew")
        else:
            self.empty.grid_remove()
        count = max(1, (len(paths) + self.page_size - 1) // self.page_size)
        self.page = max(0, min(count - 1, self.page))
        self.position.configure(text=f"{self.page + 1}  /  {count}")
        for button, enabled in ((self.back, self.page > 0), (self.next, self.page + 1 < count)):
            button.configure(state="normal" if enabled else "disabled")
        for widget in (self.back, self.position, self.next):
            widget.grid() if count > 1 else widget.grid_remove()
        start = self.page * self.page_size
        visible = paths[start:start+self.page_size]
        self.items = {}
        for i, path in enumerate(visible):
            if i == len(self.slots):
                self.slots.append(self.make_tile(i))
            tile, var, box = self.slots[i]
            self.items[path] = self.slots[i]
            details = size_text(self.files[path])
            if self.kind == "wot":
                tag = variant(path)
                if tag:
                    details += "  ·  " + tag
            content = (path, self.names[path], details)
            if getattr(tile, "content", None) != content:
                tile.path = path
                tile.content = content
                tile.title_label.configure(text=short(self.names[path], 28))
                tile.caption.configure(text=details)
                self.show_art(tile, path)
            state = path in self.selected
            if var.get() != state:
                var.set(state)
            if getattr(tile, "checked", None) != state:
                self.paint(tile, state)
            if not tile.grid_info():
                tile.grid()
        for tile, *_ in self.slots[len(visible):]:
            tile.grid_remove()
        self.changed()

    def show_art(self, tile, path):
        picture = self.pictures.get(path.stem)
        tile.art.configure(image=picture or t.icon("map", t.MUTED, 23),
                           fg_color=t.SUBTLE if picture else t.RAIL)

    def make_tile(self, i):
        row, col = divmod(i, 3)
        tile = t.frame(self.tiles, corner_radius=t.RADIUS, border_width=1, cursor="hand2")
        tile.grid(row=row, column=col, padx=(0 if col == 0 else 4, 0 if col == 2 else 4),
                  pady=4, sticky="ew")
        tile.grid_columnconfigure(1, weight=1)
        var = BooleanVar(master=tile)
        box = t.check(tile, var, lambda: self.choose(tile.path, var, tile))
        box.grid(row=0, column=2, rowspan=2, padx=(2, 7))
        clickable = [tile]
        tile.art = t.label(tile, height=44, width=55, corner_radius=8, anchor="center")
        tile.art.grid(row=0, column=0, rowspan=2, padx=(7, 7), pady=8)
        clickable.append(tile.art)
        tile.title_label = t.label(tile, "", "small", bold=True, height=20, justify="left", wraplength=115)
        tile.title_label.grid(row=0, column=1, sticky="sw", pady=(5, 0))
        tile.caption = t.label(tile, "", "tiny", t.MUTED, height=18)
        tile.caption.grid(row=1, column=1, sticky="nw", pady=(0, 5))
        for widget in (*clickable, tile.title_label, tile.caption):
            widget.bind("<Button-1>", lambda _: box.toggle())
        return tile, var, box

    @staticmethod
    def paint(tile, checked):
        tile.checked = checked
        tile.configure(fg_color=t.SUBTLE if checked else t.SURFACE,
                       border_width=t.SELECTED_WIDTH if checked else 1,
                       border_color=t.PRIMARY if checked else t.BORDER)

    def choose(self, path, var, tile):
        if var.get():
            self.selected.add(path)
        else:
            self.selected.discard(path)
        if self.only_selected:
            if not self.selected:
                self.only_selected = False
            self.render()
            return
        self.selection_controls()
        self.paint(tile, var.get())
        self.changed()
