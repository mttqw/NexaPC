"""Opt-in, local CS2 game-state receiver. No game memory access."""
import hmac
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from .common import plain, read_json, save_json

PORT = 38731
CFG = "gamestate_integration_nexapc.cfg"


def export_gsi(folder):
    directory = plain(folder / "cs2" / "gsi")
    secret = directory / "auth.json"
    token = read_json(secret, None)
    if token is None:
        token = secrets.token_hex(24)
        save_json(secret, token)
    output = plain(directory / CFG)
    output.write_text(template(token), encoding="ascii")
    return output, token


def installed_token(folder, cfg):
    token = read_json(plain(folder / "cs2/gsi/auth.json"), None)
    installed = plain(cfg / CFG)
    if (not token or not installed.is_file() or installed.stat().st_size > 4096
            or installed.read_text("utf-8-sig").strip() != template(token).strip()):
        raise ValueError("Экспортируйте GSI заново, скопируйте файл в game\\csgo\\cfg и перезапустите CS2.")
    return token


def template(token):
    return f'''"NexaPC Suite"
{{
    "uri" "http://127.0.0.1:{PORT}/cs2"
    "timeout" "3.0"
    "buffer" "0.1"
    "throttle" "0.1"
    "heartbeat" "5.0"
    "auth" {{ "token" "{token}" }}
    "data"
    {{
        "provider" "1"
        "map" "1"
        "round" "1"
        "player_id" "1"
        "player_state" "1"
        "player_match_stats" "1"
    }}
}}
'''


class KillCounter:
    def __init__(self):
        self.last = None

    def update(self, event):
        provider = event.get("provider") or {}
        player = event.get("player") or {}
        game = event.get("map") or {}
        phase = (event.get("round") or {}).get("phase")
        if (provider.get("appid") != 730 or not provider.get("steamid")
                or str(provider["steamid"]) != str(player.get("steamid"))
                or game.get("phase") != "live" or phase not in ("freezetime", "live", "over")):
            self.last = None
            return False
        kills = (player.get("state") or {}).get("round_kills")
        if type(kills) is not int or kills < 0:
            return False
        key = (provider["steamid"], game.get("name"), game.get("round"))
        old = self.last
        self.last = (key, kills)
        return phase != "freezetime" and old is not None and old[0] == key and kills > old[1]


class Receiver:
    def __init__(self, token, event, port=PORT):
        counter = KillCounter()

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(2)

            def log_message(self, *args):
                pass

            def do_POST(self):
                if self.path != "/cs2":
                    self.send_error(404)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 65536:
                        raise ValueError()
                    payload = json.loads(self.rfile.read(length))
                    auth = payload.get("auth", {}).get("token", "")
                    if not hmac.compare_digest(auth, token):
                        self.send_error(403)
                        return
                    killed = counter.update(payload)
                except (TypeError, ValueError, AttributeError, OSError, RecursionError):
                    self.send_error(400)
                    return
                event(killed)
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = HTTPServer(("127.0.0.1", port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(.1,),
                                       name="Nexa-CS2-GSI", daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
