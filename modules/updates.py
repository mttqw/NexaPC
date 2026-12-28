"""Stable GitHub releases for the Windows x64 desktop app."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

REPO = "mttqw/NexaPC"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
MAX_SIZE = 256 * 1024 * 1024


def version(text):
    if not re.fullmatch(r"v?\d{1,6}\.\d{1,6}\.\d{1,6}", text, re.ASCII):
        raise ValueError("Invalid version")
    return tuple(map(int, text.removeprefix("v").split(".")))


def validate_url(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in {
        "api.github.com", "github.com", "release-assets.githubusercontent.com",
        "objects.githubusercontent.com", "github-releases.githubusercontent.com"
    }:
        raise ValueError("Unexpected download host")


class GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url):
    validate_url(url)
    req = Request(url, headers={"User-Agent": "NexaPC-Updater"})
    return build_opener(GitHubRedirect()).open(req, timeout=15)


def localized_notes(info, english, ukrainian=False):
    if ukrainian:
        return info.get("notes_uk") or "Переклад опису поки недоступний. Подробиці оновлення є на GitHub."
    text = info.get("notes" if english else "notes_ru", "")
    if text:
        return text
    if not english and info["number"] == "0.6.2":
        return "«Открыть NexaPC» теперь первым пунктом в трее. Бустер расположен под ним, а выход — внизу."
    return ("Release notes are available on GitHub." if english else
            "Подробности обновления доступны на GitHub. Русского описания пока нет.")


def release(data, current):
    tag = data["tag_name"]
    if data.get("draft") or data.get("prerelease") or version(tag) <= version(current):
        return None
    number = tag.removeprefix("v")
    names = {"nexapc.exe", *(f"nexapc{sep}{number}.exe" for sep in " .-_")}
    for asset in data["assets"]:
        name = asset["name"]
        if name.lower() not in names:
            continue
        url = asset["browser_download_url"]
        digest = asset.get("digest") or ""
        if (unquote(url) != f"https://github.com/{REPO}/releases/download/{tag}/{name}"
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
                or not 0 < asset["size"] <= MAX_SIZE):
            continue
        lines = []
        body = data.get("body") or ""
        # Keep GitHub's public release notes in English with an optional Russian block.
        russian = re.search(r"<!--\s*nexa:ru\s+(.*?)-->", body, re.S | re.I)
        notes_ru = "\n".join(line.strip() for line in russian[1].splitlines() if re.search("[А-Яа-яЁё]",line))[:4000] if russian else ""
        ukrainian = re.search(r"<!--\s*nexa:uk\s+(.*?)-->",body,re.S | re.I)
        notes_uk = ukrainian[1].strip()[:4000] if ukrainian else ""
        for line in re.sub(r"<!--.*?-->", "", body, flags=re.S).splitlines():
            text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line.strip())
            if lines and text.startswith("#") and not re.search("[А-Яа-яЁё]",text):
                break
            if not text or text.startswith(("#", "<", "!", "http")):
                continue
            if re.search("[А-Яа-яЁё]", text):
                if not russian:
                    notes_ru = (notes_ru + "\n" + text).strip()[:4000]
                continue
            lines.append(text.replace("**", "").replace("`", ""))
        return dict(number=number, notes_ru=notes_ru, notes_uk=notes_uk, notes="\n".join(lines)[:4000], url=url,
                    digest=digest[7:], size=asset["size"])
    raise ValueError("No verified Windows release")


def latest(current):
    with fetch(LATEST) as response:
        return release(json.loads(response.read(2**20)), current)


def download(info, directory, progress):
    digest = hashlib.sha256()
    count, previous = 0, -1
    target = tempfile.NamedTemporaryFile(dir=directory, prefix=".nexa-", suffix=".part", delete=False)
    path = Path(target.name)
    try:
        with target as output, fetch(info["url"]) as response:
            while block := response.read(256 * 1024):
                count += len(block)
                if count > info["size"] or (count == len(block) and not block.startswith(b"MZ")):
                    raise ValueError("Unexpected executable")
                output.write(block)
                digest.update(block)
                percent = count * 100 // info["size"]
                if percent != previous:
                    progress(percent)
                    previous = percent
            output.flush()
            os.fsync(output.fileno())
        if count != info["size"] or digest.hexdigest() != info["digest"]:
            raise ValueError("SHA-256 mismatch")
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


# Keep paths and all release metadata out of the script source. The helper
# survives the parent and the temporary embedded interpreter being removed.
REPLACE = r"""
$ErrorActionPreference = 'Stop'
$file = $env:NEXA_BINARY
$stage = $env:NEXA_STAGE
$old = $stage + '.backup'
function Read-NexaHash($stream) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }
    finally { $sha.Dispose() }
}
$parent = Get-Process -Id ([int]$env:NEXA_WINDOW_PID) -ErrorAction SilentlyContinue
if ($parent -and !$parent.WaitForExit(60000)) { exit 2 }
try {
    $source = [IO.File]::OpenRead($stage)
    try {
        if ((Read-NexaHash $source) -ne $env:NEXA_SHA) { throw 'Invalid download' }
    } finally { $source.Dispose() }
    [IO.File]::Replace($stage, $file, $old)
    try {
        $stream = [IO.File]::OpenRead($file)
        try {
            if ((Read-NexaHash $stream) -ne $env:NEXA_SHA) { throw 'Invalid replacement' }
            $process = Start-Process -FilePath $file -WorkingDirectory ([IO.Path]::GetDirectoryName($file)) -PassThru
        } finally { $stream.Dispose() }
        if ($process.WaitForExit(6000) -and $process.ExitCode -ne 0) { throw 'Startup failed' }
    } catch {
        [IO.File]::Replace($old, $file, $stage)
        throw
    }
    try { [IO.File]::Delete($old) } catch { }
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    [Windows.Forms.MessageBox]::Show('Update failed. Check the NexaPC folder and try again.', 'NexaPC')
    exit 1
}
"""


def install(path, digest):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.Popen([str(shell), "-NoProfile", "-NonInteractive", "-Command", REPLACE],
                     env=dict(os.environ, NEXA_STAGE=str(path), NEXA_SHA=digest),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=subprocess.CREATE_NO_WINDOW, cwd=shell.parent)
