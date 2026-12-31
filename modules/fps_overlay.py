"""Non-activating Windows FPS badge. No game hooks or screen capture."""
import ctypes as c
from ctypes import wintypes as w
import logging
import os
import psutil
import threading

CORNERS = ("tl", "tr", "bl", "br")


POSITIONS = {"Слева сверху": "tl", "Справа сверху": "tr", "Слева снизу": "bl", "Справа снизу": "br"}
FIELDS = {"fps":"FPS", "ms":"Frame", "latency":"Display", "ping":"Ping", "temp":"GPU °C",
          "gpu":"GPU", "vram":"VRAM", "cpu":"CPU", "ram":"RAM"}
EXTRA = {"temp","gpu","vram","cpu","ram","ping"}


def foreground_pid():
    user = c.WinDLL("user32")
    user.GetForegroundWindow.restype = w.HWND
    hwnd = user.GetForegroundWindow()
    pid = w.DWORD()
    if hwnd:
        user.GetWindowThreadProcessId(w.HWND(hwnd), c.byref(pid))
    if pid.value and pid.value not in (os.getpid(), os.getppid()):
        return pid.value


def rows(fields, data):
    result = []
    for key, label in FIELDS.items():
        if key not in fields:
            continue
        value = data.get(key)
        unit = " ms" if key in ("ping","ms","latency") else "%" if key in ("cpu","ram","gpu","vram") else ""
        result.append((label, "—" if value is None else f"{value}{unit}"))
    return tuple(result)


def origin(rect, corner, width, height, margin):
    left, top, right, bottom = rect
    if right-left < width+2*margin or bottom-top < height+2*margin:
        return None
    return (left+margin if corner[1]=="l" else right-width-margin,
            top+margin if corner[0]=="t" else bottom-height-margin)


def badge(lines, dpi):
    from PIL import Image, ImageDraw, ImageFont
    scale = dpi / 96
    def px(n):
        return round(n*scale)
    simple = len(lines) == 1 and lines[0][0] == "FPS"
    image = Image.new("RGBA", (px(94 if simple else 156), px(10+22*len(lines))))
    pen = ImageDraw.Draw(image)
    pen.rounded_rectangle((0, 0, image.width-1, image.height-1), px(9),
                          (10, 10, 12, 212), (88, 90, 96, 206))
    value_font = ImageFont.truetype("segoeuib.ttf", px(18 if simple else 14))
    label_font = ImageFont.truetype("segoeuib.ttf", px(11))
    for i, (label, value) in enumerate(lines):
        y = px(15+22*i)
        pen.text((px(51 if simple else 144), y), value, fill="white", font=value_font, anchor="rm")
        pen.text((px(82 if simple else 12), y), label, fill="#BCC1CB", font=label_font,
                 anchor="rm" if simple else "lm")
    return image


