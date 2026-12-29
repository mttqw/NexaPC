"""Reversible changes for explicitly selected, user-owned applications."""
import ctypes as ct
from contextlib import contextmanager
import os
import re
import subprocess
import uuid
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import Path

import psutil

from .common import DATA, read_json, save_json

HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
ULTIMATE = "e9a42b02-d5df-448d-aa00-03f14749eb61"
GUID = re.compile(r"[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}", re.I)
DENY = set("""explorer.exe winlogon.exe wininit.exe services.exe csrss.exe smss.exe
svchost.exe lsass.exe dwm.exe fontdrvhost.exe taskhostw.exe ctfmon.exe audiodg.exe
sihost.exe runtimebroker.exe securityhealthsystray.exe searchhost.exe taskmgr.exe
msmpeng.exe applicationframehost.exe shellexperiencehost.exe ffmpeg.exe
startmenuexperiencehost.exe nvcontainer.exe nvidia share.exe""".split())


def background_allowed(path):
    path = Path(path)
    name = path.name.casefold()
    return (path.is_absolute() and path.suffix.lower() == ".exe" and name not in DENY
            and name not in {"tslgame.exe", "cs2.exe", "worldoftanks.exe", "wot.exe", "rust.exe", "rustclient.exe",
                             "nvidia share.exe", "nexapc.exe", "nexapc suite.exe"}
            and not name.startswith(("steam", "discord", "easyanticheat", "faceit", "battleye")))


def purge_standby():
    class Privileges(ct.Structure):
        _fields_ = [("count", wt.DWORD), ("low", wt.DWORD), ("high", wt.LONG),
                    ("attributes", wt.DWORD)]

    adv = ct.WinDLL("advapi32", use_last_error=True)
    token = wt.HANDLE()
    if not adv.OpenProcessToken(wt.HANDLE(-1), 0x28, ct.byref(token)):
        raise ct.WinError(ct.get_last_error())
    old, new = Privileges(), Privileges(1, 0, 0, 2)
    length = wt.DWORD()
    try:
        if not adv.LookupPrivilegeValueW(None, "SeProfileSingleProcessPrivilege",
                                         ct.byref(new, 4)):
            raise ct.WinError(ct.get_last_error())
        ct.set_last_error(0)
        ok = adv.AdjustTokenPrivileges(token, False, ct.byref(new), ct.sizeof(old),
                                       ct.byref(old), ct.byref(length))
        if not ok or ct.get_last_error():
            raise ct.WinError(ct.get_last_error())
        command = wt.DWORD(4)
        status = ct.windll.ntdll.NtSetSystemInformation(80, ct.byref(command), 4)
        if status:
            raise OSError(f"Standby List: NTSTATUS {status & 0xffffffff:08X}")
    finally:
        if old.count:
            adv.AdjustTokenPrivileges(token, False, ct.byref(old), 0, None, None)
        ct.windll.kernel32.CloseHandle(token)


def power(*args):
    exe = Path(os.environ["SystemRoot"]) / "System32/powercfg.exe"
    return subprocess.run([str(exe), *args], creationflags=subprocess.CREATE_NO_WINDOW,
                          capture_output=True, timeout=10, check=True).stdout.decode("ascii", "ignore").lower()


@dataclass(frozen=True)
class Task:
    pid: int
    created: float
    exe: str
    rss: int

    @property
    def name(self):
        return Path(self.exe).name


class GameGpuPriority:
    """Temporary above-normal GPU scheduling for a single matched game."""
    TARGET = 3

    def __init__(self, api):
        self.api = api
        self.task = self.saved = None

    def restore(self):
        task = self.task
        if task is None:
            return
        try:
            if self.saved is not None and self.api.get(task) is not None:
                if self.api.gpu(task) == self.TARGET:
                    self.api.gpu(task, self.saved)
                    if self.api.gpu(task) != self.saved:
                        raise OSError("Не удалось восстановить приоритет GPU")
        except psutil.NoSuchProcess:
            pass
        self.task = self.saved = None

    def apply(self, task):
        self.restore()
        if self.api.get(task) is None:
            raise psutil.NoSuchProcess(task.pid)
        current = self.api.gpu(task)
        if current >= self.TARGET:
            self.task = task
            return
        self.task, self.saved = task, current
        try:
            self.api.gpu(task, self.TARGET)
            if self.api.gpu(task) != self.TARGET:
                raise OSError("Драйвер не подтвердил приоритет GPU")
        except (OSError, psutil.Error):
            self.restore()
            raise


