"""Optional per-user task and a desktop shortcut for the local launcher."""
import csv
import os
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .common import ROOT


def run(name, *args, check=True, env=None):
    exe = Path(os.environ["SystemRoot"]) / "System32" / name
    return subprocess.run([str(exe), *args], timeout=25, capture_output=True,
                          creationflags=subprocess.CREATE_NO_WINDOW, check=check, env=env)


def identity():
    result = run("whoami.exe", "/user", "/fo", "csv", "/nh")
    sid = next(csv.reader(result.stdout.decode("oem").splitlines()))[1]
    return sid, f"NexaPC Suite ({sid})"


def enabled():
    return run("schtasks.exe", "/query", "/tn", identity()[1], check=False).returncode == 0


def set_enabled(value):
    sid, name = identity()
    if not value:
        if enabled():
            run("schtasks.exe", "/delete", "/tn", name, "/f")
        return False
    task = ET.Element("Task", xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task",
                      version="1.2")
    trigger = ET.SubElement(ET.SubElement(task, "Triggers"), "LogonTrigger")
    ET.SubElement(trigger, "UserId").text = sid
    principal = ET.SubElement(ET.SubElement(task, "Principals"), "Principal", id="User")
    for key, text in (("UserId", sid), ("LogonType", "InteractiveToken"),
                      ("RunLevel", "HighestAvailable")):
        ET.SubElement(principal, key).text = text
    settings = ET.SubElement(task, "Settings")
    for key, text in (("DisallowStartIfOnBatteries", "false"),
                      ("StopIfGoingOnBatteries", "false"), ("ExecutionTimeLimit", "PT0S")):
        ET.SubElement(settings, key).text = text
    action = ET.SubElement(ET.SubElement(task, "Actions", Context="User"), "Exec")
    ET.SubElement(action, "Command").text = str(ROOT / ".venv/Scripts/pythonw.exe")
    ET.SubElement(action, "Arguments").text = subprocess.list2cmdline(
        ["-E", "-s", str(ROOT / "main.py"), "--tray"])
    ET.SubElement(action, "WorkingDirectory").text = str(ROOT)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "task.xml"
        ET.ElementTree(task).write(path, encoding="utf-16", xml_declaration=True)
        run("schtasks.exe", "/create", "/tn", name, "/xml", str(path), "/f")
    return True


def shortcut(art, desktop=None, *, start=False):
    icon = ROOT / "bin/NexaPC.ico"
    icon.parent.mkdir(exist_ok=True)
    art.save(icon, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128)])
    ps = r"""
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$folder = $env:NEXAPC_SHORTCUT_DESKTOP
if ($env:NEXA_START -eq '1') { $folder = [Environment]::GetFolderPath('Programs', 'Create') }
if (!$folder) { $folder = $shell.SpecialFolders.Item('Desktop') }
$path = Join-Path $folder 'NexaPC Suite.lnk'
$link = $shell.CreateShortcut($path)
$link.TargetPath = Join-Path $env:NEXAPC_SHORTCUT_ROOT 'start.bat'
$link.WorkingDirectory = $env:NEXAPC_SHORTCUT_ROOT
$link.IconLocation = (Join-Path $env:NEXAPC_SHORTCUT_ROOT 'bin/NexaPC.ico') + ',0'
$link.Save()
if ($env:NEXA_START -eq '1') { & "$env:WINDIR\explorer.exe" "/select,$path" }
"""
    run(r"WindowsPowerShell\v1.0\powershell.exe", "-NoProfile", "-NonInteractive",
        "-Command", ps, env={**os.environ, "NEXAPC_SHORTCUT_ROOT": str(ROOT),
                             "NEXA_START": "1" if start else "0", "NEXAPC_SHORTCUT_DESKTOP": str(desktop or "")})
