from core import settings
from apps import base_app
from apis import spotify_api

from PIL import Image, ImageDraw
try:
    import cutlet
except ImportError:
    # Optional: cutlet (via fugashi/MeCab) has no wheels for some Python
    # versions. Without it Japanese titles are simply shown unmodified.
    cutlet = None
import requests
import threading
import time
from io import BytesIO


class SpotifyApp(base_app.BaseApp):
    def __init__(self):
        super().__init__()
        self.spotify = spotify_api.SpotifyApi(settings.keys)

        self.last_response = None
        self.last_art_url = None
        self.art_img = Image.new("RGB", (settings.canvas_height, settings.canvas_height), settings.background_color)
        self.is_playing, self.progress_ms, self.duration_ms, self.response, self.art_url, self.artist, self.title = False, 1, 1, "", "", "", ""
        self.raw_artist, self.raw_title = "", ""
        self.artist_animation_cnt, self.title_animation_cnt = 0, 0

        self.animation_speed = 1
        self.katsu = cutlet.Cutlet() if cutlet is not None else None
        self.volume_bar_until = 0.0
        self.volume_bar_showing = False

        # Device picker
        self.device_menu = False
        self.no_active_device = False
        self.devices = []
        self.device_index = 0
        self.devices_fetching = False
        self.last_device_fetch = 0.0

        self.update_image_event = threading.Event()
        self.art_updated = False
        threading.Thread(
            None, self.update_image_async, daemon=True, name="spotify-art"
        ).start()

    def set_active(self, active: bool) -> None:
        # Poll often while the screen is visible, lazily in the background.
        self.spotify.set_poll_interval(2 if active else 15)
        if active:
            # Warm the device/volume cache when the screen becomes visible.
            self._start_device_fetch(force=True)

    def update(self) -> bool:
        update = self.update_api()

        # The image worker runs separately; redraw as soon as it finishes.
        if self.art_updated:
            self.art_updated = False
            update = True

        volume_bar_visible = time.monotonic() < self.volume_bar_until
        if volume_bar_visible != self.volume_bar_showing:
            self.volume_bar_showing = volume_bar_visible
            update = True

        # Poll quickly only when the visible screen is actually playing.
        # Paused/blanked screens can back off significantly.
        if not settings.display_on:
            self.spotify.set_poll_interval(15)
        elif self.is_playing:
            self.spotify.set_poll_interval(2)
        else:
            self.spotify.set_poll_interval(5)

        if self.device_menu:
            update = self._update_device_menu() or update
        elif not settings.input.held:
            update = super().update() or update
            update = self._handle_playback_buttons() or update
        elif not settings.input_disabled:
            update = self._handle_held_controls() or update

        return update or self.is_animating()

    # --------------------------------------------------------------- controls

    def _handle_playback_buttons(self) -> bool:
        value = settings.input.value
        if value == settings.InputStatus.SINGLE_PRESS:
            if self.is_playing:
                self.spotify.pause_playback()
            else:
                self.spotify.resume_playback()
            return True
        if value == settings.InputStatus.DOUBLE_PRESS:
            self.spotify.next_track()
            return True
        if value == settings.InputStatus.TRIPLE_PRESS:
            self._open_device_menu()
            return True
        return False

    def _handle_held_controls(self) -> bool:
        update = self._handle_playback_buttons()
        delta = settings.input.encoder_delta
        if delta:
            self.spotify.change_volume(delta)
            self.volume_bar_until = time.monotonic() + 1.5
            update = True
        return update

    def _update_device_menu(self) -> bool:
        self._maybe_fetch_devices()
        update = False
        delta = settings.input.encoder_delta
        value = settings.input.value

        if delta:
            if self.devices:
                self.device_index = (self.device_index + delta) % len(self.devices)
            else:
                self._start_device_fetch(force=True)
            update = True

        if value == settings.InputStatus.SINGLE_PRESS:
            if self.devices:
                self.device_index %= len(self.devices)
                device = self.devices[self.device_index]
                if self.spotify.transfer_to_device(device.get('id')):
                    self.device_menu = False
            else:
                self._start_device_fetch(force=True)
            update = True
        elif value == settings.InputStatus.DOUBLE_PRESS:
            self.device_menu = False
            update = True
        elif value == settings.InputStatus.TRIPLE_PRESS:
            self._start_device_fetch(force=True)
            update = True

        return update

    def _open_device_menu(self) -> None:
        self.device_menu = True
        self.device_index = 0
        if self.devices:
            self.device_index %= len(self.devices)
            for i, device in enumerate(self.devices):
                if device.get('is_active'):
                    self.device_index = i
                    break
        self._start_device_fetch(force=not self.devices)
        settings.mark_changed()

    def _maybe_fetch_devices(self) -> None:
        if self.devices_fetching:
            return
        if (time.monotonic() - self.last_device_fetch) < 5.0:
            return
        self._start_device_fetch()

    def _start_device_fetch(self, force: bool = False) -> None:
        if self.devices_fetching:
            return
        if not force and (time.monotonic() - self.last_device_fetch) < 5.0:
            return
        self.devices_fetching = True
        threading.Thread(
            target=self._fetch_devices_async, daemon=True, name="spotify-devices"
        ).start()

    def _fetch_devices_async(self) -> None:
        try:
            new_devices = self.spotify.fetch_devices()

            selected_id = None
            if self.devices and 0 <= self.device_index < len(self.devices):
                selected_id = self.devices[self.device_index].get('id')

            self.devices = new_devices

            if selected_id:
                for i, device in enumerate(self.devices):
                    if device.get('id') == selected_id:
                        self.device_index = i
                        break
                else:
                    self.device_index = 0
            else:
                self.device_index = 0
            self.last_device_fetch = time.monotonic()
        finally:
            self.devices_fetching = False
            settings.mark_changed()

    def is_animating(self) -> bool:
        if (
            self.device_menu
            or self.no_active_device
            or not settings.display_on
            or self.animation_speed <= 0
        ):
            return False
        return (
            self.font.getlength(self.artist) > 31
            or self.font.getlength(self.title) > 31
        )

    def update_image_async(self):
        while True:
            self.update_image_event.wait()
            self.update_image_event.clear()
            art_url = self.art_url
            if not art_url:
                continue
            try:
                response = requests.get(art_url, timeout=10)
                response.raise_for_status()
                img = Image.open(BytesIO(response.content))
                self.art_img = img.resize((settings.canvas_height, settings.canvas_height), resample=Image.LANCZOS)
                self.art_updated = True
                settings.wake_event.set()
                if settings.debug:
                    print("Spotify: album art updated")
            except Exception as e:
                print("Spotify: could not load album art:", e)

    # --------------------------------------------------------------- rendering

    def generate(self) -> Image:
        if self.device_menu:
            frame = self.generate_device_menu()
        elif self.no_active_device:
            frame = self.generate_no_device()
        else:
            frame = self.generate_now_playing()

        if not settings.input.horizontal:
            rotatedFrame: Image = Image.new("RGB", (settings.canvas_width, settings.canvas_height), settings.background_color)
            rotatedFrame.paste(frame.rotate(90, expand=True), (0, -settings.canvas_height))
            rotatedFrame.paste(frame.rotate(90, expand=True), (settings.canvas_height, 0))
            frame = rotatedFrame

        super().postprocessing(frame)
        return frame

    def generate_now_playing(self) -> Image:
        frame: Image = Image.new("RGB", (settings.canvas_width, settings.canvas_height), settings.background_color)
        canvas: ImageDraw = ImageDraw.Draw(frame)
        self.drawPlayPause(canvas)

        # Progress bar, briefly replaced by a green volume bar while adjusting.
        show_volume = (
            time.monotonic() < self.volume_bar_until
            and self.spotify.get_active_device() is not None
        )
        if show_volume:
            canvas.line((38, 17, 57, 17), fill=(100, 100, 100))
            volume = max(0, min(100, int(round(self.spotify.get_cached_volume()))))
            canvas.line((38, 17, 38 + round(19 * volume / 100), 17), fill=(0, 255, 0))
        else:
            canvas.line((38,17,57,17), fill=(100,100,100))
            canvas.line((38,17,38+round(((self.progress_ms / self.duration_ms) * 100) // 5),17), fill=(180,180,180))

        #draw artist
        self.draw_artist(canvas)

        #draw title
        self.draw_title(canvas)

        canvas.rectangle((0,0,33,32), fill=(0,0,0))

        #draw image
        if self.art_img is not None:
            frame.paste(self.art_img, (0,0))

        return frame

    def generate_no_device(self) -> Image:
        frame: Image = Image.new("RGB", (settings.canvas_width, settings.canvas_height), settings.background_color)
        canvas: ImageDraw = ImageDraw.Draw(frame)
        canvas.text((0, 4), "No active", fill=settings.text_color, font=self.font)
        canvas.text((0, 14), "device", fill=settings.text_color, font=self.font)
        canvas.text((0, 24), "3x: devices", fill=settings.text_color, font=self.font)
        return frame

    def generate_device_menu(self) -> Image:
        frame: Image = Image.new("RGB", (settings.canvas_width, settings.canvas_height), settings.background_color)
        canvas: ImageDraw = ImageDraw.Draw(frame)

        if not self.devices:
            canvas.text((0, 4), "No devices", fill=settings.text_color, font=self.font)
            canvas.text((0, 14), "Open Spotify", fill=settings.text_color, font=self.font)
            canvas.text((0, 24), "on a device", fill=settings.text_color, font=self.font)
            return frame

        visible = 4
        count = len(self.devices)
        if count > visible:
            start = max(0, min(self.device_index - 1, count - visible))
        else:
            start = 0

        for row, i in enumerate(range(start, min(start + visible, count))):
            device = self.devices[i]
            marker = ">" if i == self.device_index else " "
            if device.get('is_active') and i != self.device_index:
                marker = "*"
            name = (device.get('name') or "?").strip()
            canvas.text(
                (0, 2 + row * 7),
                (marker + name)[:20],
                fill=settings.text_color,
                font=self.font,
            )

        return frame

    def drawPlayPause(self, canvas):
        if not self.is_playing:
            canvas.line((45,21,45,27), fill = settings.play_color)
            canvas.line((46,22,46,26), fill = settings.play_color)
            canvas.line((47,22,47,26), fill = settings.play_color)
            canvas.line((48,23,48,25), fill = settings.play_color)
            canvas.line((49,23,49,25), fill = settings.play_color)
            canvas.line((50,24,50,24), fill = settings.play_color)
        else:
            canvas.line((45,21,45,27), fill = settings.play_color)
            canvas.line((46,21,46,27), fill = settings.play_color)
            canvas.line((49,21,49,27), fill = settings.play_color)
            canvas.line((50,21,50,27), fill = settings.play_color)

    def draw_artist(self, canvas):
        artist_len = self.font.getlength(self.artist)
        if artist_len > 31:
            spacer = "     "
            canvas.text((34-self.artist_animation_cnt, 9), self.artist + spacer + self.artist, settings.artist_color, font = self.font)
            self.artist_animation_cnt += self.animation_speed
            if self.artist_animation_cnt >= self.font.getlength(self.artist + spacer):
                self.artist_animation_cnt = 0
        else:
            self.artist_animation_cnt = 0
            canvas.text((34-self.artist_animation_cnt, 9), self.artist, settings.artist_color, font = self.font)

    def draw_title(self, canvas):
        title_len = self.font.getlength(self.title)
        if title_len > 31:
            spacer = "   "
            canvas.text((34-self.title_animation_cnt, 2), self.title + spacer + self.title, settings.title_color, font = self.font)
            self.title_animation_cnt += self.animation_speed
            if self.title_animation_cnt >= self.font.getlength(self.title + spacer):
                self.title_animation_cnt = 0
        else:
            self.title_animation_cnt = 0
            canvas.text((34-self.title_animation_cnt, 2), self.title, settings.title_color, font = self.font)

    def translate(self):
        if self.katsu is None:
            return
        backup = self.artist
        self.artist = self.katsu.romaji(self.artist)
        if self.artist.__contains__("????"):
            self.artist = backup

        backup = self.title
        self.title = self.katsu.romaji(self.title)
        if self.title.__contains__("????"):
            self.title = backup

    # ------------------------------------------------------------------- API

    def update_api(self) -> bool:
        response = self.spotify.getCurrentPlayback()
        if response is None:
            if self.spotify.has_polled:
                # Keep the active-device/volume cache fresh when playback is
                # idle or the device changed externally.
                self._maybe_fetch_devices()
                self.no_active_device = self.spotify.get_active_device() is None
            return False

        self.no_active_device = False
        changed = response != self.last_response
        self.response = response
        (artist, title, art_url, is_playing, progress_ms, duration_ms) = response
        artist = artist or ""
        title = title or ""

        # Only re-run Romanization when the track metadata actually changed.
        if (artist, title) != (self.raw_artist, self.raw_title):
            self.raw_artist, self.raw_title = artist, title
            self.artist, self.title = artist, title
            self.translate()

        self.is_playing = bool(is_playing)
        self.progress_ms = progress_ms or 0
        self.duration_ms = duration_ms or 1

        if art_url and art_url != self.last_art_url:
            self.last_art_url = art_url
            self.art_url = art_url
            self.update_image_event.set()
            changed = True

        self.last_response = response
        return changed
