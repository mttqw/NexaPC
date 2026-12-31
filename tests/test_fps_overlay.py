from unittest.mock import Mock
from io import StringIO

from modules.fps_overlay import Window, badge, origin, rows, FIELDS
from modules.performance import FrameMonitor


def test_badge_corners_and_dpi():
    rect = (-1920,20,0,1100)
    assert [origin(rect,k,94,32,16) for k in ("tl","tr","bl","br")] == [
        (-1904,36),(-110,36),(-1904,1052),(-110,1052)]
    assert origin((0,0,40,40),"tl",94,32,16) is None
    for dpi in (96,120,144,192):
        content = rows(FIELDS,dict(fps=144,ms=6.9,temp=65))
        assert ("Display","—") in content
        assert badge(content,dpi).height == round(208*dpi/96)


def test_overlay_only(tmp_path):
    monitor = FrameMonitor(12,"manual",tmp_path,Mock(),Mock(),Mock())
    monitor.overlay_only = True
    monitor.overlay.corner = "tr"
    monitor.overlay.fields = ("fps","latency")
    monitor._read(StringIO("SwapChainAddress,TimeInMs,MsBetweenPresents,MsUntilDisplayed\na,1,8,10\na,9,8,12\nb,1,20,60\n"))
    monitor.stopping.wait = Mock(side_effect=[False,True])
    hardware = Mock()
    monitor._sample_frames(Mock(poll=lambda:None),hardware)
    assert monitor.overlay.frame == dict(fps=125,ms=8,latency=11)
    hardware.sample.assert_not_called()
    monitor.update.assert_not_called()


def test_native_badge_hidden():
    window = Window()
    try:
        window.paint((0,0),badge(rows(["fps"],{"fps":120}),96))
        assert not window.u.IsWindowVisible(window.h)
        assert window.u.GetWindowLongW(window.h,-20) & 0x080800A8 == 0x080800A8
    finally:
        window.close()
