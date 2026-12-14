import queue
import sys
import threading
import spotipy
from spotipy.oauth2 import SpotifyOauthError

from apis import spotify_auth
from core import settings


class SpotifyApi:
    """Spotify client with a cached playback snapshot.

    A background thread polls the Web API (often while the Spotify screen is
    visible, lazily otherwise) and keeps the last response in ``self.track``.
    The UI only reads that cached snapshot, so it never blocks on HTTP.
    """

    def __init__(self, config):
        self.invalid = False
        self.resetCache = 0
        self.sp = None
        self.auth_manager = None
        self.track = None
        self.isPlaying = False
        self.devices = []
        self.active_device = None
        self.volume = 0
        self.has_polled = False
        self._poll_interval = 15.0
        self._wake = threading.Event()
        self._poll_lock = threading.Lock()
        self._commands = queue.Queue()
        self._command_thread = threading.Thread(
            target=self._command_worker, daemon=True, name="spotify-commands"
        )
        self._command_thread.start()

        self.credentials = spotify_auth.load_credentials(config)
        if self.credentials is None:
            self.invalid = True
            return

        self.cache_path = spotify_auth.token_cache_path()

        try:
            self.auth_manager = spotify_auth.build_auth_manager(
                self.credentials, token_file=self.cache_path
            )
        except Exception as e:
            print("Spotify Api init:", e)
            self.invalid = True
            return

        # First run (or revoked token): run the one-time browser login.
        # Only do this interactively when there is a terminal; a service should
        # use spotify_login.py and the background thread picks the token up.
        interactive = bool(sys.stdin and sys.stdin.isatty())
        self.invalid = not spotify_auth.ensure_authorized(
            self.auth_manager, interactive=interactive
        )
        if self.invalid:
            print(
                "Spotify Api: no valid login. Run '.venv/bin/python spotify_login.py' "
                "to authorize the dashboard; it will reconnect automatically."
            )
        else:
            self.invalid = not self._connect()

        # Keep polling (and pick up a login done in another terminal).
        t = threading.Thread(target=self.updateCache, daemon=True)
        t.start()

    def _build_client(self):
        client = spotipy.Spotify(auth_manager=self.auth_manager, requests_timeout=10)
        # Force a lightweight call to validate the token/refresh it now.
        client.current_user()
        self.invalid = False
        return client

    def _refresh_token(self):
        token = self.auth_manager.cache_handler.get_cached_token()
        if not token or not token.get("refresh_token"):
            return False
        try:
            self.auth_manager.refresh_access_token(token["refresh_token"])
            return True
        except SpotifyOauthError as e:
            message = str(e)
            if "invalid_grant" in message.lower() or "invalid_client" in message.lower():
                spotify_auth.remove_cached_token(self.auth_manager)
                print(
                    "Spotify Api: login expired; run "
                    "'.venv/bin/python spotify_login.py'."
                )
            else:
                print("Spotify Api: could not refresh login:", message)
            return False
        except Exception as e:
            print("Spotify Api: could not refresh login:", e)
            return False

    def _connect(self):
        """Create a working client, refreshing a rejected access token once."""
        try:
            self.sp = self._build_client()
            return True
        except spotipy.exceptions.SpotifyException as e:
            if getattr(e, "http_status", None) == 401:
                if not self._refresh_token():
                    return False
                try:
                    self.sp = self._build_client()
                    return True
                except Exception as ee:
                    print("Spotify Api: re-authentication failed:", ee)
                    return False
            print("Spotify Api:", e)
            return False
        except Exception as e:
            print("Spotify Api:", e)
            return False

    def _recover(self):
        """Try to pick up a valid login without prompting the user."""
        if not spotify_auth.ensure_authorized(self.auth_manager, interactive=False):
            return False
        if not self._connect():
            return False
        print("Spotify Api: authenticated again.")
        settings.wake_event.set()
        return True

    def set_poll_interval(self, seconds: float) -> None:
        """Change the background poll rate and apply it immediately."""
        seconds = max(1.0, float(seconds))
        if seconds == self._poll_interval:
            return
        self._poll_interval = seconds
        self._wake.set()

    def _wait(self, seconds: float) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def _command_worker(self) -> None:
        while True:
            func, args, kwargs, refresh = self._commands.get()
            try:
                func(*args, **kwargs)
            except Exception as e:
                print("Spotify Api: command failed:", e)
            finally:
                self._commands.task_done()
            # Commands are user-visible; make the UI redraw promptly.
            settings.mark_changed()
            if not refresh:
                continue
            # Commands change server state; refresh the cached snapshot.
            try:
                self.forceUpdateCache()
            except Exception as e:
                print("Spotify Api: refresh after command failed:", e)

    def _submit(self, func, *args, refresh: bool = True, **kwargs) -> None:
        if self.invalid or self.sp is None:
            return
        self._commands.put((func, args, kwargs, refresh))

    def updateCache(self):
        retry_delay = 2
        while True:
            try:
                if self.invalid:
                    if self._recover():
                        retry_delay = 2
                    else:
                        # Back off while waiting for spotify_login.py.
                        self._wait(retry_delay)
                        retry_delay = min(retry_delay * 2, 10)
                        continue
                self.forceUpdateCache()
                retry_delay = 2
            except SpotifyOauthError as e:
                message = str(e)
                print("Spotify Api cache:", message)
                if "invalid_grant" in message.lower():
                    spotify_auth.remove_cached_token(self.auth_manager)
                    self.invalid = True
                    print(
                        "Spotify Api: login expired. Run "
                        "'.venv/bin/python spotify_login.py' to log in again."
                    )
            except spotipy.exceptions.SpotifyException as e:
                if getattr(e, "http_status", None) == 401:
                    # The access token was revoked; _recover() will try to
                    # refresh it or ask for a new login.
                    self.invalid = True
                    print("Spotify Api: access token rejected; reconnecting ...")
                else:
                    print("Spotify Api cache:", str(e))
            except Exception as e:
                print("Spotify Api cache:", str(e))
            self._wait(self._poll_interval)

    def forceUpdateCache(self, blocking: bool = True):
        # Skip when there is no client (e.g. not logged in), and avoid
        # overlapping requests from the UI and the background poller.
        if self.invalid or self.sp is None:
            return
        if blocking:
            acquired = self._poll_lock.acquire()
        else:
            acquired = self._poll_lock.acquire(blocking=False)
        if not acquired:
            return
        try:
            self.track = self.sp.current_user_playing_track()
            self.isPlaying = bool(self.track and self.track.get('is_playing'))
            # The current_user_playing_track response often has "device": null
            # even while audio is playing. Keep the device learned from the
            # /me/player/devices endpoint instead of clearing it.
            device = (self.track or {}).get('device') if self.track else None
            if device:
                self.active_device = device
                self.volume = device.get('volume_percent', self.volume)
            self.has_polled = True
            settings.wake_event.set()
        finally:
            self._poll_lock.release()

    def isInvalid(self):
        return self.invalid

    def getCurrentPlayback(self):
        if self.invalid:
            return None
        try:
            track = self.track
            if not track:
                return None

            item = track.get('item')
            if item is None:
                artist = None
                title = None
                art_url = None
                duration_ms = None
            else:
                artists = item.get('artists') or []
                artist = ", ".join([a.get('name') for a in artists[:2]]) if artists else None
                title = item.get('name')
                images = (item.get('album') or {}).get('images') or []
                art_url = images[0]['url'] if images else None
                duration_ms = item.get('duration_ms')

            self.isPlaying = bool(track.get('is_playing'))
            progress_ms = track.get("progress_ms")
            return (artist, title, art_url, self.isPlaying, progress_ms, duration_ms)
        except Exception as e:
            print("Spotify Api: Exception getting current song ", e)
            return None

    def resume_playback(self):
        self._submit(self._resume_playback)

    def _resume_playback(self):
        try:
            self.sp.start_playback()
            print("Spotify Api: resume from active device")
        except spotipy.exceptions.SpotifyException:
            devices_list = self.sp.devices()
            devices = devices_list.get('devices', [])
            if len(devices) > 0:
                try:
                    self.sp.start_playback(device_id=devices[0]['id'])
                except Exception as e:
                    print("Spotify Api:", e)
        except Exception as e:
            print("Spotify Api:", e)

    def pause_playback(self):
        self._submit(self._pause_playback)

    def _pause_playback(self):
        try:
            self.sp.pause_playback()
        except Exception as e:
            print("Spotify Api: problem pausing playback", e)

    def next_track(self):
        self._submit(self._next_track)

    def _next_track(self):
        try:
            self.sp.next_track()
        except spotipy.exceptions.SpotifyException:
            devices = self.sp.devices().get('devices', [])
            if devices:
                self.sp.next_track(device_id=devices[0]['id'])
        except Exception as e:
            print(e)

    def previous_track(self):
        self._submit(self._previous_track)

    def _previous_track(self):
        try:
            self.sp.previous_track()
        except spotipy.exceptions.SpotifyException:
            devices = self.sp.devices().get('devices', [])
            if devices:
                self.sp.previous_track(device_id=devices[0]['id'])
        except Exception as e:
            print("Spotify Api: ", e)

    def active_devices(self, devices):
        return [d for d in devices if d.get('is_active')]

    def fetch_devices(self):
        """Refresh and return the cached Spotify Connect device list."""
        if self.invalid or self.sp is None:
            return self.devices
        try:
            devices = self.sp.devices().get('devices', [])
            # Keep the picker order stable between polls.
            self.devices = sorted(
                devices, key=lambda d: (d.get('name') or '').lower()
            )
            active = self.active_devices(self.devices)
            if active:
                self.active_device = active[0]
                self.volume = active[0].get('volume_percent', self.volume)
            else:
                self.active_device = None
        except Exception as e:
            print("Spotify Api: Exception getting devices ", e)
        return self.devices

    def get_devices(self):
        return self.fetch_devices()

    def get_active_device(self):
        return self.active_device

    def get_cached_volume(self):
        return self.volume

    def transfer_to_device(self, device_id):
        """Move playback to a device and start playing there."""
        if self.invalid or self.sp is None or not device_id:
            return False
        self._submit(self._transfer_to_device, device_id)
        return True

    def _transfer_to_device(self, device_id):
        try:
            self.sp.transfer_playback(device_id=device_id, force_play=True)
            return
        except Exception as e:
            print("Spotify Api: transfer playback failed:", e)
        try:
            self.sp.start_playback(device_id=device_id)
        except Exception as e:
            print("Spotify Api: start playback failed:", e)

    def change_volume(self, steps: int):
        """Change volume by ``steps`` detents (5% each)."""
        if self.invalid or self.sp is None or not steps:
            return
        self._submit(self._change_volume, steps, refresh=False)

    def _change_volume(self, steps: int):
        try:
            devices = self.sp.devices().get('devices', [])
            active = self.active_devices(devices)
            if not active:
                return
            curr_volume = active[0].get('volume_percent', self.volume)
            new_volume = max(0, min(100, curr_volume + 5 * steps))
            self.sp.volume(new_volume)
            self.volume = new_volume
        except Exception as e:
            print("Spotify Api: Exception changing volume ", e)

    def increase_volume(self):
        self.change_volume(1)

    def decrease_volume(self):
        self.change_volume(-1)

    def set_volume(self, volume):
        if self.invalid or self.sp is None:
            return
        self._submit(self._set_volume, volume, refresh=False)

    def _set_volume(self, volume):
        try:
            self.sp.volume(volume)
            self.volume = max(0, min(100, int(volume)))
        except Exception as e:
            print("Spotify Api: Exception setting volume ", e)

    def get_volume(self):
        if self.invalid or not self.isPlaying:
            print("Spotify Api: not playing default volume 10")
            return 10
        try:
            devices = self.sp.devices().get('devices', [])
            active = self.active_devices(devices)
            return active[0].get('volume_percent', 10) if active else 10
        except Exception as e:
            print("Spotify Api: Exception getting volume ", e)
            return 10