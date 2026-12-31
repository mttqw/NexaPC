"""Frame times from PresentMon and read-only OS/GPU telemetry."""
import csv
import math
import os
import statistics
import subprocess
import threading
import time
import uuid
from collections import Counter, defaultdict, deque
from datetime import datetime
from pathlib import Path

import psutil

from .fps_overlay import Overlay
from .common import BIN, read_json, save_json, sha

PRESENTMON = BIN / "PresentMon.exe"
DIGEST = "364e5d98d4d134bd54dd25c22ed2ca2f4883f8bc3ed6502bee0c151e3436d30c"
FLAGS = subprocess.CREATE_NO_WINDOW


MISSING = "Для мониторинга FPS нужен PresentMon. Откройте раздел «Оверлей» для установки."


def presentmon_ready():
    try:
        return PRESENTMON.is_file() and sha(PRESENTMON) == DIGEST
    except OSError:
        return False


def install_presentmon(progress):
    from .common import plain
    from .updates import download
    path = plain(PRESENTMON)
    if presentmon_ready():
        return
    path.parent.mkdir(exist_ok=True, parents=True)
    info = dict(url="https://github.com/GameTechDev/PresentMon/releases/download/v2.3.1/PresentMon-2.3.1-x64.exe",
                size=421312, digest=DIGEST)
    try:
        staged = download(info, path.parent, progress)
    except (ValueError, OSError) as exc:
        raise RuntimeError("Не удалось скачать или проверить PresentMon. Повторите установку.") from exc
    try:
        staged.replace(plain(path))
    finally:
        staged.unlink(missing_ok=True)


def frame_stats(samples):
    values = sorted(x for x in samples if math.isfinite(x) and x > 0)
    if not values:
        return {}
    worst = values[-math.ceil(len(values) / 100):]
    average = statistics.fmean(values)
    return {"fps": round(1000 / average, 1), "low": round(1000 / statistics.fmean(worst), 1),
            "ms": round(average, 2), "stalls": sum(v >= 50 for v in values), "frames": len(values)}


def _nvidia_stats():
    nvidia = Path(os.environ["SystemRoot"]) / "System32/nvidia-smi.exe"
    try:
        result = subprocess.run([str(nvidia), "--id=0",
                                 "--query-gpu=temperature.gpu,utilization.gpu,memory.used,memory.total",
                                 "--format=csv,noheader,nounits"], capture_output=True, text=True,
                                timeout=3, check=True, creationflags=FLAGS)
        temp, load, used, total = map(float, result.stdout.strip().split(","))
        return {"temp": round(temp), "gpu": round(load), "vram": round(used / total * 100),
                "vram_gb": (round(used / 1024, 1), round(total / 1024, 1))}
    except (OSError, subprocess.SubprocessError, ValueError, ZeroDivisionError):
        return {}


def gpu_stats():
    hardware = Hardware()
    try:
        return hardware.gpu()
    finally:
        hardware.close()


class Hardware:
    def __init__(self):
        self.last = None
        self.radeon = None
        self.nvidia_seen = False

    def gpu(self):
        # Never mix readings from different adapters in one session.
        if self.radeon is not None and self.radeon.index is not None:
            return self.radeon.sample()
        sample = _nvidia_stats()
        if sample:
            self.nvidia_seen = True
        if not self.nvidia_seen and self.radeon is None:
            from .amd_metrics import Radeon
            self.radeon = Radeon()
            return self.radeon.sample()
        return sample

    def close(self):
        if self.radeon is not None:
            self.radeon.close()
            self.radeon = None

    def sample(self):
        now = time.monotonic()
        ram = psutil.virtual_memory()
        data = {"cpu": round(max(psutil.cpu_percent(percpu=True), default=0)),
                "ram": round(ram.percent), "ram_gb": (round((ram.total - ram.available) / 2**30, 1),
                                                     round(ram.total / 2**30, 1))}
        try:
            disk = psutil.disk_io_counters()
            if disk:
                if self.last:
                    previous, at = self.last
                    count = disk.read_count - previous.read_count
                    data["read"] = round((disk.read_bytes - previous.read_bytes) / max(now-at, .01) / 2**20, 1)
                    if count > 0:
                        data["disk_ms"] = round((disk.read_time - previous.read_time) / count, 1)
                self.last = disk, now
        except OSError:
            pass
        return data | self.gpu()


