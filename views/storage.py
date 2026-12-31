import ctypes
import os
import string
from pathlib import Path
from tkinter import BooleanVar, filedialog, messagebox

import theme as t
from modules import cleaner
from modules.common import size_text
from modules.game_cache import LIMITS
from .base import Page, clear, short


class Storage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.selected, self.sizes, self.results = {}, {}, {}
        card, header = self.card("Безопасная очистка C:\\", "clean")
        self.scan_btn = t.button(header, "Сканировать", self.scan, "primary", "scan", width=142)
        self.scan_btn.grid(row=0, column=2)
        t.rule(card, 1)
        rows = self.row(card, 2, (8, 8), 2)
        for i, (key, (name, hint)) in enumerate(cleaner.GROUPS.items()):
            var = self.selected[key] = BooleanVar(value=key not in ("bin", "amd"))
            control = t.check(rows, var, self.total)
            control.grid(row=i, column=0, sticky="w", padx=(0, 10), pady=7)
            text = t.label(rows, name, cursor="hand2")
            text.grid(row=i, column=1, sticky="w", padx=(0, 40))
            text.bind("<Button-1>", lambda e, c=control: c.toggle())
            t.label(rows, hint, "small", t.MUTED).grid(row=i, column=2, sticky="w")
            size = self.sizes[key] = t.label(rows, "—", bold=True)
            size.grid(row=i, column=3, sticky="e")
        t.rule(card, 3)
        footer = self.row(card, 4, (12, 16), 1)
        t.label(footer, "К очистке", color=t.MUTED).grid(row=0, column=0)
        self.count = t.label(footer, "—", "number")
        self.count.grid(row=0, column=1, sticky="w", padx=10)
        self.clean_btn = t.button(footer, "Очистить выбранное", self.clean, "danger", "trash", width=196)
        self.clean_btn.grid(row=0, column=2)
        card, header = self.card("Перенос папок", "transfer")
        drives = [f"{c}:" for c in string.ascii_uppercase[3:]
                  if ctypes.windll.kernel32.GetDriveTypeW(f"{c}:\\") == 3]
        chosen = app.settings.get("drive", "F:")
        if chosen not in drives:
            drives.append(chosen)
        t.label(header, "Диск назначения", "small", t.MUTED).grid(row=0, column=2, padx=10)
        self.drive = t.combo(header, drives, self.target_changed, 76)
        self.drive.set(chosen)
        self.drive.grid(row=0, column=3)
        self.explain = t.label(card, "", "small", t.MUTED)
        self.explain.grid(row=1, column=0, padx=16, sticky="w", pady=(0, 10))
        self.target_changed(chosen, False)
        fields = self.row(card, 2, col=1)
        self.preset = t.combo(fields, ["Быстрый выбор", "Загрузки", "Кэш Steam", "Кэш Epic",
                                       "AppData\\Local"], self.choose_preset, 162)
        self.preset.grid(row=0, column=0, padx=(0, 8))
        self.path = t.entry(fields, "Выберите папку на C:\\")
        self.path.grid(row=0, column=1, sticky="ew")
        t.button(fields, "", self.browse, "outline", "folder", width=39).grid(row=0, column=2, padx=8)
        t.button(fields, "Перенести", self.move, width=126).grid(row=0, column=3)
        t.rule(card, 3)
        self.table = self.row(card, 4, (9, 12))
        self.refresh()
        self.cache = app.game_cache
        self.cache_card()
        if not app.isolated:
            self.after(400, getattr(app, "auto_scan", self.scan))

    def cache_card(self):
        card, header = self.card("Кэш игр на SSD", "boost")
        t.label(header, "Лимит кэша", "small", t.MUTED).grid(row=0, column=2, padx=10)
        self.limit = t.combo(header, [f"{n} ГБ" for n in LIMITS], width=100)
        self.limit.grid(row=0, column=3)
        t.label(card, "Закройте игру. На C: останется минимум 10 ГБ. Перед обновлением игры верните файлы.",
                "small", t.MUTED).grid(row=1, column=0, padx=16, pady=(0, 10), sticky="w")
        fields = self.row(card, 2)
        self.game_path = t.entry(fields, "Папка игры на любом диске, кроме C:")
        self.game_path.grid(row=0, column=0, sticky="ew")
        t.button(fields, "", self.pick_game, "outline", "folder", width=39).grid(row=0, column=1, padx=8)
        t.button(fields, "Ускорить", self.accelerate, width=126).grid(row=0, column=2)
        t.rule(card, 3)
        self.cache_table = self.row(card, 4, (9, 12))
        self.show_cache()

    def pick_game(self):
        path = filedialog.askdirectory(parent=self.app, mustexist=True,
                                       title="Корневая папка игры")
        if path:
            self.game_path.delete(0, "end")
            self.game_path.insert(0, str(Path(path)))

    def show_cache(self, changed=None):
        records = self.cache.records()
        for view in self.app.sessions.views.values():
            panel = view.cache_panel
            if panel is changed or panel.record != panel.cached(records)[1]:
                view.show_cache()
        clear(self.cache_table)
        if not records:
            t.label(self.cache_table, "Игровой кэш пуст", "small", t.MUTED).grid(row=0, column=0, sticky="w")
            return
        t.label(self.cache_table, "Игры в кэше", bold=True).grid(row=0, column=0, sticky="w")
        for row, (game, info) in enumerate(records.items(), 1):
            text = size_text(info["size"]) if info["active"] else "Требуется откат"
            t.label(self.cache_table, short(game, 40), "small").grid(row=row, column=0, sticky="w")
            t.label(self.cache_table, text, "small", t.MUTED).grid(row=row, column=1, padx=10)
            t.button(self.cache_table, f"Вернуть файлы на {Path(game).drive}\\", lambda g=game: self.uncache(g),
                     "outline", width=184).grid(row=row, column=2, pady=3)

    def accelerate(self):
        game = Path(self.game_path.get().strip().strip('"'))
        limit = int(self.limit.get().split()[0])

        def progress(done, total):
            self.app.call(self.app.note, f"Кэширование   {size_text(done)} из {size_text(total)}")

        def finished(result):
            count, total = result
            self.show_cache()
            self.app.note(f"Игра ускорена. Файлов в кэше: {count}   •   {size_text(total)}", notify=True)

        self.app.job("storage", "Отбор игровых пакетов…",
                     lambda: self.cache.enable(game, limit, progress), finished, self.show_cache)

    def uncache(self, path):
        def finished(_):
            self.show_cache()
            self.app.note(f"Оригиналы восстановлены в {path}", notify=True)
        self.app.job("storage", "Возврат файлов игры…", lambda: self.cache.restore(Path(path)),
                     finished, self.show_cache)

    def total(self):
        size = sum(self.results[k].size for k, v in self.selected.items() if v.get() and k in self.results)
        self.count.configure(text=size_text(size) if self.results else "—")

    def scanned(self, results):
        self.results = results
        for k, result in results.items():
            text = size_text(result.size)
            if result.skipped:
                text += "  *"
            self.sizes[k].configure(text=text)
        self.total()
        if any(r.skipped for r in results.values()):
            self.app.note("* Часть файлов недоступна или является ссылками")

    def scan(self):
        if hasattr(self.app, "deferred"):
            self.app.deferred.pop("auto-scan", None)
        self.app.job("storage", "Поиск временных файлов…", cleaner.run, self.scanned)

    def clean(self):
        chosen = [k for k, v in self.selected.items() if v.get()]
        if not chosen:
            return self.app.note("Выберите категории для очистки")
        names = "\n".join("• " + cleaner.GROUPS[key][0] for key in chosen)
        if not messagebox.askyesno("Очистить выбранное?",
                                   f"Файлы будут удалены безвозвратно.\n\n{names}\n\nПродолжить?",
                                   parent=self.app, default="no"):
            return

        def work():
            deleted = cleaner.run(chosen, delete=True)
            return deleted, cleaner.run()

        def finished(results):
            deleted, scanned = results
            self.scanned(scanned)
            size = sum(item.size for item in deleted.values())
            skipped = sum(item.skipped for item in deleted.values())
            self.app.note(f"Удалено {size_text(size)}   •   Пропущено объектов: {skipped}", notify=True)
        self.app.job("storage", "Безопасная очистка…", work, finished)

    def target_changed(self, drive, save=True):
        self.explain.configure(text=f"Папка переместится в {drive}\\MovedCache. Приложения смогут открыть её по старому пути.")
        if save:
            self.app.persist(drive=drive)

    def fill_path(self, value):
        if value:
            self.path.delete(0, "end")
            self.path.insert(0, str(value))

    def browse(self, initial="C:\\"):
        self.fill_path(filedialog.askdirectory(parent=self.app, initialdir=initial,
                                               title="Выберите папку на диске C:", mustexist=True))

    def choose_preset(self, choice):
        local = Path(os.environ["LOCALAPPDATA"])
        if choice == "Загрузки":
            self.fill_path(Path.home() / "Downloads")
        elif choice == "Кэш Steam":
            self.fill_path(local / "Steam/htmlcache")
        elif choice == "Кэш Epic":
            base = local / "EpicGamesLauncher/Saved"
            self.fill_path(next(base.glob("webcache*"), base / "webcache"))
        elif choice == "AppData\\Local":
            self.browse(str(local))

    def move(self):
        source = Path(self.path.get().strip().strip('"'))
        target = Path(self.drive.get() + "\\MovedCache")
        if not source.is_absolute():
            return self.app.error("Сначала выберите папку")
        if messagebox.askyesno("Перенести папку?",
                               f"{source}\n→ {target}\n\nЗакройте использующие папку программы. Продолжить?",
                               parent=self.app):
            self.app.job("storage", "Копирование и проверка SHA-256…",
                         lambda: self.app.mover.move(source, target), self.moved, self.refresh)

    def moved(self, message):
        self.refresh()
        self.path.delete(0, "end")
        self.app.note(message, notify=True)
        if "\n" in message:
            messagebox.showwarning("Перенос", message, parent=self.app)

    def restore(self, path):
        if messagebox.askyesno("Вернуть на C:?", f"Закройте программы и подтвердите возврат в\n{path}",
                               parent=self.app):
            self.app.job("storage", "Возврат и проверка файлов…",
                         lambda: self.app.mover.restore(Path(path)), self.moved, self.refresh)

    def recover(self, path):
        if messagebox.askyesno("Прерванный перенос", f"Восстановить доступ к {path}?\n"
                               "Резервные копии останутся на диске.", parent=self.app):
            self.app.job("storage", "Проверка переноса…", lambda: self.app.mover.recover(Path(path)),
                         self.moved, self.refresh)

    def refresh(self):
        clear(self.table)
        records = self.app.mover.records()
        if not records:
            t.label(self.table, "Перенесённых папок пока нет", "small", t.MUTED).grid(row=0, column=0, sticky="w")
            return
        t.label(self.table, "Перенесённые папки", bold=True).grid(row=0, column=0, sticky="w")
        for row, (src, record) in enumerate(records.items(), 1):
            t.label(self.table, short(src, 56) + "\n" + short(record["target"], 56),
                    "small", t.MUTED, justify="left").grid(row=row, column=0, sticky="w", pady=6)
            interrupted = record["state"] != "active"
            action = self.recover if interrupted else self.restore
            name = "Восстановить путь" if interrupted else "Вернуть обратно на C:\\"
            t.button(self.table, name, lambda p=src, fn=action: fn(p), "outline", width=184
                     ).grid(row=row, column=1)
