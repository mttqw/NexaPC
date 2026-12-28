"""Read the local WoT catalogue without loading map packages or running the game."""
import gettext
import io
import re
import struct
import zipfile
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageOps

from .common import linked, plain

PACKAGES = Path("res/packages")
ARENA = re.compile(r"\d{2,4}_[a-z][a-z0-9_-]*\.pkg", re.I)
SPECIAL = re.compile(r"_(?:sm\d+|comp7|ls\d+|nom|scc|bf_epic|wg_epic|epic_random|er_alaska|br_battle|gift_defend|last_gift)(?:_|$)")
MISSING = (OSError, ValueError, EOFError, struct.error, UnicodeError, LookupError)


def is_arena(path):
    return path.parent == PACKAGES and bool(ARENA.fullmatch(path.name))


def available(root):
    folder = plain(root / PACKAGES)
    if not folder.is_dir():
        return {}
    result = {}
    for file in folder.iterdir():
        name = PACKAGES / file.name
        if (not is_arena(name) or linked(file) or not file.is_file()
                or file.with_name(file.name + ".hdd_bak").exists()):
            continue
        size = file.stat().st_size
        if size:
            result[name] = size
    return result


def on_ssd(record):
    if not record:
        return {}
    return {Path(name): info["original"][1] for name, info in record["files"].items()
            if is_arena(Path(name))}


def fallback(stem):
    return re.sub(r"^\d+_", "", stem).replace("_", " ").title()


def names(root, files):
    folder = root / "res/text/lc_messages"
    result = {}
    for file in ("arenas.mo", "last_stand.arenas.extend.mo"):
        try:
            path = plain(folder / file)
            if path.stat().st_size > 4 * 1024**2:
                continue
            with path.open("rb") as stream:
                strings = gettext.GNUTranslations(stream)
            for rel in files:
                key = rel.stem + "/name"
                text = strings.gettext(key)
                if text != key and text.strip():
                    result[rel] = " ".join(text.split())[:80]
        except MISSING:
            continue
    for rel in files:
        result.setdefault(rel, fallback(rel.stem))
    return result


def catalog(root, record):
    cached = on_ssd(record)
    files = available(root) | cached
    special = {p.stem for p in files if SPECIAL.search(p.stem.lower())}
    modes = {"base": {p.stem for p in files} - special, "special": special,
             "ssd": {p.stem for p in cached}}
    return files, modes, names(root, files)


@lru_cache(maxsize=6)
def _previews(pack, mtime, size, stems):
    """Read only small images from local GUI archives, without extracting to disk."""
    result = {}
    alias = {"108_normandy_nom": "108_normand_nom", "14_siegfried_line_nom": "14_siegried_nom"}
    with zipfile.ZipFile(pack) as archive:
        for stem in stems:
            candidates = [f"gui/maps/icons/map/{group}/{stem}.png" for group in ("small", "battleLoading", "stats")]
            candidates.extend((f"last_stand/gui/maps/icons/map/small/{stem}.extend.png",
                               f"gui/maps/icons/battleRoyale/spawnBg/{stem}.png",
                               f"gui/maps/icons/map/{alias.get(stem, stem)}.png"))
            for name in candidates:
                try:
                    info = archive.getinfo(name)
                    if info.file_size > 1024**2 or info.compress_size > 1024**2:
                        continue
                    with Image.open(io.BytesIO(archive.read(info)), formats=["PNG"]) as img:
                        if img.width * img.height > 1024**2:
                            continue
                        result[stem] = ImageOps.fit(img.convert("RGB"), (116, 92), Image.Resampling.LANCZOS)
                    break
                except (KeyError, OSError, ValueError, zipfile.BadZipFile, Image.DecompressionBombError):
                    continue
    return result


@lru_cache(maxsize=32)
def _minimap(pack, mtime, size):
    """Some special modes only ship an in-game minimap."""
    with zipfile.ZipFile(pack) as archive:
        info = archive.getinfo(f"spaces/{pack.stem}/mmap.dds")
        if info.file_size > 2 * 1024**2 or info.compress_size > 2 * 1024**2:
            return None
        with Image.open(io.BytesIO(archive.read(info)), formats=["DDS"]) as img:
            if img.width * img.height <= 1024**2:
                return ImageOps.fit(img.convert("RGB"), (116, 92), Image.Resampling.LANCZOS)
    return None


def previews(root, files):
    pictures = {}
    stems = tuple(sorted(p.stem for p in files))
    if not stems:
        return pictures
    folder = plain(root / PACKAGES)
    for pack in [*sorted(folder.glob("gui-part*.pkg")), folder / "last_stand.pkg"]:
        try:
            if linked(pack):
                continue
            info = pack.stat()
            for key, value in _previews(pack, info.st_mtime_ns, info.st_size, stems).items():
                pictures.setdefault(key, value)
        except (*MISSING, zipfile.BadZipFile, RuntimeError):
            continue
    # Restrict fallback reads to maps that are local ordinary files.
    for rel in files:
        if not is_arena(rel) or rel.stem in pictures:
            continue
        try:
            pack = plain(root / rel)
            info = pack.stat()
            image = _minimap(pack, info.st_mtime_ns, info.st_size)
            if image:
                pictures[rel.stem] = image
        except (*MISSING, zipfile.BadZipFile, RuntimeError, Image.DecompressionBombError):
            continue
    return pictures
