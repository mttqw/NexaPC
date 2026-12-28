"""Read local matchmaking templates without loading entire map archives."""
import io
import re
import struct
import zlib
from functools import lru_cache

from PIL import Image, ImageOps

from .common import plain
from .game_cache import available_maps


# Used only when the local game archive is missing or its format changes.
DEFAULT_MODES = {
    "2v2": frozenset("de_cbble de_inferno de_nuke de_overpass de_vertigo de_debris de_eldorado de_poseidon".split()),
    "competitive": frozenset(("de_cbble de_inferno de_mirage de_dust2 de_anubis de_nuke de_cache "
                              "de_vertigo de_ancient de_train de_overpass cs_office cs_italy").split()),
}


def read_templates(folder):
    loose = plain(folder / "gamemodes.txt")
    if loose.is_file():
        with loose.open("rb") as stream:
            return stream.read(2**20)
    with plain(folder / "pak01_dir.vpk").open("rb") as index:
        magic, version, length = struct.unpack("<III", index.read(12))
        if (magic, version) != (0x55AA1234, 2) or length > 64 * 2**20:
            raise ValueError("Unsupported VPK")
        index.seek(28)
        tree = index.read(length)
        tag = b"gamemodes\0"
        for match in re.finditer(tag, tree):
            pos = match.end()
            crc, preload, archive, offset, size, end = struct.unpack_from("<IHHIIH", tree, pos)
            if end != 65535 or size > 2**20:
                continue
            data = tree[pos+18:pos+18+preload]
            if archive == 0x7fff:
                index.seek(28 + length + offset)
                data += index.read(size)
            elif size:
                with plain(folder / f"pak01_{archive:03}.vpk").open("rb") as pack:
                    pack.seek(offset)
                    data += pack.read(size)
            if len(data) == size + preload and zlib.crc32(data) == crc and b'"templates#include"' in data:
                return data
    raise ValueError("No matchmaking templates")


def map_modes(folder):
    try:
        text = read_templates(folder).decode("utf-8-sig", errors="replace")
        text = re.sub(r"//[^\r\n]*", "", text).split('"templates#include"', 1)[-1]
        modes = {}
        for key in DEFAULT_MODES:
            block = re.search(rf'"{key}"\s*\{{([^{{}}]*)\}}', text)
            names = block and re.findall(r'"mg_([a-zA-Z0-9_]+)"\s*"\d+"', block[1])
            if not names:
                raise ValueError("Missing map group")
            modes[key] = frozenset(name.lower() for name in names)
        return modes
    except (OSError, ValueError, struct.error):
        return DEFAULT_MODES


def catalog(root, cached=None):
    cached = cached or {}
    return available_maps(root) | cached, map_modes(root.parent) | {"ssd": {p.stem for p in cached}}


def _screenshot_entries(tree, wanted):
    """Read only Panorama screenshot entries, skipping other game textures."""
    for resolution in ("360p", "720p"):
        folder = f"panorama/images/map_icons/screenshots/{resolution}\0".encode()
        pos = tree.find(folder)
        if pos < 0:
            continue
        pos += len(folder)
        while pos < len(tree) and tree[pos]:
            end = tree.index(b"\0", pos)
            name = tree[pos:end].decode("ascii", "replace").removesuffix("_png")
            crc, pre, archive, offset, size, term = struct.unpack_from("<IHHIIH", tree, end+1)
            if term != 0xffff:
                break
            pos = end + 19 + pre
            if name in wanted and size <= 4 * 1024**2:
                yield name, crc, tree[end+19:pos], archive, offset, size


@lru_cache(maxsize=2)
def _pictures(index, modified, length, stems):
    with index.open("rb") as stream:
        magic, version, size = struct.unpack("<III", stream.read(12))
        if magic != 0x55AA1234 or version != 2 or size > 64 * 1024**2:
            return {}
        stream.seek(28)
        tree = stream.read(size)
    result = {}
    missing = set(stems)
    for name, crc, prefix, archive, offset, size in _screenshot_entries(tree, missing):
        try:
            if archive == 0x7fff:
                pack = index
                offset += 28 + len(tree)
            else:
                pack = plain(index.parent / f"pak01_{archive:03}.vpk")
            with pack.open("rb") as stream:
                stream.seek(offset)
                texture = prefix + stream.read(size)
            if len(texture) != len(prefix)+size or zlib.crc32(texture) != crc:
                continue
            start = texture.index(b"\x89PNG\r\n\x1a\n")
            with Image.open(io.BytesIO(texture[start:]), formats=["PNG"]) as image:
                if image.width * image.height > 2**21:
                    continue
                result[name] = ImageOps.fit(image.convert("RGB"), (116, 92), Image.Resampling.LANCZOS)
            missing.remove(name)
            if not missing:
                break
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return result


def previews(root, files):
    try:
        index = plain(root.parent / "pak01_dir.vpk")
        info = index.stat()
        return _pictures(index, info.st_mtime_ns, info.st_size, tuple(sorted(p.stem for p in files)))
    except (OSError, ValueError, struct.error):
        return {}
