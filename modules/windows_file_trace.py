"""Real-time Windows ETW reader for Microsoft-Windows-Kernel-File. No ETL files."""
import ctypes as c
from ctypes import wintypes as w
import struct
import threading
from uuid import UUID, uuid4

# The manifest can be inspected using Get-WinEvent -ListProvider Microsoft-Windows-Kernel-File.
PROVIDER = UUID("edd08927-9cc4-4e65-b970-c2560fb5c289").bytes_le
GUID = c.c_ubyte * 16
HANDLE = c.c_uint64
U32 = c.c_uint32
U16 = c.c_uint16
POINTER = c.c_void_p
INVALID = (1 << 64) - 1
REAL_TIME = 0x100
EVENT_RECORD = 0x10000000


def device_path(drive):
    query = c.WinDLL("kernel32", use_last_error=True).QueryDosDeviceW
    query.argtypes = (w.LPCWSTR, w.LPWSTR, U32)
    query.restype = U32
    result = c.create_unicode_buffer(32768)
    if not query(drive, result, len(result)):
        raise c.WinError(c.get_last_error())
    return result.value


class FileEvents:
    """Resolve IDs for this PID, then retain only paths from the static asset inventory."""
    def __init__(self, pid, window):
        self.pid = pid
        self.window = window
        self.handles = {}
        self.keys = {}
        self.names = {}
        self.reads_seen = 0
        root = window.root
        device = device_path(root.drive)
        for rel in window.files:
            full = str(root / rel)
            for name in (device + full[2:], full, "\\??\\" + full, "\\\\?\\" + full):
                self.names[name.casefold()] = rel

    def feed(self, pid, event, version, width, when, payload):
        if pid != self.pid or event not in (10, 11, 12, 13, 14, 15, 16):
            return
        if version not in (0, 1) or width not in (4, 8):
            raise ValueError("Неизвестный формат событий файловой системы Windows")
        pointer = "<Q" if width == 8 else "<I"
        if event in (10, 11, 12):
            if event == 12:
                offset = width if version else 2 * width
                start = 2 * width + 16 if version else 3 * width + 12
                table = self.handles
            else:
                offset, start, table = 0, width, self.keys
            identifier = struct.unpack_from(pointer, payload, offset)[0]
            table.pop(identifier, None)
            if identifier and event != 11:
                name = payload[start:].decode("utf-16-le", "replace").partition("\0")[0]
                rel = self.names.get(name.casefold())
                if rel is not None:
                    table[identifier] = rel
        elif event in (13, 14):
            handle = struct.unpack_from(pointer, payload, width if version else 2 * width)[0]
            self.handles.pop(handle, None)
        else:
            offset = 8 + (width if version else 2 * width)
            handle = struct.unpack_from(pointer, payload, offset)[0]
            key = struct.unpack_from(pointer, payload, offset + width)[0]
            size = struct.unpack_from("<I", payload, offset + 2 * width + (4 if version else 0))[0]
            self.reads_seen += int(event == 15)
            rel = self.handles.get(handle) or self.keys.get(key)
            if rel is not None:
                self.window.add(rel, when, size, write=event == 16,
                                offset=struct.unpack_from("<Q", payload)[0])


class _Wnode(c.Structure):
    _fields_ = [("size", U32), ("provider", U32), ("context", HANDLE), ("timestamp", HANDLE),
                ("guid", GUID), ("clock", U32), ("flags", U32)]


class _Properties(c.Structure):
    _fields_ = [("node", _Wnode), ("buffer_kb", U32), ("minimum", U32), ("maximum", U32),
                ("file_mb", U32), ("mode", U32), ("flush", U32), ("flags", U32),
                ("age", U32), ("buffers", U32), ("free", U32), ("lost", U32),
                ("written", U32), ("log_lost", U32), ("realtime_lost", U32),
                ("thread", POINTER), ("file_offset", U32), ("name_offset", U32),
                ("name", c.c_wchar * 128), ("file", c.c_wchar * 1024)]


class _Record(c.Structure):
    _fields_ = [("size", U16), ("header_type", U16), ("flags", U16), ("property", U16),
                ("tid", U32), ("pid", U32), ("time", HANDLE), ("provider", GUID),
                ("event", U16), ("version", c.c_uint8), ("descriptor_tail", c.c_byte * 13),
                ("cpu", HANDLE), ("activity", GUID), ("context", U32), ("extended_count", U16),
                ("length", U16), ("extended", POINTER), ("data", POINTER), ("user", POINTER)]


_CALLBACK = c.WINFUNCTYPE(None, c.POINTER(_Record))


class _Logfile(c.Structure):
    # EVENT_TRACE_LOGFILEW on x64. The legacy EVENT_TRACE and TRACE_LOGFILE_HEADER
    # are output-only. Keep their alignment without dereferencing obsolete fields.
    _fields_ = [("file", w.LPWSTR), ("name", w.LPWSTR), ("current", HANDLE), ("buffers", U32),
                ("mode", U32), ("legacy", HANDLE * 11), ("header", HANDLE * 35),
                ("on_buffer", POINTER), ("buffer_size", U32), ("filled", U32), ("lost", U32),
                ("callback", _CALLBACK), ("kernel", U32), ("context", POINTER)]


