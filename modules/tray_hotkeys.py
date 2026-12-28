"""OS callbacks enqueue actions; tkinter stays on its owning thread."""
import ctypes as ct
import threading

import keyboard
import pystray


class Tray:
    def __init__(self, logo, post):
        self.post = post
        self.bindings = {}
        self.print_hook = None
        self.ready = False
        self.icon = pystray.Icon(
            "NexaPCSuite", logo, "NexaPC Suite",
            pystray.Menu(
                pystray.MenuItem("Открыть NexaPC Suite", lambda: post("open"), default=True),
                pystray.MenuItem("Переключить ускорение", lambda: post("boost")),
                pystray.MenuItem("Сохранить повтор", lambda: post("save")),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Выйти", lambda: post("exit")),
            ),
        )

    def bind(self, action, key):
        if not key.strip() or len(key) > 48 or "+" not in key or "," in key:
            raise ValueError("Нужно сочетание клавиш, например Alt+F10")
        handle = keyboard.add_hotkey(key, lambda: self.post(action), trigger_on_release=True)
        if action in self.bindings:
            keyboard.remove_hotkey(self.bindings[action])
        self.bindings[action] = handle

    def print_released(self, event):
        if not any(ct.windll.user32.GetAsyncKeyState(key) & 0x8000 for key in (16, 17, 18, 91, 92)):
            self.post("snip")

    def start(self, key):
        def setup(icon):
            icon.visible = True
            self.ready = True
            try:
                self.print_hook = keyboard.on_release_key("print screen", self.print_released, suppress=False)
            except (ValueError, OSError, KeyError) as error:
                self.post("error", f"Print Screen: {error}")
            for event, shortcut in (("boost", "ctrl+shift+b"), ("save", key)):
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
        if self.ready:
            self.icon.stop()
