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
from uuid import uuid4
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


RESOLUTIONS = {
    "720p": (1280, 720, (4, 7, 12)),
    "1080p": (1920, 1080, (8, 12, 24)),
    "1440p": (2560, 1440, (14, 24, 40)),
    "4K": (3840, 2160, (30, 50, 85)),
}
PROFILES = {f"{name} / {fps} FPS": (w, h, fps, rate)
            for name, (w, h, rates) in RESOLUTIONS.items()
            for fps, rate in zip((30, 60, 120), rates)}
DEFAULT = "1080p / 60 FPS"

def display_white():
    """SDR white relative to scRGB's 80 nits on the primary Windows display."""
    user = ctypes.windll.user32
    n, m = ctypes.c_uint(), ctypes.c_uint()
    if not user.GetDisplayConfigBufferSizes(2, ctypes.byref(n), ctypes.byref(m)):
        # DISPLAYCONFIG_PATH_INFO and DISPLAYCONFIG_MODE_INFO, in DWORD units.
        paths = ((ctypes.c_uint * 18) * n.value)()
        modes = ((ctypes.c_uint * 16) * m.value)()
        if not user.QueryDisplayConfig(2, ctypes.byref(n), paths, ctypes.byref(m), modes, None):
            for path in paths[:n.value]:
                if path[3] >= m.value or any(modes[path[3]][7:9]):
                    continue
                # DISPLAYCONFIG_DEVICE_INFO_GET_SDR_WHITE_LEVEL
                level = (ctypes.c_uint * 6)(11, 24, *path[5:8])
                if not user.DisplayConfigGetDeviceInfo(level) and level[5] >= 1000:
                    return level[5] / 1000
    return 2.5


def hdr_lut(white):
    # swscale clamps rgbaf16le to 1.0. Decode the original binary16 words
    # in a 65536-entry lookup table before conversion to 8-bit sRGB.
    linear = "if(gte(val,32768),0,if(lt(val,1024),val/16777216,(1+mod(val,1024)/1024)*pow(2,floor(val/1024)-15)))"
    curve = (f"st(0,{linear}/{white});"
             "st(1,if(lt(ld(0),0.72),ld(0),1-0.28/(1+(ld(0)-0.72)/0.28)));"
             "65535*if(lte(ld(1),0.0031308),12.92*ld(1),1.055*pow(ld(1),1/2.4)-0.055)")
    return "lutrgb=" + ":".join(f"{c}='{curve}'" for c in "rgb") + ":a=maxval"


def hdr_source(exe, fps, snapshot=False, audio_args=()):
    video = (f"ddagrab=output_idx=0:framerate={fps}:draw_mouse={int(not snapshot)}"
             ":output_fmt=16bit:force_fmt=1,hwdownload,format=rgbaf16le")
    # Transport half floats losslessly as RGBA64 words with frame timestamps.
    return [str(exe), "-v", "error", "-nostdin", "-f", "lavfi", "-i", video, *audio_args,
            *(["-frames:v", "1"] if snapshot else []),
            "-c:v", "rawvideo", "-threads:v", "1", "-tag:v", "0x40414252", "-c:a", "pcm_s16le", "-f", "nut", "pipe:1"]


def frame_pipe():
    # A Windows default pipe is only 4 KiB. A single 1080p FP16 frame is 16 MiB.
    import _winapi
    import msvcrt
    read, write = _winapi.CreatePipe(None, 16 * 1024 * 1024)
    return (os.fdopen(msvcrt.open_osfhandle(read, os.O_RDONLY | os.O_BINARY), "rb"),
            os.fdopen(msvcrt.open_osfhandle(write, os.O_WRONLY | os.O_BINARY), "wb"))


def pcm_input(rate, channels):
    return ["-f", "s16le", "-ar", str(rate), "-ac", str(channels),
            "-probesize", "4096", "-analyzeduration", "0", "-i", "pipe:0"]


ENCODERS = {"auto": "Авто", "nvenc": "NVIDIA NVENC", "amf": "AMD AMF"}


