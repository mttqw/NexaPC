"""In-window help. Opening a topic never runs an operation or changes settings."""
import theme as t

from .base import Page, clear
from .help_text import HELP


RUST_TOPICS = (
    ("cache", "SSD и ОЗУ", "Как перенести файлы на SSD",
     "Закройте Rust, откройте «SSD и ОЗУ», выберите долгий этап и начните замер. По подсказке запустите Rust в Steam. "
     "Дождитесь меню, закройте игру и нажмите «Перенести на SSD»."),
    ("startup", "Загрузка", "Где посмотреть результат",
     "В «Загрузке» включите «Замерять при запуске». «От запуска» считается от RustClient.exe до меню, «Bootstrap» — по журналу игры. "
     "Для сравнения лучше брать запуски в одинаковых условиях."),
    ("monitor", "FPS", "Как проверить плавность",
     "Откройте игру, зайдите на сервер и нажмите «Замерить 30 с». Вернитесь в игру. "
     "Красные точки отмечают долгие кадры. Для сравнения повторите замер в том же месте с другим режимом бустера."),
    ("servers", "Серверы", "Как подключиться к серверу",
     "Введите название и адрес с игровым портом. Для команды «Войти» нужен ещё Query-порт. "
     "Без него скопируйте команду и вставьте в консоль Rust по F1."),
)


class HelpPanel(Page):
    def __init__(self, app):
        super().__init__(app)
        self.topic = None
        self.links = {}
        card, header = self.card("Как пользоваться", "help")
        self.back = t.button(header, "Назад в раздел", app.close_help, "outline", "back", width=151)
        self.back.grid(row=0, column=2)
        self.rows = self.row(card, 1, (0, 12))

    def show(self, index):
        if self.topic != index:
            self.topic = index
            self.links.clear()
            clear(self.rows)
            topics = RUST_TOPICS if index == 6 else [(None, "", *item) for item in HELP[index]]
            for i, (key, name, title, body) in enumerate(topics):
                if i:
                    t.rule(self.rows, 2*i-1, pad=0)
                row = t.frame(self.rows)
                row.grid(row=2*i, column=0, sticky="ew", pady=(9, 12))
                row.grid_columnconfigure(1, weight=1)
                t.label(row, str(i+1), "body", t.TEXT, True, width=28, height=28, corner_radius=14,
                        fg_color=t.TINT, anchor="center").grid(row=0, column=0, sticky="n", rowspan=2, padx=(0, 12))
                t.label(row, title, "body", bold=True).grid(row=0, column=1, sticky="w")
                t.label(row, body, "body", t.MUTED, wraplength=486 if key else 612,
                        justify="left").grid(row=1, column=1, sticky="w", pady=(3, 0))
                if key:
                    button = t.button(row, name, lambda k=key: self.jump(k), "soft", "next",
                                      width=114, font=t.font("small", True))
                    button.grid(row=0, column=2, rowspan=2, padx=(12, 0))
                    self.links[key] = button
            if index in (4, 5):
                nav = t.frame(self.rows)
                nav.grid(row=len(topics)*2, column=0, sticky="w", pady=(3, 4))
                for i, (key, tab) in enumerate(self.app.page(index).tabs.items()):
                    button = t.button(nav, tab.cget("text"), lambda k=key: self.jump(k), "soft", "next",
                                      width=128, font=t.font("small", True))
                    button.grid(row=0, column=i, padx=(0, 8))
                    self.links[key] = button
        self.scroll_top()

    def jump(self, key):
        self.app.close_help()
        page = self.app.page(self.topic)
        page.section(key)
        page.scroll_top()
