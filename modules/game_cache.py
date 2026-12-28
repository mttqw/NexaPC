"""Reversible file-level SSD cache. Originals stay on the game's volume."""
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from . import rust_assets, rust_bootstrap, wot_maps
from .common import DATA, ROOT, linked, plain, read_json, relative, save_json, sha

GIB = 1024**3
RESERVE = 10 * GIB
LIMITS = (5, 10, 15, 20)
CS2_MAPS = Path("game/csgo/maps")
PACKAGES = {".pkg", ".vpk", ".rpf", ".pak"}
SKIP = {"_backuporiginal", "$recycle.bin", "system volume information", "windowsapps"}
PRIORITIES = (("shared", "common", "global", "base_", "core_"),
              ("hangar", "garage"), ("map", "arena", "spaces"))


def priority(path):
    name = path.as_posix().casefold()
    for rank, tags in enumerate(PRIORITIES):
        if any(tag in name for tag in tags):
            return rank
    return len(PRIORITIES)


def is_map(path):
    stem = path.stem.casefold()
    return (path.suffix.casefold() == ".vpk" and not stem.endswith("_vanity")
            and stem not in {"graphics_settings", "lobby_mapveto"}
            and not stem.startswith("workshop_preview_"))


def cs2_on_ssd(record, whole_game=False):
    prefix = CS2_MAPS if whole_game else Path(".")
    return {path.relative_to(prefix): info["original"][1]
            for name, info in (record or {}).get("files", {}).items()
            if (path := Path(name)).parent == prefix and is_map(path)}


def available_maps(game):
    return select_files(game, None, maps_only=True)


def map_plan(game, selection, budget):
    return checked_plan(available_maps(game), selection, budget)


def checked_plan(available, selection, budget):
    if not selection:
        raise ValueError("Выберите хотя бы одну карту")
    plan = {}
    for name, size in selection.items():
        rel = relative(name)
        if rel not in available or available[rel] != size or rel in plan:
            raise ValueError(f"Список карт изменился. Обновите его и повторите выбор: {rel}")
        plan[rel] = available[rel]
    if sum(plan.values()) > budget:
        raise ValueError("Выбранные карты превышают лимит SSD")
    return plan


def select_files(game, budget, *, maps_only=False, exclude_arenas=False):
    ranked = []
    for folder, dirs, names in os.walk(plain(game)):
        base = Path(folder)
        # CS2 stores playable maps at the top level. Subfolders are UI and editor assets.
        dirs[:] = [] if maps_only else [d for d in dirs if d.casefold() not in SKIP and not linked(base / d)]
        for name in names:
            path = base / name
            if path.suffix.casefold() == ".hdd_bak" or linked(path) or not path.is_file():
                continue
            if maps_only and not is_map(path):
                continue
            size = path.stat().st_size
            if not size or (path.suffix.casefold() not in PACKAGES and size <= 150 * 1024**2):
                continue
            rel = relative(path.relative_to(game))
            if exclude_arenas and wot_maps.is_arena(rel):
                continue
            ranked.append((priority(rel), -size, rel))
    chosen = {}
    for _, neg_size, rel in sorted(ranked):
        if budget is None or -neg_size <= budget:
            chosen[rel] = -neg_size
            if budget is not None:
                budget += neg_size
    return chosen


def backup_path(path):
    return path.with_name(path.name + ".hdd_bak")


def stamp(path):
    info = path.stat()
    return [info.st_ino, info.st_size, info.st_mtime_ns]


def source_root(game):
    if not game.is_absolute() or len(game.drive) != 2 or game.drive.upper() == "C:":
        raise ValueError("Выберите папку игры на локальном диске, кроме C:")
    return Path(game.anchor)


