"""Explicit, opt-in server actions. Never launch Steam from startup or tests."""
import os
from tkinter import messagebox

import theme as t
from modules import rust_servers as servers
from .base import clear, short


class Servers:
    def __init__(self, page):
        self.page, self.app = page, page.app
        self.folder = page.folder / "rust"
        self.pings = {}
        self.connect_buttons = []
        card, _ = page.card("Добавить сервер", "plus")
        row = page.row(card, 1)
        for index, title in enumerate(("Название", "IPv4 и игровой порт", "Query-порт")):
            t.label(row, title, "small", t.MUTED).grid(row=0, column=index, sticky="w",
                                                    padx=8 if index == 1 else 0, pady=(0, 3))
        self.name = t.entry(row, "Мой сервер", width=135)
        self.name.grid(row=1, column=0, sticky="ew")
        self.ip = t.entry(row, "192.0.2.1:28015", width=173)
        self.ip.grid(row=1, column=1, padx=8)
        self.query = t.entry(row, "Query-порт", width=110)
        self.query.grid(row=1, column=2, padx=(0, 8))
        t.button(row, "Добавить", self.add, width=105).grid(row=1, column=3)
        page.line(card, 2, "Введите адрес и игровой порт вместе, например 192.0.2.1:28015. "
                  "Нажмите «Добавить». Избранное хранится только в NexaPC.").grid_configure(pady=0)
        page.line(card, 3, "Query-порт нужен для кнопки «Войти» через Steam. Если вы его не знаете, "
                  "оставьте поле пустым. Нажмите «Копия F1», откройте консоль в Rust клавишей F1 "
                  "и вставьте команду.").grid_configure(pady=(4, 12))
        card, _ = page.card("Избранные серверы", "server")
        self.rows = page.row(card, 1)
        page.line(card, 2, "Пинг проверяется по ICMP вручную. Сервер может не отвечать на такие запросы.").grid_configure(
            pady=(0, 13))
        try:
            self.items = servers.favorites(self.folder)
        except (ValueError, OSError, TypeError):
            self.items = None
        self.render()

    def render(self):
        clear(self.rows)
        self.connect_buttons.clear()
        if not self.items:
            title = ("Список пока пуст" if self.items == [] else
                     "Не удалось прочитать servers.json. Список сохранён без изменений.")
            t.label(self.rows, title, color=t.MUTED).grid(row=0, column=0, sticky="w")
            return
        for i, item in enumerate(self.items):
            text = short(item["name"], 24) + "\n" + item["endpoint"]
            t.label(self.rows, text, justify="left", height=44).grid(row=i, column=0, sticky="w", pady=4)
            t.button(self.rows, self.pings.get(item["endpoint"], "Пинг"), lambda v=item: self.ping(v),
                     "soft", width=92).grid(row=i, column=1, padx=4)
            t.button(self.rows, "Копия F1", lambda v=item: self.copy(v), "outline", width=99).grid(row=i, column=2)
            button = t.button(self.rows, "Войти", lambda v=item: self.connect(v), width=89)
            button.grid(row=i, column=3, padx=5)
            self.connect_buttons.append((button, item))
            t.button(self.rows, "", lambda v=item: self.remove(v), "quiet", "trash", width=34).grid(row=i, column=4)
        self.controls()

    def controls(self):
        for button, item in self.connect_buttons:
            enabled = self.page.installed and bool(item["query"])
            button.configure(state="normal" if enabled else "disabled", fg_color=t.PRIMARY if enabled else t.BORDER)

    def add(self):
        if self.items is None:
            return self.app.error("Сначала проверьте файл servers.json в папке NexaPC.")
        try:
            entry = servers.server(self.name.get(), self.ip.get(), self.query.get())
            self.items = servers.save_favorites(self.folder, self.items + [entry])
        except (ValueError, OSError) as error:
            return self.app.error(error)
        for field in self.name, self.ip, self.query:
            field.delete(0, "end")
        self.render()

    def remove(self, item):
        self.items = servers.save_favorites(self.folder, [s for s in self.items if s != item])
        self.render()

    def ping(self, item):
        endpoint = item["endpoint"]

        def show(value):
            self.pings[endpoint] = value
            self.render()
        self.app.job("rust-ping", "Проверка пинга…", lambda: servers.ping(endpoint), show)

    def copy(self, item):
        self.app.clipboard_clear()
        self.app.clipboard_append("client.connect " + servers.address(item["endpoint"]))
        self.app.note("Команда подключения скопирована. Вставьте её в консоль Rust по F1.")

    def connect(self, item):
        if self.app.isolated or not self.page.installed:
            return
        if {"storage", "rust-warm", "games"}.intersection(self.app.jobs):
            return self.app.note("Дождитесь завершения операций с файлами")
        url = servers.connect_url(item)
        if messagebox.askyesno("Подключение через Steam",
                               f"Открыть {url} через Steam?\n\nЕсли Rust закрыт, Steam может запустить игру.",
                               parent=self.app):
            os.startfile(url)
