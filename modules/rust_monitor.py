"""Small read-only sampler for the part of Rust startup that may not log anything."""
import ctypes as ct
from ctypes import wintypes as wt
import os
import subprocess
import threading
from datetime import datetime, timezone
from dataclasses import replace
from pathlib import Path

import psutil

from .rust_log import Startup, history, read_log


def physical_drive(drive):
    """Resolve a single local volume to psutil's PhysicalDriveN without opening files for I/O."""
    if len(drive) != 2 or drive[1] != ":" or drive[0].upper() not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        return None

    class Extent(ct.Structure):
        _fields_ = [("disk", wt.DWORD), ("offset", ct.c_int64), ("length", ct.c_int64)]

    class Volume(ct.Structure):
        _fields_ = [("count", wt.DWORD), ("first", Extent)]

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    open_volume = kernel.CreateFileW
    open_volume.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE)
    open_volume.restype = wt.HANDLE
    query = kernel.DeviceIoControl
    query.argtypes = (wt.HANDLE, wt.DWORD, wt.LPVOID, wt.DWORD, wt.LPVOID, wt.DWORD,
                      ct.POINTER(wt.DWORD), wt.LPVOID)
    kernel.CloseHandle.argtypes = (wt.HANDLE,)
    handle = open_volume("\\\\.\\" + drive, 0, 3, None, 3, 0, None)
    if handle == wt.HANDLE(-1).value:
        return None
    try:
        volume, size = Volume(), wt.DWORD()
        if (query(handle, 0x560000, None, 0, ct.byref(volume), ct.sizeof(volume), ct.byref(size), None)
                and size.value == ct.sizeof(volume) and volume.count == 1):
            return f"PhysicalDrive{volume.first.disk}"
        return None
    finally:
        kernel.CloseHandle(handle)


def pagefile(game_drive=None):
    # psutil.swap_memory on Windows reports commit charge, not OS paging file size.
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    query = ("$ErrorActionPreference='Stop'; Get-CimInstance Win32_PageFileUsage | "
             "ForEach-Object { '{0}|{1}|{2}' -f $_.Name.Substring(0,2),$_.AllocatedBaseSize,$_.CurrentUsage }")
    try:
        process = subprocess.run([str(exe), "-NoLogo", "-NonInteractive", "-NoProfile", "-Command", query],
                                 capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                                 timeout=8, check=True)
        result = []
        disk = physical_drive(game_drive) if game_drive else None
        for row in process.stdout.decode("ascii").splitlines():
            drive, total, used = row.split("|")
            shared = " (диск игры)" if disk and physical_drive(drive) == disk else ""
            result.append(f"{drive}  {int(used)} МБ из {int(total)} МБ{shared}")
        return "   •   ".join(result) or "Файл подкачки не обнаружен"
    except (ValueError, OSError, subprocess.SubprocessError):
        return "Нет данных о файле подкачки"


class ConfigTrace:
    """Aggregate process counters only while in Bootstrap Config, with no cross-PID deltas."""
    def __init__(self, drive=None):
        self.drive = drive
        self.device = None
        self.previous = None
        self.start = None
        self.data = None

    def add(self, start, stamp, cpu, read, free, disk):
        if self.start != start:
            self.start = start
            self.previous = None
            self.data = {"samples": 0, "cpu": 0, "read": 0, "seconds": 0,
                         "free": free, "disk_ms": None, "drive": self.drive if self.device else None,
                         "reads": 0, "read_seconds": 0}
        prior = self.previous
        self.previous = stamp, cpu, read, disk
        info = self.data
        info["free"] = min(free, info["free"])
        info["samples"] += 1
        if prior and 0 < (elapsed := stamp - prior[0]) <= 15:
            info["seconds"] += elapsed
            info["cpu"] += max(0, cpu - prior[1])
            info["read"] += max(0, read - prior[2])
            if disk and prior[3]:
                count = disk.read_count - prior[3].read_count
                # Windows psutil 7.2.2 divides 100 ns ticks by 10,000,000, yielding
                # whole seconds. Aggregate before converting to ms, not per 2 s poll.
                seconds = disk.read_time - prior[3].read_time
                if count > 0 and seconds >= 0:
                    info["reads"] += count
                    info["read_seconds"] += seconds
                    if info["read_seconds"] >= 10:
                        info["disk_ms"] = round(1000 * info["read_seconds"] / info["reads"], 1)
        return info.copy()

    def sample(self, report, pid):
        if not pid or not report.config_start or report.config_end or report.menu is not None:
            return None
        try:
            now = datetime.now(timezone.utc)
            process = psutil.Process(pid)
            with process.oneshot():
                if process.create_time() > report.config_start.timestamp() + 1:
                    return None  # Stale log left by an earlier client.
                times = process.cpu_times()
                read = process.io_counters().read_bytes
            if self.drive and self.device is None:
                self.device = physical_drive(self.drive) or ""
            try:
                disk = (psutil.disk_io_counters(perdisk=True).get(self.device) if self.device
                        else psutil.disk_io_counters())
            except OSError:
                disk = None
            return self.add(report.config_start, now.timestamp(), times.system + times.user,
                            read, psutil.virtual_memory().available, disk)
        except (psutil.Error, OSError):
            return None


def trace_text(data):
    if not data or not data["seconds"]:
        return "При следующем запуске с открытым NexaPC здесь появятся показатели за время Bootstrap Config."
    seconds = data["seconds"]
    drive = f"диска {data['drive']}" if data.get("drive") else "всех дисков"
    delay = "нет данных" if data["disk_ms"] is None else f"{data['disk_ms']} мс"
    return (f"Замер за {seconds:.0f} с   •   CPU Rust {data['cpu']/seconds*100:.0f}% (100% = одно ядро)   •   "
            f"Чтение Rust {data['read']/seconds/2**20:.1f} МБ/с\n"
            f"Минимум свободной ОЗУ {data['free']/2**30:.1f} ГБ   •   "
            f"Средняя задержка чтения {drive}   {delay}")


class RustWatch:
    """Serialize manual refreshes and background session polls, even after a log rotation."""
    def __init__(self, folder):
        self.folder = folder
        self.lock = threading.Lock()
        self.signature = None
        self.trace = ConfigTrace()
        self.report = None
        self.pid = None
        self.root = None

    def poll(self, game, pid=None, force=False, *, timed=False):
        with self.lock:
            log = game.root / "output_log.txt"
            try:
                info = log.stat()
                signature = (game.root, info.st_mtime_ns, info.st_size)
            except FileNotFoundError:
                signature = (game.root, None)
            created = None
            if timed and pid:
                try:
                    created = psutil.Process(pid).create_time()
                except (psutil.Error, OSError):
                    return None
            signature = signature, created
            changed = force or signature != self.signature or self.pid != pid
            if self.root != game.root or (pid and pid != self.pid):
                self.trace = ConfigTrace(game.root.drive)
            if changed:
                self.report = read_log(game.root)
                self.signature = signature
                self.pid = pid
                self.root = game.root
            report = self.report
            if created is not None:
                # Rust may leave the preceding run's log in place for several seconds.
                if not report.start or report.start.timestamp() < created - .001:
                    report = Startup(client_started=created)
                else:
                    report = replace(report, client_started=created)
            current = self.trace.sample(report, pid)
            if not changed and current is None and not (created and report.menu is None):
                return None
            counters = self.trace.data if report.config_start == self.trace.start else None
            if changed:
                self.rows = history(self.folder, report, counters.copy() if counters else None)
            return report, self.rows, current, game.exe.is_file()
