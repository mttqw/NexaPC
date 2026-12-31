"""NexaPC services. One private stdin/stdout connection to the native window."""
import ctypes as ct
from ctypes import wintypes
import heapq
import itertools
import json
import logging
import os
from pathlib import Path
import queue
import shutil
import sys
import tempfile
import threading
import time

import psutil
import language
from language import tr
import controls as t
from modules import windows_startup, mouse_response, updates
from modules.booster import Booster, GameGpuPriority, Task
from modules.clipper import Replay
from modules.common import ROOT, DATA, read_json, save_json
from modules.game_cache import GameCache
from modules.game_sessions import Sessions
from modules.mod_manager import Games
from modules.symlink_tool import Mover
from modules.tray_hotkeys import Tray
from panels.storage import Storage
from panels.games import ModPage
from panels.boost import BoostPage
from panels.clips import ClipsPage
from panels.game_hub import CS2Page, TanksPage
from panels.rust import RustPage
from panels.help_panel import HelpPanel
from panels.github import GitHubPage
from panels.gta import GTAPage
from panels.compare import ComparePage
from panels.fps import FPSPage
from panels.pubg import PUBGPage
from panels.overlay import OverlayPage
from modules.tray_hotkeys import overlay_key

PAGES = [Storage, ModPage, BoostPage, ClipsPage, CS2Page, TanksPage, RustPage, GitHubPage, GTAPage, ComparePage, FPSPage, PUBGPage, OverlayPage]

def send(**payload):
    try:
        for field in ("notice","boost","status"):
            if field in payload: payload[field]=tr(payload[field])
        print(json.dumps(payload,ensure_ascii=False,separators=(",",":")),flush=True)
    except (BrokenPipeError,OSError):
        pass