def codec_options(encoder, fps, mbps):
    if encoder == "amf":
        options = ["-c:v", "h264_amf", "-usage", "lowlatency", "-quality",
                   "speed" if fps == 120 else "balanced", "-forced_idr", "1", "-aud", "1"]
    elif encoder == "nvenc":
        options = ["-c:v", "h264_nvenc", "-preset", "p1" if fps == 120 else "p4",
                   "-tune", "ll", "-no-scenecut", "1", "-forced-idr", "1"]
    else:
        raise ValueError(encoder)
    return options + ["-rc", "cbr", "-b:v", f"{mbps}M", "-maxrate", f"{mbps}M",
                      "-bufsize", f"{2*mbps}M", "-g", str(fps), "-bf", "0"]


def select_encoder(exe, preference, profile, stop):
    # Listing codecs only proves FFmpeg was built with support. Open a real
    # session at the selected resolution before starting desktop/audio capture.
    w, h, fps, mbps = PROFILES[profile]
    for name in (("nvenc", "amf") if preference == "auto" else (preference,)):
        if stop.is_set():
            return None
        args = [str(exe), "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                f"color=black:size={w}x{h}:rate={fps},format=nv12",
                "-frames:v", "2", *codec_options(name, fps, mbps), "-f", "null", "-"]
        try:
            result = subprocess.run(args, capture_output=True, timeout=6, creationflags=FLAGS)
        except subprocess.TimeoutExpired:
            continue
        if result.returncode == 0:
            return name
    raise RuntimeError({
        "auto": "NVENC и AMF недоступны. Проверьте драйвер и качество записи.",
        "amf": "AMD AMF недоступен. Проверьте драйвер Radeon или выберите другое качество.",
        "nvenc": "NVENC недоступен. Проверьте драйвер NVIDIA или выберите другое качество.",
    }[preference])


def capture_args(exe, rate, channels, native=True, profile=DEFAULT, hdr=False, widescreen=False,
                 encoder="nvenc"):
    width, height, fps, mbps = PROFILES[profile]
    video = f"ddagrab=output_idx=0:framerate={fps}:draw_mouse=1"
    if hdr:
        video = hdr_lut(display_white()) + ",scale=out_color_matrix=bt709,format=nv12"
    elif encoder == "amf":
        # System memory also works when the display and encoder use different adapters.
        video += ",hwdownload,format=bgra"
        if native:
            video += ",format=nv12"
    elif not native:
        video += ",hwdownload,format=bgra"
    if not native:
        if widescreen and encoder == "nvenc":
            video += f",format=nv12,hwupload_cuda,scale_cuda={width}:{height}:interp_algo=bilinear"
        else:
            video += (f",scale={width}:{height}:flags=fast_bilinear:force_original_aspect_ratio=decrease:force_divisible_by=2"
                      f",pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,format=nv12")
    return [
        str(exe), "-hide_banner", "-loglevel", "error", "-nostdin",
        *(["-f", "nut", "-probesize", "32", "-analyzeduration", "0", "-i", "pipe:0"] if hdr
          else ["-f", "lavfi", "-i", video]),
        *([] if hdr else pcm_input(rate, channels)),
        "-map", "0:v", "-map", "0:a" if hdr else "1:a", *codec_options(encoder, fps, mbps),
        *(["-vf", video, "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"] if hdr else []),
        "-r", str(fps), "-fps_mode", "cfr",
        "-force_key_frames", "expr:gte(t,n_forced*1)",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k", "-shortest",
        "-f", "segment", "-segment_time", "1", "-segment_format", "mpegts",
        "-reset_timestamps", "1", "%010d.ts",
    ]


def execute(args, cwd=None, data=None):
    result = subprocess.run(args, cwd=cwd, capture_output=True, input=data, stdin=subprocess.DEVNULL if data is None else None,
                            creationflags=FLAGS, timeout=180)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip()[-700:]
                           or f"Ошибка FFmpeg {result.returncode}")
    return result.stdout.decode("utf-8", "replace").strip()


