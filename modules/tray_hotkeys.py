"""OS callbacks enqueue actions; tkinter stays on its owning thread."""
import ctypes as ct
from ctypes import wintypes
import os
import threading

import keyboard
import pystray


MODS = {"ctrl": (2, 17), "alt": (1, 18), "shift": (4, 16)}
KEYS = {chr(k).lower(): k for k in (*range(48, 58), *range(65, 91))}
KEYS.update({f"f{i}": 111 + i for i in range(1, 25)})
KEYS.update(space=32, insert=45, home=36, end=35, pause=19)


def shortcut(key):
    *mods, name = key.lower().split("+")
    if len(set(mods)) != len(mods) or not set(mods) <= MODS.keys() or name not in KEYS:
        raise ValueError("Выберите клавишу или сочетание с Ctrl, Alt или Shift")
    if set(mods) == {"ctrl", "shift"} and name == "b":
        raise ValueError("Ctrl+Shift+B используется бустером")
    return sum(MODS[m][0] for m in mods), KEYS[name]


def check_conflict(key, other):
    if shortcut(key) == shortcut(other):
        raise ValueError("Горячие клавиши клиппера и оверлея совпадают. Измените одну из них.")


def overlay_key(settings):
    key = settings.get("overlay_key", "ctrl+shift+f9")
    try:
        check_conflict(key, settings.get("hotkey", "alt+f10"))
    except ValueError:
        return next(k for k in ("ctrl+shift+f9", "ctrl+shift+f8")
                    if shortcut(k) != shortcut(settings.get("hotkey", "alt+f10")))
    return key


def pressed_shortcut():
    down = lambda vk: ct.windll.user32.GetAsyncKeyState(vk) & 0x8000
    if down(27):
        return "cancel"
    mods = [name for name, (_, vk) in MODS.items() if down(vk)]
    for name, vk in KEYS.items():
        if down(vk):
            return "+".join(mods + [name])


class PanelIcon(pystray.Icon):
    REBIND = 0x8051
    registered = None

    def register_save(self, key):
        mods, vk = shortcut(key)
        hwnd = wintypes.HWND(self._hwnd)
        if not hwnd.value or not ct.windll.user32.SendMessageW(hwnd, self.REBIND, mods, vk):
            raise ValueError("Сочетание занято. Выберите другое")

    def rebind(self, mods, vk):
        # RegisterHotKey must run on the thread that owns the tray window.
        user = ct.windll.user32
        hwnd = wintypes.HWND(self._hwnd)
        if not vk:
            if self.registered:
                user.UnregisterHotKey(hwnd, self.registered[0])
                self.registered = None
            return 1
        if self.registered and self.registered[1:] == (mods, vk):
            return 1
        ident = 2 if self.registered and self.registered[0] == 1 else 1
        if not user.RegisterHotKey(hwnd, ident, mods | 0x4000, vk):
            return 0
        if self.registered:
            user.UnregisterHotKey(hwnd, self.registered[0])
        self.registered = ident, mods, vk
        return 1

    def _on_notify(self, wparam, lparam):
        if lparam == 0x205:  # WM_RBUTTONUP
            point = wintypes.POINT()
            user = ct.windll.user32
            if user.GetCursorPos(ct.byref(point)):
                user.SetForegroundWindow(wintypes.HWND(self._hwnd))
                user.AllowSetForegroundWindow(os.getppid())
                self.open_panel((point.x, point.y))
                return
        return super()._on_notify(wparam, lparam)


class Tray:
    def __init__(self, logo, post, custom=False):
        self.post = post
        self.bindings = {}
        self.bound_keys = {}
        self.print_hook = None
        self.ready = False
        icon_type = PanelIcon if custom else pystray.Icon
        self.icon = icon_type(
            "NexaPCSuite", logo, "NexaPC",
            pystray.Menu(
                pystray.MenuItem("Открыть NexaPC Suite", lambda: post("open"), default=True),
                pystray.MenuItem("Переключить ускорение", lambda: post("boost")),
                pystray.MenuItem("Сохранить повтор", lambda: post("save")),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Выйти", lambda: post("exit")),
            ),
        )
        if custom:
            self.icon._message_handlers[PanelIcon.REBIND] = self.icon.rebind
            self.icon._message_handlers[0x0312] = lambda *_: post("save")
            self.icon.open_panel = lambda position: post("tray-panel", position)

    def bind(self, action, key):
        if not key.strip() or len(key) > 48 or (action not in ("save","overlay") and "+" not in key) or "," in key:
            raise ValueError("Нужно сочетание клавиш, например Alt+F10")
        native = isinstance(self.icon, PanelIcon)
        if action in ("save","overlay"):
            mods, vk = shortcut(key)
            if native and action == "save" and (mods or (112 <= vk <= 135 and vk != 123)):
                self.icon.register_save(key)
                if action in self.bindings:
                    keyboard.remove_hotkey(self.bindings.pop(action))
                    self.bound_keys.pop(action, None)
                return
            if not mods:
                # Never take typing keys away from games or text fields.
                key = ct.windll.user32.MapVirtualKeyW(vk, 0)
                if not key:
                    raise ValueError("Выберите клавишу или сочетание с Ctrl, Alt или Shift")
        if self.bound_keys.get(action) == key:
            return
        handle = keyboard.add_hotkey(key, lambda: self.post(action), trigger_on_release=True)
        if native and action == "save" and self.icon.registered:
            ct.windll.user32.SendMessageW(wintypes.HWND(self.icon._hwnd), PanelIcon.REBIND, 0, 0)
        if action in self.bindings:
            keyboard.remove_hotkey(self.bindings[action])
        self.bindings[action] = handle
        self.bound_keys[action] = key

    def print_released(self, event):
        if not any(ct.windll.user32.GetAsyncKeyState(key) & 0x8000 for key in (16, 17, 18, 91, 92)):
            self.post("snip")

    def start(self, key, overlay="ctrl+shift+f9"):
        def setup(icon):
            icon.visible = True
            self.ready = True
            try:
                self.print_hook = keyboard.on_release_key("print screen", self.print_released, suppress=False)
            except (ValueError, OSError, KeyError) as error:
                self.post("error", f"Print Screen: {error}")
            keys = [("boost", "ctrl+shift+b"), ("save", key)]
            if isinstance(icon, PanelIcon):
                keys.append(("overlay", overlay))
            for event, shortcut in keys:
                try:
                    self.bind(event, shortcut)
                except Exception as error:
                    self.post("error", f"Горячая клавиша {shortcut}: {error}")

        def run():
            try:
                self.icon.run(setup)
            except Exception as error:
                self.post("error", f"Трей недоступен: {error}")
            finally:
                self.ready = False

        threading.Thread(target=run, daemon=True, name="NexaTray").start()

    def notify(self, message):
        if self.ready:
            try:
                self.icon.notify(message, "NexaPC Suite")
            except OSError:
                pass

    def stop(self):
        if self.print_hook is not None:
            keyboard.unhook(self.print_hook)
            self.print_hook = None
        for handle in self.bindings.values():
            keyboard.remove_hotkey(handle)
        self.bindings.clear()
        self.bound_keys.clear()
        if self.ready:
            self.icon.stop()
