"""ADL driver contract tests, without games or physical Radeon hardware."""
import ctypes as ct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from modules import amd_metrics as amd, performance as perf


class Driver:
    destroyed = 0
    temperature = 62
    load = 93
    usage = 4096
    legacy = False

    def ADL2_Main_Control_Create(self, allocator, connected, output):
        output._obj.value = 0x123456789
        return 0

    def ADL2_Main_Control_Destroy(self, ctx):
        assert ctx.value == 0x123456789
        self.destroyed += 1
        return 0

    def ADL2_Adapter_NumberOfAdapters_Get(self, ctx, output):
        output._obj.value = 3
        return 0

    def ADL2_Adapter_AdapterInfo_Get(self, ctx, rows, size):
        assert size == 3 * 1572
        for row, vendor, index in zip(rows, (1002, 0x1002, 0x10de), (2, 7, 9)):
            row.present, row.vendor, row.index = 1, vendor, index
        return 0

    def ADL2_Adapter_MemoryInfo2_Get(self, ctx, index, out):
        out._obj.bytes = {2: 512, 7: 8192}[index] * 2**20
        return 0

    def ADL2_New_QueryPMLogData_Get(self, ctx, index, out):
        assert index == 7 and out._obj.size == 2052
        if self.legacy:
            return -1
        out._obj.sensors[8] = amd.Sensor(1, self.temperature)
        out._obj.sensors[19] = amd.Sensor(1, self.load)
        return 0

    def ADL2_Adapter_DedicatedVRAMUsage_Get(self, ctx, index, out):
        assert index == 7
        out._obj.value = self.usage
        return 0


@pytest.fixture
def driver(monkeypatch):
    fake = Driver()
    monkeypatch.setattr(amd, "load_driver", lambda: fake)
    monkeypatch.setattr(perf, "_nvidia_stats", lambda: {})
    return fake


def test_primary_discrete_and_cleanup(driver):
    assert ct.sizeof(amd.MemoryInfo2) == 296
    hw = perf.Hardware()
    assert hw.gpu() == dict(temp=62, gpu=93, vram=50, vram_gb=(4, 8))
    driver.load, driver.usage = 0, 0
    assert hw.gpu() == dict(temp=62, gpu=0, vram=0, vram_gb=(0, 8))
    hw.close()
    hw.close()
    assert driver.destroyed == 1


def test_unsupported_or_invalid_readings(driver):
    driver.load, driver.usage = -1, 10000
    assert perf.gpu_stats() == {"temp": 62}
    driver.temperature, driver.load = 65535, 100
    assert perf.gpu_stats() == {"gpu": 100}


def test_legacy_driver(driver):
    driver.legacy = True
    def temp(ctx, index, controller, fields):
        fields[1] = 58000
        return 0
    def load(ctx, index, fields):
        fields[4] = 27
        return 0
    driver.ADL2_Overdrive5_Temperature_Get = temp
    driver.ADL2_Overdrive5_CurrentActivity_Get = load
    driver.ADL2_Adapter_VRAMUsage_Get = driver.ADL2_Adapter_DedicatedVRAMUsage_Get
    driver.ADL2_Adapter_DedicatedVRAMUsage_Get = lambda *args: -1
    assert perf.gpu_stats() == dict(temp=58, gpu=27, vram=50, vram_gb=(4, 8))


def test_nvidia_preferred_even_after_temporary_error(monkeypatch):
    load = Mock(side_effect=AssertionError("should not initialize AMD"))
    monkeypatch.setattr(amd, "load_driver", load)
    run = Mock(side_effect=[SimpleNamespace(stdout="47, 35, 1536, 6144"), OSError(), SimpleNamespace(stdout="48, 44, 3072, 6144")])
    monkeypatch.setattr(perf.subprocess, "run", run)
    hw = perf.Hardware()
    assert hw.gpu() == dict(temp=47, gpu=35, vram=25, vram_gb=(1.5, 6))
    assert hw.gpu() == {}
    assert hw.gpu()["gpu"] == 44
    load.assert_not_called()


def test_missing_driver(monkeypatch):
    monkeypatch.setattr(perf, "_nvidia_stats", lambda: {})
    loader = Mock(side_effect=OSError())
    monkeypatch.setattr(amd, "load_driver", loader)
    hw = perf.Hardware()
    assert hw.gpu() == hw.gpu() == {}
    loader.assert_called_once()


def test_session_releases_context_on_monitor_error(driver, monkeypatch):
    def fail(proc, hw):
        assert hw.gpu()["temp"] == 62
        raise RuntimeError("stopped")
    with pytest.raises(RuntimeError, match="stopped"):
        perf.FrameMonitor._sample(SimpleNamespace(_sample_frames=fail), None)
    assert driver.destroyed == 1
