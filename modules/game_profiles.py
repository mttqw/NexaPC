"""Read-only game discovery and configuration exports into NexaPC's own library."""
import os
import re
import shutil
import tempfile
import winreg
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .common import linked, plain, relative, sha

CS_DIR = "Counter-Strike Global Offensive"
CLIENTS = {"cs2": Path("game/bin/win64/cs2.exe"), "wot": Path("win64/WorldOfTanks.exe"),
           "pubg": Path("TslGame/Binaries/Win64/TslGame.exe"), "rust": Path("RustClient.exe")}
PAIRS = re.compile(r'"([^"]+)"\s+"([^"]*)"')


@dataclass(frozen=True)
class Game:
    kind: str
    root: Path
    userdata: Path | None = None

    @property
    def exe(self):
        return self.root / CLIENTS[self.kind]

    @property
    def cfg(self):
        return self.root / ("cfg" if self.kind == "rust" else "game/csgo/cfg")

    @property
    def cache_root(self):
        return self.root / "game/csgo/maps" if self.kind == "cs2" else self.root


def steam_folder():
    for hive, key, field in [(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                             (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")]:
        try:
            with winreg.OpenKey(hive, key) as handle:
                return Path(winreg.QueryValueEx(handle, field)[0])
        except OSError:
            continue
    return Path(r"C:\Program Files (x86)\Steam")


def libraries(steam):
    yield steam
    try:
        text = (steam / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return
    for key, value in PAIRS.findall(text):
        if key == "path":
            path = Path(value.replace("\\\\", "\\"))
            if path.is_absolute() and len(path.drive) == 2 and path != steam:
                yield path


def active_config(steam):
    profiles = steam / "userdata"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\ActiveProcess") as key:
            account = winreg.QueryValueEx(key, "ActiveUser")[0]
            folder = profiles / str(int(account)) / "730/local/cfg"
            if account and folder.is_dir():
                return folder
    except (OSError, ValueError):
        pass
    files = list(profiles.glob("*/730/local/cfg/cs2_video.txt"))
    if files:
        return max(files, key=lambda path: path.stat().st_mtime_ns).parent
    return None


def discover(settings, steam=None):
    use_defaults = steam is None
    steam = steam or steam_folder()
    roots = {key: [] for key in CLIENTS}
    for kind in roots:
        if settings.get(kind + "_root"):
            roots[kind].append(Path(settings[kind + "_root"]))
    for path in map(Path, settings.get("executables", [])):
        if path.name.lower() == "tslgame.exe" and len(path.parents)>=4:
            roots["pubg"].append(path.parents[3])
        if path.name.lower() == "rustclient.exe":
            roots["rust"].append(path.parent)
        if path.name.lower() == "worldoftanks.exe":
            roots["wot"].append(path.parents[1] if path.parent.name.lower() == "win64" else path.parent)
        if path.name.lower() == "cs2.exe" and len(path.parents) >= 4:
            roots["cs2"].append(path.parents[3])
    for library in libraries(steam):
        common = library / "steamapps/common"
        roots["cs2"].append(common / CS_DIR)
        roots["wot"].append(common / "World of Tanks")
        roots["rust"].append(common / "Rust")
        roots["pubg"].append(common / "PUBG")
    if use_defaults:
        roots["wot"].append(Path(r"D:\World_of_Tanks_EU"))
    result = {}
    for kind, paths in roots.items():
        for root in paths:
            if root.is_absolute() and (root / CLIENTS[kind]).is_file():
                result[kind] = Game(kind, root, active_config(steam) if kind == "cs2" else None)
                break
    # Steam may leave a useful startup log behind when uninstalling Rust.
    if "rust" not in result:
        archives = [root for root in roots["rust"] if root.is_absolute() and (root / "output_log.txt").is_file()]
        if archives:
            newest = max(archives, key=lambda root: (root / "output_log.txt").stat().st_mtime_ns)
            result["rust"] = Game("rust", newest)
    return result


def video_summary(game):
    settings = {}
    if game.userdata:
        video = game.userdata / "cs2_video.txt"
        if video.is_file():
            settings = dict(PAIRS.findall(video.read_text("utf-8-sig", errors="replace")))
    width, height = settings.get("setting.defaultres"), settings.get("setting.defaultresheight")
    msaa = settings.get("setting.msaa_samples")
    lines = []
    if width and height:
        lines.append(f"{width} × {height}")
    if msaa is not None:
        lines.append(f"MSAA {msaa}×" if msaa not in ("0", "1") else "MSAA выкл.")
    if "setting.mat_vsync" in settings:
        lines.append("V-Sync " + ("выкл." if settings["setting.mat_vsync"] == "0" else "вкл."))
    if settings.get("setting.r_low_latency") in ("1", "2"):
        lines.append("Reflex вкл.")
    hint = ("Если видеокарта загружена на 95–100%, сравните FPS с отключённым MSAA."
            if msaa and msaa not in ("0", "1") else
            "При высокой загрузке GPU сравните текущий режим с более низким разрешением.")
    if settings.get("setting.mat_vsync") == "1":
        hint = "Если FPS упирается в частоту монитора, сравните результат с отключённой V-Sync."
    return "   •   ".join(lines) or "Файл cs2_video.txt не найден", hint


def backup_configs(game, folder):
    paths = []
    if game.kind == "cs2":
        paths.append(("game/csgo/cfg", game.cfg, ("*.cfg",)))
        if game.userdata:
            paths.append(("userdata/730/local/cfg", game.userdata, ("*.vcfg", "cs2_video.txt", "*.cfg")))
    elif game.kind == "rust":
        paths.append(("cfg", game.cfg, ("*.cfg",)))
    else:
        paths.append(("Wargaming.net/WorldOfTanks", Path(os.environ["APPDATA"]) / "Wargaming.net/WorldOfTanks",
                      ("preferences.xml",)))
    folder = plain(folder / game.kind / "backups")
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    count = 0
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp) / "snapshot"
        for group, root, patterns in paths:
            for pattern in patterns:
                for src in plain(root).glob(pattern):
                    if linked(src) or not src.is_file():
                        continue
                    dst = stage / group / relative(src.name)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, dst)
                    if sha(dst) != sha(src):
                        raise OSError(f"Файл изменился во время копирования: {src.name}")
                    count += 1
        if not count:
            raise FileNotFoundError("Нет файлов настроек для копирования")
        stage.rename(dest)
    return dest, count


def autoexec(bindings, length, gap, thickness, color, dot):
    """Only produce text. No shell, game console or game directory is used."""
    lines = ["// NexaPC Suite - CS2"]
    keys = set()
    for row in bindings.splitlines():
        if not row.strip():
            continue
        key, sep, action = row.strip().partition(" ")
        key, action = key.lower(), action.strip()
        if (not sep or not re.fullmatch(r"[a-z0-9_]+", key) or not action
                or '"' in action or any(ord(ch) < 32 for ch in action) or key in keys):
            raise ValueError(f"Проверьте строку бинда: {row}")
        keys.add(key)
        lines.append(f'bind "{key}" "{action}"')
    for arg, raw, lo, hi in (("size", length, 0, 100), ("gap", gap, -100, 100),
                             ("thickness", thickness, 0, 20)):
        value = float(str(raw).replace(",", "."))
        if not lo <= value <= hi:
            raise ValueError(f"{arg}: допустимо от {lo} до {hi}")
        lines.append(f"cl_crosshair{arg} {value:g}")
    if color not in range(5):
        raise ValueError("Неизвестный цвет прицела")
    lines += ["cl_crosshairstyle 4", f"cl_crosshaircolor {color}", f"cl_crosshairdot {int(bool(dot))}"]
    return "\n".join(lines) + "\n"


def export_config(folder, name, text):
    name = relative(name.strip())
    if len(name.parts) != 1:
        raise ValueError("Введите короткое имя профиля без пути")
    dest = plain(folder / "cs2" / "profiles" / name)
    dest.mkdir(parents=True, exist_ok=True)
    file = dest / "autoexec.cfg"
    with file.open("x", encoding="utf-8") as stream:
        stream.write(text)
    return file


def battle_times(path, count=6):
    """Read at most the last 8 MiB and pair complete WoT loading events."""
    if not path.is_file():
        return []
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 8 * 1024**2))
        data = stream.read(8 * 1024**2)
    start = None
    rows = []
    for raw in data.splitlines():
        if b"Space is changed: " not in raw:
            continue
        try:
            moment = datetime.fromisoformat(raw[1:24].decode("ascii"))
        except ValueError:
            continue
        change = raw.split(b"Space is changed: ", 1)[1].strip()
        if change == b"WaitingSpace() -> BattleLoadingSpace()":
            start = moment
        elif start:
            if change in (b"BattleLoadingSpace() -> BattleSpace()", b"BattleLoadingSpace() -> ReplayBattleSpace()"):
                seconds = (moment - start).total_seconds()
                if 0 < seconds < 600:
                    rows.append((moment, "Повтор" if b"Replay" in change else "Бой", seconds))
            start = None
    return rows[-count:][::-1]
