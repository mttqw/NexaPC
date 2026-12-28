"""Verified cross-volume copies and native NTFS directory junctions."""
import _winapi
import ctypes
import os
import re
import shutil
import uuid
from pathlib import Path

from .common import DATA, ROOT, linked, plain, read_json, save_json, sha, tree

PROTECTED = {
    "windows", "program files", "program files (x86)", "programdata", "microsoft",
    "system volume information", "$recycle.bin", "boot", "recovery", "perflogs", "msocache",
    "windows.old", "windowsapps", "system32", "winsxs", "efi", "microsoft shared",
    "$windows.~bt", "documents and settings", "config.msi", "systemapps",
}


def check_source(path, origin):
    if path == origin or not path.is_relative_to(origin):
        raise ValueError(f"Выберите папку внутри {origin}")
    parts = [p.casefold() for p in path.relative_to(origin).parts]
    if (PROTECTED.intersection(parts) or (parts[0] == "users" and len(parts) <= 2)
            or parts[-1] in {"appdata", "local", "roaming", "locallow"}
            or path in ROOT.parents or path == ROOT):
        raise ValueError("Защищённый системный каталог или профиль пользователя")
    if any(p.endswith((".", " ")) or ":" in p or "~" in p for p in parts):
        raise ValueError("Используйте полный путь без коротких имён NTFS")
    plain(path.parent)


def snapshot(root):
    index = {}
    for item in tree(root):
        stat = item.stat()
        if item.is_file() and stat.st_nlink > 1:
            raise ValueError(f"Обнаружена жёсткая ссылка: {item}")
        index[item.relative_to(root)] = (None if item.is_dir()
                                         else (stat.st_size, stat.st_mtime_ns))
    return index


def verified_copy(source, dest):
    index = snapshot(source)
    needed = sum(v[0] for v in index.values() if v)
    if shutil.disk_usage(dest.parent).free < needed + 32 * 1024**2:
        raise OSError("Недостаточно свободного места на целевом диске")
    dest.mkdir()
    try:
        for rel, meta in index.items():
            src, dst = plain(source / rel), plain(dest / rel)
            if meta is None:
                dst.mkdir()
            else:
                if not ctypes.windll.kernel32.CopyFileW(str(src), str(dst), True):
                    raise ctypes.WinError()
                if sha(src) != sha(dst):
                    raise OSError(f"Копия не прошла проверку: {rel}")
        if index != snapshot(source):
            raise OSError("Папка изменилась. Закройте использующие её программы")
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    return index


def junction(source, target):
    _winapi.CreateJunction(str(target), str(source))


def points_to(path, target):
    return (path.is_junction() and target.is_dir()
            and path.resolve(strict=True) == target.resolve(strict=True))


def remove_old(path, index):
    # Never remove files written after the snapshot or follow nested links.
    try:
        if snapshot(path) != index:
            raise OSError("Содержимое изменилось")
        for rel, meta in reversed(index.items()):
            child = plain(path / rel)
            if meta is None:
                child.rmdir()
            else:
                st = child.stat()
                if (st.st_size, st.st_mtime_ns) != meta:
                    raise OSError("Файл изменён")
                child.unlink()
        path.rmdir()
    except (OSError, ValueError) as error:
        return f"Готово. Осталась резервная копия в {path}\n{error}"
    return "Перенос завершён и проверен"


