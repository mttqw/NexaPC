"""Direct3D desktop capture, WASAPI loopback and a disk-bounded replay window."""
import ctypes
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

from .common import BIN, ROOT, plain, sha

ARCHIVE = "ffmpeg-9.1-essentials_build"
URL = f"https://www.gyan.dev/ffmpeg/builds/packages/{ARCHIVE}.zip"
SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
CACHE = ROOT / ".work" / "ffmpeg.zip"
CLIPS = Path(r"F:\GameClips")
FLAGS = subprocess.CREATE_NO_WINDOW


def install(progress, folder=BIN, cache=CACHE):
    plain(folder).mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        local = Path(tmp) / "build.zip"
        if cache.is_file() and sha(cache) == SHA256:
            progress(0.75)
            local = cache
        else:
            with urllib.request.urlopen(URL, timeout=30) as response, local.open("xb") as file:
                size = int(response.headers.get("Content-Length", 120_000_000))
                while chunk := response.read(512 * 1024):
                    file.write(chunk)
                    if file.tell() > 200 * 1024**2:
                        raise OSError("Сборка превышает допустимый размер")
                    progress(min(0.75, file.tell() / max(1, size) * 0.75))
            if sha(local) != SHA256:
                raise ValueError("Контрольная сумма FFmpeg не совпала")
        with zipfile.ZipFile(local) as z:
            for i, name in enumerate(("ffprobe.exe", "ffmpeg.exe")):
                dest = Path(tmp) / name
                with z.open(f"{ARCHIVE}/bin/{name}") as inp, dest.open("xb") as out:
                    shutil.copyfileobj(inp, out)
                dest.replace(folder / name)
                progress(0.875 + 0.125 * i)


def capture_args(exe, rate, channels, native=True):
    video = "ddagrab=output_idx=0:framerate=60:draw_mouse=1"
    if not native:
        video += (",hwdownload,format=bgra,scale=1920:1080:force_original_aspect_ratio=decrease"
                  ",pad=1920:1080:(ow-iw)/2:(oh-ih)/2,format=nv12")
    return [
        str(exe), "-hide_banner", "-loglevel", "error", "-nostdin",
        "-f", "lavfi", "-i", video,
        "-f", "s16le", "-ar", str(rate),
        "-ac", str(channels), "-probesize", "4096", "-analyzeduration", "0", "-i", "pipe:0",
        "-map", "0:v", "-map", "1:a", "-c:v", "h264_nvenc", "-preset", "p4",
        "-tune", "ll", "-rc", "cbr", "-b:v", "12M", "-maxrate", "12M", "-bufsize", "24M",
        "-r", "60", "-fps_mode", "cfr", "-g", "60", "-bf", "0", "-no-scenecut", "1",
        "-force_key_frames", "expr:gte(t,n_forced*1)", "-forced-idr", "1",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k", "-shortest",
        "-f", "segment", "-segment_time", "1", "-segment_format", "mpegts",
        "-reset_timestamps", "1", "%010d.ts",
    ]


def execute(args, cwd=None):
    result = subprocess.run(args, cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL,
                            creationflags=FLAGS, timeout=180)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip()[-700:]
                           or f"Ошибка FFmpeg {result.returncode}")
    return result.stdout.decode("utf-8", "replace").strip()


def mp4(exe, args, output, cwd=None):
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        part = Path(tmp) / "video.mp4"
        execute([str(exe), "-v", "error", "-nostdin", *args, "-c", "copy",
                 "-movflags", "+faststart", str(part)], cwd)
        part.rename(output)
    return output


def duration(clip, folder=BIN):
    return float(execute([str(folder / "ffprobe.exe"), "-v", "error", "-show_entries",
                          "format=duration", "-of", "csv=p=0", str(plain(clip))]))


def trim(clip, start, end, folder=BIN):
    length = duration(clip, folder)
    if not 0 <= start < end <= length + 0.05:
        raise ValueError(f"Выберите интервал от 0 до {length:.2f} с")
    out = clip.with_name(f"{clip.stem}_trim_{datetime.now():%H%M%S_%f}.mp4")
    return mp4(folder / "ffmpeg.exe",
               ["-ss", str(start), "-i", str(clip), "-t", str(end - start),
                "-avoid_negative_ts", "make_zero"], out)


