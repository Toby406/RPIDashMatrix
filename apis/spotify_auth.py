"""Spotify authentication helpers.

The goal is a login that is as painless as possible while keeping credentials
out of the repository:

* Client id/secret are read from environment variables when present
  (``SPOTIFY_CLIENT_ID`` / ``SPOTIFY_CLIENT_SECRET`` / ``SPOTIFY_REDIRECT_URI``)
  and fall back to the gitignored ``keys.ini``.
* The OAuth token is written to ``$XDG_CONFIG_HOME/RPIDashMatrix/spotify_token.json``
  (default ``~/.config/RPIDashMatrix/spotify_token.json``) with mode 0600, so it
  does not depend on the working directory and is not readable by other users.
  An old ``~/.cache/myapp/spotify_token.json`` is migrated automatically.
* The interactive login starts a tiny local HTTP server on the redirect URI, so
  the browser callback completes the flow without copying/pasting URLs. On a
  headless machine open the printed URL on another device (optionally via an SSH
  tunnel) or use the paste fallback of ``spotify_login.py``.
"""

import configparser
import json
import os
import signal
import sys
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer

from spotipy.cache_handler import CacheFileHandler
from spotipy.oauth2 import SpotifyOAuth, SpotifyOauthError

SCOPE = "user-read-currently-playing user-read-playback-state user-modify-playback-state"

APP_NAME = "RPIDashMatrix"
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8080/callback"
DEFAULT_LOGIN_TIMEOUT = 300  # seconds

# Token cache used by earlier versions of this project.
LEGACY_TOKEN_PATH = os.path.join(
    os.path.expanduser("~"), ".cache", "myapp", "spotify_token.json"
)


@dataclass
class SpotifyCredentials:
    client_id: str
    client_secret: str
    redirect_uri: str


def token_cache_path() -> str:
    """Return the absolute path of the Spotify token cache file."""
    override = os.environ.get("SPOTIFY_TOKEN_FILE")
    if override:
        return os.path.abspath(os.path.expanduser(override))

    config_dir = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config"
    )
    return os.path.join(config_dir, APP_NAME, "spotify_token.json")


class SecureCacheFileHandler(CacheFileHandler):
    """Token cache that is created with mode 0600 from the start."""

    def __init__(self, cache_path=None, encoder_cls=None):
        super().__init__(cache_path=cache_path, encoder_cls=encoder_cls)
        # Tighten permissions of a cache written by an older version.
        try:
            if os.path.exists(self.cache_path) and (
                os.stat(self.cache_path).st_mode & 0o077
            ):
                os.chmod(self.cache_path, 0o600)
        except OSError:
            pass

    def save_token_to_cache(self, token_info):
        directory = os.path.dirname(os.path.abspath(self.cache_path))
        try:
            os.makedirs(directory, mode=0o700, exist_ok=True)
        except OSError:
            pass

        tmp_path = f"{self.cache_path}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(tmp_path, flags, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(token_info, f, cls=self.encoder_cls)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        os.replace(tmp_path, self.cache_path)
        try:
            os.chmod(self.cache_path, 0o600)
        except OSError:
            pass


