"""Local-only Rust favourites. A user must request each network check or Steam handoff."""
import ipaddress
import os
import re
import subprocess
from pathlib import Path

from .common import plain, read_json, save_json


def address(text):
    try:
        host, port = text.strip().rsplit(":", 1)
        host = ipaddress.IPv4Address(host)
        if (not re.fullmatch("[0-9]{1,5}", port) or not 0 < int(port) < 65536 or
                host.is_multicast or host.is_unspecified or int(host) == 0xffffffff):
            raise ValueError
        return f"{host}:{int(port)}"
    except (ValueError, AttributeError):
        raise ValueError("Введите IPv4 и порт от 1 до 65535, например 192.0.2.1:28015") from None


def server(name, endpoint, query=""):
    name = name.strip()
    if not name or len(name) > 48 or not name.isprintable():
        raise ValueError("Введите название сервера до 48 символов")
    endpoint = address(endpoint)
    host = endpoint.split(":")[0]
    query = address(f"{host}:{query.strip()}").split(":")[1] if query.strip() else ""
    return {"name": name, "endpoint": endpoint, "query": query}


def favorites(folder):
    data = read_json(plain(folder / "servers.json"), [])
    return [server(**item) for item in data]


def save_favorites(folder, entries):
    clean = [server(**item) for item in entries]
    if len({item["endpoint"] for item in clean}) != len(clean):
        raise ValueError("Сервер уже есть в избранном")
    save_json(plain(folder / "servers.json"), clean)
    return clean


def connect_url(item):
    item = server(**item)
    if not item["query"]:
        raise ValueError("Для Steam нужен Query-порт сервера")
    return "steam://connect/" + item["endpoint"].split(":")[0] + ":" + item["query"]


def ping(endpoint):
    host = address(endpoint).split(":")[0]
    exe = Path(os.environ["SystemRoot"]) / "System32/ping.exe"
    try:
        reply = subprocess.run([str(exe), "-4", "-n", "1", "-w", "1200", host], capture_output=True,
                               timeout=4, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return "Нет ответа"
    # Look for the time preceding TTL, regardless of the console language/codepage.
    match = re.search(rb"([=<])\s*(\d+)[^\d=<>\r\n]*\bTTL\s*=", reply.stdout, re.I)
    if not match:
        return "Нет ответа"
    return ("<" if match[1] == b"<" else "") + f"{int(match[2])} мс"
