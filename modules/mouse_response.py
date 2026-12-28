"""Session-only pointer acceleration and a short raw mouse report sampler."""
import ctypes as ct
from ctypes import wintypes as w
import time


def pointer(values=None):
    params = (ct.c_int * 3)(*(values or ()))
    # SPI_SETMOUSE without SPIF_UPDATEINIFILE keeps the change session-local.
    if not ct.windll.user32.SystemParametersInfoW(3 if values else 2, 0, params, 0):
        raise ct.WinError()
    return tuple(params)


class PointerSession:
    def __init__(self, api=pointer):
        self.api = api
        self.original = None

    def state(self):
        values = self.api()
        if self.original and values != (*self.original[:2], 0):
            # Respect later changes from Windows Settings or another application.
            self.original = None
        return values

    def disable(self):
        values = self.state()
        if values[2]:
            self.api((*values[:2], 0))
            self.original = values

    def restore(self):
        if self.original:
            self.state()
            if self.original:
                self.api(self.original)
                self.original = None


class RawDevice(ct.Structure):
    _fields_ = [('page', w.USHORT), ('usage', w.USHORT), ('flags', w.DWORD), ('target', w.HWND)]


def estimate(samples):
    # Median of full, fixed-length windows avoids guessing from a single burst.
    active = sorted(count for count in samples if count >= 5)
    if len(active) < 4:
        raise ValueError("Мало данных. Двигайте мышью кругами все 4 секунды.")
    return active[len(active) // 2] * 4


def sample_reports():
    # The service runs separately from Slint. Register only the mouse on this
    # worker's message-only window. Never suppress input or store coordinates.
    user = ct.WinDLL("user32", use_last_error=True)
    create = user.CreateWindowExW
    create.restype = w.HWND
    create.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ct.c_int, ct.c_int,
                       ct.c_int, ct.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
    hwnd = create(0, "STATIC", "", 0, 0, 0, 0, 0, -3, None, None, None)
    if not hwnd:
        raise ct.WinError(ct.get_last_error())
    device = RawDevice(1, 2, 0x100, hwnd)
    registered = False
    try:
        registered = user.RegisterRawInputDevices(ct.byref(device), 1, ct.sizeof(device))
        if not registered:
            raise ct.WinError(ct.get_last_error())
        msg = w.MSG()
        samples = [0] * 16
        start = time.monotonic()
        while True:
            bucket = int((time.monotonic() - start) * 4)
            if bucket >= len(samples):
                break
            if user.PeekMessageW(ct.byref(msg), w.HWND(hwnd), 0, 0, 1):
                if msg.message == 0xFF:  # WM_INPUT
                    samples[bucket] += 1
                user.DispatchMessageW(ct.byref(msg))
            else:
                user.MsgWaitForMultipleObjects(0, None, False, 10, 0x04FF)
        return estimate(samples)
    finally:
        if registered:
            device.flags, device.target = 1, None  # RIDEV_REMOVE
            user.RegisterRawInputDevices(ct.byref(device), 1, ct.sizeof(device))
        user.DestroyWindow(w.HWND(hwnd))
