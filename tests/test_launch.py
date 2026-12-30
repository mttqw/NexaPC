import json
import shutil
import subprocess
import sys
import time
from unittest.mock import Mock

import pytest

import main
import theme
from modules.common import ROOT
from modules.tray_hotkeys import Tray


def test_launch_request_is_quoted_and_only_once(tmp_path, monkeypatch):
    api = Mock()
    api.shell32.IsUserAnAdmin.return_value = False
    api.shell32.ShellExecuteW.return_value = 42
    monkeypatch.setattr(main.ctypes, "windll", api)
    monkeypatch.setattr(main, "HERE", tmp_path / "Папка с пробелами")
    monkeypatch.setattr(sys, "argv", ["main.py"])
    main.main()
    _, verb, exe, args, folder, show = api.shell32.ShellExecuteW.call_args.args
    assert verb == "runas" and exe == sys.executable
    assert '"'+str(main.HERE / "main.py")+'"' in args
    assert "--elevated" in args and folder == str(main.HERE) and show == 1
    sys.argv.append("--elevated")
    main.main()
    api.shell32.ShellExecuteW.assert_called_once()
    api.user32.MessageBoxW.assert_called_once()


@pytest.mark.parametrize("tray", [False, True])
def test_second_instance_requests_window_only_for_manual_start(monkeypatch, tray):
    api, kernel = Mock(), Mock()
    api.shell32.IsUserAnAdmin.return_value = True
    kernel.CreateEventW.return_value = 23
    kernel.CreateMutexW.return_value = 24
    monkeypatch.setattr(main.ctypes, "windll", api)
    monkeypatch.setattr(main.ctypes, "WinDLL", Mock(return_value=kernel))
    monkeypatch.setattr(main.ctypes, "get_last_error", lambda: 183)
    monkeypatch.setattr(sys, "argv", ["main.py", "--tray" if tray else "--elevated"])
    main.main()
    if tray:
        kernel.SetEvent.assert_not_called()
    else:
        kernel.SetEvent.assert_called_once_with(23)
    assert kernel.CloseHandle.call_count == 2


def test_invalid_display_dpi_retains_last_scale(monkeypatch):
    import app_ui
    window = object()
    tracker = Mock(window_dpi_scaling_dict={window: 1.25})
    monkeypatch.setattr(app_ui, "_read_dpi", lambda w: 0)
    assert app_ui._safe_dpi(tracker, window) == 1.25
    assert app_ui._safe_dpi(tracker, object()) == 1.0


@pytest.mark.ui
def test_manual_launch_and_second_open(tmp_path):
    script = """
import ctypes
from pathlib import Path
from app_ui import App
from main import watch_open_requests
app = App(Path.cwd(), isolated=True)
app.update()
bindings = app.bind("<Map>")
kernel = ctypes.WinDLL('kernel32', use_last_error=True)
kernel.CreateEventW.restype = ctypes.c_void_p
event = ctypes.c_void_p(kernel.CreateEventW(None, False, False, None))
assert event.value
states = []
def inspect():
    states.append((app.state(), app.winfo_viewable()))
    app.withdraw()
    kernel.SetEvent(event)
    watch_open_requests(app, kernel, event)
    app.after(400, finish)
def finish():
    states.append((app.state(), app.winfo_viewable()))
    states.append(app.bind("<Map>") == bindings)
    app.destroy()
app.after(800, inspect)
app.after(9000, app.destroy)
app.mainloop()
kernel.CloseHandle(event)
assert states == [('normal', 1), ('normal', 1), True], states
"""
    subprocess.run([sys.executable, "-E", "-s", "-c",
                    f"import sys; sys.path.insert(0, {str(ROOT)!r})\n" + script],
                   cwd=tmp_path, timeout=35, check=True)


def test_tray_dispatch_without_os_hooks(tmp_path, monkeypatch):
    import modules.tray_hotkeys as tray
    post = Mock()
    hooks = Mock()
    monkeypatch.setattr(tray, "keyboard", hooks)
    service = Tray(theme.logo(), post)
    for index, name in [(0, "open"), (1, "boost"), (2, "save"), (4, "exit")]:
        service.icon.menu.items[index](service.icon)
        post.assert_called_with(name)
    for action, key in (("boost", "ctrl+shift+b"), ("save", "alt+f10"), ("save", "ctrl+f8")):
        service.bind(action, key)
        hooks.add_hotkey.call_args.args[1]()
        post.assert_called_with(action)
    hooks.remove_hotkey.assert_called_once()
    service.stop()
    assert hooks.remove_hotkey.call_count == 3


@pytest.mark.ui
def test_batch_starts_local_pythonw(tmp_path):
    """Launch the actual .bat with a test-only main and no UAC, hooks or disk scans."""
    project = tmp_path / "Nexa PC"
    scripts = project / ".venv/Scripts"
    scripts.mkdir(parents=True)
    shutil.copyfile(ROOT / "start.bat", project / "start.bat")
    shutil.copyfile(ROOT / ".venv/Scripts/pythonw.exe", scripts / "pythonw.exe")
    shutil.copyfile(ROOT / ".venv/pyvenv.cfg", project / ".venv/pyvenv.cfg")
    (project / "main.py").write_text(
        "import json,sys,tkinter,pathlib\n"
        "pathlib.Path('ready.json').write_text(json.dumps([sys.executable, tkinter.Tcl().eval('info patchlevel')]))",
        encoding="utf-8")
    subprocess.run([str(project / "start.bat")], cwd=project, check=True,
                   timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.monotonic() + 8
    ready = project / "ready.json"
    while not ready.is_file() and time.monotonic() < deadline:
        time.sleep(.05)
    assert ready.is_file()
    exe, version = json.loads(ready.read_text())
    assert exe == str(scripts / "pythonw.exe") and version.startswith("8.6")

def test_registered_shortcut_collision_preserves_old(monkeypatch):
    from modules import tray_hotkeys as tray
    from types import SimpleNamespace
    user=Mock()
    monkeypatch.setattr(tray.ct.windll,"user32",user)
    icon=SimpleNamespace(_hwnd=5,registered=None)
    assert tray.PanelIcon.rebind(icon,*tray.shortcut("alt+f12"))
    assert icon.registered==(1,1,123)
    user.RegisterHotKey.return_value=False
    assert not tray.PanelIcon.rebind(icon,*tray.shortcut("ctrl+f8"))
    assert icon.registered==(1,1,123)
    user.UnregisterHotKey.assert_not_called()
    with pytest.raises(ValueError):
        tray.shortcut("shift+ctrl+b")

def test_single_replay_key_and_switch(monkeypatch):
    from modules import tray_hotkeys as tray
    user=Mock()
    keys=Mock()
    user.MapVirtualKeyW.return_value=30
    monkeypatch.setattr(tray,"keyboard",keys)
    monkeypatch.setattr(tray.ct.windll,"user32",user)
    t=Tray(theme.logo(),Mock(),custom=True)
    t.icon._hwnd=5
    t.bind("save","a")
    t.bind("save","a")
    keys.add_hotkey.assert_called_once()
    assert keys.add_hotkey.call_args.args[0]==30
    t.bind("save","f9")
    user.SendMessageW.assert_called_once()
    assert user.SendMessageW.call_args.args[2:]==(0,120)
    keys.remove_hotkey.assert_called_once()
    assert tray.shortcut("alt+f10")== (1,121)
    for invalid in ["shift","ctrl+","","ctrl+ctrl+k"]:
        with pytest.raises(ValueError):
            tray.shortcut(invalid)
