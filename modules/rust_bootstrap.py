"""File-level Rust bootstrap measurements, bound to one installation and one startup."""
from array import array
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import time

import psutil

from . import rust_assets, rust_log
from .common import linked, plain, read_json, relative, save_json

LIMITS = (5, 10, 15)
MAX_READS = 4_000_000
PROFILE_NAME = "bootstrap.json"
EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)
EXTENSIONS = {".bundle", ".assets", ".ress", ".resource", ".unity3d"}
EXCLUDED = {"cfg", "managed", "plugins", "easyanticheat", "easyanticheat_eos", "mods",
            "logs", "cache", "temp", "_backuporiginal", "config", "settings"}


def ticks(moment):
    """FILETIME units, retaining the precision of UTC log boundaries without floats."""
    delta = moment - EPOCH
    return ((delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds) * 10


def eligible(rel):
    parts = [part.casefold() for part in rel.parts]
    return (len(parts) >= 2 and parts[0] in ("bundles", "rustclient_data")
            and not EXCLUDED.intersection(parts) and rel.suffix.casefold() in EXTENSIONS)


def fingerprint(path):
    info = plain(path).stat()
    if not path.is_file() or info.st_nlink != 1:
        raise ValueError(f"Требуется обычный файл без дополнительных ссылок: {path.name}")
    return (info.st_ino, info.st_size, info.st_mtime_ns)


def inventory(root):
    """Snapshot safe static assets before Rust starts. Never follow junctions."""
    files = {}
    for base in (root / "Bundles", root / "RustClient_Data"):
        if not plain(base).is_dir():
            continue
        for folder, dirs, names in base.walk():
            dirs[:] = [d for d in dirs if d.casefold() not in EXCLUDED and not linked(folder / d)]
            for name in names:
                src = folder / name
                rel = src.relative_to(root)
                if not eligible(rel) or linked(src):
                    continue
                info = src.stat()
                if info.st_size and info.st_nlink == 1:
                    files[relative(rel)] = (info.st_ino, info.st_size, info.st_mtime_ns)
    return files


@dataclass(frozen=True)
class Hit:
    path: Path
    stamp: tuple
    amount: int
    calls: int
    spans: tuple = ()  # sorted, non-overlapping byte intervals [start, end)

    @property
    def size(self):
        return self.stamp[1]


@dataclass(frozen=True)
class Profile:
    root: Path
    client: tuple
    start: datetime
    end: datetime
    files: tuple[Hit, ...]
    stage: str = rust_log.CONFIG

    def selected(self, limit=5):
        # Charge the full on-disk size even when only a small range was accessed.
        if limit not in LIMITS:
            raise ValueError("Лимит Rust должен быть 5, 10 или 15 ГБ.")
        remaining = limit * 1024**3
        result = []
        for hit in sorted(self.files, key=lambda h: (-h.amount, -h.calls, h.size, h.path)):
            if hit.size <= remaining:
                result.append(hit)
                remaining -= hit.size
        return tuple(result)

    def validate(self, root):
        if self.stage not in (rust_log.CONFIG, rust_log.PREFABS):
            raise ValueError("Неизвестный этап загрузки Rust.")
        if root != self.root or fingerprint(root / "RustClient.exe") != self.client:
            raise ValueError("Папка или версия Rust изменилась. Повторите замер.")
        if self.start.tzinfo is None or self.end.tzinfo is None or self.start >= self.end:
            raise ValueError("В журнале нет корректных границ Bootstrap Config.")
        seen = set()
        for hit in self.files:
            if (not eligible(relative(hit.path)) or hit.path in seen or hit.size <= 0
                    or hit.calls <= 0 or hit.amount < hit.calls):
                raise ValueError("Некорректный список файлов замера. Повторите замер.")
            previous = 0
            for begin, end in hit.spans:
                if type(begin) is not int or type(end) is not int or not previous <= begin < end <= hit.size:
                    raise ValueError("Недопустимый диапазон чтения Rust.")
                previous = end
            seen.add(hit.path)
            if fingerprint(root / hit.path) != hit.stamp:
                raise ValueError(f"После замера изменился файл {hit.path.name}. Повторите замер.")

    def save(self, folder):
        self.validate(self.root)
        data = {"schema": 1, "stage": self.stage, "root": str(self.root), "client": self.client,
                "start": self.start.isoformat(), "end": self.end.isoformat(),
                "files": [{"path": h.path.as_posix(), "stamp": h.stamp, "bytes": h.amount, "calls": h.calls,
                           "spans": h.spans}
                          for h in self.files]}
        save_json(plain(folder / PROFILE_NAME), data)


def load_profile(folder, root):
    try:
        data = read_json(plain(folder / PROFILE_NAME), None)
        if data is None or Path(data["root"]) != root:
            return None
        if data["schema"] != 1:
            raise ValueError
        hits = tuple(Hit(relative(item["path"]), tuple(item["stamp"]), item["bytes"], item["calls"],
                         tuple(tuple(pair) for pair in item.get("spans", ())))
                     for item in data["files"])
        profile = Profile(root, tuple(data["client"]), datetime.fromisoformat(data["start"]),
                          datetime.fromisoformat(data["end"]), hits, data.get("stage", rust_log.CONFIG))
        profile.validate(root)
        return profile
    except (IndexError, KeyError, TypeError, FileNotFoundError, ValueError) as exc:
        raise ValueError("Замер устарел или файлы игры изменились. Повторите замер Bootstrap Config.") from exc


def merge_ranges(intervals):
    merged = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(merged[-1][1], b)
        else:
            merged.append((a, b))
    return merged


class ReadWindow:
    """Keep compact timestamps until the game's log provides both exact markers."""
    def __init__(self, root, client, files):
        self.root = root
        self.client = client
        self.files = files
        self.reads = {}
        self.written = set()
        self.count = 0

    def add(self, rel, when, size, write=False, offset=None):
        if rel not in self.files or size <= 0:
            return
        if write:
            self.written.add(rel)
            return
        if self.count >= MAX_READS:
            raise RuntimeError("Слишком много событий чтения. Перенос отменён.")
        if rel not in self.reads:
            self.reads[rel] = (array("Q"), array("I"), array("Q"))
        times, sizes, offsets = self.reads[rel]
        offsets.append(self.files[rel][1] if offset is None else offset)
        times.append(when)
        sizes.append(size)
        self.count += 1

    def finish(self, start, end, stage=rust_log.CONFIG):
        first, last = ticks(start), ticks(end)
        if first >= last:
            raise ValueError("Неверный интервал Bootstrap Config")
        results = []
        for rel, (times, sizes, offsets) in self.reads.items():
            if rel in self.written:
                continue
            count = total = 0
            intervals = []
            length = self.files[rel][1]
            for when, size, offset in zip(times, sizes, offsets):
                if first <= when < last:
                    count += 1
                    total += size
                    if offset < length:
                        if len(intervals) >= 131072:
                            intervals = merge_ranges(intervals)
                            if len(intervals) >= 131072:
                                raise RuntimeError("Слишком много разрозненных чтений в одном файле.")
                        intervals.append((offset, min(offset+size, length)))
            if count:
                merged = merge_ranges(intervals)
                results.append(Hit(rel, self.files[rel], total, count, tuple(merged)))
        return Profile(self.root, self.client, start, end, tuple(results), stage)


def find_client(game):
    for process in psutil.process_iter(["name"]):
        if (process.info.get("name") or "").lower() != "rustclient.exe":
            continue
        try:
            if Path(process.exe()) == game.exe:
                return process
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            continue
        except psutil.AccessDenied as exc:
            raise PermissionError("Windows запретила проверку пути RustClient.exe.") from exc
    return None


def capture(game, folder, cancel, notify, *, trace_factory=None, stage=rust_log.CONFIG):
    """One user-armed startup. Never start, suspend or inject code into the game."""
    if trace_factory is None:
        from .windows_file_trace import FileTrace
        trace_factory = FileTrace
    rust_assets.ensure_closed(game.root)
    client = fingerprint(game.exe)
    files = inventory(game.root)
    if not files:
        raise ValueError("В папке Rust не найдены подходящие ресурсы для замера.")
    window = ReadWindow(game.root, client, files)
    notify("waiting")
    deadline = time.monotonic() + 600
    while not cancel.is_set():
        process = find_client(game)
        if process:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError("Запуск Rust не обнаружен за 10 минут. Повторите замер.")
        cancel.wait(.25)
    else:
        return None
    created = datetime.fromtimestamp(process.create_time(), timezone.utc)
    deadline = time.monotonic() + 2700
    start = end = None
    last = None
    with trace_factory(process.pid, window) as trace:
        armed = datetime.now(timezone.utc)
        notify("client")
        while not cancel.is_set():
            trace.check()
            if time.monotonic() >= deadline:
                raise TimeoutError(f"За 45 минут не получены обе отметки {stage}.")
            try:
                info = plain(game.root / "output_log.txt").stat()
                signature = (info.st_size, info.st_mtime_ns)
                if signature != last:
                    report = rust_log.read_log(game.root)
                    last = signature
                    begin, finish = ((report.prefabs_start, report.prefabs_end) if stage == rust_log.PREFABS
                                     else (report.config_start, report.config_end))
                    if begin and begin >= created:
                        if begin < armed:
                            raise RuntimeError("Замер начался слишком поздно. Повторите до запуска Rust.")
                        if start and begin != start:
                            raise RuntimeError("Во время замера журнал Rust сменился. Повторите замер.")
                        if not start:
                            start = begin
                            notify("reading")
                        if finish:
                            end = finish
                            break
                        if report.menu is not None:
                            raise RuntimeError(f"В журнале нет конца {stage}. Данные неполные.")
            except (FileNotFoundError, PermissionError):
                last = None
            if not process.is_running():
                raise RuntimeError("Rust закрыт до получения обеих отметок. Повторите замер.")
            cancel.wait(.5)
    if cancel.is_set() or not start or not end:
        return None
    if not trace.events.reads_seen:
        raise RuntimeError("Windows не передала события чтения Rust. Перенос по догадке отключён.")
    profile = window.finish(start, end, stage)
    if cancel.is_set():
        return None
    profile.save(folder)
    return profile