def _migrate_legacy_token(destination: str) -> None:
    if not os.path.exists(LEGACY_TOKEN_PATH):
        return
    if os.path.exists(destination):
        # The new location wins; drop the stale (possibly world-readable) copy.
        try:
            os.remove(LEGACY_TOKEN_PATH)
        except OSError:
            pass
        return
    try:
        directory = os.path.dirname(os.path.abspath(destination))
        os.makedirs(directory, mode=0o700, exist_ok=True)
        with open(LEGACY_TOKEN_PATH, "r", encoding="utf-8") as src:
            data = src.read()
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(destination, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as dst:
            dst.write(data)
        try:
            os.remove(LEGACY_TOKEN_PATH)
        except OSError:
            pass
        print(f"Spotify: migrated token cache to {destination}")
    except OSError as e:
        print(f"Spotify: could not migrate old token cache: {e}")


def load_credentials(config: configparser.ConfigParser):
    """Resolve Spotify credentials from env vars, falling back to keys.ini.

    Returns ``SpotifyCredentials`` or ``None`` if the required values are
    missing.
    """

    def read(option: str, env_var: str) -> str:
        env_value = os.environ.get(env_var, "").strip()
        if env_value:
            return env_value
        try:
            return (config.get("Spotify", option) or "").strip()
        except (configparser.Error, KeyError, TypeError):
            return ""

    client_id = read("client_id", "SPOTIFY_CLIENT_ID")
    client_secret = read("client_secret", "SPOTIFY_CLIENT_SECRET")
    redirect_uri = (
        read("redirect_uri", "SPOTIFY_REDIRECT_URI") or DEFAULT_REDIRECT_URI
    )

    if not client_id or not client_secret:
        print(
            "Spotify: no client id/secret configured. Add them to keys.ini "
            "or set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET."
        )
        return None

    return SpotifyCredentials(client_id, client_secret, redirect_uri)


def build_auth_manager(
    credentials: SpotifyCredentials, token_file: str = None
) -> SpotifyOAuth:
    cache_path = token_file or token_cache_path()
    _migrate_legacy_token(cache_path)
    return SpotifyOAuth(
        client_id=credentials.client_id,
        client_secret=credentials.client_secret,
        redirect_uri=credentials.redirect_uri,
        scope=SCOPE,
        cache_handler=SecureCacheFileHandler(cache_path=cache_path),
        open_browser=False,
        show_dialog=False,
        requests_timeout=10,
    )


def remove_cached_token(auth: SpotifyOAuth) -> None:
    cache_path = getattr(auth.cache_handler, "cache_path", None)
    if cache_path:
        try:
            os.remove(cache_path)
        except OSError:
            pass


def ensure_authorized(
    auth: SpotifyOAuth, interactive: bool = True, allow_paste: bool = False
) -> bool:
    """Make sure the auth manager holds a usable token.

    Refreshes an expired token when possible. If no usable token exists and
    ``interactive`` is true, runs the browser login flow. Returns ``True`` on
    success.
    """
    token_info = auth.cache_handler.get_cached_token()
    try:
        if auth.validate_token(token_info):
            return True
    except SpotifyOauthError as e:
        print(f"Spotify: stored login is no longer valid ({e})")
        remove_cached_token(auth)
    except Exception as e:
        print(f"Spotify: could not validate stored login: {e}")

    if not interactive:
        return False
    return login(auth, allow_paste=allow_paste)


def _respond(handler: BaseHTTPRequestHandler, status: int, title: str, message: str):
    body = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{title}</title></head><body style='font-family:sans-serif;"
        "text-align:center;margin-top:10vh'>"
        f"<h1>{title}</h1><p>{message}</p></body></html>"
    ).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _make_callback_handler(path: str, expected_state: str, result: dict):
    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - required by BaseHTTPRequestHandler
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != path:
                _respond(self, 404, "Not found", "This is not the Spotify callback URL.")
                return

            params = urllib.parse.parse_qs(parsed.query)
            if params.get("error"):
                result["error"] = params["error"][0]
                _respond(
                    self,
                    400,
                    "Spotify login failed",
                    f"Spotify returned: {result['error']}",
                )
                return

            state = (params.get("state") or [None])[0]
            if expected_state and state != expected_state:
                result["error"] = "state mismatch"
                _respond(
                    self,
                    400,
                    "Spotify login failed",
                    "The returned state did not match the request.",
                )
                return

            code = (params.get("code") or [None])[0]
            if not code:
                result["error"] = "missing code"
                _respond(
                    self,
                    400,
                    "Spotify login failed",
                    "No authorization code was returned.",
                )
                return

            result["code"] = code
            _respond(
                self,
                200,
                "Spotify login successful",
                "You can close this tab and return to the dashboard.",
            )

        def log_message(self, *args):
            pass  # keep the console output clean

    return CallbackHandler


def _open_browser(url: str) -> bool:
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def _local_callback_server(auth: SpotifyOAuth, url: str, result: dict):
    """Start the callback server and wait for the browser redirect.

    Returns the bound server (or ``None`` when a local server cannot be used).
    """
    parsed = urllib.parse.urlparse(auth.redirect_uri)
    host = parsed.hostname
    if parsed.scheme != "http" or host not in ("127.0.0.1", "localhost"):
        return None

    port = parsed.port or 80
    path = parsed.path or "/"
    try:
        server = HTTPServer(
            (host, port), _make_callback_handler(path, auth.state, result)
        )
    except OSError as e:
        print(
            f"Spotify: cannot listen on {host}:{port} for the login callback "
            f"({e})."
        )
        return None

    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True
    )
    thread.start()

    print("\n" + "=" * 70)
    print("Spotify login required")
    print("Open this URL in a browser to authorize the dashboard:\n")
    print("  " + url + "\n")
    if _open_browser(url):
        print("A browser window was opened.")
    else:
        print("Could not open a browser automatically; use the URL above.")
    print(f"Waiting for the callback on {auth.redirect_uri} ...")
    print("On a headless machine use an SSH tunnel, e.g.:")
    print(f"  ssh -L {port}:127.0.0.1:{port} <user>@<pi>")
    print("Press Ctrl-C to cancel.")
    print("=" * 70 + "\n")
    return server


