"""All visual tokens, scalable line icons and controls for NexaPC Suite."""
from functools import lru_cache
import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

# CustomTkinter selects the light or dark member of each pair at draw time.
BG = ("#F6F6F7", "#0A0A0C")
SURFACE = ("#FFFFFF", "#121316")
BORDER = ("#DFE0E4", "#24262D")
LINE = ("#E7E7EA", "#24262D")
RAIL = ("#EBECEF", "#121316")
SUBTLE = ("#F5F5F7", "#18191E")
TAG = ("#F1F1F3", "#1C1D22")
EDGE = ("#D8D9DF", "#2E3038")
TEXT = ("#141518", "#FFFFFF")
MUTED = ("#555961", "#9CA3AF")
DISABLED = ("#777B84", "#898D96")
TINT = ("#E9EAED", "#23252B")
WHITE = "#FFFFFF"
PRIMARY = ("#131416", WHITE)
ON_PRIMARY = (WHITE, "#000000")
HOVER = ("#303136", "#E3E3E6")
ERROR = ("#BA2020", "#FF8787")
DANGER_BG, DANGER_HOVER = "#DC2626", "#B91C1C"
RADIUS, PADX, PADY = 16, 16, (16, 12)
ACTION_RADIUS = 10
SELECTED_WIDTH = 1.5
# CTk already reserves the scrollbar on the right.
GUTTER = (20, 8)
SIZES = {"page": 24, "brand": 20, "title": 16, "body": 13, "small": 12, "nav": 13,
         "number": 20, "tiny": 11}


@lru_cache(maxsize=16)
def font(style="body", bold=False):
    strong = bold or style in ("title", "page", "brand", "number")
    if style in ("page", "brand"):
        return ctk.CTkFont(family="Segoe UI", weight="bold", slant="italic" if style == "brand" else "roman",
                           size=SIZES[style])
    return ctk.CTkFont(family="Segoe UI Semibold" if strong else "Segoe UI", size=SIZES[style])


def fps_chart(chart):
    """A fixed 30-second timeline, with paired light and dark images for CTk."""
    def draw(mode):
        image = Image.new("RGB", (1120, 144), SUBTLE[mode])
        pen = ImageDraw.Draw(image)
        peak = max(1, max(chart["fps"]))
        points = [(9 + i*38, 132 - round(fps * 120 / peak)) for i, fps in enumerate(chart["fps"])]
        pen.polygon([(9, 132), *points, (1111, 132)], fill=TINT[mode])
        for y in (12, 72, 132):
            pen.line((9, y, 1111, y), fill=BORDER[mode], width=2)
        pen.line(points, fill=TEXT[mode], width=4, joint="curve")
        for (x, y), count in zip(points, chart["stalls"]):
            if count:
                pen.ellipse((x-8, y-8, x+8, y+8), fill=ERROR[mode], outline=SURFACE[mode], width=2)
        return image

    return ctk.CTkImage(light_image=draw(0), dark_image=draw(1), size=(560, 72))


def logo():
    art = Image.new("RGBA", (128, 128))
    d = ImageDraw.Draw(art)
    d.rounded_rectangle((1, 1, 126, 126), 31, fill="#121316", outline="#36373C", width=3)
    # Leaning N with a notch at the head of each stroke.
    d.polygon([(16, 99), (37, 29), (58, 29), (77, 70), (90, 29), (111, 29),
               (90, 99), (69, 99), (50, 58), (37, 99)], fill=WHITE)
    d.polygon([(21, 29), (32, 29), (29, 39), (18, 39)], fill=WHITE)
    return art


@lru_cache(maxsize=1)
def header_arc():
    """Two opaque, pre-rendered colour variants of one arc, independent of window size."""
    width, height, scale = 570, 60, 6
    w, h = width * scale, height * scale
    line = Image.new("L", (w, h * 2))
    pen = ImageDraw.Draw(line)
    for x in range(w):
        t = x / w
        y = round((60 - 56 * t ** 2.7) * scale)
        strength = min(1, t ** 1.45 * 1.9) * min(1, (1 - t) ** 2 * 12)
        pen.line((x, y - 3, x, y + 3), fill=round(255 * strength))
    glow = line.filter(ImageFilter.GaussianBlur(4 * scale))
    bloom = line.filter(ImageFilter.GaussianBlur(13 * scale))
    light = ImageChops.add(line, ImageChops.add(glow.point(lambda p: p * 2), bloom.point(lambda p: p * 3)))
    light = light.crop((0, 0, w, h)).resize((width,height),Image.Resampling.LANCZOS)
    dark = ImageOps.colorize(light, BG[1], WHITE)
    day = ImageOps.colorize(light, BG[0], "#73757C")
    return ctk.CTkImage(light_image=day, dark_image=dark, size=(width, height))


