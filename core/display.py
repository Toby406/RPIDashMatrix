import sys
from core import settings

#setup rgbmatrixlibary, fallback to virtual display if not found
sys.path.append(settings.rgbmatrixlib_path)
print("Loading rgbmatrix from: " + settings.rgbmatrixlib_path)

try:
    from rgbmatrix import RGBMatrix, RGBMatrixOptions
except:
    from RGBMatrixEmulator import RGBMatrix, RGBMatrixOptions

#setup display
options: RGBMatrixOptions = RGBMatrixOptions()

#important options
options.drop_privileges = False
options.rows = settings.canvas_height
options.cols = settings.canvas_width
options.hardware_mapping = "regular"

# HUB75 panels with FM6126A/FM6127 driver chips need a configuration-register
# init sequence before they show anything. The rgbmatrix library sends it when
# panel_type is set; this is the same sequence reset.py used to send manually.
if settings.panel_type:
    options.panel_type = settings.panel_type

options.gpio_slowdown = 3

#other options
options.daemon = False
options.show_refresh_rate = 0
# options.pwm_lsb_nanoseconds = 80
# options.limit_refresh_rate_hz = 150
options.brightness = settings.default_brightness

# Enable if you want to rotate the display 180 degrees
# options.pixel_mapper_config = "U-mapper;Rotate:180"

matrix: RGBMatrix = RGBMatrix(options=options)

# RGBMatrixEmulator (at least <= 0.20.0) does not allocate the canvas in its
# constructor, so the first SetImage() would fail. Creating a frame canvas up
# front is also the canonical usage of the real rgbmatrix library.
matrix.CreateFrameCanvas()

#base display features

# Listeners are notified whenever the visible display state changes, so other
# integrations (e.g. Home Assistant) can publish the new brightness/on-off state.
_state_listeners = []

def add_state_listener(callback):
    if callback not in _state_listeners:
        _state_listeners.append(callback)

def remove_state_listener(callback):
    try:
        _state_listeners.remove(callback)
    except ValueError:
        pass

def _notify_state_changed():
    for callback in list(_state_listeners):
        try:
            callback()
        except Exception as e:
            print("Display: state listener failed:", e)

def set_display(on: bool):
    on = bool(on)
    if settings.display_on == on:
        return
    settings.display_on = on
    # Make the main loop push the new blank/normal frame immediately.
    settings.mark_changed()
    if settings.debug:
        print("Display on: " + str(settings.display_on))
    _notify_state_changed()

def toggle_display():
    set_display(not settings.display_on)

def set_brightness(value: int):
    value = max(0, min(100, int(value)))
    if value == settings.default_brightness:
        return
    settings.default_brightness = value
    matrix.brightness = value
    # The emulator (and some hardware setups) picks up brightness on the next
    # frame push; request one so the change is visible immediately.
    settings.mark_changed()
    _notify_state_changed()

def decrease_brightness():
    set_brightness(settings.default_brightness - 5)

def increase_brightness():
    set_brightness(settings.default_brightness + 5)

def change_brightness(steps: int):
    """Change brightness by ``steps`` detents (5% each)."""
    set_brightness(settings.default_brightness + 5 * steps)
