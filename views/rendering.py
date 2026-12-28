"""Native frame and hit testing. Tk owns all client-area painting."""
import ctypes as ct
import logging
import sys
from ctypes import wintypes as wt


def _api(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.argtypes = args
    fn.restype = result
    return fn


_user = ct.WinDLL("user32", use_last_error=True)
_position = _api(_user, "SetWindowPos", wt.BOOL, wt.HWND, wt.HWND, *([ct.c_int] * 4), wt.UINT)
_attribute = _api(ct.WinDLL("dwmapi"), "DwmSetWindowAttribute", wt.LONG,
                  wt.HWND, wt.DWORD, ct.c_void_p, wt.DWORD)


def titlebar(window, mode):
    # CTk 5.2 normally withdraws and remaps the entire window to change this.
    wrapper = int(str(window.wm_frame()), 0)
    dark = wt.BOOL(mode.lower() == "dark")
    for key in (20, 19):
        if not _attribute(wrapper, key, ct.byref(dark), ct.sizeof(dark)):
            break


DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND = 33, 2
WM_NCDESTROY, WM_NCCALCSIZE, WM_NCHITTEST = 0x82, 0x83, 0x84
HTCLIENT, HTCAPTION = 1, 2
HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT = 10, 11, 12, 13, 14
HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT = 15, 16, 17
_proc = ct.WINFUNCTYPE(ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, ct.c_size_t, ct.c_size_t)
_comctl = ct.WinDLL("comctl32")
_attach = _api(_comctl, "SetWindowSubclass", wt.BOOL, wt.HWND, _proc, ct.c_size_t, ct.c_size_t)
_detach = _api(_comctl, "RemoveWindowSubclass", wt.BOOL, wt.HWND, _proc, ct.c_size_t)
_default = _api(_comctl, "DefSubclassProc", ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_bounds = _api(_user, "GetWindowRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
_zoomed = _api(_user, "IsZoomed", wt.BOOL, wt.HWND)
_dpi = _api(_user, "GetDpiForWindow", wt.UINT, wt.HWND)
_metric = _api(_user, "GetSystemMetricsForDpi", ct.c_int, ct.c_int, wt.UINT)


def hit_test(x, y, width, height, scale, maximized):
    edge = 0 if maximized else round(6 * scale)
    if y < edge:
        return HTTOPLEFT if x < edge else HTTOPRIGHT if x >= width - edge else HTTOP
    if y >= height - edge:
        return HTBOTTOMLEFT if x < edge else HTBOTTOMRIGHT if x >= width - edge else HTBOTTOM
    if x < edge:
        return HTLEFT
    if x >= width - edge:
        return HTRIGHT
    if y < 60 * scale and x < width - 144 * scale:
        return HTCAPTION
    return HTCLIENT


class WindowFrame:
    """Keep the native resizable, taskbar-aware wrapper with a client-drawn caption."""
    def __init__(self, window):
        self.hwnd = int(str(window.wm_frame()), 0)
        self.callback = _proc(self._message)
        self.attached = bool(_attach(self.hwnd, self.callback, 1, 0))
        if self.attached:
            # SWP_FRAMECHANGED, with size, position, z-order and focus unchanged.
            _position(self.hwnd, None, 0, 0, 0, 0, 0x37)
        if sys.getwindowsversion().build >= 22000:
            mode = wt.DWORD(DWMWCP_ROUND)
            _attribute(self.hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ct.byref(mode), ct.sizeof(mode))

    def detach(self):
        if self.attached:
            _detach(self.hwnd, self.callback, 1)
            self.attached = False

    def _message(self, hwnd, msg, wp, lp, subclass, ref):
        # Never enter Tk from a window procedure: it can run mid-layout.
        try:
            if msg == WM_NCCALCSIZE and wp:
                if _zoomed(hwnd):
                    # The normal resize border would extend past the work area.
                    dpi = _dpi(hwnd) or 96
                    padding = _metric(92, dpi)  # SM_CXPADDEDBORDER
                    dx, dy = _metric(32, dpi) + padding, _metric(33, dpi) + padding
                    rect = wt.RECT.from_address(lp)
                    rect.left += dx
                    rect.top += dy
                    rect.right -= dx
                    rect.bottom -= dy
                return 0
            if msg == WM_NCHITTEST:
                rect = wt.RECT()
                if _bounds(hwnd, ct.byref(rect)):
                    x = ct.c_short(lp).value - rect.left
                    y = ct.c_short(lp >> 16).value - rect.top
                    return hit_test(x, y, rect.right - rect.left, rect.bottom - rect.top,
                                    (_dpi(hwnd) or 96) / 96, _zoomed(hwnd))
            if msg == WM_NCDESTROY:
                self.detach()
        except Exception:
            logging.exception("Window frame")
        return _default(hwnd, msg, wp, lp)
