import sys, signal, os

from core import settings

# Always run from the project root so that relative assets and the
# emulator configuration (emulator_config.json) resolve reliably.
# This must happen before core.display is imported, because the RGB matrix
# (or emulator) is constructed at import time.
os.chdir(settings.current_path)

from core import display, controls
from core import http_api
from apps import hello_app, home_app, spotify_app as spo, departure_app

from PIL import Image
import logging

running: bool = True

def _set_app_active(app, active: bool) -> None:
    callback = getattr(app, "set_active", None)
    if callable(callback):
        callback(active)

def main():
    logging.getLogger().setLevel(logging.INFO)

    # Optional local HTTP API for the Home Assistant custom integration.
    http_server = http_api.HttpApiServer(settings.configs, settings.keys, display)
    http_server.start()

    #setup apps
    settings.vertical_app_list = [
        home_app.HomeApp(),
        spo.SpotifyApp(),
        departure_app.DepartureApp(),
    ]
    
    frame: Image = settings.blank_screen
    frame_changed: bool = True
    first_frame: bool = True
    last_change: int = settings.change_counter
    active_app_id: int = settings.current_vertical_app_id
    _set_app_active(settings.vertical_app_list[active_app_id], True)

    try:
        #main loop
        while running:
            # Snapshot the change counter. Changes arriving during this
            # iteration are picked up on the next pass instead of being lost.
            current_change: int = settings.change_counter

            # Drain all pending encoder detents. Multiple fast steps must not
            # be collapsed into a single event by the main loop.
            encoder_delta = 0
            while settings.input.encoder_events:
                encoder_delta += settings.input.encoder_events.popleft()
            settings.input.encoder_delta = encoder_delta

            #check if display needs to be updated
            update_display: bool = (
                settings.vertical_app_list[settings.current_vertical_app_id].update()
                or current_change != last_change
                or first_frame
            )
            first_frame = False

            #let apps know when they become (in)active, e.g. to pause API polling
            if settings.current_vertical_app_id != active_app_id:
                _set_app_active(settings.vertical_app_list[active_app_id], False)
                active_app_id = settings.current_vertical_app_id
                _set_app_active(settings.vertical_app_list[active_app_id], True)
                if settings.debug:
                    print("Active app:", type(settings.vertical_app_list[active_app_id]).__name__)
                update_display = True

            #update display only when something actually changed
            if update_display:
                settings.input.value = settings.InputStatus.NOTHING
                if settings.display_on:
                    frame = settings.vertical_app_list[settings.current_vertical_app_id].generate()
                else:
                    frame = settings.blank_screen
                frame_changed = True

            if frame_changed:
                if frame.mode != "RGB":
                    frame = frame.convert("RGB")
                display.matrix.SetImage(frame)
                frame_changed = False
            
            last_change = current_change
            settings.input.encoder_delta = 0

            # Sleep until input/API/artwork arrives. Only poll at 10 Hz while
            # an animation is actually running; otherwise 1 Hz (5 Hz when the
            # panel is blanked) is plenty.
            active_app = settings.vertical_app_list[settings.current_vertical_app_id]
            animated = getattr(active_app, "is_animating", None)
            if not settings.display_on:
                timeout = 5.0
            elif animated is not None and animated():
                timeout = 0.1
            else:
                timeout = 1.0
            settings.wake_event.wait(timeout)
            settings.wake_event.clear()
    finally:
        http_server.stop()
        
#Setup interrupt with Ctrl-C
def signal_handler(signal, frame):
    global running
    running = False
    settings.wake_event.set()
    print("\nprogram exiting gracefully")

signal.signal(signal.SIGINT, signal_handler)


if __name__ == "__main__":
    main()
    sys.exit(0)