class Service:
    def __init__(self,data,isolated):
        self.app = self
        self.children = []
        self.data,self.isolated = data,isolated
        self.settings_path = data/"settings.json"
        self.settings = read_json(self.settings_path,{})
        language.english=self.settings.get("language")=="en"
        language.ukrainian=self.settings.get("language")=="uk"
        self.dark = self.settings.get("theme") != "light"
        self.clear_standby = t.BooleanVar(value=self.settings.get("clear_standby",False))
        self.mover = Mover(data)
        self.games = Games(data,data/"F") if isolated else Games(data)
        self.game_cache = GameCache(data,data/"D",data/"C/FastGameCache") if isolated else GameCache(data)
        self.booster = Booster(data)
        self.replay = Replay(data/"clips",data/"bin") if isolated else Replay()
        self.tray = None if isolated else Tray(t.logo(),self.post,custom=True)
        self.pointer = mouse_response.PointerSession()
        self.latency = GameGpuPriority(self.booster.api)
        self.latency_views = []
        self.latency_target = None
        self.latency_error = False
        self.mouse_views = []
        self.mouse_rate = None
        self.sessions = Sessions(self)
        self.events = queue.Queue()
        self.timers,self.cancelled = [],set()
        self.counter = itertools.count()
        self.jobs,self.pages,self.actions = {},{},{}
        self.exiting,self.closed = False,False
        self.offer = self.staged = None
        self.checking = self.prompted = self.installing = False
        self.hidden = "--tray" in sys.argv
        self.current = -1
        self.visible_page = None
        self.help_open = False
        self.width,self.height = 880,620
        self.status,self.problem = "Готово к работе",False
        self.automatic = False
        self.reset_scroll = True
        self.last_frame = None
        self.last_state = None
        self.last_token = None
        self.dirty = True
        self.end_metrics = threading.Event()
        self.deferred = {}
        self.awaiting_games = not isolated
        self.quiet = False
        for i,cls in enumerate(PAGES):
            self.pages[i] = cls(self)
        self.help_panel = HelpPanel(self)
        if not isolated:
            self.sessions.start()
            self.after(10000,self.periodic_update)
            self.page(3).refresh()
            self.tray.start(self.settings.get("hotkey","alt+f10"), overlay_key(self.settings))
            self.job("startup","Проверка автозапуска…",windows_startup.enabled,self.set_auto)
            if self.booster.active:
                self.after(100,lambda:self.toggle_boost(restore=True))
            if self.hidden:
                self.after(4000,self.ensure_tray)
            threading.Thread(target=self.metrics,daemon=True).start()

    def set_quiet(self, enabled):
        self.persist(quiet_match=enabled)
        self.refresh_quiet()

    def sync_quiet(self):
        self.awaiting_games = False
        self.refresh_quiet()

    def refresh_quiet(self):
        self.quiet = bool(self.settings.get("quiet_match") and self.sessions.pids)
        if self.defer_checks or self.exiting:
            return
        for key in list(self.deferred):
            if key == "auto-scan" and {"storage","games","rust-warm","rust-profile"}.intersection(self.jobs):
                continue
            self.deferred.pop(key)()

    @property
    def defer_checks(self):
        return self.quiet or (self.awaiting_games and self.settings.get("quiet_match",False))

    def auto_scan(self):
        if self.defer_checks:
            self.deferred["auto-scan"] = self.auto_scan
        else:
            self.page(0).scan()

    def tray_summary(self):
        def label(ru,en,uk):
            return uk if language.ukrainian else en if language.english else ru

        pids = self.sessions.pids
        owner = self.sessions.auto_owner
        key = owner[0] if owner and pids.get(owner[0]) == owner[1] else next(iter(pids), None)
        names = {"cs2":"Counter-Strike 2","rust":"Rust","wot":"World of Tanks","pubg":"PUBG"}
        game = names.get(key) or (Path(key.removeprefix("exe:")).name if key else
                                  label("Игра не обнаружена","No game detected","Гру не виявлено"))
        if len(pids)>1:
            game += f"  +{len(pids)-1}"
        effects = []
        if "boost" in self.jobs:
            effects.append(label("Смена режима…","Switching mode…","Зміна режиму…"))
        else:
            state = self.booster.state
            actions = state.get("actions",[])
            targets = [a["task"] for a in actions if "gpu" not in a and a["priority"] is not None]
            if not owner:
                key = next((k for k,pid in pids.items() if any(t["pid"]==pid for t in targets)),key)
                if key:
                    game = names.get(key,Path(key.removeprefix("exe:")).name)
                    if len(pids)>1:
                        game += f"  +{len(pids)-1}"
            if any(t["pid"]==pids.get(key) for t in targets):
                effects.append("CPU ↑")
            if self.latency.task and self.latency.task.pid==pids.get(key) and "frame" not in self.jobs:
                effects.append("GPU ↑" if self.latency.saved is not None else "GPU High")
            if state.get("power_applied"):
                effects.append(label("Питание","Power plan","Живлення"))
            if state.get("standby_cleared"):
                effects.append("Standby ✓")
            lowered = {a["task"]["pid"] for a in actions if "gpu" in a}
            paused = sum(a["priority"] is None for a in actions)
            if lowered:
                effects.append(label("Фон","Apps","Фон")+f" ↓ {len(lowered)}")
            if paused:
                effects.append(label("Пауза","Paused","Пауза")+f" {paused}")
            if state.get("mode")=="partial":
                effects.append(label("Частично","Partial","Частково"))
        if self.quiet:
            effects.append(tr("Тихий матч"))
        if not effects:
            effects.append(label("Нет активных изменений","No active changes","Немає активних змін"))
        return dict(detected_game=game,effects="  ·  ".join(effects),active=self.booster.active)

    def periodic_update(self):
        if self.exiting:
            return
        self.check_update(False)
        self.after(6*3600*1000,self.periodic_update)

    def check_update(self, manual):
        if self.isolated or self.exiting or self.installing or self.checking:
            return
        if self.offer:
            if manual:
                self.prompt_update(True)
            return
        if not manual and self.defer_checks:
            self.deferred["update"] = lambda: self.check_update(False)
            return
        self.deferred.pop("update",None)
        self.checking = True
        if manual:
            self.note("Проверка обновлений…")
        def query():
            try:
                result = updates.latest(os.environ["NEXA_VERSION"])
            except Exception:
                logging.exception("GitHub update check")
                self.call(self.checked_update, None, manual, True)
            else:
                self.call(self.checked_update, result, manual, False)
        threading.Thread(target=query,daemon=True,name="NexaUpdate").start()

    def checked_update(self, info, manual, failed):
        self.checking = False
        if self.exiting:
            return
        if not info:
            if manual:
                self.note("Не удалось проверить обновления" if failed else "Установлена последняя версия",failed,True)
            return
        if not manual and self.settings.get("skip_release")==info["number"]:
            return
        self.offer = info
        self.prompt_update(manual)

    def prompt_update(self, manual=False):
        if self.exiting or not self.offer or self.prompted or self.installing:
            return
        if self.sessions.pids:
            if manual:
                self.note("Обновление доступно после выхода из игры",notify=True)
            return
        if not manual and time.time()<self.settings.get("update_after",0):
            return
        self.prompted = True
        send(update=self.offer["number"],notes=updates.localized_notes(self.offer,language.english,language.ukrainian))
        if self.hidden:
            self.note("Доступно обновление. Откройте NexaPC",notify=True)

    def update_choice(self, choice, number):
        if not self.offer or not self.prompted or self.installing or number!=self.offer["number"]:
            return
        if choice in (0,1):
            if choice==0:
                self.persist(skip_release=number,update_after=0)
                self.offer=None
            else:
                self.persist(update_after=time.time()+3600,skip_release="")
            self.prompted=False
            send(update="")
        elif choice==2 and not self.isolated:
            if self.sessions.pids:
                self.prompted=False
                send(update="")
                return
            self.installing=True
            send(download=0)
            def fetch():
                return updates.download(self.offer,Path(os.environ["NEXA_BINARY"]).parent,
                                        lambda pct:self.call(self.progress_update,pct))
            def failed():
                self.installing=False
                self.prompted=False
                self.offer=None
                send(update="")
            def ready(path):
                if self.sessions.pids or self.exiting:
                    path.unlink(missing_ok=True)
                    self.installing=self.prompted=False
                    send(update="")
                    return
                self.staged=path
                self.quit_app()
            self.job("update","Загрузка обновления…",fetch,ready,failed)

    def progress_update(self, percent):
        if self.installing:
            send(download=percent)

    def mouse_panel(self, page):
        card, header = page.card("Приоритет кадра", "boost")
        button = t.button(header, "", self.toggle_latency, width=150)
        button.grid(row=0, column=2)
        row = page.row(card, 1)
        status = t.label(row, "", bold=True)
        status.grid(row=0, column=0, sticky="ew")
        t.label(row, "Даёт игре приоритет на GPU при фоновой нагрузке. CS2 и игры из списка бустера.",
                "small", t.MUTED).grid(row=1,column=0,sticky="ew")
        self.latency_views.append((button, status))
        self.show_latency()
        card, header = page.card("Отклик мыши", "pulse")
        test = t.button(header, "Тест 4 с", self.measure_mouse, "outline", "pulse", width=128)
        test.grid(row=0, column=2)
        top = page.row(card, 1)
        rate = t.label(top, "", bold=True)
        rate.grid(row=0, column=0, sticky="ew")
        t.label(top, "Частота событий Windows. Задержку клика тест не измеряет.",
                "small", t.MUTED).grid(row=1, column=0, sticky="ew")
        t.rule(card, 2)
        row = page.row(card, 3, (12, 14))
        state = t.label(row, "", bold=True)
        state.grid(row=0, column=0, sticky="ew")
        t.label(row, "Отключается до выхода из NexaPC. DPI сохраняется.",
                "small", t.MUTED).grid(row=1, column=0, sticky="ew")
        toggle = t.button(row, "", self.toggle_pointer, "outline", width=156)
        toggle.grid(row=0, column=1, rowspan=2)
        self.mouse_views.append((test, rate, state, toggle))
        self.sync_pointer()

    def show_latency(self):
        enabled = self.settings.get("frame_priority", False)
        text = "Отключено"
        if self.latency_error:
            text = "Не удалось изменить приоритет GPU"
        elif enabled:
            text = "Ожидание игры"
            if self.latency.task:
                text = "Приоритет GPU повышен" if self.latency.saved is not None else "Приоритет GPU уже высокий"
        for button, status in self.latency_views:
            button.configure(text="Отключить" if enabled else "Включить", state="disabled" if "frame" in self.jobs else "normal")
            status.configure(text=text)

    def toggle_latency(self):
        if "frame" not in self.jobs:
            self.persist(frame_priority=not self.settings.get("frame_priority",False))
            self.sync_latency(force=True)

    def sync_latency(self, force=False):
        if "frame" in self.jobs or self.exiting:
            return
        target = None
        if self.settings.get("frame_priority") and not self.isolated:
            paths = self.sessions.listed()
            if "cs2" in self.sessions.games:
                paths["cs2"] = self.sessions.games["cs2"].exe
            for key in ["cs2", *self.sessions.pids]:
                if key in paths and key in self.sessions.pids:
                    target = self.sessions.pids[key], paths[key]
                    break
        if not force and target == self.latency_target:
            return
        self.latency_target = target
        self.latency_error = False
        if not target and not self.latency.task:
            self.show_latency()
            return
        def change():
            self.latency.restore()
            if target:
                pid, path = target
                proc = psutil.Process(pid)
                exe = proc.exe()
                if Path(exe) != path:
                    raise psutil.NoSuchProcess(pid)
                task = Task(pid,proc.create_time(),exe,0)
                # The process can exist before the first graphics device is ready.
                for attempt in range(6):
                    if self.exiting or pid not in self.sessions.pids.values():
                        return
                    try:
                        self.latency.apply(task)
                        break
                    except OSError:
                        if attempt == 5 or self.latency.task:
                            raise
                        time.sleep(1)
        def done(_):
            self.show_latency()
            self.note("Приоритет GPU проверен" if self.latency.task else "Приоритет GPU восстановлен")
        def failed():
            self.latency_error = True
            self.show_latency()
        self.job("frame","Настройка приоритета GPU…",change,done,failed)
        self.show_latency()

    def sync_pointer(self):
        try:
            values = None if self.isolated else self.pointer.state()
        except OSError:
            values = None
        measuring = "mouse" in self.jobs
        for test, rate, state, toggle in self.mouse_views:
            test.configure(state="disabled" if measuring else "normal")
            text = "Двигайте мышью кругами в течение 4 секунд"
            if self.mouse_rate and not measuring:
                text = f"≈ {self.mouse_rate} Hz   ·   {1000/self.mouse_rate:.2f} ms"
            rate.configure(text=text)
            state.configure(text="Ускорение Windows недоступно" if values is None else
                            "Ускорение Windows включено" if values[2] else "Ускорение Windows выключено")
            toggle.configure(text="Восстановить" if self.pointer.original else "Отключить",
                             state="normal" if values and (values[2] or self.pointer.original) else "disabled")

    def measure_mouse(self):
        if self.isolated or "mouse" in self.jobs:
            return
        self.mouse_rate = None
        def done(rate):
            self.mouse_rate = rate
            self.sync_pointer()
            self.note(f"≈ {rate} Hz   ·   {1000/rate:.2f} ms")
        self.job("mouse","Двигайте мышью кругами в течение 4 секунд",
                 mouse_response.sample_reports,done,self.sync_pointer)
        self.sync_pointer()

    def toggle_pointer(self):
        if self.isolated:
            return
        if self.pointer.original:
            self.pointer.restore()
        else:
            self.pointer.disable()
        self.sync_pointer()

    def page(self,index): return self.pages[index]
    def set_auto(self,value): self.automatic = value
    def ensure_tray(self):
        if self.hidden and not self.tray.ready: self.action("open")
    def persist(self,**changes):
        self.settings.update(changes)
        save_json(self.settings_path,self.settings)
    def caption(self): self.dirty = True
    def update_boost_badge(self): self.dirty = True
    # Used only for the explicit Rust server "Copy" button.
    def clipboard_clear(self):
        self.clip_text=""
    def clipboard_append(self,text):
        self.clip_text+=text
        data=(self.clip_text+"\0").encode("utf-16-le")
        mem=ct.WinDLL("kernel32",use_last_error=True)
        ui=ct.WinDLL("user32",use_last_error=True)
        mem.GlobalAlloc.restype=mem.GlobalLock.restype=ui.SetClipboardData.restype=ct.c_void_p
        if not ui.OpenClipboard(t.window): raise ct.WinError(ct.get_last_error())
        ptr=None
        try:
            ptr=ct.c_void_p(mem.GlobalAlloc(2,len(data)))
            dst=mem.GlobalLock(ptr)
            if not dst: raise ct.WinError(ct.get_last_error())
            ct.memmove(dst,data,len(data))
            mem.GlobalUnlock(ptr)
            if not ui.EmptyClipboard() or not ui.SetClipboardData(13,ptr): raise ct.WinError(ct.get_last_error())
            ptr=None
        finally:
            if ptr: mem.GlobalFree(ptr)
            ui.CloseClipboard()
    def call(self,fn,*args): self.events.put((fn,args))
    def post(self,action,message=""): self.call(self.action,action,message)
    def after(self,ms,fn,*args):
        token = next(self.counter)
        heapq.heappush(self.timers,(time.monotonic()+ms/1000,token,fn,args))
        return token
    def after_idle(self,fn): return self.after(0,fn)
    def after_cancel(self,token): self.cancelled.add(token)
    def note(self,text,error=False,notify=False):
        self.status,self.problem = str(text).replace("\n"," ")[:230],error
        if notify:
            send(notice=self.status,problem=self.problem)
    def error(self,text):
        self.note(text,True,True)


    def job(self,key,message,work,done=None,failed=None):
        if key in {"cs2-maps","wot-maps","rust-assets"} and self.defer_checks:
            self.deferred[key] = lambda: self.job(key,message,work,done,failed)
            return
        critical = {"games","storage","rust-warm","rust-profile"}
        if key in critical and critical.intersection(self.jobs):
            return self.note("Дождитесь завершения операции с файлами")
        if key in self.jobs or self.exiting and key != "shutdown":
            return self.note("Операция уже выполняется")
        self.jobs[key] = message
        interactive = key not in {"update","startup","clips","processes","cs2-maps","wot-maps","battle-log","video-info","shutdown"}
        # Storage scans already report totals and skipped files in the page.
        if key == "storage" and done == self.page(0).scanned:
            interactive = False
        self.note(message)
        def finish(ok,result):
            self.jobs.pop(key,None)
            self.note(next(iter(self.jobs.values()),"Готово к работе"))
            if ok:
                if done: done(result)
                if interactive and key!="boost":
                    send(notice=self.status if self.status!="Готово к работе" else message.rstrip("…")+" — готово",problem=self.problem)
            else:
                if failed: failed()
                self.error("Ошибка загрузки или проверки обновления" if key=="update" else result)
            if self.deferred:
                self.refresh_quiet()
        def run():
            try: result = work()
            except Exception as error:
                logging.exception("Job %s",key)
                self.call(finish,False,str(error) or type(error).__name__)
            else: self.call(finish,True,result)
        threading.Thread(target=run,name="Nexa-"+key,daemon=True).start()

    # BOOST

    @staticmethod
    def usage(processes, prior, dt, cores):
        cpu = rss = io = 0
        current = {}
        for p in processes:
            try:
                with p.oneshot():
                    key = p.pid, p.create_time()
                    t = p.cpu_times()
                    counters = p.io_counters()
                    rss += p.memory_info().rss
                    current[key] = t.user+t.system, counters.read_bytes+counters.write_bytes
            except psutil.Error:
                continue
            if key in prior:
                cpu += max(0,current[key][0]-prior[key][0])
                io += max(0,current[key][1]-prior[key][1])
        return current, dict(cpu=min(100,cpu*100/(dt*cores)) if prior else None,
                             ram=rss/1048576,io=io/(1024*dt) if prior else None)

    def metrics(self):
        service = psutil.Process()
        # Windows virtual environments may insert a launcher between Rust and Python.
        owners = [service]
        target = int(os.environ.get("NEXA_WINDOW_PID", "0"))
        if target:
            try:
                frontend = psutil.Process(target)
                owners.append(frontend)
                launcher = service.parent()
                if launcher and launcher.pid != target and launcher.ppid() == target:
                    owners.append(launcher)
            except psutil.Error: pass
        prior, last = {}, time.monotonic()
        cores = psutil.cpu_count() or 1
        psutil.cpu_percent()
        while not self.end_metrics.is_set():
            if self.hidden and (self.latency.task or self.quiet):
                self.end_metrics.wait(2)
                continue
            disks = []
            for drive in ("C:/","F:/"):
                try:
                    u = shutil.disk_usage(drive)
                    disks.append([f"{u.free/1024**3:.1f} ГБ", u.free/max(1,u.total)])
                except OSError: disks.append(["—",0])
            now = time.monotonic()
            owned = owners.copy()
            try:
                for child in service.children():
                    try:
                        if child.name().lower() in {"ffmpeg.exe","ffprobe.exe","presentmon.exe"}:
                            owned.append(child)
                    except psutil.Error: pass
            except psutil.Error: pass
            prior, usage = self.usage(owned,prior,max(0.001,now-last),cores)
            last = now
            self.call(self.update_metrics,disks,psutil.virtual_memory().percent,psutil.cpu_percent(),usage)
            self.end_metrics.wait(8 if self.quiet else 2)

    def update_metrics(self,disks,ram,cpu,usage): send(english=language.english,disks=disks,ram=ram,cpu=cpu,nexa=usage)

    def offer_presentmon(self, kind, monitor):
        from modules.performance import MISSING
        page = self.page(12)
        if kind != "manual":
            page.pending[kind] = (monitor.pid, monitor.measure.is_set(), monitor.overlay_only)
        if "presentmon" in self.jobs:
            return
        if self.hidden or self.current not in (4, 5, 6, 11, 12):
            self.error(MISSING)
        else:
            page.offer()

    def select(self,i):
        if not -1 <= i < len(PAGES): return
        if i in (2,4): self.sync_pointer()
        self.current = i
        self.help_open = False
        self.visible_page = self.pages.get(i)
        if self.visible_page: self.visible_page.opened()
        self.reset_scroll = True

    def close_help(self):
        self.help_open = False
        self.visible_page = self.pages.get(self.current)
        self.reset_scroll = True

    def action(self,action,message=""):
        if self.exiting: return
        if action in ("save","overlay","boost") and (self.page(3).capturing or self.page(12).capturing):
            return
        if action == "tray-panel":
            send(event="tray-panel",x=message[0],y=message[1],
                 **self.tray_summary(),recording=self.replay.active)
        elif action == "open":
            self.hidden = False
            send(event="show")
        elif action == "hide":
            if self.tray and self.tray.ready:
                self.hidden = True
                send(event="hide")
            else: self.quit_app()
        elif action == "exit": self.quit_app()
        elif action == "boost": self.toggle_boost()
        elif action == "overlay":
            from modules.fps_overlay import foreground_pid
            if not self.page(3).capturing:
                self.sessions.toggle_overlay(foreground_pid())
        elif action == "save":
            if not self.page(3).capturing and (self.replay.active or "+" in self.settings.get("hotkey", "alt+f10")):
                self.page(3).save()
        elif action == "error": self.error(message)
        elif action == "snip" and not self.hidden:
            send(event="print")
        elif action == "auto":
            value = not self.automatic
            self.job("startup","Изменение автозапуска…",lambda:windows_startup.set_enabled(value),self.set_auto)
        elif action == "pin":
            self.job("pin","Создание ярлыка…",lambda:windows_startup.shortcut(t.logo(),start=True),
                     lambda _:self.note("ПКМ по ярлыку NexaPC → «Закрепить на начальном экране»."))
        elif action == "shortcut":
            self.job("shortcut","Создание ярлыка…",lambda:windows_startup.shortcut(t.logo()),
                     lambda _:self.note("Ярлык NexaPC создан на рабочем столе"))

    def command(self,cmd):
        name=cmd["op"]
        if self.exiting: return
        if name=="check-update":
            self.check_update(True)
        elif name=="update-choice":
            self.update_choice(cmd["id"],cmd.get("value"))
        elif name=="tray-action":
            key = cmd.get("value")
            if key in ("cs2","mouse","clips"):
                self.action("open")
                self.select(3 if key == "clips" else 4)
                if key == "mouse":
                    self.page(4).section("monitor")
            elif key in ("sound","theme"):
                self.command({"op":key})
            elif key in ("open","exit"):
                self.action(key)
            elif not self.isolated:
                if key == "folder":
                    self.page(3).open_folder()
                elif key in ("boost","save"):
                    self.action(key)
        elif name=="page": self.select(cmd["id"])
        elif name=="resize":
            self.width=max(540,min(2600,cmd["width"]))
            self.height=cmd["height"]
            for i in [4,5]: self.pages[i].picker.resize(self.height<605)
        elif name=="window": t.window=cmd["id"]
        elif name=="sound":
            enabled = not self.settings.get("notification_sound",True)
            self.persist(notification_sound=enabled)
            send(sound=enabled)
            self.note("Звук уведомлений включён" if enabled else "Звук уведомлений выключен",notify=True)
        elif name=="language":
            locale = "ru" if language.ukrainian else "uk" if language.english else "en"
            self.persist(language=locale)
            language.english = locale == "en"
            language.ukrainian = locale == "uk"
            send(english=language.english,ukrainian=language.ukrainian)
            if self.prompted and not self.installing:
                send(update=self.offer["number"], notes=updates.localized_notes(self.offer,language.english,language.ukrainian))
            self.last_frame=None
            self.help_panel.topic=None
            if self.help_open:self.help_panel.show(self.current)
            if self.tray and self.tray.ready:self.tray.icon.update_menu()
        elif name=="theme":
            self.dark=not self.dark
            self.persist(theme="dark" if self.dark else "light")
        elif name=="help" and self.current>=0:
            if self.help_open: self.close_help()
            else:
                self.help_open=True
                self.help_panel.show(self.current)
                self.visible_page=self.help_panel
                self.reset_scroll=True
        elif name=="input":
            item=self.actions.get(cmd["id"])
            if item:
                if self.isolated and item.kind=="button" and item not in getattr(self.visible_page,"tabs",{}).values():
                    return self.note("Проверочный режим")
                item.interact(cmd.get("value",""))
        elif name in ("exit","hide","open") or not self.isolated and name in ("auto","shortcut","pin"):
            self.action(name)

    def render(self):
        if self.offer and not self.installing:
            if self.prompted and self.sessions.pids:
                self.prompted=False
                send(update="")
            elif not self.prompted:
                self.prompt_update()
        p=self.visible_page
        items,actions=[],{}
        height=0
        if p:
            root=p.content
            root.measure()
            root.layout(self.width)
            root.draw(0,0,items,actions,self.dark)
            height=round(root.h)
        self.actions=actions
        current=self.pages.get(self.current)
        game=getattr(current,"game",None)
        token=(self.current,self.help_open,getattr(p,"current_section",None))
        frame=(token,items,height,self.dark,str(game.root) if game else "")
        if frame!=self.last_frame or self.reset_scroll:
            cuts = [v["y"] for v in items if v["kind"]=="frame" and v["radius"]==16 and v["w"]>=self.width-5]
            if not p:
                home_h=self.height+84
                first=round(min(265,max(145,home_h*.32)))
                cuts=[first-40,first+round(min(200,max(156,home_h*.29)))+10]
            send(page=self.current,help=self.help_open,content=items,height=height,dark=self.dark,cuts=cuts[:3],
                 reset=self.reset_scroll,transition=token!=self.last_token,path=frame[-1])
            self.last_frame=frame
            self.last_token=token
            self.reset_scroll=False
        state=dict(english=language.english,ukrainian=language.ukrainian,sound=self.settings.get("notification_sound",True),status=self.status,problem=self.problem,auto=self.automatic,busy=bool(self.jobs),
                   boost="…" if "boost" in self.jobs else ("Частично" if self.booster.state.get("mode")=="partial"
                   else "Вкл") if self.booster.active else "Выкл")
        state.update(self.tray_summary())
        if state!=self.last_state:
            send(**state)
            self.last_state=state

    def quit_app(self):
        if self.exiting: return
        self.exiting=True
        panel=self.page(6).cache_panel
        for flag in (panel.stopping,panel.recording):
            if flag: flag.set()
        self.close_when_idle()

    def close_when_idle(self):
        if self.jobs:
            self.note("Завершение текущих операций…")
            self.after(150,self.close_when_idle)
            return
        def stop():
            self.sessions.shutdown()
            self.replay.stop()
            if not self.isolated:
                self.pointer.restore()
                self.latency.restore()
                msg=self.booster.restore()
                if msg: raise RuntimeError(msg)
                if self.staged:
                    updates.install(self.staged,self.offer["digest"])
                self.tray.stop()
        def done(_):
            self.end_metrics.set()
            self.closed=True
        def failed():
            self.exiting=False
            if self.staged:
                self.staged.unlink(missing_ok=True)
                self.staged=self.offer=None
                self.installing=self.prompted=False
                send(update="")
            self.action("open")
        self.job("shutdown","Восстановление системы…",stop,done,failed)

    def listen(self):
        try:
            for line in sys.stdin:
                self.call(self.command,json.loads(line))
        finally: self.call(self.quit_app)

    def run(self):
        threading.Thread(target=self.listen,daemon=True).start()
        self.render()
        while not self.closed:
            try:
                now=time.monotonic()
                while self.timers and self.timers[0][0]<=now:
                    _,token,fn,args=heapq.heappop(self.timers)
                    if token in self.cancelled: self.cancelled.discard(token)
                    else:
                        fn(*args)
                        self.dirty=True
                delay=max(0,self.timers[0][0]-now) if self.timers else None
                try:
                    if not self.dirty:
                        fn,args=self.events.get(timeout=delay)
                        fn(*args)
                    for _ in range(80):
                        fn,args=self.events.get_nowait()
                        fn(*args)
                except queue.Empty: pass
                self.dirty=False
                self.render()
            except Exception as exc:
                logging.exception("Controller failure")
                self.note(str(exc),True)
                send(status=self.status,problem=True,busy=False,auto=self.automatic,boost="—")
        send(event="exit")

if __name__=="__main__":
    isolated="--test" in sys.argv
    sandbox=tempfile.TemporaryDirectory() if isolated else None
    data=Path(sandbox.name) if sandbox else DATA
    data.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(filename=data/"nexa2.log",encoding="utf-8",level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(message)s")
    try:
        Service(data,isolated).run()
    finally:
        logging.shutdown()
        if sandbox: sandbox.cleanup()