class GameCache:
    def __init__(self, data=DATA, hdd=None, cache=Path(r"C:\FastGameCache")):
        self.db = data / "game_cache.json"
        self.hdd = hdd
        self.cache = cache

    def records(self):
        return read_json(self.db, {})

    def _target(self, game):
        root = self.hdd or source_root(game)
        plain(game)
        if not game.is_relative_to(root) or game == root or not game.is_dir():
            raise ValueError(f"Выберите папку игры на {root}")
        parts = relative(game.relative_to(root)).parts
        if (any(p.casefold() in SKIP for p in parts) or ROOT.is_relative_to(game)
                or (self.hdd is None and game.is_relative_to(ROOT))
                or game.is_relative_to(self.cache) or self.cache.is_relative_to(game)):
            raise ValueError("Выберите отдельную папку игры")
        return plain(self.cache / game.name)

    def _space(self, size):
        free = shutil.disk_usage(self.cache.parent).free
        if free - size < RESERVE:
            raise OSError("Кэширование остановлено. На C: должно остаться минимум 10 ГБ.")

    def _copy(self, src, dst, size):
        original = stamp(plain(src))
        if original[1] != size or os.path.lexists(backup_path(src)):
            raise OSError(f"Файл изменился или есть резервная копия: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        remaining = size
        with src.open("rb") as source, plain(dst).open("xb") as dest:
            while block := source.read(8 * 1024**2):
                if len(block) > remaining:
                    raise OSError(f"Размер файла изменился: {src}")
                self._space(len(block))
                dest.write(block)
                digest.update(block)
                remaining -= len(block)
            dest.flush()
            os.fsync(dest.fileno())
        self._space(0)
        if remaining or stamp(src) != original or sha(dst) != digest.hexdigest():
            raise OSError(f"Копия не прошла проверку: {src}")
        return {"original": original, "sha256": digest.hexdigest(), "copy": stamp(dst)}

    def enable(self, game, limit, progress=lambda done, total: None, *, maps_only=False, selection=None,
               wot_group=None, cs2_full=False, rust=False, expected_profile=None):
        target = self._target(game)
        if limit not in LIMITS:
            raise ValueError("Лимит кэша должен быть 5, 10, 15 или 20 ГБ")
        records = self.records()
        if wot_group not in (None, "maps", "common"):
            raise ValueError("Неизвестный тип пакетов WoT")
        key = next((k for k in records if Path(k) == game), str(game))
        previous = records.get(key)
        for other in map(Path, records):
            if (wot_group or selection is not None) and other == game and previous and previous["active"]:
                continue
            if (game.is_relative_to(other) or other.is_relative_to(game)
                    or other.name.casefold() == game.name.casefold()):
                raise ValueError("Сначала верните существующий кэш этой игры")
        if previous:
            if not target.is_dir():
                raise FileNotFoundError(f"Папка существующего кэша не найдена: {target}")
        elif os.path.lexists(target):
            raise FileExistsError(f"Путь уже занят: {target}")

        budget = limit * GIB
        cached = wot_maps.on_ssd(previous) if wot_group else {}
        rust = bool(rust or expected_profile is not None or (game / "RustClient.exe").is_file())
        if rust:
            rust_assets.ensure_closed(game)
            if limit not in rust_bootstrap.LIMITS or selection is not None or wot_group or maps_only:
                raise ValueError("Кэш Rust доступен после замера загрузки с лимитом 5, 10 или 15 ГБ.")
            profile = rust_bootstrap.load_profile(self.db.parent / "gaming/rust", game)
            if profile is None:
                raise ValueError("В разделе Rust → SSD и ОЗУ сначала запишите чтения Loading Menu Prefabs или Bootstrap Config.")
            if expected_profile is not None and profile != expected_profile:
                raise ValueError("Список файлов изменился. Обновите замер перед переносом.")
            hits = profile.selected(limit)
            plan = {hit.path: hit.size for hit in hits}
            if not plan or sum(plan.values()) > budget:
                raise ValueError(f"Нет измеренных файлов Rust, которые помещаются в {limit} ГБ.")
        elif wot_group == "maps":
            plan = checked_plan(wot_maps.available(game), selection, budget - sum(cached.values()))
        elif wot_group == "common":
            if previous and len(cached) != len(previous["files"]):
                raise ValueError("Сначала верните общие пакеты WoT")
            plan = select_files(game, budget, exclude_arenas=True)
        elif selection is not None:
            prefix = CS2_MAPS if cs2_full else Path(".")
            used = sum(cs2_on_ssd(previous, cs2_full).values())
            selected = map_plan(game / prefix, selection, budget - used)
            plan = {prefix / rel: size for rel, size in selected.items()}
        else:
            plan = select_files(game, budget, maps_only=maps_only)
        if not plan:
            raise ValueError("Нет подходящих файлов в пределах лимита")
        existing = previous["files"] if previous else {}
        if set(plan).intersection(map(Path, existing)):
            raise ValueError("Файлы уже есть в кэше. Обновите список карт.")
        if previous:
            for rel in plan:
                if os.path.lexists(plain(target / rel)):
                    raise FileExistsError(f"На SSD уже существует файл: {rel}")
        total = sum(plan.values())
        self._space(sum((n + 4095) // 4096 * 4096 for n in plan.values()))
        self.cache.mkdir(exist_ok=True)
        files = {}
        with tempfile.TemporaryDirectory(dir=self.cache, prefix=".nexa-") as tmp:
            stage = Path(tmp) / "files"
            done = 0
            for rel, size in plan.items():
                files[rel.as_posix()] = self._copy(game / rel, stage / rel, size)
                done += size
                progress(done, total)
            if rust:
                profile.validate(game)
                if any(files[h.path.as_posix()]["original"] != list(h.stamp) for h in hits):
                    raise OSError("Во время копирования изменились ресурсы Rust. Повторите замер.")
            # Journal the batch before moving any originals. Old entries stay intact.
            record = records[key] = {"files": existing | files, "size": total + (previous or {}).get("size", 0),
                                     "active": False, "pending": list(files)}
            if rust:
                record["rust"] = True
                record["limit"] = limit
                record["stage"] = profile.stage
                record["bootstrap"] = profile.start.isoformat()
            save_json(self.db, records)
            try:
                if previous:
                    for rel in plan:
                        dest = plain(target / rel)
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        (stage / rel).rename(plain(dest))
                else:
                    stage.rename(target)
            except Exception:
                if previous:
                    # Only remove files this transfer actually placed. Never delete a conflicting file.
                    for rel in plan:
                        dest = plain(target / rel)
                        if not (stage / rel).exists() and dest.exists() and stamp(dest) == files[rel.as_posix()]["copy"]:
                            dest.unlink()
                    records[key] = previous
                else:
                    del records[key]
                save_json(self.db, records)
                raise
        try:
            if rust:
                rust_assets.ensure_closed(game)
            for rel in plan:
                src = plain(game / rel)
                if stamp(src) != files[rel.as_posix()]["original"]:
                    raise OSError(f"Игра изменила файл: {rel}")
                src.rename(backup_path(src))
                src.symlink_to(plain(target / rel), target_is_directory=False)
            self._space(0)
            record["active"] = True
            record.pop("pending")
            save_json(self.db, records)
        except Exception:
            self._restore(game, files)
            raise
        return len(files), total

    def restore(self, game):
        if any(Path(key) == game and record.get("rust") for key, record in self.records().items()):
            rust_assets.ensure_closed(game, require_install=False)
        self._restore(game)

    def restore_cs2(self, game, selection, *, cs2_full=False):
        record = next((r for key, r in self.records().items() if Path(key) == game), None)
        if not record or not record["active"]:
            raise ValueError("Кэш CS2 недоступен. Обновите список карт.")
        plan = checked_plan(cs2_on_ssd(record, cs2_full), selection, record["size"])
        prefix = CS2_MAPS if cs2_full else Path(".")
        names = {prefix / name for name in plan}
        self._restore(game, [name for name in record["files"] if Path(name) in names])

    def recover(self, game):
        record = next((r for key, r in self.records().items() if Path(key) == game), None)
        if not record or record["active"] or not record.get("pending"):
            raise ValueError("Нет незавершённого переноса")
        self._restore(game, record["pending"])

    def restore_wot(self, game, *, selection=None, common=False, recover=False):
        record = next((r for key, r in self.records().items() if Path(key) == game), None)
        if not record:
            raise ValueError("Кэш WoT не найден")
        if recover:
            return self.recover(game)
        elif not record["active"]:
            raise ValueError("Сначала завершите откат")
        elif common:
            names = [name for name in record["files"] if not wot_maps.is_arena(Path(name))]
        else:
            plan = checked_plan(wot_maps.on_ssd(record), selection, record["size"])
            names = [name for name in record["files"] if Path(name) in plan]
        if not names:
            raise ValueError("Нет выбранных файлов для возврата")
        self._restore(game, names)

    def _restore(self, game, only=None):
        target = self._target(game)
        records = self.records()
        key = next((p for p in records if Path(p) == game), str(game))
        record = records[key]
        names = set(record["files"] if only is None else only)
        if not names or not names.issubset(record["files"]):
            raise ValueError("Запись кэша изменилась. Обновите список.")
        work = []
        # Validate all paths before changing the first link. A previous return
        # may have stopped between unlink, rename and deleting the SSD copy.
        for name, entry in record["files"].items():
            if name not in names:
                continue
            rel = relative(name)
            src, dst = game / rel, plain(target / rel)
            plain(src.parent)
            bak = plain(backup_path(src))
            if src.is_symlink():
                actual = str(src.readlink()).removeprefix("\\\\?\\")
                if Path(actual) != dst or not bak.is_file():
                    raise OSError(f"Ссылка или резервная копия изменены: {src}")
            elif linked(src) or (os.path.lexists(src) and bak.exists()):
                raise OSError(f"Исходный путь занят: {src}")
            original = bak if bak.exists() else src
            if not original.is_file() or stamp(original) != entry["original"]:
                raise OSError(f"Проверьте оригинал игры: {original}")
            if dst.exists() and stamp(dst) != entry["copy"] and sha(dst) != entry["sha256"]:
                raise OSError(f"Файл на SSD изменён. Сохраните его отдельно и переместите из кэша: {dst}")
            work.append((src, bak, dst))
        if record["active"] or set(record.get("pending", [])) != names:
            record.update(active=False, pending=sorted(names))
            save_json(self.db, records)
        for src, bak, dst in work:
            plain(src.parent)
            plain(bak)
            if src.is_symlink():
                if Path(str(src.readlink()).removeprefix("\\\\?\\")) != dst:
                    raise OSError(f"Ссылка изменилась: {src}")
                src.unlink()
            if bak.exists():
                bak.rename(src)
            plain(dst).unlink(missing_ok=True)
            for folder in dst.parents:
                if not folder.is_relative_to(target):
                    break
                try:
                    folder.rmdir()
                except OSError:
                    break
        for name in names:
            del record["files"][name]
        if record["files"]:
            record["size"] = sum(e["original"][1] for e in record["files"].values())
            record["active"] = True
            record.pop("pending", None)
        else:
            del records[key]
        save_json(self.db, records)