def _api():
    if (c.sizeof(POINTER) != 8 or c.sizeof(_Logfile) != 448 or _Logfile.callback.offset != 424
            or _Record.data.offset != 96 or _Properties.name.offset != 120):
        raise RuntimeError("Для сбора событий требуется 64-разрядный Python для Windows.")
    api = c.WinDLL("advapi32", use_last_error=True)
    signatures = {
        "StartTraceW": [c.POINTER(HANDLE), w.LPCWSTR, c.POINTER(_Properties)],
        "EnableTraceEx2": [HANDLE, c.POINTER(GUID), U32, c.c_uint8, HANDLE, HANDLE, U32, POINTER],
        "ControlTraceW": [HANDLE, w.LPCWSTR, c.POINTER(_Properties), U32],
        "OpenTraceW": [c.POINTER(_Logfile)],
        "ProcessTrace": [c.POINTER(HANDLE), U32, POINTER, POINTER],
        "CloseTrace": [HANDLE],
    }
    for name, args in signatures.items():
        fn = getattr(api, name)
        fn.argtypes = args
        fn.restype = HANDLE if name == "OpenTraceW" else U32
    return api


def _check(code):
    if code == 5:
        raise PermissionError("Для записи чтений Windows нужны права администратора. Используйте start.bat.")
    if code:
        raise c.WinError(code)


class FileTrace:
    """Stop only the private named session started here and drain its final buffers."""
    def __init__(self, pid, window):
        self.events = FileEvents(pid, window)
        self.api = _api()
        self.name = "NexaPC-Rust-" + uuid4().hex
        self.props = _Properties()
        self.props.node.size = c.sizeof(self.props)
        self.props.node.flags = 0x20000  # WNODE_FLAG_TRACED_GUID
        self.props.node.clock = 1  # QPC, translated by ProcessTrace to UTC FILETIME.
        self.props.name_offset = _Properties.name.offset
        self.props.buffer_kb = 128
        self.props.minimum, self.props.maximum = 32, 128
        self.props.mode, self.props.flush = REAL_TIME, 1
        self.session = HANDLE()
        self.log = _Logfile()
        self.log.name = self.name
        self.log.mode = REAL_TIME | EVENT_RECORD
        self.log.callback = _CALLBACK(self._consume)
        self.handle = HANDLE(INVALID)
        self.worker = None
        self.failure = None
        self.stopped = False

    def _consume(self, record):
        try:
            item = record.contents
            # Do not copy paths or event data from other processes.
            if (item.pid != self.events.pid or not 10 <= item.event <= 16 or self.failure
                    or bytes(item.provider) != PROVIDER or not item.data):
                return
            width = 4 if item.flags & 0x20 else 8
            self.events.feed(item.pid, item.event, item.version, width, item.time,
                             c.string_at(item.data, item.length))
        except Exception as exc:
            self.failure = exc

    def _process(self):
        try:
            _check(self.api.ProcessTrace(c.byref(self.handle), 1, None, None))
            if not self.stopped:
                raise RuntimeError("Сеанс чтений Windows прерван")
        except Exception as exc:
            self.failure = exc

    def __enter__(self):
        _check(self.api.StartTraceW(c.byref(self.session), self.name, c.byref(self.props)))
        try:
            self.handle = HANDLE(self.api.OpenTraceW(c.byref(self.log)))
            if self.handle.value == INVALID:
                raise c.WinError(c.get_last_error())
            self.worker = threading.Thread(target=self._process, name="NexaRustEvents", daemon=True)
            self.worker.start()
            guid = GUID.from_buffer_copy(PROVIDER)
            # File names, open/close, read and write. No stacks, memory or file contents.
            _check(self.api.EnableTraceEx2(self.session, c.byref(guid), 1, 5, 0x3B0, 0, 5000, None))
            self.check()
            return self
        except BaseException:
            self.stop()
            raise

    def check(self):
        if self.failure:
            raise self.failure

    def stop(self):
        if self.stopped:
            return
        self.stopped = True
        code = self.api.ControlTraceW(self.session, None, c.byref(self.props), 1)
        try:
            if self.worker and self.worker.is_alive() and not code:
                self.worker.join(8)
        finally:
            if self.handle.value != INVALID:
                self.api.CloseTrace(self.handle)
        _check(code)
        if self.worker and self.worker.is_alive():
            raise RuntimeError("Не удалось дочитать события Windows. Повторите замер.")
        if self.props.lost or self.props.realtime_lost:
            raise RuntimeError("Windows потеряла часть событий. Закройте фоновые загрузки и повторите замер.")

    def __exit__(self, kind, value, tb):
        self.stop()
        if kind is None:
            self.check()