@lru_cache(None)
def icon(name, color=TEXT, size=19):
    light, dark = color if isinstance(color, tuple) else (color, color)
    return ctk.CTkImage(light_image=_draw_icon(name, light), dark_image=_draw_icon(name, dark),
                        size=(size, size))


def _draw_icon(name, color):
    im = Image.new("RGBA", (96, 96))
    draw = ImageDraw.Draw(im)
    def line(*coords):
        draw.line([v*4 for v in coords], fill=color, width=8, joint="curve")
    def box(x, y, r, b, radius=2):
        draw.rounded_rectangle((x*4, y*4, r*4, b*4), radius*4, outline=color, width=8)
    def dot(x, y, r, fill=None):
        draw.ellipse(((x-r)*4, (y-r)*4, (x+r)*4, (y+r)*4), outline=color, width=8, fill=fill)
    if name == "brand":
        im = logo()
    elif name == "minimize":
        line(4, 12, 20, 12)
    elif name == "maximize":
        box(5, 5, 19, 19, 1)
    elif name == "restore":
        box(4, 8, 16, 20, 1)
        line(8, 8, 8, 4, 20, 4, 20, 16, 16, 16)
    elif name == "camera":
        line(3, 7, 7, 7, 9, 4, 15, 4, 17, 7, 21, 7, 21, 20, 3, 20, 3, 7)
        dot(12, 13, 4)
    elif name == "map":
        line(2, 5, 9, 2, 16, 5, 22, 2, 22, 19, 16, 22, 9, 19, 2, 22, 2, 5)
        line(9, 2, 9, 19)
        line(16, 5, 16, 22)
    elif name == "help":
        dot(12, 12, 10)
        draw.arc((34, 24, 62, 51), start=177, end=445, fill=color, width=8)
        line(12, 11, 12, 14)
        dot(12, 17, 1, color)
    elif name == "pulse":
        line(1, 12, 6, 12, 10, 3, 14, 21, 18, 12, 23, 12)
    elif name == "refresh":
        draw.arc((12, 12, 84, 84), start=310, end=601, fill=color, width=8)
        line(14, 6, 20, 6, 20, 0)
    elif name == "back":
        line(15, 5, 8, 12, 15, 19)
    elif name == "next":
        line(9, 5, 16, 12, 9, 19)
    elif name == "history":
        draw.arc((12, 12, 84, 84), start=180, end=508, fill=color, width=8)
        line(0, 8, 3, 12, 7, 9)
        line(12, 6, 12, 12, 16, 15)
    elif name == "sliders":
        line(2, 7, 6, 7)
        dot(9, 7, 3)
        line(12, 7, 22, 7)
        line(2, 17, 12, 17)
        dot(15, 17, 3)
        line(18, 17, 22, 17)
    elif name == "moon":
        draw.ellipse((9, 9, 87, 87), fill=color)
        draw.ellipse((34, -7, 100, 59), fill=(0, 0, 0, 0))
    elif name == "sun":
        dot(12, 12, 5)
        for x, y in ((0, 8), (8, 0), (6, 6), (-6, 6)):
            for s in (-1, 1):
                line(12+s*x, 12+s*y, 12+s*x*1.35, 12+s*y*1.35)
    elif name == "cs2":
        dot(12, 12, 8)
        line(12, 1, 12, 7)
        line(12, 17, 12, 23)
        line(1, 12, 7, 12)
        line(17, 12, 23, 12)
        dot(12, 12, 1, color)
    elif name == "rust":
        # A campfire in a simple outline, shared by both colour themes.
        line(4, 22, 20, 18)
        line(4, 18, 20, 22)
        line(12, 16, 8, 15, 6, 12, 6, 8, 9, 10, 12, 2, 17, 8, 18, 12, 16, 15, 12, 16)
    elif name == "server":
        box(2, 3, 22, 11)
        box(2, 13, 22, 21)
        for y in (7, 17):
            dot(6, y, 1, color)
            line(12, y, 18, y)
    elif name == "wot":
        box(2, 13, 22, 21, 4)
        line(5, 13, 8, 7, 15, 7, 17, 13)
        line(15, 8, 22, 4)
        line(7, 17, 17, 17)
    elif name == "ssd":
        box(2, 13, 22, 21)
        line(3, 14, 6, 4, 18, 4, 21, 14)
        line(6, 17, 9, 17)
        dot(17, 17, 1, color)
    elif name == "mods":
        line(12, 2, 22, 7, 12, 12, 2, 7, 12, 2)
        line(2, 12, 12, 17, 22, 12)
        line(2, 17, 12, 22, 22, 17)
    elif name == "boost":
        line(14, 2, 4, 14, 11, 14, 10, 22, 20, 10, 13, 10, 14, 2)
    elif name == "video":
        box(2, 5, 16, 19, 3)
        line(15, 10, 22, 6, 22, 18, 15, 14)
    elif name == "clean":
        for x, y, r in [(10, 14, 8), (18, 5, 3), (20, 18, 2)]:
            line(x, y-r, x+r//3, y-r//3, x+r, y, x+r//3, y+r//3, x, y+r,
                 x-r//3, y+r//3, x-r, y, x-r//3, y-r//3, x, y-r)
    elif name == "transfer":
        line(2, 7, 21, 7, 16, 2)
        line(22, 17, 3, 17, 8, 22)
    elif name == "folder":
        line(3, 6, 3, 4, 10, 4, 13, 7, 21, 7, 21, 20, 3, 20, 3, 6)
    elif name == "trash":
        line(2, 6, 22, 6)
        line(9, 6, 9, 3, 15, 3, 15, 6)
        line(5, 6, 6, 21, 18, 21, 19, 6)
        line(10, 10, 10, 17)
        line(14, 10, 14, 17)
    elif name == "scan":
        dot(10, 10, 8)
        line(15, 15, 22, 22)
    elif name == "shield":
        line(12, 2, 21, 6, 20, 15, 17, 19, 12, 22, 7, 19, 4, 15, 3, 6, 12, 2)
        line(8, 12, 11, 15, 16, 9)
    elif name == "monitor":
        box(2, 3, 22, 17)
        line(12, 17, 12, 21)
        line(6, 21, 18, 21)
    elif name == "plus":
        line(3, 12, 21, 12)
        line(12, 3, 12, 21)
    elif name == "close":
        line(5, 5, 19, 19)
        line(19, 5, 5, 19)
    elif name == "download":
        line(12, 2, 12, 16)
        line(6, 10, 12, 16, 18, 10)
        line(3, 16, 3, 21, 21, 21, 21, 16)
    elif name == "record":
        dot(12, 12, 9)
        dot(12, 12, 5, color)
    elif name == "check":
        line(3, 12, 10, 19, 21, 5)
    return im


def thumbnail(image):
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, image.width-1, image.height-1), 15, fill=255)
    preview = image.copy()
    preview.putalpha(mask)
    return ctk.CTkImage(light_image=preview, dark_image=preview, size=(55, 44))