# These are concurrent readings for the whole PC, not proof of the cause.
SIGNALS = (
    ("ram", 90, "ОЗУ ≥ 90%", "Проверьте расход ОЗУ в мониторе процессов перед следующей игрой."),
    ("vram", 95, "видеопамять ≥ 95%", "Сравните расход видеопамяти с открытым браузером и без него."),
    ("gpu", 95, "GPU ≥ 95%", "Проверьте, совпадают ли просадки с записью клипов или работой оверлеев."),
    ("cpu", 95, "ядро CPU ≥ 95%", "Проверьте фоновые процессы и сравните ту же сцену с повышенным приоритетом."),
    ("disk_ms", 20, "чтение диска ≥ 20 мс", "Проверьте фоновые загрузки и сравните повторный вход на ту же карту."),
)


def signals(sample):
    for key, limit, label, tip in SIGNALS:
        if key == "disk_ms" and sample.get("read", 0) < 1:
            continue
        if sample.get(key, 0) >= limit:
            yield label, tip


def timeline(values):
    """Count completed frames and mark long frames on a fixed 30-second axis."""
    fps, stalls = [0] * 30, [0] * 30
    elapsed = worst = at = 0
    for ms in values:
        if ms > worst:
            worst, at = ms, elapsed
        if ms >= 50:
            stalls[min(29, int(elapsed // 1000))] += 1
        elapsed += ms
        if elapsed <= 30_000:
            fps[max(0, math.ceil(elapsed / 1000) - 1)] += 1
        if elapsed >= 30_000:
            break
    return {"fps": fps, "stalls": stalls, "worst": round(worst, 1), "at": round(at / 1000, 2)}


def next_check(samples):
    hits = Counter(tip for s in samples if s.get("stalls") for _, tip in signals(s))
    if hits:
        return hits.most_common(1)[0][0]
    if any(s.get("stalls") for s in samples):
        return "Повторите замер в игре без переходов в меню и сворачивания окна."
    return ""


def comparison(history, index):
    """Compare to the nearest earlier opposite mode. Always report boost minus off."""
    current = history[index]
    mode = current.get("mode")
    if mode not in {"boost", "priority", "off"}:
        return None
    for previous in reversed(history[:index]):
        other = previous.get("mode")
        if mode == "off" and other in {"boost", "priority"}:
            on, off = previous, current
        elif mode in {"boost", "priority"} and other == "off":
            on, off = current, previous
        else:
            continue
        return {"mode": on["mode"], "date": previous["date"],
                **{key: round(on[key] - off[key], 1) for key in ("fps", "low", "stalls")}}
    return None


def diagnosis(samples):
    """Correlate long frames with machine-wide load; do not infer causation."""
    if not samples:
        return "Для диагностики нужны кадры игры и данные датчиков."
    slow = [s for s in samples if s.get("stalls", 0)]
    counts = Counter(label for s in slow or samples for label, _ in signals(s))
    prefix = "В интервалах с кадрами ≥ 50 мс" if slow else "За время замера"
    if not counts:
        return ("Есть кадры ≥ 50 мс. По датчикам причина неясна." if slow
                else "Кадров дольше 50 мс и пиков нагрузки не обнаружено.")
    return prefix + " — " + ", ".join(k for k, _ in counts.most_common(3)) + "."


def record_sample(folder, kind, values, sensors, mode=None):
    path = folder / kind / "measurements.json"
    result = frame_stats(values)
    if len(values) < 30 or sum(values) < 25_000:
        raise RuntimeError("Недостаточно кадров. Повторите замер в активной игре.")
    result.update(date=datetime.now().isoformat(timespec="seconds"), diagnosis=diagnosis(sensors),
                  mode=mode, timeline=timeline(values), tip=next_check(sensors))
    history = read_json(path, [])
    save_json(path, (history + [result])[-20:])
    return result


def parse_frame(row):
    try:
        ms = float(row["MsBetweenPresents"])
        timestamp = float(row["TimeInMs"])
        if math.isfinite(ms) and ms > 0 and math.isfinite(timestamp):
            return row["SwapChainAddress"], timestamp, ms
    except (KeyError, ValueError, TypeError):
        pass
    return None


class FrameMonitor:
    """A session follows a single PID. Only this session is stopped on exit."""
    def __init__(self, pid, kind, folder, update, saved, failed, *, mode=lambda: (None, 0)):
        self.overlay = Overlay(pid)
        self.overlay_only = False
        self.finished = None
        self.mode = mode
        self.pid, self.kind, self.folder = pid, kind, folder
        self.update, self.saved, self.failed = update, saved, failed
        self.session = "NexaPC-" + uuid.uuid4().hex
        self.stopping = threading.Event()
        self.measure = threading.Event()
        self.delays = deque(maxlen=20000)
        self.frames = deque(maxlen=20000)
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.run, daemon=True, name="Nexa-PresentMon")

    def start(self):
        self.thread.start()

    def close(self):
        self.stopping.set()
        self.overlay.close()
        if self.thread.is_alive():
            self.thread.join(timeout=10)

    def _read(self, stream):
        for row in csv.DictReader(stream):
            if self.stopping.is_set():
                break
            frame = parse_frame(row)
            if frame:
                with self.lock:
                    self.frames.append(frame)
                    if "latency" in self.overlay.fields:
                        try:
                            delay = float(row.get("DisplayLatency", row.get("MsUntilDisplayed")))
                            if math.isfinite(delay) and delay >= 0:
                                self.delays.append((frame[0], delay))
                        except (TypeError, ValueError):
                            pass

    def run(self):
        try:
            if not presentmon_ready():
                raise RuntimeError(MISSING)
            self._capture()
        except Exception as exc:
            if not self.stopping.is_set():
                self.failed(str(exc))
        finally:
            self.overlay.close()
            if self.finished:
                self.finished()

    def _capture(self):
        args = [str(PRESENTMON), "--process_id", str(self.pid), "--output_stdout",
                "--v1_metrics", "--no_track_gpu", "--no_console_stats", "--no_track_input", "--terminate_on_proc_exit",
                "--session_name", self.session]
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                errors="replace", creationflags=FLAGS)
        reader = threading.Thread(target=self._read, args=(proc.stdout,), daemon=True)
        reader.start()
        try:
            self._sample(proc)
        finally:
            if proc.poll() is None:
                try:
                    subprocess.run([str(PRESENTMON), "--session_name", self.session,
                                    "--terminate_existing_session"], timeout=3,
                                   creationflags=FLAGS, capture_output=True)
                    proc.wait(timeout=2)
                except (subprocess.SubprocessError, OSError):
                    proc.terminate()
                    proc.wait(timeout=2)
            reader.join(timeout=1)
            proc.stdout.close()
            proc.stderr.close()

    def _sample(self, proc):
        hardware = Hardware()
        try:
            self._sample_frames(proc, hardware)
        finally:
            hardware.close()

    def _sample_frames(self, proc, hardware):
        chain = snapshot = None
        values, sensors = [], []
        last_frame = time.monotonic()
        last_mode = self.mode()
        while not self.stopping.wait(1):
            if proc.poll() is not None:
                if proc.returncode or psutil.pid_exists(self.pid):
                    raise RuntimeError(proc.stderr.read()[-400:] or "Ошибка PresentMon")
                return
            with self.lock:
                batch = list(self.frames)
                self.frames.clear()
                delays = list(self.delays)
                self.delays.clear()
            groups = defaultdict(list)
            for address, timestamp, ms in batch:
                groups[address].append((timestamp, ms))
            if self.overlay.corner:
                dominant = max(groups, key=lambda k: len(groups[k]), default=None)
                points = groups.get(dominant, [])
                total = sum(ms for _, ms in points)
                frame = {}
                if total:
                    frame = dict(fps=round(1000*len(points)/total), ms=round(total/len(points), 1))
                    displayed = [ms for address, ms in delays if address == dominant]
                    if displayed:
                        frame["latency"] = round(statistics.fmean(displayed), 1)
                self.overlay.frame = frame
            if self.overlay_only and not self.measure.is_set():
                last_frame = time.monotonic()
                continue
            sample = hardware.sample()
            prior, last_mode = last_mode, self.mode()
            if groups:
                last_frame = time.monotonic()
                active = max(groups, key=lambda k: len(groups[k]))
                points = groups[active]
                sample.update(frame_stats([ms for _, ms in points]))
                if self.measure.is_set():
                    if chain != active:
                        values.clear()
                        sensors.clear()
                        chain = active
                    current = last_mode if prior == last_mode else ("mixed", None)
                    if not values:
                        points = points[1:]
                        snapshot = current
                    elif current != snapshot:
                        snapshot = ("mixed", None)
                    batch_ms = []
                    elapsed = sum(values)
                    for _, ms in points:
                        batch_ms.append(ms)
                        elapsed += ms
                        if elapsed >= 30_000:
                            break
                    values.extend(batch_ms)
                    if batch_ms:
                        sensors.append(sample | {"stalls": sum(ms >= 50 for ms in batch_ms)})
                    seconds = elapsed / 1000
                    sample["seconds"] = min(30, int(seconds))
                    if seconds >= 30:
                        result = record_sample(self.folder, self.kind, values, sensors, snapshot[0])
                        self.measure.clear()
                        self.saved(result)
                        values.clear()
                        sensors.clear()
            elif time.monotonic() - last_frame > 20:
                raise RuntimeError("Нет кадров PresentMon. Откройте игру и повторите замер.")
            self.update(sample)