class Mover:
    def __init__(self, data=DATA, origin=Path("C:\\")):
        self.db = data / "moves.json"
        self.origin = origin

    def records(self):
        return read_json(self.db, {})

    def move(self, source, target_root):
        check_source(source, self.origin)
        plain(source)
        plain(target_root)
        if not source.is_dir():
            raise ValueError(f"Папка не найдена: {source}")
        if (target_root.name != "MovedCache" or target_root.is_relative_to(self.origin)
                or target_root in source.parents):
            raise ValueError("Выберите MovedCache на другом диске")
        items = self.records()
        if str(source) in items:
            raise ValueError("Для папки уже есть запись переноса")
        token = uuid.uuid4().hex[:12]
        dest = target_root / f"{source.name}-{token}"
        old = source.with_name(".nexa-old-" + token)
        target_root.mkdir(parents=True, exist_ok=True)
        index = verified_copy(source, dest)
        record = items[str(source)] = {"target": str(dest), "old": str(old), "state": "pending"}
        try:
            save_json(self.db, items)
            source.rename(old)
            try:
                if snapshot(old) != index:
                    raise OSError("Папка изменилась во время копирования")
                junction(source, dest)
                if not points_to(source, dest):
                    raise OSError("Не удалось проверить Junction")
            except Exception:
                if points_to(source, dest):
                    source.rmdir()
                if os.path.lexists(source):
                    raise OSError(f"Исходная папка сохранена: {old}")
                old.rename(source)
                raise
        except Exception:
            if not old.exists() and source.is_dir() and not linked(source):
                items.pop(str(source))
                save_json(self.db, items)
                shutil.rmtree(dest, ignore_errors=True)
            raise
        record["state"] = "active"
        save_json(self.db, items)
        return remove_old(old, index)

    def recover(self, source):
        """Reconnect a path after a crash between the two filesystem renames.

        Keep both copies for inspection when it is unclear which one was newer.
        """
        check_source(source, self.origin)
        items = self.records()
        record = items[str(source)]
        dest = plain(Path(record["target"]))
        token = dest.name[-12:]
        if (dest.parent.name != "MovedCache" or dest.is_relative_to(self.origin)
                or not re.fullmatch("[0-9a-f]{12}", token)
                or dest.name != source.name + "-" + token):
            raise ValueError("Некорректная запись переноса")
        old = plain(source.with_name(".nexa-old-" + token))
        if record["state"] == "pending":
            if points_to(source, dest):
                record["state"] = "active"
                save_json(self.db, items)
                return f"Перенос восстановлен. Проверьте исходную копию:\n{old}"
            if not os.path.lexists(source) and old.is_dir():
                old.rename(source)
            if not plain(source).is_dir():
                raise OSError(f"Проверьте папки {dest} и {old}")
        elif record["state"] == "returning":
            stage = plain(Path(record["stage"]))
            if stage.parent != source.parent or not re.fullmatch(r"\.nexa-return-[0-9a-f]{12}", stage.name):
                raise ValueError("Неверный путь возврата")
            if not os.path.lexists(source) and stage.is_dir():
                stage.rename(source)
            if points_to(source, dest):
                record["state"] = "active"
                save_json(self.db, items)
                return f"Ссылка цела. Проверьте незавершённую копию:\n{stage}"
            if not plain(source).is_dir():
                raise OSError(f"Проверьте папки {dest} и {stage}")
        else:
            raise ValueError("Нет прерванного переноса")
        del items[str(source)]
        save_json(self.db, items)
        return f"Исходный путь доступен. Дополнительная копия сохранена:\n{dest}"

    def restore(self, source):
        check_source(source, self.origin)
        items = self.records()
        record = items[str(source)]
        dest = plain(Path(record["target"]))
        if (dest.parent.name != "MovedCache" or dest.is_relative_to(self.origin)
                or not dest.name.startswith(source.name + "-")):
            raise ValueError("Некорректная запись о переносе")
        if not points_to(source, dest):
            raise ValueError(f"Junction изменена или недоступна. Данные сохранены: {dest}")
        stage = source.with_name(".nexa-return-" + uuid.uuid4().hex[:12])
        index = verified_copy(dest, stage)
        try:
            record.update(state="returning", stage=str(stage))
            save_json(self.db, items)
            if not points_to(source, dest) or snapshot(dest) != index:
                raise OSError("Целевая папка изменилась")
            source.rmdir()  # Removes only the verified junction.
            try:
                stage.rename(source)
            except Exception:
                junction(source, dest)
                raise
        except Exception:
            if points_to(source, dest):
                record["state"] = "active"
                save_json(self.db, items)
                shutil.rmtree(stage, ignore_errors=True)
            raise
        del items[str(source)]
        save_json(self.db, items)
        return remove_old(dest, index)
