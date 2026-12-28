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
from modules import windows_startup
from modules.booster import Booster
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

PAGES = [Storage, ModPage, BoostPage, ClipsPage, CS2Page, TanksPage, RustPage, GitHubPage, GTAPage, ComparePage]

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
        self.dark = self.settings.get("theme") != "light"
        self.clear_standby = t.BooleanVar(value=self.settings.get("clear_standby",False))
        self.mover = Mover(data)
        self.games = Games(data,data/"F") if isolated else Games(data)
        self.game_cache = GameCache(data,data/"D",data/"C/FastGameCache") if isolated else GameCache(data)
        self.booster = Booster(data)
        self.replay = Replay(data/"clips",data/"bin") if isolated else Replay()
        self.tray = None if isolated else Tray(t.logo(),self.post)
        self.sessions = Sessions(self)
        self.events = queue.Queue()
        self.timers,self.cancelled = [],set()
        self.counter = itertools.count()
        self.jobs,self.pages,self.actions = {},{},{}
        self.exiting,self.closed = False,False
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
        for i,cls in enumerate(PAGES):
            self.pages[i] = cls(self)
        self.help_panel = HelpPanel(self)
        if not isolated:
            self.sessions.start()
            self.page(3).refresh()
            self.tray.start(self.settings.get("hotkey","alt+f10"))
            self.job("startup","Проверка автозапуска…",windows_startup.enabled,self.set_auto)
            if self.booster.active:
                self.after(100,lambda:self.toggle_boost(restore=True))
            if self.hidden:
                self.after(4000,self.ensure_tray)
            threading.Thread(target=self.metrics,daemon=True).start()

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
        critical = {"games","storage","rust-warm","rust-profile"}
        if key in critical and critical.intersection(self.jobs):
            return self.note("Дождитесь завершения операции с файлами")
        if key in self.jobs or self.exiting and key != "shutdown":
            return self.note("Операция уже выполняется")
        self.jobs[key] = message
        interactive = key not in {"startup","clips","processes","cs2-maps","wot-maps","battle-log","video-info","shutdown"}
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
                self.error(result)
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
            self.end_metrics.wait(2)

    def update_metrics(self,disks,ram,cpu,usage): send(english=language.english,disks=disks,ram=ram,cpu=cpu,nexa=usage)

    def select(self,i):
        if not -1 <= i < len(PAGES): return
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
        if action == "open":
            self.hidden = False
            send(event="show")
        elif action == "hide":
            if self.tray and self.tray.ready:
                self.hidden = True
                send(event="hide")
            else: self.quit_app()
        elif action == "exit": self.quit_app()
        elif action == "boost": self.toggle_boost()
        elif action == "save": self.page(3).save()
        elif action == "error": self.error(message)
        elif action == "snip" and not self.hidden:
            send(event="print")
        elif action == "auto":
            value = not self.automatic
            self.job("startup","Изменение автозапуска…",lambda:windows_startup.set_enabled(value),self.set_auto)
        elif action == "shortcut":
            self.job("shortcut","Создание ярлыка…",lambda:windows_startup.shortcut(t.logo()),
                     lambda _:self.note("Ярлык NexaPC создан на рабочем столе"))

    def command(self,cmd):
        name=cmd["op"]
        if self.exiting: return
        if name=="page": self.select(cmd["id"])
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
            enabled=not language.english
            self.persist(language="en" if enabled else "ru")
            language.english=enabled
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
        elif name in ("exit","hide","open") or not self.isolated and name in ("auto","shortcut"):
            self.action(name)

    def render(self):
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
        state=dict(english=language.english,sound=self.settings.get("notification_sound",True),status=self.status,problem=self.problem,auto=self.automatic,busy=bool(self.jobs),
                   boost="…" if "boost" in self.jobs else ("Частично" if self.booster.state.get("mode")=="partial"
                   else "Вкл") if self.booster.active else "Выкл")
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
                msg=self.booster.restore()
                if msg: raise RuntimeError(msg)
                self.tray.stop()
        def done(_):
            self.end_metrics.set()
            self.closed=True
        def failed():
            self.exiting=False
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
