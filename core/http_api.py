"""Small local HTTP API used by the Home Assistant custom integration.

It exposes just enough to control the panel as a brightness-only light:

    GET  /api/state      -> {"on": true, "brightness": 100, ...}
    POST /api/display    -> {"on": true|false}
    POST /api/brightness -> {"brightness": 0-100}
    GET  /api/health     -> {"status": "ok"}

Configuration lives in ``config.ini``:

    [HTTP]
    enabled = true
    host = 0.0.0.0
    port = 8081

An optional shared token can be set in ``keys.ini`` (gitignored) or via
``HTTP_TOKEN``. When set, requests must send ``X-API-Token: <token>``.
"""

import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from core import settings


class HttpApiServer:
    def __init__(self, configs, keys, display_module):
        self.display = display_module
        self.config = self._load_config(configs, keys)
        self.server = None
        self.last_brightness = max(1, settings.default_brightness)

    # ------------------------------------------------------------------ config

    @staticmethod
    def _as_bool(value, default=False):
        if value is None:
            return default
        return str(value).strip().lower() in ("1", "true", "yes", "on")

    @staticmethod
    def _read(configs, keys, option, env_var, default=""):
        env_value = os.environ.get(env_var, "").strip()
        if env_value:
            return env_value
        for source in (configs, keys):
            try:
                value = source.get("HTTP", option)
            except Exception:
                continue
            if value and value.strip():
                return value.strip()
        return default

    def _load_config(self, configs, keys):
        try:
            port = int(self._read(configs, keys, "port", "HTTP_PORT", "8081"))
        except ValueError:
            port = 8081
        return {
            "enabled": self._as_bool(
                self._read(configs, keys, "enabled", "HTTP_ENABLED", "true")
            ),
            "host": self._read(configs, keys, "host", "HTTP_HOST", "0.0.0.0"),
            "port": port,
            "token": self._read(configs, keys, "token", "HTTP_TOKEN", ""),
        }

    # ------------------------------------------------------------------- setup

    def start(self):
        if not self.config["enabled"]:
            return

        try:
            server = ThreadingHTTPServer(
                (self.config["host"], self.config["port"]), self._make_handler()
            )
        except OSError as e:
            print(
                "HTTP API: cannot listen on "
                f"{self.config['host']}:{self.config['port']} ({e}); skipping."
            )
            return

        thread = threading.Thread(
            target=server.serve_forever, name="http-api", daemon=True
        )
        thread.start()
        self.server = server
        self.display.add_state_listener(self._remember_state)

        token_note = "token required" if self.config["token"] else "no token"
        print(
            "HTTP API: listening on "
            f"http://{self.config['host']}:{self.config['port']} ({token_note})"
        )

    def stop(self):
        if not self.server:
            return
        try:
            self.display.remove_state_listener(self._remember_state)
        except Exception:
            pass
        server = self.server
        self.server = None
        server.shutdown()
        server.server_close()

    def _remember_state(self):
        if settings.default_brightness > 0:
            self.last_brightness = settings.default_brightness

    # ------------------------------------------------------------------ state

    @staticmethod
    def _app_name(app):
        names = {
            "HomeApp": "Home",
            "SpotifyApp": "Spotify",
            "DepartureApp": "Departures",
        }
        cls = type(app).__name__
        return names.get(cls, cls[:-3] if cls.endswith("App") else cls)

    def _apps(self):
        return [
            self._app_name(app)
            for app in getattr(settings, "vertical_app_list", [])
        ]

    def _set_app(self, target) -> bool:
        apps = getattr(settings, "vertical_app_list", [])
        if not apps:
            return False

        if isinstance(target, str) and target.strip().isdigit():
            target = int(target.strip())

        index = None
        if isinstance(target, int):
            if 0 <= target < len(apps):
                index = target
        elif isinstance(target, str):
            wanted = target.strip().lower()
            for i, app in enumerate(apps):
                if wanted in (
                    self._app_name(app).lower(),
                    type(app).__name__.lower(),
                ):
                    index = i
                    break

        if index is None:
            return False
        settings.current_vertical_app_id = index
        settings.mark_changed()
        return True

    def _state(self):
        apps = getattr(settings, "vertical_app_list", [])
        app = None
        try:
            app = apps[settings.current_vertical_app_id]
        except Exception:
            pass
        return {
            "on": bool(settings.display_on and settings.default_brightness > 0),
            "brightness": settings.default_brightness,
            "width": settings.canvas_width,
            "height": settings.canvas_height,
            "app": type(app).__name__ if app is not None else None,
            "app_name": self._app_name(app) if app is not None else None,
            "apps": self._apps(),
        }

    def _turn_on(self):
        if settings.default_brightness <= 0:
            self.display.set_brightness(self.last_brightness or 100)
        self.display.set_display(True)

    def _turn_off(self):
        self.display.set_display(False)

    def _set_brightness(self, value: int):
        value = max(0, min(100, int(value)))
        if value <= 0:
            self._turn_off()
            return
        self.last_brightness = value
        self.display.set_brightness(value)
        self.display.set_display(True)

    # ----------------------------------------------------------------- routing

    def _authorized(self, handler):
        token = self.config["token"]
        if not token:
            return True
        supplied = handler.headers.get("X-API-Token", "")
        if not supplied:
            query = parse_qs(urlparse(handler.path).query)
            supplied = (query.get("token") or [""])[0]
        return hmac.compare_digest(str(supplied), token)

    def _send_json(self, handler, status, payload):
        body = json.dumps(payload).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        try:
            handler.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_json(self, handler):
        try:
            length = int(handler.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        try:
            return json.loads(handler.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None

    def _make_handler(self):
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "RPIDashMatrix/1.0"

            def do_GET(self):  # noqa: N802 - required by BaseHTTPRequestHandler
                if not bridge._authorized(self):
                    bridge._send_json(self, 401, {"error": "unauthorized"})
                    return
                path = urlparse(self.path).path
                if path == "/api/state":
                    bridge._send_json(self, 200, bridge._state())
                elif path == "/api/apps":
                    bridge._send_json(self, 200, bridge._apps())
                elif path == "/api/health":
                    bridge._send_json(self, 200, {"status": "ok"})
                else:
                    bridge._send_json(self, 404, {"error": "not found"})

            def do_POST(self):  # noqa: N802 - required by BaseHTTPRequestHandler
                if not bridge._authorized(self):
                    bridge._send_json(self, 401, {"error": "unauthorized"})
                    return
                path = urlparse(self.path).path

                if path == "/api/on":
                    bridge._turn_on()
                elif path == "/api/off":
                    bridge._turn_off()
                elif path == "/api/display":
                    data = bridge._read_json(self)
                    if data is None or "on" not in data:
                        bridge._send_json(
                            self, 400, {"error": "expected JSON body with 'on'"}
                        )
                        return
                    if data["on"]:
                        bridge._turn_on()
                    else:
                        bridge._turn_off()
                elif path == "/api/brightness":
                    data = bridge._read_json(self)
                    if data is None or "brightness" not in data:
                        bridge._send_json(
                            self,
                            400,
                            {"error": "expected JSON body with 'brightness'"},
                        )
                        return
                    try:
                        value = int(round(float(data["brightness"])))
                    except (TypeError, ValueError):
                        bridge._send_json(
                            self, 400, {"error": "'brightness' must be a number"}
                        )
                        return
                    bridge._set_brightness(value)
                elif path == "/api/app":
                    data = bridge._read_json(self)
                    if not isinstance(data, dict):
                        bridge._send_json(
                            self, 400, {"error": "expected JSON body with 'app'"}
                        )
                        return
                    target = data.get("app", data.get("index"))
                    if not bridge._set_app(target):
                        bridge._send_json(self, 400, {"error": "unknown app"})
                        return
                else:
                    bridge._send_json(self, 404, {"error": "not found"})
                    return

                bridge._send_json(self, 200, bridge._state())

            def log_message(self, *args):
                pass  # keep the console output clean

        return Handler
