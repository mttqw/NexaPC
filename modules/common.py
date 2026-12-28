"""Shared path checks and crash-resistant local storage."""
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
BIN = ROOT / "bin"


def size_text(size):
    value = float(size)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if value < 1024 or unit == "ТБ":
            return f"{value:.1f} {unit}" if unit != "Б" else f"{int(value)} Б"
        value /= 1024


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def save_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(obj, file, ensure_ascii=False, separators=(",", ":"))
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def linked(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def plain(path):
    """Refuse any reparse point, including a junction in an ancestor."""
    if not path.is_absolute() or ".." in path.parts or path.drive.startswith("\\"):
        raise ValueError(f"Нужен абсолютный локальный путь: {path}")
    for p in (*reversed(path.parents), path):
        if linked(p):
            raise ValueError(f"Ссылка или облачная папка: {p}")
    return path


def relative(name):
    parts = str(name).replace("\\", "/").rstrip("/").split("/")
    for part in parts:
        if (not part or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
                or any(c in '<>:"|?*' or ord(c) < 32 for c in part)):
            raise ValueError(f"Недопустимое имя: {name}")
    return Path(*parts)


def tree(root):
    """Walk without following junctions. Surface all access errors."""
    def fail(error):
        raise error

    plain(root)
    for folder, dirs, names in os.walk(root, onerror=fail):
        for name in dirs + names:
            path = Path(folder) / name
            if linked(path):
                raise ValueError(f"Вложенная ссылка: {path}")
            yield path