class Loopback:
    """Emit time-paced PCM even when Windows stops delivering silent samples."""
    def __init__(self):
        import pyaudiowpatch as pa
        self.audio = pa.PyAudio()
        self.chunks = queue.Queue(maxsize=40)

        def collect(data, count, timing, status):
            try:
                self.chunks.put_nowait(data)
            except queue.Full:
                pass
            return None, pa.paContinue

        try:
            device = self.audio.get_default_wasapi_loopback()
            self.rate = int(device["defaultSampleRate"])
            self.channels = int(device["maxInputChannels"])
            self.frames = self.rate // 50
            self.stream = self.audio.open(
                format=pa.paInt16, channels=self.channels, rate=self.rate, input=True,
                input_device_index=device["index"], frames_per_buffer=self.frames,
                stream_callback=collect,
            )
        except Exception as error:
            self.audio.terminate()
            raise RuntimeError(f"Недоступен системный звук WASAPI: {error}") from error

    def feed(self, pipe, stop):
        deadline = time.monotonic()
        stride = self.frames * self.channels * 2
        pending = bytearray()
        try:
            while not stop.is_set():
                deadline += self.frames / self.rate
                while len(pending) < stride:
                    try:
                        pending.extend(self.chunks.get(timeout=max(0, deadline - time.monotonic())))
                    except queue.Empty:
                        break
                pipe.write(pending[:stride].ljust(stride, b"\0"))
                del pending[:stride]
                stop.wait(max(0, deadline - time.monotonic()))
        except (OSError, ValueError):
            pass
        finally:
            try:
                pipe.close()
            except OSError:
                pass

    def close(self):
        self.stream.close()
        self.audio.terminate()


class Replay:
    def __init__(self, clips=CLIPS, folder=BIN):
        self.clips = clips
        self.exe = folder / "ffmpeg.exe"
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread = None
        self.ring = None
        self.seconds = 60
        self.buffered = 0

    @property
    def active(self):
        return bool(self.thread and self.thread.is_alive())

    def start(self, seconds, failed):
        if self.active or seconds not in (30, 60, 120):
            raise ValueError("Нельзя изменить активный буфер")
        if not self.exe.is_file():
            raise FileNotFoundError("Сначала установите FFmpeg")
        self.seconds = seconds
        self.buffered = 0
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._capture, args=(failed,),
                                       name="NexaReplay", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=15)
            if self.active:
                raise RuntimeError("Не удалось остановить запись. Повторите попытку")

    def _capture(self, failed):
        try:
            plain(self.clips).mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.clips).free < self.seconds * 4_000_000 + 100_000_000:
                raise OSError("Недостаточно места для буфера и клипа")
            with tempfile.TemporaryDirectory(dir=self.clips, prefix=".nexa-ring-") as tmp:
                ring = Path(tmp)
                audio = Loopback()
                try:
                    with (ring / "record.log").open("w+b") as log:
                        self._record(ring, audio, log)
                finally:
                    with self.lock:
                        self.ring = None
                        self.buffered = 0
                    audio.close()
        except Exception as error:
            if not self.stop_event.is_set():
                failed(str(error))
        finally:
            self.stop_event.set()

    def _record(self, ring, audio, log):
        metrics = ctypes.windll.user32.GetSystemMetrics
        args = capture_args(self.exe, audio.rate, audio.channels,
                            (metrics(0), metrics(1)) == (1920, 1080))
        proc = subprocess.Popen(args, cwd=ring, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=log, creationflags=FLAGS)
        worker = threading.Thread(target=audio.feed, args=(proc.stdin, self.stop_event), daemon=True)
        worker.start()
        last_change = time.monotonic()
        latest = None
        try:
            while not self.stop_event.wait(0.25):
                if proc.poll() is not None or not worker.is_alive():
                    log.seek(0)
                    detail = log.read().decode("utf-8", "replace").strip()[-650:]
                    raise RuntimeError(detail or "Запись прервана. Проверьте драйвер NVIDIA и звук")
                with self.lock:
                    self.ring = ring
                    segments = sorted(ring.glob("*.ts"))
                    for file in segments[:-(self.seconds + 1)]:
                        file.unlink(missing_ok=True)
                    self.buffered = min(self.seconds, max(len(segments) - 1, 0))
                if segments and segments[-1] != latest:
                    latest = segments[-1]
                    last_change = time.monotonic()
                if time.monotonic() - last_change > 15:
                    raise RuntimeError("Нет видеосигнала. Проверьте доступность рабочего стола")
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
            worker.join(timeout=3)

    def save(self):
        with tempfile.TemporaryDirectory(dir=self.clips, prefix=".nexa-save-") as tmp:
            stage = Path(tmp)
            with self.lock:
                if not self.ring:
                    raise ValueError("Буфер ещё не запущен")
                files = sorted(self.ring.glob("*.ts"))[:-1][-self.seconds:]
                if not files:
                    raise ValueError("Буфер наполняется. Подождите пару секунд")
                for file in files:
                    try:
                        os.link(file, stage / file.name)
                    except OSError:
                        shutil.copyfile(file, stage / file.name)
            listing = "".join(f"file '{file.name}'\n" for file in files)
            (stage / "list.txt").write_text(listing, encoding="ascii")
            dest = self.clips / f"{datetime.now():%Y-%m-%d_%H-%M-%S_%f}.mp4"
            return mp4(self.exe, ["-f", "concat", "-safe", "1", "-i", "list.txt",
                                  "-bsf:a", "aac_adtstoasc"], dest, stage)