class FlatFrame(ctk.CTkBaseClass):
    """Native, opaque Tk layout surface with CTk scaling and colour tracking, no canvas."""
    bind = tk.Frame.bind
    unbind = tk.Frame.unbind

    def _draw(self, no_color_updates=False):
        if not no_color_updates:
            tk.Frame.configure(self, background=self._apply_appearance_mode(self._bg_color))

    def cget(self, attribute_name):
        return super().cget("bg_color" if attribute_name == "fg_color" else attribute_name)


def frame(master, **kw):
    if not kw.get("corner_radius") and not kw.get("border_width"):
        color = kw.pop("fg_color", master.cget("fg_color"))
        kw.pop("corner_radius", None)
        kw.pop("bg_color", None)
        return FlatFrame(master, bg_color=color, **({"height": 1, "width": 1} | kw))
    style = dict(fg_color=master.cget("fg_color"), height=1, width=1)
    return ctk.CTkFrame(master, **(style | kw))


def label(master, text="", style="body", color=TEXT, bold=False, **kw):
    options = dict(text=text, font=font(style, bold), text_color=color, anchor="w", height=22)
    return ctk.CTkLabel(master, **(options | kw))


class Badge(ctk.CTkFrame):
    """A compact text capsule. The edge remains one pixel in either theme."""
    def __init__(self, master, text="", width=0, height=26):
        super().__init__(master, fg_color=TAG, border_color=EDGE, border_width=1,
                         corner_radius=height // 2, height=height, width=width)
        pad = height // 2
        self.caption = label(self, text, "small", TEXT, True, anchor="center",
                             width=max(1, width - 2 * pad), height=height - 6)
        self.caption.grid(row=0, column=0, padx=pad, pady=3)

    def configure(self, **kw):
        if "text" in kw:
            self.caption.configure(text=kw.pop("text"))
        if kw:
            super().configure(**kw)

    def cget(self, name):
        return self.caption.cget(name) if name == "text" else super().cget(name)


def button(master, text, command, kind="primary", symbol=None, **kw):
    bg, fg, hover, edge = {
        "primary": (PRIMARY, ON_PRIMARY, HOVER, 0),
        "danger": (DANGER_BG, WHITE, DANGER_HOVER, 0),
        "outline": (SURFACE, TEXT, SUBTLE, 1),
        "quiet": (master.cget("fg_color"), MUTED, TINT, 0),
        "soft": (TAG, TEXT, TINT, 1),
    }[kind]
    style = dict(text=text, command=command, height=34, width=100, corner_radius=ACTION_RADIUS,
                 font=font(bold=True), fg_color=bg, hover_color=hover, text_color=fg,
                 text_color_disabled=DISABLED, border_width=edge, border_color=EDGE,
                 image=icon(symbol, fg, 16) if symbol else None, border_spacing=5)
    return ctk.CTkButton(master, **(style | kw))


def combo(master, values, command=None, width=170, **kw):
    return ctk.CTkOptionMenu(master, values=values, command=command, width=width, height=34,
                             dynamic_resizing=False, corner_radius=ACTION_RADIUS, fg_color=SUBTLE,
                             button_color=SUBTLE, button_hover_color=EDGE, text_color=TEXT,
                             font=font(), dropdown_font=font(), dropdown_fg_color=SURFACE,
                             dropdown_text_color=TEXT,
                             dropdown_hover_color=TINT, **kw)


def entry(master, hint="", width=160, **kw):
    return ctk.CTkEntry(master, placeholder_text=hint, width=width, height=34, corner_radius=ACTION_RADIUS,
                        font=font(), text_color=TEXT, placeholder_text_color=MUTED,
                        fg_color=SUBTLE, border_color=EDGE, border_width=1, **kw)


def check(master, variable, command=None, **kw):
    return ctk.CTkCheckBox(master, text="", width=22, height=22, checkbox_width=18,
                           checkbox_height=18, corner_radius=5, border_width=2,
                           fg_color=PRIMARY, hover_color=HOVER, border_color=DISABLED, checkmark_color=ON_PRIMARY,
                           variable=variable, command=command, **kw)


class Switch(ctk.CTkSwitch):
    def _draw(self, no_color_updates=False):
        self._button_color = ON_PRIMARY if self._check_state else WHITE
        self._button_hover_color = self._button_color
        super()._draw(no_color_updates)


def switch(master, text, variable, command):
    return Switch(master, text=text, variable=variable, command=command, state="disabled",
                         font=font("small"), text_color=TEXT, fg_color=("#777A83", "#43464E"),
                         progress_color=PRIMARY, button_color=ON_PRIMARY, button_hover_color=("#D9D9DD", "#323238"),
                         switch_width=32, switch_height=18, width=195)


def progress(master, color=PRIMARY, height=6):
    return ctk.CTkProgressBar(master, height=height, fg_color=BORDER, progress_color=color,
                              corner_radius=height // 2, width=100)


def rule(master, row, span=1, pad=PADX):
    frame(master, height=1, fg_color=LINE, bg_color=LINE).grid(
        row=row, column=0, columnspan=span, padx=pad, sticky="ew")