class Window:
    def __init__(self):
        u, g = self.u, self.g = c.WinDLL("user32"), c.WinDLL("gdi32")
        for fn in (u.CreateWindowExW, u.GetForegroundWindow, g.CreateCompatibleDC,
                   g.CreateDIBSection, g.SelectObject, u.SetThreadDpiAwarenessContext):
            fn.restype = c.c_void_p
        u.SetThreadDpiAwarenessContext(c.c_void_p(-4))
        # NOACTIVATE | LAYERED | TOOLWINDOW | TRANSPARENT | TOPMOST
        self.h = w.HWND(u.CreateWindowExW(0x080800A8, "STATIC", "", 0x80000000,
                                         0, 0, 1, 1, None, None, None, None))
        if not self.h:
            raise c.WinError()
        self.last = None

    def target(self, pid):
        u = self.u
        hwnd = w.HWND(u.GetForegroundWindow())
        owner, rect, pt = w.DWORD(), w.RECT(), w.POINT()
        if not hwnd:
            return
        u.GetWindowThreadProcessId(hwnd, c.byref(owner))
        if (owner.value == pid and not u.IsIconic(hwnd)
                and u.GetClientRect(hwnd, c.byref(rect)) and u.ClientToScreen(hwnd, c.byref(pt))):
            return (pt.x, pt.y, pt.x+rect.right, pt.y+rect.bottom), u.GetDpiForWindow(hwnd) or 96

    def tick(self, pid, corner, lines):
        msg = w.MSG()
        while self.u.PeekMessageW(c.byref(msg), None, 0, 0, 1):
            self.u.DispatchMessageW(c.byref(msg))
        target = self.target(pid) if lines is not None else None
        state = (target, corner, lines) if target else None
        if state == self.last:
            return
        if target:
            rect, dpi = target
            image = badge(lines, dpi)
            pos = origin(rect, corner, *image.size, round(dpi/6))
            if pos:
                self.paint(pos, image)
                self.u.ShowWindow(self.h, 8)  # SW_SHOWNA
            else:
                self.u.ShowWindow(self.h, 0)
        else:
            self.u.ShowWindow(self.h, 0)
        self.last = state

    def paint(self, pos, image):
        g = self.g
        width, height = image.size
        # Top-down, premultiplied BGRA DIB for UpdateLayeredWindow.
        header = (c.c_int * 10)(40, width, -height, (32 << 16) | 1)
        bits = c.c_void_p()
        dc = w.HDC(g.CreateCompatibleDC(None))
        bitmap = w.HBITMAP(g.CreateDIBSection(dc, header, 0, c.byref(bits), None, 0))
        old = None
        try:
            if not dc or not bitmap or not bits:
                raise c.WinError()
            old = c.c_void_p(g.SelectObject(dc, bitmap))
            pixels = image.convert("RGBa").tobytes("raw", "BGRa")
            c.memmove(bits, pixels, len(pixels))
            blend = (c.c_ubyte * 4)(0, 0, 255, 1)
            if not self.u.UpdateLayeredWindow(self.h, None, c.byref(w.POINT(*pos)),
                    c.byref(w.SIZE(width, height)), dc, c.byref(w.POINT()), 0, blend, 2):
                raise c.WinError()
        finally:
            if old:
                g.SelectObject(dc, old)
            g.DeleteObject(bitmap)
            g.DeleteDC(dc)

    def close(self):
        self.u.DestroyWindow(self.h)


class Overlay:
    def __init__(self, pid):
        self.pid = pid
        self.corner = ""
        self.fields = ("fps",)
        self.frame = {}
        self.extra = {}
        self.sensors = None
        self.visible = False
        self.end = threading.Event()
        self.thread = None

    def set_corner(self, corner):
        self.corner = corner if corner in CORNERS else ""
        if self.corner and self.thread is None:
            self.thread = threading.Thread(target=self.run, daemon=True, name="FPS badge")
            self.thread.start()

    def read_sensors(self):
        from .performance import Hardware
        from .rust_servers import ping
        hardware = Hardware()
        try:
            while not self.end.is_set():
                selected = EXTRA.intersection(self.fields)
                if self.visible and selected:
                    data = {}
                    if "cpu" in selected:
                        data["cpu"] = round(psutil.cpu_percent())
                    if "ram" in selected:
                        data["ram"] = round(psutil.virtual_memory().percent)
                    if selected.intersection(("temp", "gpu", "vram")):
                        data.update(hardware.gpu())
                    if "ping" in selected:
                        result = ping("1.1.1.1:53")
                        if result.endswith(" мс"):
                            data["ping"] = result.split()[0]
                    self.extra = data
                self.end.wait(3)
        finally:
            hardware.close()

    def run(self):
        window = None
        try:
            while not self.end.is_set():
                corner = self.corner
                if corner:
                    if window is None:
                        window = Window()
                    frame = self.frame
                    lines = rows(self.fields, self.extra | frame) if frame else None
                    window.tick(self.pid, corner, lines)
                    self.visible = window.last is not None
                    if self.visible and self.sensors is None and EXTRA.intersection(self.fields):
                        self.sensors = threading.Thread(target=self.read_sensors, daemon=True, name="Badge sensors")
                        self.sensors.start()
                elif window:
                    self.visible = False
                    window.close()
                    window = None
                self.end.wait(0.2 if corner else 0.5)
        except Exception:
            logging.exception("FPS overlay")
        finally:
            if window:
                window.close()

    def close(self):
        self.end.set()
        if self.thread:
            self.thread.join(timeout=1)
