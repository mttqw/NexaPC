from pathlib import Path
from tkinter import filedialog, messagebox

import theme as t
from .base import Page, clear, short


class ModPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.games = app.games
        self.key, self.title = None, None
        profile, header = self.card("Профили игр", "folder")
        t.button(header, "Добавить игру", self.register, "primary", "plus", width=157).grid(row=0, column=3)
        self.update_btn = t.button(header, "Обновить манифест", self.reindex, "quiet", width=176)
        self.profiles = self.row(profile, 1)
        sets, header = self.card("Наборы модов", "mods")
        self.body = self.row(sets, 1)
        self.refresh()

    def refresh(self, key=None, title=None):
        clear(self.profiles)
        profiles = self.games.profiles()
        if not profiles:
            t.label(self.profiles, "Выберите папку игры на F:\\. Программа запишет пути, размеры и хеши SHA-256.",
                    color=t.MUTED).grid(row=0, column=0, sticky="w")
            t.label(self.profiles, "Файлы игры останутся на месте.", color=t.MUTED).grid(
                row=1, column=0, sticky="w")
            self.render(None)
            return
        self.update_btn.grid(row=0, column=2, padx=(0, 8))
        self.key = key or self.key or next(iter(profiles))
        mapping = {f"{i}. {short(Path(v['path']).name, 30)}": k
                   for i, (k, v) in enumerate(profiles.items(), 1)}
        picker = t.combo(self.profiles, list(mapping), lambda s: self.refresh(mapping[s]), 250)
        picker.set(next(k for k, v in mapping.items() if v == self.key))
        picker.grid(row=0, column=0, sticky="w")
        info = profiles[self.key]
        t.label(self.profiles, f"Файлов: {info['files']:,}   •   SHA-256".replace(",", " "),
                color=t.TEXT, bold=True).grid(row=0, column=1, sticky="e")
        t.label(self.profiles, short(info["path"], 75), "small", t.MUTED).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(7, 0))
        self.render(title or info["active"])

    def reindex(self):
        key = self.key
        if messagebox.askyesno("Обновить манифест?",
                               "Текущие файлы станут эталоном. Подтвердите, что игра закрыта и моды сняты.",
                               parent=self.app, default="no"):
            self.app.job("games", "Обновление SHA-256…", lambda: self.games.reindex(key), self.refresh)

    def register(self):
        path = filedialog.askdirectory(parent=self.app, title="Корневая папка чистой игры",
                                       initialdir="F:\\", mustexist=True)
        if path:
            def count(n):
                self.app.call(self.app.note, f"Проверено файлов: {n}")
            self.app.job("games", "Создание манифеста SHA-256…",
                         lambda: self.games.register(Path(path), count), self.refresh)

    def render(self, title):
        clear(self.body)
        if not self.key:
            t.label(self.body, "Добавьте игру, чтобы создать первый набор.", color=t.MUTED).grid(
                row=0, column=0, sticky="w", pady=(0, 15))
            t.rule(self.body, 1, pad=0)
            t.label(self.body, "Папки, ZIP и 7z   •   Конфиги и DLL   •   Откат к оригиналам",
                    "small", t.MUTED).grid(row=2, column=0, sticky="w", pady=(12, 0))
            return
        info = self.games.info(self.key)
        active = info["active"]
        journal = self.games.folder(self.key) / "installed.json"
        sets = list(info["sets"])
        row = t.frame(self.body)
        row.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        row.grid_columnconfigure(1, weight=1)
        self.title = title if title in sets else (sets[0] if sets else None)
        if sets:
            picker = t.combo(row, sets, self.render, 200)
            picker.set(self.title)
            picker.grid(row=0, column=0, padx=(0, 10))
        self.name = t.entry(row, "Название нового набора")
        self.name.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        t.button(row, "Создать", self.create, "outline", "plus", width=117).grid(row=0, column=2)
        if not sets:
            t.label(self.body, "Например, «Графика» или «Русификация».", color=t.MUTED).grid(
                row=1, column=0, sticky="w")
            return
        t.rule(self.body, 1, pad=0)
        bar = t.frame(self.body)
        bar.grid(row=2, column=0, sticky="ew", pady=12)
        bar.grid_columnconfigure(0, weight=1)
        status = f"Активен набор «{short(active, 22)}»" if active else "Чистое состояние"
        if journal.exists() and not active:
            status = "Требуется восстановление"
        t.label(bar, status, color=t.TEXT if active else t.MUTED, bold=True).grid(
            row=0, column=0, sticky="w")
        t.button(bar, "Папка", lambda: self.add(False), "soft", "folder", width=110).grid(row=0, column=1)
        t.button(bar, "ZIP / 7z", lambda: self.add(True), "soft", "plus", width=119).grid(
            row=0, column=2, padx=(8, 0))
        packages = info["sets"][self.title]
        body = t.frame(self.body)
        body.grid(row=3, column=0, sticky="ew")
        if packages:
            body.grid_columnconfigure(0, weight=1)
            for i, package in enumerate(packages, 1):
                t.label(body, f"{i:02}     {short(package['name'], 65)}").grid(
                    row=i, column=0, padx=15, pady=7, sticky="w")
                if not journal.exists():
                    t.button(body, "Убрать", lambda idx=i-1: self.remove(idx), "quiet",
                             width=90, height=30).grid(row=i, column=1, padx=8)
        else:
            t.label(body, "Добавьте папку с модами или архив.", color=t.MUTED).grid(
                row=0, column=0, padx=15, pady=14, sticky="w")
        t.label(self.body, "Пути задаются от корня игры. При совпадении имён действует последний мод.",
                "small", t.MUTED).grid(row=4, column=0, sticky="w", pady=12)
        buttons = t.frame(self.body)
        buttons.grid(row=5, column=0, sticky="ew")
        t.button(buttons, "Активировать набор", lambda: self.apply(True), width=180,
                 state="normal" if packages and not journal.exists() else "disabled",
                 **({} if packages and not journal.exists() else {"fg_color": t.BORDER})
                 ).grid(row=0, column=0)
        t.button(buttons, "Откатить в чистое состояние", lambda: self.apply(False), "outline",
                 width=242, state="normal" if journal.exists() else "disabled").grid(
                     row=0, column=1, padx=10)

    def create(self):
        key, title = self.key, self.name.get()
        self.app.job("games", "Создание набора…", lambda: self.games.create_set(key, title),
                     lambda text: self.refresh(key, text))

    def add(self, archive):
        if archive:
            name = filedialog.askopenfilename(parent=self.app, filetypes=[("Архивы", "*.zip *.7z")])
        else:
            name = filedialog.askdirectory(parent=self.app, mustexist=True, title="Содержимое корня игры")
        if name:
            key, title = self.key, self.title
            self.app.job("games", "Импорт модов…", lambda: self.games.add(key, title, Path(name)),
                         lambda _: self.refresh(key, title))

    def remove(self, index):
        key, title = self.key, self.title
        if messagebox.askyesno("Убрать мод?", "Импортированная копия будет удалена. Исходник сохранится.",
                               parent=self.app, default="no"):
            self.app.job("games", "Обновление набора…",
                         lambda: self.games.remove_package(key, title, index),
                         lambda _: self.refresh(key, title))

    def apply(self, enable):
        key, title = self.key, self.title
        text = (f"Активировать «{title}»?\nУстанавливайте DLL только из доверенных источников."
                if enable else "Вернуть оригиналы? Изменённые конфиги будут сохранены отдельно.")
        if not messagebox.askyesno("Закройте игру", text, parent=self.app):
            return

        def work():
            if enable:
                self.games.activate(key, title)
                return "Набор активирован"
            return self.games.rollback(key)

        def done(result):
            self.refresh(key, title)
            self.app.note(result, notify=True)
            if "Recovered" in result:
                messagebox.showinfo("Восстановление", result, parent=self.app)
        self.app.job("games", "Проверка и перенос файлов…", work, done, self.refresh)