def mp4(exe, args, output, cwd=None):
    # Inherit the destination ACL, even when the service runs elevated.
    part = output.with_name(f".nexa-{uuid4().hex}.part.mp4")
    try:
        execute([str(exe), "-v", "error", "-nostdin", *args, "-c", "copy",
                 "-movflags", "+faststart", str(part)], cwd)
        part.rename(output)
    finally:
        part.unlink(missing_ok=True)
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
        self.encoder = None
        self.seconds = 60
        self.buffered = 0

    @property
    def active(self):
        return bool(self.thread and self.thread.is_alive())

    def screenshot(self):
        plain(self.clips).mkdir(parents=True, exist_ok=True)
        output = self.clips / datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f.png")
        time.sleep(3)
        frame = subprocess.run(hdr_source(self.exe, 10, True), capture_output=True,
                               timeout=12, creationflags=FLAGS, check=True).stdout
        execute([str(self.exe), "-v", "error", "-nostdin", "-f", "nut", "-i", "pipe:0",
                 "-vf", hdr_lut(display_white()) + ",format=rgb24",
                 "-frames:v", "1", "-update", "1", str(output)], data=frame)
        return output

    def start(self, seconds, failed, profile=DEFAULT, hdr=False, encoder="auto"):
        if self.active or seconds not in (30, 60, 120):
            raise ValueError("Нельзя изменить активный буфер")
        if not self.exe.is_file():
            raise FileNotFoundError("Сначала установите FFmpeg")
        if profile not in PROFILES:
            raise ValueError(profile)
        if encoder not in ENCODERS:
            raise ValueError(encoder)
        self.preference = encoder
        self.encoder = None
        self.profile = profile
        self.hdr = hdr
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
            if shutil.disk_usage(self.clips).free < self.seconds * (PROFILES[self.profile][3] + 1) * 300_000 + 100_000_000:
                raise OSError("Недостаточно места для буфера и клипа")
            self.encoder = select_encoder(self.exe, self.preference, self.profile, self.stop_event)
            if self.stop_event.is_set():
                return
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
        screen = metrics(0), metrics(1)
        args = capture_args(self.exe, audio.rate, audio.channels,
                            screen == PROFILES[self.profile][:2], self.profile, self.hdr,
                            screen[0] * 9 == screen[1] * 16, self.encoder)
        source = None
        if self.hdr:
            cmd = hdr_source(self.exe, PROFILES[self.profile][2], audio_args=pcm_input(audio.rate, audio.channels))
            reader, writer = frame_pipe()
            with reader, writer:
                source = subprocess.Popen(cmd, cwd=ring, stdin=subprocess.PIPE, stdout=writer,
                                          stderr=log, creationflags=FLAGS)
                try:
                    proc = subprocess.Popen(args, cwd=ring, stdin=reader, stdout=subprocess.DEVNULL,
                                            stderr=log, creationflags=FLAGS)
                except Exception:
                    source.kill()
                    source.wait()
                    raise
        else:
            proc = subprocess.Popen(args, cwd=ring, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=log, creationflags=FLAGS)
        worker = threading.Thread(target=audio.feed, args=((source or proc).stdin, self.stop_event), daemon=True)
        worker.start()
        last_change = time.monotonic()
        latest = None
        try:
            while not self.stop_event.wait(0.25):
                if proc.poll() is not None or (source and source.poll() is not None) or not worker.is_alive():
                    log.seek(0)
                    detail = log.read().decode("utf-8", "replace").strip()[-650:]
                    raise RuntimeError(detail or "Запись прервана. Проверьте видеодрайвер и звук")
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
            for child in (proc, source):
                if child and child.poll() is None:
                    child.terminate()
            for child in (proc, source):
                if child:
                    try:
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait(timeout=3)
            worker.join(timeout=3)

    def save(self):
        # A press during encoder startup should save the first complete segment.
        deadline = time.monotonic() + 6
        while self.active and not self.buffered and time.monotonic() < deadline:
            if self.stop_event.wait(0.05):
                break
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
