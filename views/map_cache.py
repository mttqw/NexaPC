"""Game-specific disk controls. Map discovery and all file operations run off Tk."""
import shutil
import threading
from pathlib import Path
from tkinter import messagebox

import theme as t
from modules import cs2_maps, wot_maps
from modules.common import size_text
from modules.game_cache import GIB, LIMITS, RESERVE, cs2_on_ssd
from .map_picker import MapPicker


class MapCachePanel:
    def __init__(self, page):
        self.page = page
        self.app = page.app
        self.cache = self.app.game_cache
        self.kind = page.kind
        self.wot = self.kind == "wot"
        self.record = None
        self.capacity = None
        self.busy = False
        self.loading = False
        self.reload = False
        self.root = None
        card, header = page.card("Карты на SSD", "map")
        self.count = t.Badge(header)
        self.count.grid(row=0, column=2, padx=8)
        self.refresh_btn = t.button(header, "Обновить", self.refresh, "quiet", "refresh",
                                    width=110, height=32, font=t.font("small", True))
        self.refresh_btn.grid(row=0, column=3, padx=(0, 10))
        t.label(header, "Лимит карт", "small", t.MUTED).grid(row=0, column=4, padx=(0, 8))
        self.limit = t.combo(header, [f"{n} ГБ" for n in LIMITS], command=lambda _: self.totals(), width=96)
        self.limit.grid(row=0, column=5)
        self.picker = MapPicker(card, self.totals, self.kind)
        self.info = t.label(card, "", "small", t.MUTED, wraplength=615, justify="left")
        self.info.grid(row=1, column=0, padx=16, sticky="w", pady=(0, 12))
        t.rule(card, 2)
        footer = page.row(card, 3, (12, 14))
        self.summary = t.label(footer, "", bold=True)
        self.summary.grid(row=0, column=0, sticky="w")
        self.bar = t.progress(footer, height=5)
        self.bar.grid(row=1, column=0, sticky="ew", padx=(0, 30), pady=5)
        self.hint = t.label(footer, "", "small", t.MUTED)
        self.hint.grid(row=2, column=0, sticky="w")
        self.action_btn = t.button(footer, "Перенести на SSD", self.action, symbol="transfer",
                                   width=190, height=40)
        self.action_btn.grid(row=0, column=1, rowspan=3)
        if self.wot:
            box, top = page.card("Общие пакеты", "ssd")
            self.shared_size = t.label(top, "", "small", t.TEXT, True)
            self.shared_size.grid(row=0, column=2, padx=10)
            self.shared_limit = t.combo(top, [f"{n} ГБ" for n in LIMITS], width=96)
            self.shared_limit.grid(row=0, column=3, padx=(0, 8))
            self.shared_btn = t.button(top, "Ускорить", self.shared_action, "outline", width=160)
            self.shared_btn.grid(row=0, column=4)
            t.label(box, "Ангар и общие ресурсы хранятся отдельно от выбранных карт.",
                    "small", t.MUTED).grid(row=1, column=0, sticky="w", padx=16, pady=(0, 12))

    @property
    def game(self):
        return self.page.game

    def cached(self, records=None):
        if self.game:
            if records is None:
                records = self.cache.records()
            for key, entry in records.items():
                if Path(key) in (self.game.root, self.game.cache_root):
                    return Path(key), entry
        return None, None

    @property
    def recovery(self):
        return self.record is not None and not self.record["active"]

    def set_action(self, text, enabled):
        enabled = enabled and not self.busy and not self.loading
        self.action_btn.configure(text=text, state="normal" if enabled else "disabled",
                                  fg_color=t.PRIMARY if enabled else t.BORDER)

    def notice(self, text):
        self.picker.panel.grid_remove()
        self.info.configure(text=text)
        self.info.grid()

    def refresh(self):
        if self.loading:
            self.reload = True
            return
        game = self.game
        path, record = self.cached()
        self.record = record
        self.cached_maps = wot_maps.on_ssd(record) if self.wot else cs2_on_ssd(record, bool(game and path == game.root))
        self.existing_size = sum(self.cached_maps.values())
        if self.wot:
            self.shared = (record["size"] if record else 0) - self.existing_size
            self.shared_size.configure(text=f"На SSD   {size_text(self.shared)}" if self.shared else "")
            self.shared_limit.grid_remove() if self.shared else self.shared_limit.grid()
            self.shared_btn.configure(text=f"Вернуть на {path.drive}" if self.shared else "Ускорить",
                                      state="normal" if game and not self.recovery and not self.busy else "disabled")
        self.limit.configure(state="normal" if game and not self.recovery else "disabled")
        self.refresh_btn.configure(state="normal" if game else "disabled")
        self.hint.configure(text_color=t.MUTED)
        self.bar.set(0)
        self.count.grid_remove()
        if not game:
            self.notice("Нажмите «Папка игры», чтобы указать расположение игры.")
            self.summary.configure(text="Игра не найдена")
            self.hint.configure(text="Файлы не изменены")
            self.set_action("Перенести на SSD", False)
            return
        if self.recovery:
            self.notice("Перенос прерван. Завершите откат перед выбором карт.")
            self.summary.configure(text=f"На SSD   {size_text(record['size'])}   ·   Файлов: {len(record['files'])}")
            self.hint.configure(text="Перед обновлением игры верните оригиналы.")
            self.set_action("Завершить откат", True)
            return
        if self.picker.root != game.cache_root or not self.picker.panel.grid_info():
            self.notice("Читаем список карт…")
        self.summary.configure(text="Проверка карт")
        self.hint.configure(text="Резерв на C: 10 ГБ")
        self.loading = True
        self.set_action("Перенести на SSD", False)

        def read():
            try:
                capacity = max(0, shutil.disk_usage(self.cache.cache.parent).free - RESERVE)
            except OSError:
                capacity = None
            contents = wot_maps.catalog(game.root, record) if self.wot else cs2_maps.catalog(game.cache_root, self.cached_maps)
            return contents, capacity

        def done(result):
            self.loading = False
            if self.reload or game != self.game or self.cached()[1] != record:
                self.reload = False
                return self.refresh()
            contents, self.capacity = result
            files = contents[0]
            if self.root != game.root:
                self.root = game.root
                current = next((n for n in LIMITS if n * GIB >= self.existing_size), LIMITS[-1])
                self.limit.set(f"{current} ГБ")
            self.count.configure(text=f"  {len(files)}  ")
            self.count.grid()
            self.info.grid_remove()
            self.picker.load(game.cache_root, *contents)
            if files and (not self.picker.pictures or set(self.picker.pictures) != {p.stem for p in files}):
                self.artwork(game.cache_root, files)

        def failed():
            self.loading = False
            self.notice("Не удалось прочитать карты. Проверьте расположение игры.")
            self.summary.configure(text="Карты недоступны")
            self.set_action("Перенести на SSD", False)

        self.app.job(self.kind+"-maps", "Чтение карт…", read, done, failed)

    def artwork(self, root, files):
        def work():
            try:
                pictures = (wot_maps if self.wot else cs2_maps).previews(root, files)
            except (OSError, ValueError):
                return
            self.app.call(self.picker.set_pictures, root, pictures)
        threading.Thread(target=work, daemon=True, name=f"{self.kind}-art").start()

    def totals(self):
        if not self.game or self.recovery:
            return
        selection = self.picker.selection()
        size = sum(selection.values())
        limit = int(self.limit.get().split()[0]) * GIB
        returning = self.picker.returning
        self.limit.configure(state="disabled" if returning else "normal")
        total = self.existing_size - size if returning else self.existing_size + size
        over = not returning and total > limit
        no_space = not returning and self.capacity is not None and size > self.capacity
        self.bar.set(min(max(total, 0) / limit, 1))
        self.bar.configure(progress_color=t.DANGER_BG if over or no_space else t.PRIMARY)
        self.summary.configure(text=f"Выбрано: {len(selection)}   ·   {size_text(size)}"
                                    + (f"    /    На SSD: {size_text(self.existing_size)}" if self.existing_size else ""))
        if returning:
            hint = f"Освободится {size_text(size)} на C:"
        elif over:
            hint = "Превышен лимит. Увеличьте его или снимите часть отметок."
        elif no_space:
            hint = f"Не хватает места. Доступно {size_text(self.capacity)} с резервом 10 ГБ."
        elif self.capacity is not None:
            hint = f"Доступно на C: {size_text(self.capacity)} с учётом резерва 10 ГБ"
        else:
            hint = "Перед переносом проверим резерв 10 ГБ на C:"
        self.hint.configure(text=hint, text_color=t.ERROR if over or no_space else t.MUTED)
        label = f"Вернуть на {self.game.root.drive}" if returning else "Перенести на SSD"
        self.set_action(label, bool(selection) and not over and not no_space)

    def action(self):
        game = self.game
        if not game or self.busy or self.loading:
            return
        path, entry = self.cached()
        if self.record != entry:
            self.refresh()
            return self.app.note("Состояние кэша изменилось. Проверьте выбор.")
        if self.recovery:
            recover = entry.get("pending")
            def restore(progress):
                if recover:
                    self.cache.recover(path)
                else:
                    self.cache.restore(path)
            return self.run("Завершить откат прерванной операции?" if recover else
                            "Вернуть оригиналы всей записи кэша и удалить копии с SSD?", restore, True)
        selected = self.picker.selection()
        if not selected or self.picker.root != game.cache_root:
            return self.app.note("Выберите карты для переноса")
        limit = int(self.limit.get().split()[0])
        returning = self.picker.returning
        names = ", ".join(self.picker.title(p) for p in selected)
        direction = f"Вернуть на {game.root.drive}" if returning else "Перенести на SSD"
        prompt = f"{direction} выбранные карты ({size_text(sum(selected.values()))})?\n\n{names}"
        if not returning:
            prompt += "\n\nОригиналы останутся в резерве, на их месте появятся ссылки."

        cache_root = path or game.cache_root
        cs2_full = not self.wot and cache_root == game.root

        def work(progress):
            if returning:
                if self.wot:
                    self.cache.restore_wot(game.root, selection=selected)
                else:
                    self.cache.restore_cs2(cache_root, selected, cs2_full=cs2_full)
                return
            return self.cache.enable(cache_root, limit, progress, cs2_full=cs2_full,
                                     selection=selected, wot_group="maps" if self.wot else None)
        self.run(prompt, work, returning)

    def shared_action(self):
        game = self.game
        if not game or self.busy or self.recovery:
            return
        limit = int(self.shared_limit.get().split()[0])
        restoring = bool(self.shared)
        prompt = ("Вернуть общие пакеты на исходный диск?" if restoring else
                  f"Перенести до {limit} ГБ общих файлов на SSD?")
        def work(progress):
            if restoring:
                self.cache.restore_wot(game.root, common=True)
                return
            return self.cache.enable(game.root, limit, progress, wot_group="common")
        self.run(prompt + "\n\nВыбранные карты останутся на месте.", work, restoring)

    def run(self, prompt, work, restoring):
        game = self.game
        if self.kind in self.page.service.pids:
            return self.app.error("Перед изменением кэша закройте игру")
        if not messagebox.askyesno("Кэш игры", f"{game.root}\n\n{prompt}", parent=self.app, default="no"):
            return
        if self.game != game or self.kind in self.page.service.pids or self.record != self.cached()[1]:
            self.refresh()
            return self.app.error("Игра или кэш изменились. Проверьте выбор.")
        if self.app.exiting or {"storage", "games"}.intersection(self.app.jobs):
            return self.app.note("Дождитесь завершения текущей операции")
        self.busy = True
        self.set_action("Возврат…" if restoring else "Перенос…", False)
        if self.wot:
            self.shared_btn.configure(state="disabled")

        def progress(done, total):
            if self.kind in self.page.service.pids:
                raise RuntimeError("Игра запущена. Перенос отменён.")
            self.app.call(self.app.note, f"Перенос на SSD   {size_text(done)} из {size_text(total)}")

        def update():
            self.busy = False
            self.app.page(0).show_cache(changed=self)

        def done(result):
            update()
            msg = "Оригиналы восстановлены" if restoring else f"Перенесено {size_text(result[1])}   ·   Файлов: {result[0]}"
            self.app.note(msg, notify=True)

        self.app.job("storage", "Возврат файлов…" if restoring else "Перенос на SSD…",
                     lambda: work(progress), done, update)
