"""Game lifecycle services. All UI callbacks are dispatched on the Tk thread."""
import logging
import threading
import time
from pathlib import Path

import psutil

from .cs2_gsi import Receiver, installed_token
from .game_profiles import CLIENTS, discover
from .fps_overlay import CORNERS
from .performance import FrameMonitor, MISSING
from .rust_monitor import RustWatch


def listed_targets(settings):
    """Map exact user-selected paths. Profile switches always win over the generic list."""
    result = {}
    for value in settings.get("executables", ()):
        if not isinstance(value, str):
            continue
        exe = Path(value)
        if exe.is_absolute() and exe.suffix.lower() == ".exe":
            result["exe:" + str(exe).casefold()] = exe
    return result


def profile_for(exe):
    return next((k for k, path in CLIENTS.items() if path.name.casefold() == exe.name.casefold()), None)


def processes(games, listed=None):
    paths = {game.exe: key for key, game in games.items()}
    for key, exe in (listed or {}).items():
        if profile_for(exe) == "wot" and exe.parent.name.lower() != "win64":
            # Watch the actual client rather than the transient launcher.
            client = exe.parent / "win64" / exe.name
            if "wot" in games or client.is_file():
                paths.setdefault(client, "wot" if "wot" in games and games["wot"].exe == client else "exe:" + str(client).casefold())
                continue
        paths.setdefault(exe, key)
    names = {path.name.lower() for path in paths}
    running = {}
    if not paths:
        return running
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower() in names:
                kind = paths.get(Path(p.exe()))
                if kind:
                    running[kind] = p.pid
        except (psutil.Error, OSError):
            continue
    return running


