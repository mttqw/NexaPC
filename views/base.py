import tkinter as tk

import customtkinter as ctk
import theme as t
from .motion import Tween, wheel_target


def clear(master):
    for child in master.winfo_children():
        child.destroy()


def short(value, limit=50):
    value = str(value)
    if len(value) <= limit:
        return value
    return value[:limit//3] + "…" + value[1+limit//3-limit:]


class Page(ctk.CTkFrame):
    """One prebuilt page. Clip a plain body only when its content overflows."""
    def __init__(self, app):
        super().__init__(app, corner_radius=0, width=1, height=1, fg_color=t.BG)
        self.app = app
        self.cards = 0
        self.content = t.frame(self)
        self.content.grid_columnconfigure(0, weight=1)
        self.content.place(x=0, y=0, relwidth=1)
        self.offset = 0
        self._scroll = Tween(self)
        self._size = None
        self.content.bind("<Configure>", self.layout, add="+")
        tk.Frame.bind(self, "<Configure>", self.layout, add="+")

    @property
    def scroll_limit(self):
        return max(0, self.content.winfo_reqheight() - self.winfo_height())

    def layout(self, event=None):
        size = self.content.winfo_reqheight(), self.winfo_height()
        if size != self._size:
            self._size = size
            self.stop_motion()
            self._move(self.offset)

    def sync_scrollbar(self):
        if self.app.visible_page is not self:
            return
        bar = self.app.scrollbar
        if self.scroll_limit:
            if not bar.grid_info():
                bar.grid(row=2, column=2, sticky="ns")
            bar.set(*self.yview())
        elif bar.grid_info():
            bar.grid_remove()

    def stop_motion(self):
        self._scroll.cancel()

    def _move(self, pixels):
        value = min(self.scroll_limit, max(0, round(pixels)))
        if self.offset != value:
            self.offset = value
            # Physical pixel offset, so do not apply CTk scaling a second time.
            tk.Frame.place_configure(self.content, y=-value)
        self.sync_scrollbar()

    def yview(self):
        height = max(1, self.content.winfo_reqheight())
        return self.offset / height, min(1, (self.offset + self.winfo_height()) / height)

    def yview_moveto(self, fraction):
        self.stop_motion()
        self._move(float(fraction) * self.content.winfo_reqheight())

    def scroll_top(self):
        self.yview_moveto(0)

    def wheel(self, pixels):
        if self.scroll_limit:
            step = pixels * self._get_widget_scaling()
            target = wheel_target(self.offset, self._scroll.target, step, self.scroll_limit)
            self._scroll.play(self.offset, target, 0.14, self._move)

    def destroy(self):
        self.stop_motion()
        super().destroy()

    def card(self, name, symbol):
        card = t.frame(getattr(self, "card_container", self.content), fg_color=t.SURFACE,
                       corner_radius=t.RADIUS, border_width=1, border_color=t.BORDER)
        card.grid(row=self.cards, column=0, padx=t.GUTTER, pady=(0, 16), sticky="ew")
        card.grid_columnconfigure(0, weight=1)
        self.cards += 1
        header = t.frame(card)
        header.grid(row=0, column=0, padx=t.PADX, pady=t.PADY, sticky="ew")
        header.grid_columnconfigure(1, weight=1)
        t.label(header, image=t.icon(symbol, t.MUTED, 19), width=20, height=24,
                anchor="center").grid(row=0, column=0)
        t.label(header, name, "title", height=25).grid(row=0, column=1, sticky="w", padx=(9, 6))
        return card, header

    @staticmethod
    def row(card, row, pad=(0, 16), col=0):
        bar = t.frame(card)
        bar.grid(row=row, column=0, padx=t.PADX, pady=pad, sticky="ew")
        bar.grid_columnconfigure(col, weight=1)
        return bar

    def opened(self):
        pass