def _parse_pasted_url(auth: SpotifyOAuth, response: str) -> str:
    try:
        state, code = SpotifyOAuth.parse_auth_response_url(response)
    except Exception as e:
        print(f"Spotify: could not parse that URL: {e}")
        return None
    if auth.state is not None and state is not None and state != auth.state:
        print("Spotify: the pasted URL belongs to a different login attempt.")
        return None
    return code


def _read_pasted_line() -> str:
    """Return a line from stdin if one is available, without blocking."""
    if not sys.stdin or not sys.stdin.isatty():
        return None
    try:
        import select

        ready, _, _ = select.select([sys.stdin], [], [], 0)
    except (ImportError, OSError, ValueError):
        return None
    if not ready:
        return None
    try:
        return sys.stdin.readline().strip()
    except (EOFError, OSError, KeyboardInterrupt):
        return None


def _prompt_for_code(auth: SpotifyOAuth) -> str:
    if not sys.stdin or not sys.stdin.isatty():
        print(
            "Spotify: not running in an interactive terminal; cannot paste the "
            "redirect URL. Open the URL above and make sure the callback can "
            "reach this machine."
        )
        return None
    try:
        response = input(
            "Paste the full URL you were redirected to (Enter to cancel): "
        ).strip()
    except (EOFError, KeyboardInterrupt):
        return None
    if not response:
        return None
    return _parse_pasted_url(auth, response)


def login(auth: SpotifyOAuth, timeout: int = None, allow_paste: bool = False) -> bool:
    """Run the interactive Authorization Code flow.

    ``allow_paste`` enables the copy/paste fallback for terminals where a
    local callback server cannot be reached (not used by the dashboard, whose
    virtual input thread also reads stdin).
    """
    if timeout is None:
        try:
            timeout = int(os.environ.get("SPOTIFY_LOGIN_TIMEOUT", DEFAULT_LOGIN_TIMEOUT))
        except ValueError:
            timeout = DEFAULT_LOGIN_TIMEOUT

    # Give the flow a unique state so the callback can be verified.
    if not auth.state:
        import secrets

        auth.state = secrets.token_urlsafe(16)

    url = auth.get_authorize_url()
    result = {}
    server = _local_callback_server(auth, url, result)

    if allow_paste and server is not None:
        print(
            "If the browser cannot reach this machine, paste the redirected URL "
            "below and press Enter instead."
        )

    # Ctrl-C should cancel the login (not the whole dashboard); the signal
    # handler installed by Main.py only flips a flag, so use a temporary one.
    cancel = {"requested": False}
    previous_handler = None
    if threading.current_thread() is threading.main_thread():
        previous_handler = signal.getsignal(signal.SIGINT)

        def _on_sigint(signum, frame):
            cancel["requested"] = True

        signal.signal(signal.SIGINT, _on_sigint)

    code = None
    try:
        if server is not None:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if cancel["requested"]:
                    print("\nSpotify: login cancelled.")
                    return False
                if "code" in result:
                    code = result["code"]
                    break
                if "error" in result:
                    print(f"Spotify: login failed: {result['error']}")
                    return False
                if allow_paste:
                    line = _read_pasted_line()
                    if line:
                        code = _parse_pasted_url(auth, line)
                        if code:
                            break
                time.sleep(0.25)
            if code is None:
                print("Spotify: login timed out before the callback arrived.")
        else:
            print("\nSpotify login required\n")
            print("Open this URL in a browser to authorize the dashboard:\n")
            print("  " + url + "\n")
            _open_browser(url)
    except KeyboardInterrupt:
        print("\nSpotify: login cancelled.")
        return False
    finally:
        if previous_handler is not None:
            signal.signal(signal.SIGINT, previous_handler)
        if server is not None:
            server.shutdown()
            server.server_close()

    if code is None and allow_paste:
        code = _prompt_for_code(auth)
    if not code:
        return False

    try:
        auth.get_access_token(code=code, as_dict=False, check_cache=False)
    except Exception as e:
        print(f"Spotify: could not complete login: {e}")
        return False

    cache_path = getattr(auth.cache_handler, "cache_path", "the token cache")
    print(f"Spotify: login successful. Token stored in {cache_path}")
    return True
