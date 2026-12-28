"""Rust game data only. Keep executables, cfg, anti-cheat and Workshop out of transfers."""
from pathlib import Path

import psutil

from .common import linked, plain, relative, size_text

MIB = 1024**2
MIN_AVAILABLE = 4096 * MIB
WARM_LIMITS = (256, 512, 1024, 2048)
PREFER = ("assetscenes", "items.preload", "skinnables.preload", "content", "maps", "monuments", "audio")


def ensure_closed(root, require_install=True):
    if require_install and not plain(root / "RustClient.exe").is_file():
        raise FileNotFoundError("Клиент Rust не найден. Укажите папку установленной игры.")
    for p in psutil.process_iter(["name"]):
        if (p.info.get("name") or "").casefold() in ("rustclient.exe", "rust.exe"):
            raise RuntimeError("Перед работой с файлами закройте Rust.")


def bundles(root):
    available = {}
    for base in (root / "Bundles", root / "RustClient_Data/StreamingAssets"):
        if not plain(base).is_dir():
            continue
        for directory, dirs, names in base.walk():
            dirs[:] = [d for d in dirs if not linked(directory / d) and d.casefold() != "_backuporiginal"]
            for name in names:
                path = directory / name
                if path.suffix.lower() != ".bundle" or linked(path) or not path.is_file():
                    continue
                if size := path.stat().st_size:
                    available[relative(path.relative_to(root))] = size
    return available


def ranking(path):
    stem = path.stem.casefold()
    return PREFER.index(stem) if stem in PREFER else len(PREFER)


def plan(available, budget):
    chosen = {}
    for rel in sorted(available, key=lambda p: (ranking(p), -available[p], p)):
        size = available[rel]
        if size <= budget:
            chosen[rel] = size
            budget -= size
    return chosen


def prefetch(root, limit, stopping, progress=lambda done, total: None):
    """Bounded buffered reads for Windows' file cache. Do not pin or purge RAM."""
    if limit not in WARM_LIMITS:
        raise ValueError("Неверный лимит чтения")
    ensure_closed(root)
    available = bundles(root)
    if not available:
        raise ValueError("Нет локальных пакетов .bundle для чтения")
    total = min(limit * MIB, sum(available.values()))
    completed = 0
    block = bytearray(MIB)
    for path in sorted(available, key=lambda p: (ranking(p), p)):
        if completed == total:
            break
        with plain(root / path).open("rb") as stream:
            while completed < total:
                if stopping.is_set():
                    return completed, "Чтение остановлено"
                if psutil.virtual_memory().available < MIN_AVAILABLE + len(block):
                    return completed, "Остановка для сохранения 4 ГБ доступной ОЗУ"
                count = stream.readinto(memoryview(block)[:total - completed])
                if not count:
                    break
                completed += count
                if completed // (32*MIB) != (completed-count) // (32*MIB):
                    progress(completed, total)
    return completed, "Прочитано для файлового кэша Windows"


def check_cache(root, cache, record):
    """Inspect link destinations and size without making any repairs."""
    if not record:
        return "Кэш NexaPC пуст"
    if not record.get("active"):
        return "Перенос прерван. Требуется откат."
    errors = 0
    for name, item in record["files"].items():
        try:
            rel = relative(name)
            original = root / rel
            plain(original.parent)
            backup = plain(original.with_name(original.name + ".hdd_bak"))
            target = plain(cache / root.name / rel)
            length = item["original"][1]
            if (not original.is_symlink() or Path(str(original.readlink()).removeprefix("\\\\?\\")) != target
                    or target.stat().st_size != length or backup.stat().st_size != length):
                errors += 1
        except (OSError, ValueError):
            errors += 1
    return f"Проблем с файлами кэша: {errors}" if errors else f"Проверено ссылок и копий: {len(record['files'])}"


def configs(root):
    result = []
    for name in ("client.cfg", "keys.cfg", "favorites.cfg"):
        path = root / "cfg" / name
        try:
            with plain(path).open("rb") as stream:
                data = stream.read(1024 * 1024)
            status = "пуст" if not data.strip() else "двоичные данные" if b"\0" in data else size_text(path.stat().st_size)
        except FileNotFoundError:
            status = "нет"
        except (OSError, ValueError):
            status = "нет доступа"
        result.append(f"{name}  {status}")
    return "   •   ".join(result)