class Windows:
    def __init__(self):
        me = psutil.Process()
        self.excluded = {0, 4, me.pid, *(p.pid for p in me.parents())}
        self.user = me.username()
        self.system = Path(os.environ["SystemRoot"]).resolve()

    def allowed(self, p):
        exe = p.exe()
        return (p.pid not in self.excluded and bool(exe) and p.username() == self.user
                and p.name().lower() not in DENY
                and not Path(exe).resolve().is_relative_to(self.system))

    def tasks(self):
        rows = []
        for p in psutil.process_iter():
            try:
                with p.oneshot():
                    if self.allowed(p):
                        rows.append(Task(p.pid, p.create_time(), p.exe(), p.memory_info().rss))
            except (psutil.Error, OSError, ValueError):
                continue
        return sorted(rows, key=lambda row: -row.rss)

    def get(self, task):
        try:
            p = psutil.Process(task.pid)
            if p.create_time() != task.created or p.exe() != task.exe:
                return None
            if not self.allowed(p):
                raise PermissionError("Системный или защищённый процесс")
            return p
        except psutil.NoSuchProcess:
            return None

    @contextmanager
    def _handle(self, task, access):
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel.OpenProcess.restype = wt.HANDLE
        kernel.CloseHandle.argtypes = [wt.HANDLE]
        handle = kernel.OpenProcess(access, False, task.pid)
        if not handle:
            raise ct.WinError(ct.get_last_error())
        try:
            if self.get(task) is None:
                raise psutil.NoSuchProcess(task.pid)
            yield handle
        finally:
            kernel.CloseHandle(handle)

    def gpu(self, task, value=None):
        # D3DKMT checks PROCESS_SET_INFORMATION even when reading the class.
        with self._handle(task, 0x0600) as handle:
            driver = ct.WinDLL("gdi32")
            try:
                if value is None:
                    priority = ct.c_int()
                    get = driver.D3DKMTGetProcessSchedulingPriorityClass
                    get.argtypes = [wt.HANDLE, ct.POINTER(ct.c_int)]
                    status = get(handle, ct.byref(priority))
                    value = priority.value
                else:
                    if value not in range(5):
                        raise OSError("Недопустимый приоритет GPU")
                    setter = driver.D3DKMTSetProcessSchedulingPriorityClass
                    setter.argtypes = [wt.HANDLE, ct.c_int]
                    status = setter(handle, value)
            except AttributeError as exc:
                raise OSError("Управление приоритетом GPU недоступно") from exc
            if status or value not in range(5):
                raise OSError("Не удалось изменить или проверить приоритет GPU")
            return value

    def trim(self, task):
        with self._handle(task, 0x0500) as handle:
            empty = ct.WinDLL("psapi", use_last_error=True).EmptyWorkingSet
            empty.argtypes = [wt.HANDLE]
            if not empty(handle):
                raise ct.WinError(ct.get_last_error())

    def terminate(self, task):
        p = self.get(task)
        if p is None:
            raise ValueError("Процесс уже завершён")
        p.terminate()

    @staticmethod
    def plans():
        current = GUID.search(power("/getactivescheme"))
        if not current:
            raise OSError("Не удалось определить текущую схему")
        available = power("/list")
        return current.group(), ULTIMATE if ULTIMATE in available else None

    @staticmethod
    def create_ultimate(guid):
        if str(uuid.UUID(guid)) != guid:
            raise ValueError("Неверный GUID")
        power("/duplicatescheme", ULTIMATE, guid)

    @staticmethod
    def remove_temporary(guid):
        if str(uuid.UUID(guid)) != guid or guid in (HIGH, ULTIMATE):
            raise ValueError("Защищённая схема")
        if guid in power("/list"):
            power("/delete", guid)

    @staticmethod
    def set_plan(guid):
        if not GUID.fullmatch(guid):
            raise ValueError("Неверный GUID")
        power("/setactive", guid)

    purge = staticmethod(purge_standby)


