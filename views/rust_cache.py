"""Manual Rust bundle transfers and prefetch, with the shared SSD journal."""
import threading
from pathlib import Path
from tkinter import messagebox

import theme as t
from modules import rust_assets, rust_bootstrap, rust_log, rust_warm
from modules.common import size_text
from .base import clear, short


class RustCachePanel:
    def __init__(self, page):
        self.page = page
        self.app = page.app
        self.record = None
        self.available = {}
        self.stopping = None
        self.recording = None
        self.folder = page.folder / "rust"
        self.profile = None
        self.warning = self.progress = ""
        card, head = page.card("Этап загрузки", "ssd")
        self.stage = t.combo(head, [rust_log.PREFABS, rust_log.CONFIG], lambda _: self.controls(), width=199)
        self.stage.set(rust_log.PREFABS)
        self.stage.grid(row=0, column=2, padx=8)
        self.limit = t.combo(head, [f"{n} ГБ" for n in rust_bootstrap.LIMITS], self.change_limit, width=103)
        t.label(head, "Лимит SSD", "small", t.MUTED).grid(row=0, column=3, padx=(4, 7))
        self.limit.grid(row=0, column=4)
        self.limit.set(f"{self.limit_gb()} ГБ")
        self.moving = ""
        self.steps = []
        rail = page.row(card, 1, (0, 10))
        for i, name in enumerate(("Подготовка", "Запуск Rust", "Перенос на SSD")):
            rail.grid_columnconfigure(i, weight=1, uniform="step")
            label = t.label(rail, "", "small", bold=True, anchor="center", corner_radius=15, height=31)
            label.grid(row=0, column=i, sticky="ew", padx=(0, 6 if i < 2 else 0))
            self.steps.append((label, name))
        self.summary = page.line(card, 2, color=t.TEXT, bold=True)
        self.summary.grid_configure(pady=0)
        self.hint = page.line(card, 3)
        self.hint.configure(font=t.font())
        self.hint.grid_configure(pady=(2, 0))
        actions = page.row(card, 4, (11, 11), col=2)
        self.measure = t.button(actions, "Начать замер", self.measure_reads, "outline", "pulse", width=171)
        self.transfer = t.button(actions, "Перенести на SSD", self.action, width=175)
        self.choose = t.button(actions, "Выбрать папку", page.choose, "primary", "folder", width=169)
        self.history = t.button(actions, "К истории загрузок", lambda: page.section("startup"), "primary", "history", width=182)
        self.size = t.label(actions, "Резерв на C: 10 ГБ", "small", t.MUTED)
        self.size.grid(row=0, column=2, sticky="e")
        self.bar = t.progress(card, height=5)
        self.bar.grid(row=5, column=0, sticky="ew", padx=16, pady=(0, 9))
        self.bar.set(0)
        self.listing = page.row(card, 6, (2, 6))
        self.explain = page.line(card, 7)
        self.explain.grid_configure(pady=(2, 12))
        card, head = page.card("Загрузка в ОЗУ · необязательно", "boost")
        self.memory = t.combo(head, [f"{v} МБ" for v in rust_assets.WARM_LIMITS], width=111)
        self.memory.set("512 МБ")
        self.memory.grid(row=0, column=3)
        self.warm_mode = t.combo(head, [rust_warm.MEASURED, rust_warm.CONTROL, rust_warm.LEGACY],
                                 lambda _: self.controls(), width=160)
        self.warm_mode.grid(row=0, column=2, padx=8)
        self.warm_tip = page.line(card, 1, "")
        self.warm_tip.grid_configure(pady=0)
        page.line(card, 2, "Перед запуском Rust нажмите «Прогреть» и дождитесь конца чтения. Резерв ОЗУ — 4 ГБ.")
        actions = page.row(card, 3, (12, 14), col=1)
        self.start = t.button(actions, "Прочитать пакеты", self.warm, "outline", width=170)
        self.start.grid(row=0, column=0)
        self.message = t.label(actions, "", "small", t.MUTED)
        self.message.grid(row=0, column=1, sticky="e")

    def limit_gb(self):
        n = self.record.get("limit", 5) if self.record else self.app.settings.get("rust_cache_gb", 5)
        return n if n in rust_bootstrap.LIMITS else 5

    def change_limit(self, value):
        self.app.persist(rust_cache_gb=int(value.split()[0]))
        self.render()
        self.controls()

    def cached(self, records):
        game = self.page.game
        return next(((Path(key), data) for key, data in records.items() if game and Path(key) == game.root),
                    (None, None))

    def refresh(self):
        game = self.page.game
        self.record = self.cached(self.app.game_cache.records())[1]
        self.limit.set(f"{self.limit_gb()} ГБ")
        if self.record:
            self.stage.set(self.record.get("stage", rust_log.CONFIG))
        self.available = {}
        self.profile = None
        self.warning = ""
        self.render()
        self.controls()
        if not game or not self.page.installed:
            return
        active = bool(self.record)

        def scan():
            files = rust_assets.bundles(game.root)
            try:
                profile = None if active else rust_bootstrap.load_profile(self.folder, game.root)
                return files, profile, ""
            except (ValueError, OSError):
                return files, None, "Файлы игры изменились. Повторите замер."

        def complete(result):
            if game == self.page.game and active == bool(self.record):
                self.available, self.profile, self.warning = result
                self.render()
                self.controls()
        if "rust-assets" not in self.app.jobs:
            self.app.job("rust-assets", "Проверка ресурсов Rust…", scan, complete)

    def render(self, offset=0):
        clear(self.listing)
        hits = self.profile.selected(self.limit_gb()) if self.profile and not self.recording else ()
        used = self.record["size"] if self.record else sum(h.size for h in hits)
        self.bar.set(min(1, used / (self.limit_gb() * 1024**3)))
        if not hits:
            self.listing.grid_remove()
            return
        self.listing.grid()
        for j, name in enumerate(("К переносу", "Запросы", "Прочитано", "На SSD")):
            t.label(self.listing, name, "small", t.MUTED).grid(row=0, column=j, sticky="e" if j else "w", padx=4)
        for i, hit in enumerate(hits[offset:offset+4], 1):
            values = (short(hit.path.as_posix(), 40), str(hit.calls), size_text(hit.amount), size_text(hit.size))
            for j, value in enumerate(values):
                t.label(self.listing, value, "small", t.TEXT if j == 3 else t.TEXT, j == 3).grid(
                    row=i, column=j, sticky="e" if j else "w", padx=4)
        if len(hits) > 4:
            pages = t.frame(self.listing)
            pages.grid(row=5, column=0, columnspan=4, sticky="e", pady=(3, 0))
            for pos, delta, symbol in ((0, -4, "back"), (2, 4, "next")):
                target = offset + delta
                t.button(pages, "", lambda n=target: self.render(n), "quiet", symbol, width=28, height=26,
                         state="normal" if 0 <= target < len(hits) else "disabled").grid(row=0, column=pos)
            t.label(pages, f"{offset//4+1} / {(len(hits)+3)//4}", "small", t.MUTED).grid(row=0, column=1)

    def update_link(self):
        if self.recording:
            text = "Замер уже идёт. Откройте «Перенос на SSD», чтобы увидеть текущий шаг."
        elif self.record:
            text = "Чтобы вернуть оригиналы перед обновлением Rust, нажмите «Перенос на SSD», затем «Вернуть оригиналы»."
        elif not self.page.installed:
            text = "Для замера нужен установленный Rust. Нажмите «Папка игры» и выберите папку с RustClient.exe."
        else:
            text = "Здесь видно время запуска. Чтобы узнать, какие файлы читает Rust, нажмите «Перенос на SSD»."
        self.page.next_step.configure(text=text)

    def controls(self):
        running = "rust" in self.page.service.pids
        if self.stopping and running:
            self.stopping.set()
        local = self.page.game and self.page.game.root.drive.upper() == "C:" and not self.app.isolated
        busy = self.recording or self.stopping or self.moving
        stage = self.stage.get()
        limit = self.limit_gb()
        self.limit.configure(state="disabled" if busy or self.record else "normal")
        self.stage.configure(state="disabled" if busy or running or self.record else "normal")
        plan = self.profile.selected(self.limit_gb()) if self.profile and not self.recording else ()
        step, buttons = 1, ()
        label = "Повторить замер" if self.profile else "Начать замер"
        if self.moving:
            step, text, hint = 3, self.moving, "Дождитесь окончания операции. Пока не запускайте Rust."
        elif self.recording:
            step = 1 if self.progress == "prepare" else 2
            text, hint = {
                "waiting": ("Теперь запустите Rust через Steam", "На запуск есть 10 минут. Оставьте NexaPC открытым, его можно свернуть в трей."),
                "client": ("Rust запущен", "Ждём выбранный этап. Оставьте игру открытой до главного меню."),
                "reading": (f"Идёт замер {stage}", "Дождитесь главного меню и закройте Rust. На сервер заходить не нужно."),
                "cancel": ("Останавливаем замер…", "Файлы игры остаются на месте."),
            }.get(self.progress, ("Проверяем файлы Rust…", "Пока не запускайте игру. Здесь появится подсказка, когда открыть Steam."))
            if not self.recording.is_set():
                buttons = (self.measure,)
                label = "Отменить замер"
        elif self.stopping:
            text, hint = "Идёт чтение в ОЗУ", "Дождитесь окончания чтения или нажмите «Остановить» в карточке ниже."
        elif self.record:
            active = self.record.get("active")
            step = 4 if active else 3
            if active:
                text = f"Файлы на SSD   •   {size_text(self.record['size'])} из {limit} ГБ"
                hint = "Для нового замера закройте Rust и нажмите «Вернуть оригиналы». Затем выберите этап загрузки."
                buttons = (self.history,)
            else:
                text, hint = "Перенос прерван", "Нажмите «Вернуть оригиналы», чтобы восстановить файлы игры."
            if running:
                hint += " Для возврата сначала закройте Rust."
            else:
                buttons += (self.transfer,)
        elif not self.page.installed:
            text = "Укажите папку установленной игры"
            hint = "Нажмите «Выбрать папку» и укажите папку с RustClient.exe. Если вы удалили Rust, сначала установите его в Steam."
            if not running:
                buttons = (self.choose,)
        elif local:
            text, hint = "Rust уже на диске C:", "Перенос не требуется. Время запуска можно посмотреть в разделе «Загрузка»."
            buttons = (self.history,)
        elif running:
            if plan:
                step = 2
                text, hint = "Замер готов. Закройте Rust", "Дождитесь главного меню и выйдите из игры. Кнопка переноса появится автоматически."
            else:
                text, hint = "Сначала закройте Rust", "Замер нужно начать до запуска игры. После выхода из Rust вернитесь сюда."
        elif self.profile and self.profile.stage != stage:
            buttons = (self.measure,)
            text = f"Прошлый замер — {self.profile.stage}. Выбран другой этап."
            hint = f"Нажмите «Повторить замер» для {stage}. Ниже показан старый результат."
        elif plan:
            step = 3
            buttons = (self.transfer, self.measure)
            text = f"Выбрано файлов   {len(plan)} из {len(self.profile.files)}   •   {size_text(sum(h.size for h in plan))} из {limit} ГБ"
            hint = "Проверьте список ниже и нажмите «Перенести на SSD». После подтверждения дождитесь окончания копирования."
        else:
            buttons = (self.measure,)
            if self.profile:
                text = "Нет подходящих чтений" if not self.profile.files else f"Файлы не помещаются в {limit} ГБ"
                hint = ("Замер не обнаружил чтений подходящих ресурсов. Нажмите «Повторить замер» до запуска игры." if not self.profile.files
                        else "Каждый архив больше лимита. NexaPC переносит только целые файлы.")
            else:
                text = self.warning or "Узнайте, какие файлы Rust читает при запуске"
                hint = "Выберите этап вверху. Нажмите «Начать замер» и дождитесь подсказки, когда запустить Rust."
        if plan and self.profile.stage == stage and not (busy or running or self.record):
            total = sum(h.amount for h in self.profile.files)
            share = 100 * sum(h.amount for h in plan) / max(1, total)
            if share < 10:
                buttons = (self.measure, self.transfer)
                hint = (f"В лимит вошло лишь {share:.2f}% прочитанных байтов. Крупные архивы не помещаются целиком. "
                        "Попробуйте увеличить лимит или выбрать другой этап.")
        if self.warning and self.profile and not busy and not self.record:
            hint = self.warning + " " + hint
        self.update_link()
        self.summary.configure(text=text)
        self.hint.configure(text=hint)
        for i, (cell, name) in enumerate(self.steps, 1):
            bg, fg = (t.PRIMARY, t.ON_PRIMARY) if i == step else (t.SUBTLE, t.MUTED)
            cell.configure(text=f"{'✓' if i < step else i}   {name}", fg_color=bg, text_color=fg)
        self.measure.configure(text=label)
        self.transfer.configure(text="Вернуть оригиналы" if self.record else "Перенести на SSD")
        for button in (self.measure, self.transfer, self.choose, self.history):
            if button not in buttons:
                button.configure(state="disabled")
                button.grid_remove()
                continue
            col = buttons.index(button)
            primary = col == 0 and not self.recording
            ink = t.ON_PRIMARY if primary else t.TEXT
            symbol = {self.measure: "pulse", self.transfer: "transfer", self.choose: "folder", self.history: "history"}[button]
            button.configure(state="normal", text_color=ink, image=t.icon(symbol, ink, 16),
                             fg_color=t.PRIMARY if primary else t.SURFACE, border_width=0 if primary else 1,
                             border_color=t.BORDER, hover_color=t.HOVER if primary else t.TINT)
            button.grid(row=0, column=col, padx=(0, 9))
        if plan or self.record:
            self.bar.grid()
        else:
            self.bar.grid_remove()
        if plan:
            date = self.profile.start.astimezone().strftime("%d.%m в %H:%M")
            self.explain.configure(text=f"Замер {date}. «Запросы» — сколько раз Rust обращался к файлу. "
                                   "«Прочитано» учитывает повторные чтения. «На SSD» — размер файла целиком.")
            self.explain.grid()
        else:
            self.explain.grid_remove()
        mode = self.warm_mode.get()
        measured = self.profile and self.profile.stage == stage and any(h.spans for h in self.profile.files)
        self.warm_mode.configure(state="disabled" if busy else "normal")
        tip = {rust_warm.MEASURED: "Только участки файлов, прочитанные Rust на выбранном этапе. Включает файлы больше лимита SSD.",
               rust_warm.CONTROL: "Для сравнения читается такой же объём из других файлов, не замеченных на этом этапе. Используйте в отдельном запуске.",
               rust_warm.LEGACY: "Чтение начала пакетов по общему списку, без замера."}[mode]
        self.warm_tip.configure(text=tip)
        usable = self.available if mode == rust_warm.LEGACY else measured
        ready = self.page.installed and usable and not (running or busy)
        self.start.configure(text="Остановить" if self.stopping else "Прогреть",
                             state="normal" if ready or self.stopping else "disabled")
        self.memory.configure(state="normal" if ready else "disabled")
        if not self.stopping:
            reason = ("Сначала закройте Rust" if running else "Дождитесь окончания операции" if busy else
                      "Нужна установленная игра" if not self.page.installed else "Нет локальных пакетов" if mode == rust_warm.LEGACY and not usable else
                      "Сначала верните оригиналы" if self.record and not usable else
                      "Нужен новый замер выбранного этапа" if not usable else "")
            self.message.configure(text=reason)

    def measure_reads(self):
        if self.recording:
            self.recording.set()
            self.progress = "cancel"
            self.controls()
            return
        if not self.page.installed or self.record or "rust" in self.page.service.pids:
            return
        if {"rust-profile", "storage", "games", "rust-warm", "rust-assets"}.intersection(self.app.jobs):
            return self.app.note("Дождитесь завершения операции с файлами")
        game = self.page.game
        stage = self.stage.get()
        self.recording = cancel = threading.Event()
        self.progress = "prepare"
        self.render()
        self.controls()

        def update(text):
            if self.recording is cancel and not cancel.is_set():
                self.progress = text
                self.controls()

        def work():
            return rust_bootstrap.capture(game, self.folder, cancel, lambda text: self.app.call(update, text), stage=stage)

        def complete(profile=None):
            self.recording = None
            if profile is not None and game == self.page.game:
                self.profile = profile
                self.warning = ""
                self.app.note("Замер завершён. Результат в разделе «SSD и ОЗУ».", notify=True)
            else:
                self.warning = "Замер отменён." if cancel.is_set() else "Замер не завершён."
                if self.profile:
                    self.warning += " Показан предыдущий замер."
                if cancel.is_set():
                    self.app.note(self.warning)
            self.render()
            self.controls()
        self.app.job("rust-profile", f"Замер чтений {stage}…", work, complete, complete)

    def action(self):
        game = self.page.game
        if not game or "rust" in self.page.service.pids or self.stopping or self.recording:
            return
        if {"storage", "games", "rust-warm", "rust-profile"}.intersection(self.app.jobs):
            return self.app.note("Дождитесь завершения операции с файлами")
        restore, profile = bool(self.record), self.profile
        limit = self.limit_gb()
        if restore:
            prompt = "Вернуть оригиналы с HDD и убрать их копии с SSD?"
        elif profile and profile.stage == self.stage.get() and (selected := profile.selected(limit)):
            total = size_text(sum(hit.size for hit in selected))
            prompt = (f"Скопировать на SSD только файлы из замера {profile.stage} ({len(selected)} шт., {total} из {limit} ГБ) "
                      "и создать ссылки в папке Rust?\n\nОригиналы останутся на HDD. "
                      "Перед обновлением или удалением игры верните их.")
        else:
            return
        if not messagebox.askyesno("Кэш Rust", prompt, parent=self.app):
            return
        store = self.app.game_cache
        self.moving = "Возвращаем оригиналы…" if restore else "Копируем файлы на SSD…"
        self.controls()

        def progress(done, total):
            self.app.call(self.app.note, f"Копирование Rust   {size_text(done)} из {size_text(total)}")

        def work():
            if restore:
                return store.restore(game.root)
            return store.enable(game.root, limit, progress, rust=True, expected_profile=profile)

        def finished():
            self.moving = ""
            self.app.page(0).show_cache(self)

        def done(result):
            finished()
            self.app.note("Оригиналы Rust восстановлены" if restore else f"На SSD скопировано {size_text(result[1])}")

        self.app.job("storage", "Подготовка пакетов Rust…", work, done, finished)

    def warm(self):
        if self.stopping:
            self.stopping.set()
            return
        game = self.page.game
        if not game or "rust" in self.page.service.pids or "rust-warm" in self.app.jobs:
            return
        if {"storage", "games", "rust-profile"}.intersection(self.app.jobs):
            return self.app.note("Дождитесь завершения операции с файлами")
        mode, profile = self.warm_mode.get(), self.profile
        if mode != rust_warm.LEGACY and (not profile or profile.stage != self.stage.get()):
            return
        limit = int(self.memory.get().split()[0])
        self.stopping = event = threading.Event()
        self.controls()
        self.message.configure(text="Чтение…")

        def progress(done, total):
            self.app.call(lambda: self.message.configure(text=f"{size_text(done)} из {size_text(total)}"))

        def complete(result=None):
            self.stopping = None
            self.controls()
            self.message.configure(text=f"{result[1]}   •   {size_text(result[0])}" if result else "Чтение прервано")
        self.app.job("rust-warm", "Чтение локальных пакетов Rust…",
                     lambda: rust_warm.warm(game.root, profile, limit, mode, event, progress), complete, complete)
