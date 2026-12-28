"""Controls for the last twenty local measurements of one game."""
import theme as t
from modules.performance import comparison
from .base import clear

MODES = {"off": "Без бустера", "boost": "Бустер", "priority": "Только приоритет",
         "mixed": "Смена режима", "partial": "Частичное ускорение"}


def show_report(parent, history, index=None):
    clear(parent)
    if not history:
        t.label(parent, "Зайдите в игру, нажмите «Замерить 30 с» и вернитесь в игру. Здесь появятся график FPS, "
                "самый долгий кадр и подсказки по нагрузке.", "small", t.MUTED, wraplength=600,
                justify="left").grid(row=0, column=0, sticky="w")
        return
    if index is None:
        index = len(history) - 1
    item = history[index]
    mode = item.get("mode")
    header = t.frame(parent)
    header.grid(row=0, column=0, sticky="ew")
    header.grid_columnconfigure(2, weight=1)
    t.label(header, item["date"].replace("T", "   "), bold=True).grid(row=0, column=0)
    t.Badge(header, MODES.get(mode, "Режим неизвестен")).grid(row=0, column=1, padx=12)
    t.label(header, f"{index+1} / {len(history)}", "small", t.MUTED).grid(row=0, column=2, sticky="e", padx=6)
    for col, (name, offset) in enumerate((("Раньше", -1), ("Позже", 1)), 3):
        t.button(header, name, lambda i=index+offset: show_report(parent, history, i), "outline",
                 width=76, height=27, font=t.font("small", True),
                 state="normal" if 0 <= index+offset < len(history) else "disabled"
                 ).grid(row=0, column=col, padx=(5, 0))

    def line(row, text, color=t.MUTED, bold=False):
        t.label(parent, text, "body" if bold else "small", color, bold, wraplength=600,
                justify="left").grid(row=row, column=0, sticky="w", pady=(4, 0))

    line(1, f"{item['fps']} FPS    •    1% low  {item['low']}    •    {item['ms']} мс    •    "
         f"Кадров ≥ 50 мс   {item.get('stalls', 0)}", t.TEXT, True)
    chart = item.get("timeline")
    if chart:
        t.label(parent, image=t.fps_chart(chart), anchor="center", height=80, fg_color=t.SUBTLE,
                corner_radius=9).grid(row=2, column=0, sticky="ew", pady=(7, 0))
        line(3, f"0–30 с   ·   {min(chart['fps'])}–{max(chart['fps'])} FPS     Красные точки — кадры ≥ 50 мс     "
             f"Пик   {chart['worst']} мс на {chart['at']} с")
    line(4, item["diagnosis"], t.TEXT)
    if item.get("tip"):
        line(5, item["tip"])
    delta = comparison(history, index)
    if delta:
        label = MODES[delta["mode"]]
        line(6, f"{label} минус обычный режим    {delta['fps']:+.1f} FPS    ·    "
             f"1% low {delta['low']:+.1f}    ·    Кадров ≥ 50 мс {delta['stalls']:+}", t.TEXT, True)
        line(7, f"Второй замер {delta['date'].replace('T', ' ')}. Сравнивайте одинаковые сцены.")
    elif mode in {"off", "priority", "boost"}:
        other = "с бустером" if mode == "off" else "без бустера"
        line(6, f"Повторите замер в той же сцене {other}, чтобы увидеть разницу.", t.TEXT)
    else:
        line(6, "Для сравнения нужен полный замер в одном режиме.", t.TEXT)
