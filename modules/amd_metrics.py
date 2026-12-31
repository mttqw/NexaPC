"""Read-only AMD Display Library telemetry. Windows x64 ADL SDK layouts."""
import ctypes as ct
import os
from pathlib import Path

Int = ct.c_int
Text = ct.c_char * 256
EDGE, GFX = 8, 19  # PMLOG_TEMPERATURE_EDGE, PMLOG_INFO_ACTIVITY_GFX


class Adapter(ct.Structure):
    _fields_ = [
        ("size", Int), ("index", Int), ("udid", Text), ("bus", Int), ("device", Int),
        ("function", Int), ("vendor", Int), ("name", Text), ("display", Text),
        ("present", Int), ("exists", Int), ("driver", Text), ("driver_ext", Text),
        ("pnp", Text), ("os_display", Int),
    ]


class MemoryInfo2(ct.Structure):
    _fields_ = [("bytes", ct.c_int64), ("kind", Text), ("bandwidth", ct.c_int64),
                ("hyper", ct.c_int64), ("invisible", ct.c_int64), ("visible", ct.c_int64)]


class Sensor(ct.Structure):
    _fields_ = [("supported", Int), ("value", Int)]


class Metrics(ct.Structure):
    _fields_ = [("size", Int), ("sensors", Sensor * 256)]


def load_driver():
    # Restrict dependency lookup to the system driver directory.
    return ct.CDLL(str(Path(os.environ["SystemRoot"]) / "System32/atiadlxx.dll"),
                   winmode=0x800)


class Radeon:
    """One ADL2 context per monitor thread. No clock, fan or power controls."""

    def __init__(self):
        self.context = ct.c_void_p()
        self.index = None
        self.total = 0
        try:
            self.api = load_driver()
            self.destroy = self.api.ADL2_Main_Control_Destroy
            self.alloc = ct.CDLL("ucrtbase.dll", winmode=0x800).malloc
            self.alloc.argtypes = [ct.c_size_t]
            self.alloc.restype = ct.c_void_p
            if self.api.ADL2_Main_Control_Create(self.alloc, 1, ct.byref(self.context)) != 0:
                self.context = ct.c_void_p()
                return
            if self.context:
                self._select()
        except (AttributeError, OSError, ct.ArgumentError):
            self.close()

    def close(self):
        if self.context:
            try:
                self.destroy(self.context)
            except (AttributeError, OSError, ct.ArgumentError):
                pass
            self.context = ct.c_void_p()
        self.index = None

    def _call(self, name, *args):
        try:
            return getattr(self.api, "ADL2_" + name)(self.context, *args) == 0
        except (AttributeError, OSError, ct.ArgumentError):
            return False

    def _select(self):
        count = Int()
        if not self._call("Adapter_NumberOfAdapters_Get", ct.byref(count)) or not 0 < count.value <= 128:
            return
        adapters = (Adapter * count.value)()
        for adapter in adapters:
            adapter.size = ct.sizeof(Adapter)
        if not self._call("Adapter_AdapterInfo_Get", adapters, ct.sizeof(adapters)):
            return
        # Some drivers report 1002 as decimal, others as the PCI vendor ID.
        for adapter in adapters:
            if adapter.vendor not in (1002, 0x1002) or not adapter.present or adapter.index < 0:
                continue
            info = MemoryInfo2()
            total = 0
            if self._call("Adapter_MemoryInfo2_Get", adapter.index, ct.byref(info)):
                total = max(0, info.bytes) / 2**20
            if self.index is None or total > self.total:
                self.index, self.total = adapter.index, total

    def sample(self):
        if self.index is None:
            return {}
        data = {}
        log = Metrics(ct.sizeof(Metrics))
        if self._call("New_QueryPMLogData_Get", self.index, ct.byref(log)):
            for key, sensor, low, high in (("temp", EDGE, 1, 150), ("gpu", GFX, 0, 100)):
                item = log.sensors[sensor]
                if item.supported and low <= item.value <= high:
                    data[key] = item.value
        # Older drivers expose only the Overdrive5 readings.
        if "temp" not in data:
            temp = (Int * 2)(8, 0)
            if self._call("Overdrive5_Temperature_Get", self.index, 0, temp) and 1000 <= temp[1] <= 150000:
                data["temp"] = round(temp[1] / 1000)
        if "gpu" not in data:
            activity = (Int * 10)(40, 0, 0, 0, -1)
            if self._call("Overdrive5_CurrentActivity_Get", self.index, activity) and 0 <= activity[4] <= 100:
                data["gpu"] = activity[4]
        used = Int(-1)
        if self.total:
            for method in ("Adapter_DedicatedVRAMUsage_Get", "Adapter_VRAMUsage_Get"):
                if self._call(method, self.index, ct.byref(used)) and 0 <= used.value <= self.total:
                    data["vram"] = round(100 * used.value / self.total)
                    data["vram_gb"] = round(used.value / 1024, 1), round(self.total / 1024, 1)
                    break
        return data