class Booster:
    def __init__(self, data=DATA, api=None):
        self.api = api or Windows()
        self.revision = 0
        self.path = data / "boost.json"
        self.state = read_json(self.path, {})

    @property
    def active(self):
        return bool(self.state)

    def save(self):
        save_json(self.path, self.state)

    def _switch_plan(self, messages):
        try:
            previous, scheme = self.api.plans()
            if scheme is None:
                # Windows normally ships Ultimate Performance as a hidden template.
                scheme = str(uuid.uuid4())
                self.state["temporary"] = scheme
                self.save()
                try:
                    self.api.create_ultimate(scheme)
                except (OSError, subprocess.SubprocessError):
                    scheme = HIGH
                    messages.append("Максимальная производительность недоступна. "
                                    "Используется высокая производительность.")
            if previous != scheme:
                self.state["plan"] = previous
                self.save()
                self.api.set_plan(scheme)
                self.state["power_applied"] = True
        except (OSError, subprocess.SubprocessError) as error:
            self.state["mode"] = "partial"
            self.save()
            messages.append(f"Схема не переключена: {error}")

    def _lower(self, task, low_gpu, trim_ram, messages):
        try:
            proc = self.api.get(task)
            if proc is None or proc.status() == psutil.STATUS_STOPPED:
                return
            previous = int(proc.nice())
            if previous == psutil.REALTIME_PRIORITY_CLASS:
                return
        except (OSError, psutil.Error) as error:
            messages.append(f"{task.name}: {error}")
            return
        for gpu in ([False, True] if low_gpu else [False]):
            target = 0 if gpu else psutil.IDLE_PRIORITY_CLASS
            try:
                old = self.api.gpu(task) if gpu else previous
            except (OSError, psutil.Error) as error:
                messages.append(f"{task.name} · GPU: {error}")
                continue
            if old == target:
                continue
            action = {"task": vars(task), "priority": old, "gpu": gpu}
            self.state["actions"].append(action)
            self.save()
            try:
                if gpu:
                    self.api.gpu(task, target)
                else:
                    proc.nice(target)
            except (OSError, psutil.Error) as error:
                self.state["actions"].remove(action)
                self.save()
                messages.append(f"{task.name} · {'GPU' if gpu else 'CPU'}: {error}")
        if trim_ram and psutil.virtual_memory().available < 4 * 1024**3:
            try:
                self.api.trim(task)
            except (OSError, psutil.Error) as error:
                messages.append(f"{task.name} · ОЗУ: {error}")

    def start(self, selected, games, *, clear_standby=False, priority_only=False,
              lowered=(), low_gpu=False, trim_ram=False):
        if self.active:
            raise ValueError("Сначала восстановите обычный режим")
        self.revision += 1
        messages = []
        self.state = {"plan": None, "temporary": None, "actions": [],
                      "mode": "priority" if priority_only else "boost"}
        self.save()
        try:
            if not priority_only:
                self._switch_plan(messages)
            if clear_standby and not priority_only:
                try:
                    self.api.purge()
                    self.state["standby_cleared"] = True
                except OSError as error:
                    messages.append(f"Кэш ОЗУ не очищен: {error}")
            targets = {Path(g) for g in games}
            # The WoT launcher exits after starting the 64-bit game client.
            for path in tuple(targets):
                if path.name.casefold() == "worldoftanks.exe" and path.parent.name.lower() != "win64":
                    targets.add(path.parent / "win64" / path.name)
            tasks = self.api.tasks() if targets else []
            running = [t for t in tasks if Path(t.exe) in targets]
            if targets and not running:
                messages.append("Выбранная игра не запущена")
            background = [] if priority_only else [task for task in selected if Path(task.exe) not in targets]
            for task in background + running:
                priority = Path(task.exe) in targets
                try:
                    process = self.api.get(task)
                    if process is None or process.status() == psutil.STATUS_STOPPED:
                        continue
                    previous = int(process.nice()) if priority else None
                    action = {"task": vars(task), "priority": previous}
                    if action in self.state["actions"]:
                        continue
                    self.state["actions"].append(action)
                    self.save()
                    try:
                        if priority:
                            process.nice(psutil.HIGH_PRIORITY_CLASS)
                        else:
                            process.suspend()
                    except (OSError, psutil.Error):
                        self.state["actions"].remove(action)
                        self.save()
                        raise
                except (OSError, psutil.Error) as error:
                    messages.append(f"{task.name}: {error}")
            if (targets or priority_only) and not any(a["priority"] is not None for a in self.state["actions"]):
                if priority_only:
                    self.restore()
                else:
                    self.state["mode"] = "partial"
                    self.save()
                if not messages:
                    messages.append("Не удалось изменить приоритет игры")
            elif running and lowered:
                paths = {Path(p) for p in lowered if background_allowed(p)} - targets
                for task in tasks:
                    if Path(task.exe) in paths and task not in background:
                        self._lower(task, low_gpu, trim_ram and not priority_only, messages)
            return "\n".join(dict.fromkeys(messages))
        except Exception:
            self.restore()
            raise

    def restore(self):
        if not self.active:
            return ""
        self.revision += 1
        messages = []
        for action in reversed(self.state["actions"][:]):
            try:
                task = Task(**action["task"])
                proc = self.api.get(task)
                if proc is not None:
                    if action.get("gpu"):
                        self.api.gpu(task, action["priority"])
                    elif action["priority"] is None:
                        proc.resume()
                    else:
                        proc.nice(action["priority"])
                self.state["actions"].remove(action)
                self.save()
            except psutil.NoSuchProcess:
                self.state["actions"].remove(action)
            except (psutil.Error, OSError) as error:
                messages.append(str(error))
        if self.state["plan"]:
            try:
                self.api.set_plan(self.state["plan"])
                self.state["plan"] = None
                self.state.pop("power_applied", None)
            except (OSError, subprocess.SubprocessError) as error:
                messages.append(str(error))
        if not self.state["plan"] and self.state.get("temporary"):
            try:
                self.api.remove_temporary(self.state["temporary"])
                self.state["temporary"] = None
            except (OSError, subprocess.SubprocessError) as error:
                messages.append(str(error))
        if not self.state["plan"] and not self.state["actions"] and not self.state.get("temporary"):
            self.state = {}
        else:
            self.state["mode"] = "partial"
        self.save()
        return "\n".join(messages)