class Sessions:
    def __init__(self, app):
        self.app = app
        self.folder = app.data / "gaming"
        self.rust = RustWatch(self.folder / "rust")
        self.games = {}
        self.pids = {}
        self.views = {}
        self.monitors = {}
        self.samples = {}
        self.auto_owner = None
        self.pending_measure = set()
        self.suppressed = set()
        self.gsi = None
        self.last_packet = 0
        self.clip_timer = None
        self.replay_owner = None
        self.replay_requested = set()
        self.end = threading.Event()
        self.lock = threading.Lock()

    def start(self):
        settings = self.app.settings.copy()

        def watch():
            try:
                self.app.call(self.discovered, discover(settings))
            except (ValueError, OSError) as exc:
                self.app.call(self.app.note, f"Укажите папки игр вручную. {exc}")
            was_running = False
            while not self.end.wait(2):
                with self.lock:
                    games = self.games.copy()
                try:
                    extra = listed_targets({"executables": self.app.settings.get("clip_exes", [])})
                    running = processes(games, self.listed() | extra)
                except (OSError, psutil.Error):
                    logging.exception("Game detection")
                    continue
                self.app.call(self.sync, running)
                timed = self.option("rust", "launch_timer")
                if timed and "rust" in games and ("rust" in running or was_running):
                    try:
                        update = self.rust.poll(games["rust"], running.get("rust"), timed=True)
                        if update:
                            self.app.call(self.views["rust"].timer_report, games["rust"], running.get("rust"), update)
                    except (OSError, ValueError, KeyError):
                        logging.exception("Rust loading monitor")
                was_running = timed and "rust" in running

        threading.Thread(target=watch, daemon=True, name="NexaGameWatch").start()

    def discovered(self, games):
        with self.lock:
            self.games.update(games)
        for page in self.views.values():
            page.refresh()

    def listed(self):
        targets = listed_targets(self.app.settings)
        for exe in tuple(targets.values()):
            if profile_for(exe) == "wot" and exe.parent.name.lower() != "win64":
                client = exe.parent / "win64" / exe.name
                targets.setdefault("exe:" + str(client).casefold(), client)
        return targets

    def option(self, kind, option):
        if kind.startswith("exe:"):
            target = self.listed().get(kind)
            if option != "boost" or not target:
                return False
            profile = profile_for(target)
            return not profile or self.app.settings.get(profile + "_boost", True)
        if option == "boost" and kind + "_boost" not in self.app.settings and kind in self.games:
            return self.games[kind].exe in self.listed().values()
        return self.app.settings.get(kind + "_" + option, False)

    def sync(self, running):
        if self.app.exiting:
            return
        previous = self.pids
        self.pids = running
        if hasattr(self.app, "sync_quiet"):
            self.app.sync_quiet()
        if hasattr(self.app, "sync_latency"):
            self.app.sync_latency()
        for key in list(previous):
            if running.get(key) != previous[key]:
                self.suppressed.discard(key)
                self.pending_measure.discard(key)
                self.stop_monitor(key)
                if key == "cs2":
                    self.cancel_highlight()
                elif key == "wot" and key in self.views:
                    self.views[key].read_battles()
        for key in running:
            if previous.get(key) != running[key]:
                if self.option(key, "measure"):
                    self.pending_measure.add(key)
                manual = self.monitors.get("manual")
                if manual and manual.pid == running[key]:
                    self.stop_monitor("manual")
                    self.start_monitor(key, overlay_only=True)
                elif self.option(key, "overlay"):
                    self.start_monitor(key, overlay_only=True)
        self.sync_replay()
        self.boost_sync()
        # Wait for the profile before recording the first frames of an auto test.
        if "boost" not in self.app.jobs:
            for key in self.pending_measure.copy():
                self.pending_measure.discard(key)
                if self.option(key, "measure"):
                    self.start_monitor(key, measure=True)
        for page in self.views.values():
            page.status()

    def boost_sync(self):
        if "boost" in self.app.jobs or self.app.exiting:
            return
        if self.auto_owner is not None:
            kind, pid = self.auto_owner
            if self.pids.get(kind) != pid or not self.option(kind, "boost"):
                self.auto_owner = None
                if self.app.booster.active:
                    self.app.toggle_boost(restore=True)
            return
        if self.app.booster.active:
            return
        for key in self.pids:
            if self.option(key, "boost") and key not in self.suppressed:
                target = self.games[key].exe if key in self.games else self.listed().get(key)
                if target is None:
                    continue
                self.auto_owner = (key, self.pids[key])
                self.app.toggle_boost(automatic=target)
                return

    def auto_failed(self):
        if self.auto_owner:
            self.suppressed.add(self.auto_owner[0])
            self.auto_owner = None

    def boost_snapshot(self, kind):
        booster = self.app.booster
        mode = booster.state.get("mode", "partial") if booster.active else "off"
        if "boost" in self.app.jobs:
            mode = "mixed"
        elif self.auto_owner and self.auto_owner[0] != kind and booster.active:
            mode = "partial"
        return mode, booster.revision

    def manual_override(self):
        self.suppressed.update(self.pids)
        self.auto_owner = None

    def corner(self):
        value = self.app.settings.get("overlay_corner", "tl")
        return value if value in CORNERS else "tl"

    def update_overlays(self):
        for monitor in self.monitors.values():
            monitor.overlay.fields = tuple(self.app.settings.get("overlay_fields", ["fps"]))
            if monitor.overlay.corner:
                monitor.overlay.set_corner(self.corner())

    def toggle_overlay(self, pid):
        if not pid:
            return
        kind = next((k for k,v in self.pids.items() if v == pid), "manual")
        current = next((k for k,m in self.monitors.items() if m.pid == pid), None)
        if current:
            monitor = self.monitors[current]
            if monitor.overlay.corner and monitor.overlay_only:
                self.stop_monitor(current)
            else:
                monitor.overlay.set_corner("" if monitor.overlay.corner else self.corner())
            return
        if kind == "manual" and kind in self.monitors:
            self.stop_monitor(kind)
        self.start_monitor(kind, overlay_only=True, pid=pid)

    def set_overlay(self, kind, corner):
        self.app.persist(**{kind + "_overlay": corner})
        monitor = self.monitors.get(kind)
        if monitor:
            if not corner and monitor.overlay_only:
                self.stop_monitor(kind)
            else:
                monitor.overlay.set_corner(self.corner() if corner else "")
        elif corner and kind in self.pids:
            self.start_monitor(kind, overlay_only=True)

    def start_monitor(self, kind, measure=False, overlay_only=False, pid=None):
        if not pid and kind not in self.pids:
            self.app.note("Запустите игру и дождитесь появления её статуса")
            return
        if measure:
            self.pending_measure.discard(kind)
        existing = self.monitors.get(kind)
        if existing:
            if not overlay_only:
                existing.overlay_only = False
            if measure:
                existing.measure.set()
            return
        monitor = FrameMonitor(
            pid or self.pids[kind], kind, self.folder,
            lambda data: self.app.call(self.on_sample, kind, monitor, data),
            lambda result: self.app.call(self.on_saved, kind, result),
            lambda error: self.app.call(self.on_error, kind, monitor, error),
            mode=lambda: self.boost_snapshot(kind))
        if measure:
            monitor.measure.set()
        monitor.overlay_only = overlay_only
        monitor.overlay.fields = tuple(self.app.settings.get("overlay_fields", ["fps"]))
        if overlay_only or self.option(kind, "overlay"):
            monitor.overlay.set_corner(self.corner())
        if kind == "manual":
            monitor.finished = lambda: self.app.call(self.manual_finished, monitor)
        self.monitors[kind] = monitor
        monitor.start()
        if kind in self.views:
            self.views[kind].status()

    def manual_finished(self, monitor):
        if self.monitors.get("manual") is monitor:
            self.stop_monitor("manual")

    def stop_monitor(self, kind):
        monitor = self.monitors.pop(kind, None)
        self.samples.pop(kind, None)
        if monitor:
            self.app.job("stop-" + kind + "-" + monitor.session, "Остановка монитора…", monitor.close)
        if kind in self.views:
            self.views[kind].status()

    def on_sample(self, kind, monitor, data):
        if self.monitors.get(kind) is monitor:
            self.samples[kind] = data
            if kind in self.views:
                self.views[kind].status()

    def on_error(self, kind, monitor, message):
        if self.monitors.get(kind) is monitor:
            self.stop_monitor(kind)
            if message == MISSING and hasattr(self.app, "offer_presentmon"):
                self.app.offer_presentmon(kind, monitor)
            else:
                self.app.error(message)

    def on_saved(self, kind, result):
        self.app.note(f"Замер сохранён   •   {result['fps']} FPS   •   1% low {result['low']}", notify=True)
        if kind in self.views:
            self.views[kind].history()

    def toggle_clips(self):
        if self.gsi:
            old, self.gsi = self.gsi, None
            self.cancel_highlight()
            self.sync_replay()
            self.last_packet = 0
            self.app.job("gsi", "Остановка приёмника…", old.close)
            return
        if not self.app.replay.exe.is_file():
            self.app.select(3)
            self.app.note("Сначала установите FFmpeg на вкладке клиппера")
            return

        cfg = self.games["cs2"].cfg

        def listen():
            token = installed_token(self.folder, cfg)
            return Receiver(token, lambda killed: self.app.call(self.packet, killed))

        def opened(receiver):
            self.gsi = receiver
            self.sync_replay()
            self.views["cs2"].status()

        self.app.job("gsi", "Подключение CS2 GSI…", listen, opened)

    def cancel_highlight(self):
        if self.clip_timer:
            self.app.after_cancel(self.clip_timer)
            self.clip_timer = None

    def sync_replay(self):
        if self.app.exiting or "replay" in self.app.jobs:
            return
        selected = set(self.app.settings.get("clip_games", []))
        extra = listed_targets({"executables": self.app.settings.get("clip_exes", [])})
        selected.update(extra)
        selected.update(k for k, game in self.games.items() if game.exe in extra.values())
        if self.gsi:
            selected.add("cs2")
        wanted = {(k, pid) for k, pid in self.pids.items() if k in selected}
        if not wanted and not self.replay_requested and self.replay_owner is None:
            return
        # Only a new game session can restart a manually stopped buffer.
        entered = wanted - self.replay_requested
        self.replay_requested = wanted
        replay = self.app.replay
        if entered and not replay.active:
            try:
                self.app.page(3).toggle()
                self.replay_owner = replay.thread
            except (OSError, ValueError) as exc:
                self.app.error(str(exc))
        elif not wanted and "save" not in self.app.jobs:
            if self.replay_owner is not None and self.replay_owner is replay.thread and replay.active:
                self.app.page(3).toggle()
            self.replay_owner = None

    def packet(self, killed):
        if not self.gsi or self.app.exiting or "cs2" not in self.pids:
            return
        self.last_packet = time.monotonic()
        if killed and self.app.replay.active:
            if self.clip_timer:
                self.app.after_cancel(self.clip_timer)
            self.clip_timer = self.app.after(3500, self.save_highlight)

    def save_highlight(self):
        self.clip_timer = None
        if self.gsi and self.app.replay.active and not self.app.exiting:
            self.app.page(3).save()

    def shutdown(self):
        self.end.set()
        if self.gsi:
            self.gsi.close()
            self.gsi = None
        for monitor in self.monitors.values():
            monitor.close()
        self.monitors.clear()
