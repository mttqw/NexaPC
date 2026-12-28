"""Original manifest, persistent mod packages and restartable file rollback."""
import ctypes
import os
import shutil
import stat
import tempfile
import uuid
import zipfile
from pathlib import Path

import py7zr

from .common import DATA, ROOT, plain, read_json, relative, save_json, sha, tree

BACKUP = "_BackupOriginal"
LIMIT = 16 * 1024**3


def member(name):
    path = relative(name)
    if path.parts[0].casefold() == BACKUP.casefold():
        raise ValueError("Зарезервировано для резервных копий")
    return path


def unpack(source, stage):
    plain(source)
    seen = set()
    total = 0

    def validate(name, size):
        nonlocal total
        rel = member(name)
        total += size
        if total > LIMIT or len(seen) >= 100_000:
            raise ValueError("Набор превышает 16 ГБ или 100 000 файлов")
        if rel in seen:
            raise ValueError(f"Повторяющийся путь: {name}")
        seen.add(rel)
        return stage / rel

    if source.is_dir():
        if stage.is_relative_to(source):
            raise ValueError("Выберите отдельную папку с модами")
        for file in tree(source):
            if file.is_file():
                dest = validate(file.relative_to(source), file.stat().st_size)
                dest.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(file, dest)
    elif source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source) as archive:
            for info in archive.infolist():
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise ValueError("Ссылки в архиве запрещены")
                dest = validate(info.filename, info.file_size)
                if not info.is_dir():
                    dest.parent.mkdir(exist_ok=True, parents=True)
                    with archive.open(info) as inp, dest.open("xb") as out:
                        shutil.copyfileobj(inp, out)
    elif source.suffix.lower() == ".7z":
        with py7zr.SevenZipFile(source, max_extract_size=LIMIT) as archive:
            for info in archive.list():
                if not (info.is_file or info.is_directory) or info.is_symlink:
                    raise ValueError("Ссылки в архиве запрещены")
                validate(info.filename, info.uncompressed)
            archive.extractall(path=stage)
    else:
        raise ValueError("Выберите папку, ZIP или 7z")
    if not any(p.is_file() for p in tree(stage)):
        raise ValueError("В наборе нет файлов")


