"""Explicit Windows cache locations. No shell globs or profile-wide deletions."""
import ctypes
import os
from dataclasses import dataclass
from pathlib import Path

from .common import linked, plain

GROUPS = {
    "temp": ("Временные файлы", "%TEMP%"),
    "windows": ("Системный кэш", r"C:\Windows\Temp"),
    "nvidia": ("Шейдеры NVIDIA", "DXCache, GLCache"),
    "amd": ("Шейдеры AMD", "DxCache, DxcCache, GLCache, VkCache"),
    "browser": ("Браузеры", "Chrome, Edge, Yandex, Opera"),
    "bin": ("Корзина", "Только диск C:"),
}


def caches():
    local = Path(os.environ["LOCALAPPDATA"])
    temp = Path(os.environ.get("TEMP", local / "Temp"))
    roots = {k: [] for k in GROUPS}
    if temp.name.lower() in ("temp", "tmp") and temp.drive.upper() == "C:":
        roots["temp"].append(temp)
    roots["windows"] = [Path(r"C:\Windows\Temp")]
    if local.drive.upper() != "C:":
        return roots
    roots["nvidia"] = [local / "NVIDIA" / kind for kind in ("DXCache", "GLCache")]
    roots["amd"] = [local / "AMD" / kind for kind in ("DxCache", "DxcCache", "GLCache", "VkCache")]
    browsers = roots["browser"]
    for vendor in ("Google/Chrome", "Microsoft/Edge", "Yandex/YandexBrowser"):
        base = local / vendor / "User Data"
        try:
            for profile in plain(base).iterdir():
                if profile.name == "Default" or profile.name.startswith("Profile "):
                    browsers.extend(profile / kind for kind in ("Cache", "Code Cache", "GPUCache"))
        except (OSError, ValueError):
            continue
    for edition in ("Opera Stable", "Opera GX Stable"):
        for profile in ("", "Default"):
            browsers.extend(local / "Opera Software" / edition / profile / kind
                            for kind in ("Cache", "Code Cache", "GPUCache"))
    return roots


class BinInfo(ctypes.Structure):
    # shellapi.h uses pshpack1 only on 32-bit Windows.
    if ctypes.sizeof(ctypes.c_void_p) == 4:
        _pack_ = 1
    _fields_ = [("size", ctypes.c_ulong), ("bytes", ctypes.c_longlong),
                ("items", ctypes.c_longlong)]


def recycle(delete):
    shell = ctypes.windll.shell32
    info = BinInfo(ctypes.sizeof(BinInfo))
    if shell.SHQueryRecycleBinW("C:\\", ctypes.byref(info)):
        raise OSError("Корзина недоступна")
    if delete and info.items and shell.SHEmptyRecycleBinW(None, "C:\\", 7):
        raise OSError("Корзина занята")
    return info.bytes


@dataclass
class Report:
    size: int = 0
    skipped: int = 0


def sweep(folder, delete, report):
    try:
        plain(folder)
        if not folder.is_dir() or not folder.name:
            return
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    item = Path(entry.path)
                    if linked(item):
                        report.skipped += 1
                    elif entry.is_dir(follow_symlinks=False):
                        sweep(item, delete, report)
                        if delete:
                            try:
                                item.rmdir()
                            except OSError:
                                pass
                    elif entry.is_file(follow_symlinks=False):
                        size = entry.stat(follow_symlinks=False).st_size
                        if delete:
                            plain(item).unlink()
                        report.size += size
                except (OSError, ValueError):
                    report.skipped += 1
    except (OSError, ValueError):
        report.skipped += 1


def run(selected=None, *, delete=False, locations=caches, bin_action=recycle):
    if delete and selected is None:
        raise ValueError("Не выбраны категории")
    roots = locations()
    result = {}
    seen = set()
    for key in GROUPS if selected is None else selected:
        report = result[key] = Report()
        if key == "bin":
            try:
                report.size = bin_action(delete)
            except OSError:
                report.skipped += 1
        else:
            for folder in roots[key]:
                if folder not in seen:
                    sweep(folder, delete, report)
                    seen.add(folder)
    return result
