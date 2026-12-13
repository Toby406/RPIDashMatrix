import os
import time
import threading
import spotipy
from spotipy.oauth2 import SpotifyOAuth, SpotifyOauthError
# from core import settings  # Uncomment if you actually use settings.input_disabled

# Stable, absolute cache path (persist across runs/users/services)
APP_CACHE_DIR = os.environ.get(
    "SPOTIFY_CACHE_DIR",
    os.path.join(os.path.expanduser("~"), ".cache", "myapp")
)
os.makedirs(APP_CACHE_DIR, mode=0o700, exist_ok=True)
CACHE = os.path.join(APP_CACHE_DIR, "spotify_token.json")

# Keep scopes constant and space-separated (NOT comma-separated)
SCOPE = "user-read-currently-playing user-read-playback-state user-modify-playback-state"

class SpotifyApi:
    def __init__(self, config):
        self.invalid = False
        self.resetCache = 0
        self.sp = None
        self.auth_manager = None
        self.track = None
        self.isPlaying = False

        if 'Spotify' not in config:
            print("Spotify Api: Missing Spotify config section")
            self.invalid = True
            return

        client_id = config['Spotify'].get('client_id')
        client_secret = config['Spotify'].get('client_secret')
        redirect_uri = config['Spotify'].get('redirect_uri')

        if not (client_id and client_secret and redirect_uri):
            print("Spotify Api: Empty Spotify client id or secret or redirect_uri")
            self.invalid = True
            return

        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.cache_path = CACHE

        try:
            self._init_client(interactive=True)
            # Start background polling thread
            t = threading.Thread(target=self.updateCache, daemon=True)
            t.start()
        except Exception as e:
            print("Spotify Api init:", e)
            self.invalid = True

    def _build_auth_manager(self):
        return SpotifyOAuth(
            client_id=self.client_id,
            client_secret=self.client_secret,
            redirect_uri=self.redirect_uri,
            scope=SCOPE,
            cache_path=self.cache_path,
            open_browser=False,
            show_dialog=False,
        )

    def _init_client(self, interactive=False):
        self.auth_manager = self._build_auth_manager()

        # Optional: print the authorize URL so you can open it in your local browser
        # when running headless (use SSH port-forwarding or paste-back flow).
        if interactive:
            try:
                print("\nSpotify Api: authorize at:", self.auth_manager.get_authorize_url(), "\n")
            except Exception:
                pass

        # Create client; this will trigger token load/refresh as needed
        self.sp = spotipy.Spotify(auth_manager=self.auth_manager, requests_timeout=10)

        # Force a lightweight call to validate token/refresh now
        try:
            self.sp.current_user()
        except SpotifyOauthError as e:
            # Auto-recover if refresh token is invalid or missing
            if "invalid_grant" in str(e).lower():
                try:
                    if os.path.exists(self.cache_path):
                        os.remove(self.cache_path)
                except Exception:
                    pass
                # Rebuild auth manager and client; print URL again for reauth
                self.auth_manager = self._build_auth_manager()
                try:
                    print("\nSpotify Api: reauthorize at:", self.auth_manager.get_authorize_url(), "\n")
                except Exception:
                    pass
                self.sp = spotipy.Spotify(auth_manager=self.auth_manager, requests_timeout=10)
                # Try once more (will block until you complete the auth flow)
                self.sp.current_user()
            else:
                raise
        self.invalid = False

    def updateCache(self):
        while True:
            try:
                self.forceUpdateCache()
            except SpotifyOauthError as e:
                # Attempt auto-recovery on invalid_grant during background refresh
                if "invalid_grant" in str(e).lower():
                    try:
                        if os.path.exists(self.cache_path):
                            os.remove(self.cache_path)
                    except Exception:
                        pass
                    try:
                        self._init_client(interactive=True)
                    except Exception as ee:
                        print("Spotify Api cache reauth failed:", ee)
                        self.invalid = True
                else:
                    print("Spotify Api cache:", str(e))
            except Exception as e:
                print("Spotify Api cache:", str(e))
            time.sleep(2)

    def forceUpdateCache(self):
        # If you use a global "settings", update it here; otherwise remove the line.
        # settings.input_disabled = False
        self.track = self.sp.current_user_playing_track()
        self.isPlaying = bool(self.track and self.track.get('is_playing'))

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
        if self.invalid:
            return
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
        if self.invalid:
            return
        try:
            self.sp.pause_playback()
        except Exception as e:
            print("Spotify Api: problem pausing playback", e)

    def next_track(self):
        if self.invalid:
            return
        try:
            self.sp.next_track()
        except spotipy.exceptions.SpotifyException:
            devices = self.sp.devices().get('devices', [])
            if devices:
                self.sp.next_track(device_id=devices[0]['id'])
        except Exception as e:
            print(e)

    def previous_track(self):
        if self.invalid:
            return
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

    def get_devices(self):
        if self.invalid:
            return []
        try:
            devices = self.sp.devices().get('devices', [])
            for device in devices:
                print(device.get('name'))
            return devices
        except Exception as e:
            print("Spotify Api: Exception getting devices ", e)
            return []

    def increase_volume(self):
        if self.invalid or not self.isPlaying:
            return
        try:
            devices = self.sp.devices().get('devices', [])
            active = self.active_devices(devices)
            if not active:
                return
            curr_volume = active[0].get('volume_percent', 0)
            self.sp.volume(min(100, curr_volume + 5))
        except Exception as e:
            print("Spotify Api: Exception increasing volume ", e)

    def decrease_volume(self):
        if self.invalid or not self.isPlaying:
            return
        try:
            devices = self.sp.devices().get('devices', [])
            active = self.active_devices(devices)
            if not active:
                return
            curr_volume = active[0].get('volume_percent', 0)
            self.sp.volume(max(0, curr_volume - 5))
        except Exception as e:
            print("Spotify Api: Exception lowering volume ", e)

    def set_volume(self, volume):
        if self.invalid or not self.isPlaying:
            return
        try:
            self.sp.volume(volume)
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