class Games:
    def __init__(self, data=DATA, drive=Path("F:\\")):
        self.library = data / "games"
        self.drive = drive

    def profiles(self):
        return {p.parent.name: read_json(p, {}) for p in self.library.glob("*/profile.json")}

    def folder(self, key):
        if uuid.UUID(hex=key).hex != key:
            raise ValueError("Неверный идентификатор игры")
        return plain(self.library / key)

    def validate(self, game):
        plain(game)
        if (not game.is_dir() or game == self.drive or not game.is_relative_to(self.drive)
                or game.is_relative_to(ROOT) and self.drive == Path("F:\\")
                or ROOT.is_relative_to(game)):
            raise ValueError(f"Нужна отдельная папка игры на {self.drive}")
        return game

    def register(self, game, progress=lambda count: None):
        self.validate(game)
        for info in self.profiles().values():
            folder = Path(info["path"])
            if game.is_relative_to(folder) or folder.is_relative_to(game):
                raise ValueError("Папка уже зарегистрирована или входит в другую игру")
        key = uuid.uuid4().hex
        info = {"path": str(game), "files": 0, "sets": {}, "active": None}
        return self._index(key, info, game, progress)

    def reindex(self, key, progress=lambda count: None):
        info = self.info(key)
        if info["active"] or (self.folder(key) / "installed.json").exists():
            raise ValueError("Сначала откатите активный набор")
        return self._index(key, info, self.validate(Path(info["path"])), progress)

    def _index(self, key, info, game, progress):
        if os.path.lexists(game / BACKUP):
            raise ValueError(f"Сначала проверьте существующую папку {BACKUP}")
        manifest = {}
        for file in tree(game):
            if file.is_file():
                path = file.relative_to(game).as_posix()
                manifest[path] = {"size": file.stat().st_size, "sha256": sha(file)}
                if len(manifest) % 50 == 0:
                    progress(len(manifest))
        base = self.folder(key)
        save_json(base / "manifest.json", manifest)
        info["files"] = len(manifest)
        save_json(base / "profile.json", info)
        return key

    def info(self, key):
        return read_json(self.folder(key) / "profile.json", None)

    def create_set(self, key, title):
        info = self.info(key)
        title = title.strip()
        if not title or len(title) > 60 or title in info["sets"]:
            raise ValueError("Укажите уникальное название до 60 символов")
        info["sets"][title] = []
        save_json(self.folder(key) / "profile.json", info)
        return title

    def add(self, key, title, source):
        base, info = self.folder(key), self.info(key)
        if info["active"] == title or source.is_relative_to(Path(info["path"])):
            raise ValueError("Откатите активный набор и выберите источник вне папки игры")
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            stage = Path(tmp) / "package"
            stage.mkdir()
            unpack(source, stage)
            package = uuid.uuid4().hex
            stage.rename(base / package)
        info["sets"][title].append({"id": package, "name": source.name})
        save_json(base / "profile.json", info)

    def remove_package(self, key, title, index):
        base, info = self.folder(key), self.info(key)
        if info["active"] == title or (base / "installed.json").exists():
            raise ValueError("Сначала откатите активный набор")
        item = info["sets"][title].pop(index)
        directory = plain(base / uuid.UUID(item["id"]).hex)
        if not directory.is_dir():
            raise FileNotFoundError(str(directory))
        # Never remove the user's source. Only imported copies have a UUID here.
        save_json(base / "profile.json", info)
        shutil.rmtree(directory)

    def activate(self, key, title):
        base, info = self.folder(key), self.info(key)
        game = self.validate(Path(info["path"]))
        backup = game / BACKUP
        journal = base / "installed.json"
        if info["active"] or journal.exists() or os.path.lexists(backup):
            raise ValueError("Сначала откатите предыдущий набор")
        original = {Path(k): v for k, v in read_json(base / "manifest.json", {}).items()}
        sources = {}
        for pkg in info["sets"][title]:
            package = base / uuid.UUID(pkg["id"]).hex
            for file in tree(package):
                if file.is_file():
                    sources[member(file.relative_to(package))] = file
        if not sources:
            raise ValueError("Сначала добавьте моды")
        plan, dirs = {}, set()
        for rel, file in sources.items():
            dest = plain(game / rel)
            entry = original.get(rel)
            if entry:
                if not dest.is_file() or sha(dest) != entry["sha256"]:
                    raise ValueError(f"Оригинал изменён с момента создания профиля: {rel}")
            elif os.path.lexists(dest):
                raise ValueError(f"Неизвестный файл уже существует: {rel}")
            for parent in rel.parents:
                if not (game / parent).exists():
                    dirs.add(parent.as_posix())
            plan[rel.as_posix()] = sha(file)
        save_json(journal, {"mods": plan, "dirs": sorted(dirs), "title": title})
        try:
            backup.mkdir()
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(backup))
            if not ctypes.windll.kernel32.SetFileAttributesW(str(backup), attrs | 2):
                raise ctypes.WinError()
            for rel, file in sources.items():
                dest = plain(game / rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                if rel in original:
                    saved = plain(backup / rel)
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    dest.rename(saved)
                with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
                    part = Path(tmp.name)
                try:
                    shutil.copyfile(file, part)
                    if sha(part) != plan[rel.as_posix()]:
                        raise OSError(f"Повреждена копия {rel}")
                    part.rename(dest)
                finally:
                    part.unlink(missing_ok=True)
            info["active"] = title
            save_json(base / "profile.json", info)
        except Exception:
            self.rollback(key)
            raise

    def rollback(self, key):
        base, info = self.folder(key), self.info(key)
        game = self.validate(Path(info["path"]))
        backup = plain(game / BACKUP)
        journal = base / "installed.json"
        plan = read_json(journal, None)
        if not plan:
            raise ValueError("Нет активного набора")
        originals = {Path(k): v for k, v in read_json(base / "manifest.json", {}).items()}
        recovery = game / ("NexaPC-Recovered-" + uuid.uuid4().hex[:8])
        todo = []
        # Preflight every original before deleting even one mod.
        for name, digest in plan["mods"].items():
            rel = member(name)
            saved, dest = plain(backup / rel), plain(game / rel)
            if rel in originals:
                expected = originals[rel]["sha256"]
                if not saved.is_file():
                    if dest.is_file() and sha(dest) == expected:
                        continue  # Already restored or activation stopped before rename.
                    raise OSError(f"Нет резервной копии {rel}")
                if sha(saved) != expected:
                    raise OSError(f"Копия повреждена: {rel}")
            elif saved.exists():
                raise OSError(f"Неожиданная резервная копия: {rel}")
            if dest.is_dir():
                raise OSError(f"Вместо файла обнаружена папка: {rel}")
            todo.append((rel, dest, saved, digest))
        for rel, dest, saved, digest in todo:
            if dest.exists():
                if sha(plain(dest)) == digest:
                    dest.unlink()
                else:
                    recovered = plain(recovery / rel)
                    recovered.parent.mkdir(parents=True, exist_ok=True)
                    dest.rename(recovered)
            if rel in originals:
                plain(saved).rename(dest)
        for name in reversed(plan["dirs"]):
            try:
                plain(game / member(name)).rmdir()
            except OSError:
                pass
        if backup.exists():
            for item in reversed(list(tree(backup))):
                if item.is_dir():
                    item.rmdir()
            backup.rmdir()
        info["active"] = None
        save_json(base / "profile.json", info)
        journal.unlink()
        return (f"Изменённые файлы сохранены в {recovery}" if recovery.exists()
                else "Оригиналы восстановлены")
