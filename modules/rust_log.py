"""Read Rust startup and join markers. Never persist raw log lines or server addresses."""
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .common import plain, read_json, save_json

CHUNK = 2 * 1024**2
STAMP = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,7})?Z)\|(?:0x[0-9A-Fa-f]+\|)?(.*)")
STEP = re.compile(r"^\[Bootstrap\] (.{1,80}?) (?:done )?in ([0-9]{1,6}(?:[.,]\d{1,5})?)s\b", re.I)
WORLD = re.compile(r"^\[([\d]{1,6}(?:[.,]\d{1,5})?)s\]\s+(.+)$")
CONFIG = "Bootstrap Config"
PREFABS = "Loading Menu Prefabs"


@dataclass
class Startup:
    start: datetime | None = None
    config_start: datetime | None = None
    config_end: datetime | None = None
    menu: float | None = None
    gap: float = 0
    stages: dict = field(default_factory=dict)
    joins: list = field(default_factory=list)
    pending: bool = False
    bad_commands: int = 0
    shaders: int = 0
    prefabs_start: datetime | None = None
    prefabs_end: datetime | None = None
    menu_at: datetime | None = None
    client_started: float | None = None

    @property
    def launch(self):
        if self.client_started is not None and self.menu_at and self.menu is not None:
            total = self.menu_at.timestamp() - self.client_started
            if 0 < total < 86400:
                return round(total, 3)
        return None

    @property
    def config(self):
        return self.stages.get(CONFIG)

    @property
    def last_join(self):
        return self.joins[-1] if self.joins else None

    def elapsed(self, now=None):
        """Elapsed time only for a live session, checked against its process by caller."""
        if not self.config_start or self.config_end:
            return None
        return max(0, ((now or datetime.now(timezone.utc)) - self.config_start).total_seconds())


def parse(lines):
    result = Startup()
    previous = joining = world = None
    for raw in lines:
        if raw is None:  # Omitted middle of an oversized file. Never pair events across it.
            previous = joining = world = None
            result.pending = False
            continue
        match = STAMP.match(raw[:512].lstrip("\ufeff"))
        if not match:
            continue
        try:
            moment = datetime.fromisoformat(match[1])
        except ValueError:
            continue
        msg = match[2].strip()
        if msg == "Bootstrap Startup" or msg == "[Bootstrap] Opening Bundles" and result.stages:
            result = Startup(start=moment)
            previous = joining = world = None
        if msg.startswith("[Bootstrap]"):
            if result.start is None:
                result.start = moment
            if msg == "[Bootstrap] Bootstrap Config":
                previous = result.config_start = moment
            if msg == "[Bootstrap] " + PREFABS:
                result.prefabs_start = moment
                result.prefabs_end = None
            step = STEP.match(msg)
            if step:
                name = step[1]
                duration = float(step[2].replace(",", "."))
                if name.lower() == "completed":
                    result.menu = duration
                    result.menu_at = moment
                else:
                    result.stages[name] = duration
                    if name == CONFIG:
                        result.config_end = moment
                    if name == PREFABS:
                        result.prefabs_end = moment
        if previous:
            result.gap = max(result.gap, (moment - previous).total_seconds())
            previous = None if result.config_end or result.menu is not None else moment
            result.bad_commands += int(msg.startswith("Command '") and "not found" in msg)
            result.shaders += int(msg.startswith("Shader '") and "not found" in msg)
        if msg.startswith(("Connecting:", "Connecting to ")):
            joining = moment
            world = None
            result.pending = True
        elif msg.startswith(("Disconnected", "Disconnecting", "Connection failed", "Connection attempt failed",
                             "Timed out", "Connection timed out", "Connection rejected")):
            joining = None
            result.pending = False
        elif joining:
            phase = WORLD.match(msg)
            if phase and phase[2] == "Spawning World":
                world = float(phase[1].replace(",", "."))
            # A warmup marker is a useful endpoint but does not certify player control.
            warmed = phase and phase[2] == "shader_warmup"
            if warmed or msg in ("Client Ready", "Entered Game", "Loading Complete"):
                seconds = (moment - joining).total_seconds()
                if 0 < seconds < 86400:
                    result.joins.append({"start": joining.isoformat(), "seconds": round(seconds, 3),
                                         "world": world, "warmup": bool(warmed)})
                result.pending = False
                joining = None
    return result


def read_log(root):
    path = plain(root / "output_log.txt")
    if not path.is_file():
        return Startup()
    with path.open("rb") as file:
        head = file.read(CHUNK * 2)
        if file.seek(0, 2) <= len(head):
            return parse(head.decode("utf-8", "replace").splitlines())
        file.seek(-CHUNK, 2)
        tail = file.read(CHUNK)
    first = head[:CHUNK].decode("utf-8", "replace").splitlines()[:-1]
    last = tail.decode("utf-8", "replace").splitlines()[1:]
    return parse(first + [None] + last)


def history(folder, report, counters=None):
    """Update one row per finished boot, including any later completed connections."""
    path = plain(folder / "loads.json")
    rows = read_json(path, [])
    if report.menu is None or report.start is None:
        return rows
    key = report.start.isoformat()
    old = next((r for r in rows if r["start"] == key), {})
    row = {"start": key, "menu": report.menu, "config": report.config,
           "launch": report.launch if report.launch is not None else old.get("launch"),
           "prefabs": report.stages.get(PREFABS),
           "gap": round(report.gap, 3), "joins": report.joins[-12:],
           "counters": counters or old.get("counters")}
    if row != old:
        rows = sorted([r for r in rows if r["start"] != key] + [row],
                      key=lambda r: r["start"])[-30:]
        save_json(path, rows)
    return rows


def duration(seconds):
    if seconds is None:
        return "—"
    if seconds < 59.95:
        return f"{seconds:.1f} с".replace(".", ",")
    mins, secs = divmod(round(seconds), 60)
    return f"{mins} мин {secs:02} с"


def summary(report):
    if report.menu is None:
        if report.prefabs_end and PREFABS in report.stages:
            return f"Loading Menu Prefabs занял {duration(report.stages[PREFABS])}. В журнале нет отметки о завершении загрузки меню."
        if report.config_start and not report.config_end:
            return "В журнале есть начало Bootstrap Config. Отметка завершения пока отсутствует."
        if report.start:
            return "В журнале нет отметки о завершении загрузки меню."
        return "Журнал запуска не найден. Выберите папку Rust с файлом output_log.txt."
    if not report.stages or not report.menu:
        return "В журнале есть общее время запуска без разбивки по этапам."
    name = max(report.stages, key=report.stages.get)
    share = round(100 * report.stages[name] / report.menu)
    message = f"{name} занял {duration(report.stages[name])} ({share}% загрузки)."
    if name == CONFIG and report.gap >= 5:
        message += f" Из них {duration(report.gap)} без записей. По журналу причина паузы не видна."
    return message
