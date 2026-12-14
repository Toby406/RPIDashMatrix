import configparser
from collections import deque
from enum import Enum
import os
import threading
from PIL import Image
from dataclasses import dataclass, field

# Set path to main directory
current_path: str = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))

# Set path to config file
config_path: str = current_path + "/config.ini"
print("Loading config from: " + config_path)

# Load config file
configs = configparser.ConfigParser()
parsed_configs: list[str] = configs.read(config_path)

# Set path to key file
key_path: str = current_path + "/keys.ini"
print("Loading key from: " + key_path)

# Load key file (no interpolation: secrets may contain '%' characters)
keys = configparser.ConfigParser(interpolation=None)
parsed_keys: list[str] = keys.read(key_path)


# Check if config file was loaded
if len(parsed_configs) == 0:
    print("Error: Config file not found.")
    exit(1)

# Check if key file was loaded
if len(parsed_keys) == 0:
    print("Error: Key file keys.ini not found.")
    exit(1)

# Keep the secrets file private when it exists (it is already gitignored).
try:
    if os.path.exists(key_path) and (os.stat(key_path).st_mode & 0o077):
        os.chmod(key_path, 0o600)
        print("Restricted permissions of keys.ini to 0600.")
except OSError:
    pass

# Generate other paths from config file

font_path: str = current_path + configs["PATHS"]["font_path"]
rgbmatrixlib_path: str = current_path + configs["PATHS"]["rgbmatrixlib_path"]

# Load display settings

canvas_width: int = configs.getint("DISPLAY", "canvas_width", fallback=64)
canvas_height: int = configs.getint("DISPLAY", "canvas_height", fallback=32)
default_brightness: int = configs.getint("DISPLAY", "default_brightness", fallback=50)
panel_type: str = (configs.get("DISPLAY", "panel_type", fallback="FM6126A") or "").strip()
blank_screen: Image = Image.new("RGB", (canvas_width, canvas_height), (0, 0, 0))

# Pin configuration
enc_switch: int = configs.getint("PINS", "enc_switch", fallback=5)
enc_A: int = configs.getint("PINS", "enc_A", fallback=13)
enc_B: int = configs.getint("PINS", "enc_B", fallback=6)
tilt: int = configs.getint("PINS", "tilt", fallback=26)

# Encoder / button tuning
enc_bouncetime: int = configs.getint("CONTROLS", "enc_bouncetime", fallback=1)
enc_steps_per_detent: int = configs.getint(
    "CONTROLS", "enc_steps_per_detent", fallback=4
)
enc_switch_pull_up: bool = configs.getboolean(
    "CONTROLS", "enc_switch_pull_up", fallback=False
)
enc_reverse: bool = configs.getboolean("CONTROLS", "enc_reverse", fallback=False)
long_press_time: float = configs.getfloat(
    "CONTROLS", "long_press_time", fallback=0.5
)
click_window: float = configs.getfloat("CONTROLS", "click_window", fallback=0.3)
tilt_settle_time: float = configs.getfloat(
    "CONTROLS", "tilt_settle_time", fallback=0.4
)

# Departure app
departure_url: str = configs.get(
    "DEPARTURES", "url", fallback="https://api.transitous.org/api"
).strip()


def _private_departure_value(option: str, env_var: str) -> str:
    value = os.environ.get(env_var, "").strip()
    if value:
        return value
    value = (keys.get("DEPARTURES", option, fallback="") or "").strip()
    if value:
        return value
    return (configs.get("DEPARTURES", option, fallback="") or "").strip()


departure_station_name: str = _private_departure_value(
    "station_name", "DEPARTURE_STATION_NAME"
)
departure_station_id: str = _private_departure_value(
    "station_id", "DEPARTURE_STATION_ID"
)
departure_line: str = configs.get("DEPARTURES", "line", fallback="4").strip()
departure_direction: str = configs.get(
    "DEPARTURES", "direction", fallback="Garbsen"
).strip()
departure_walk_minutes: int = configs.getint(
    "DEPARTURES", "walk_minutes", fallback=5
)
departure_refresh_seconds: int = configs.getint(
    "DEPARTURES", "refresh_seconds", fallback=30
)

# Unit configuration
temp_unit: str = configs.get("UNITS", "temp_unit", fallback="C")

# Color configuration
text_color: tuple[int, int, int] = (255, 255, 255)
title_color: tuple[int, int, int] = (255, 255, 255)
artist_color: tuple[int, int, int] = (255, 255, 255)
play_color: tuple[int, int, int] = (255, 255, 255)
background_color: tuple[int, int, int] = (0, 0, 0)

light_pink: tuple[int, int, int] = (255,219,218)
dark_pink: tuple[int, int, int] = (219,127,142)
white: tuple[int, int, int] = (230,255,255)

# User preferences
#initial app id
current_horizontal_app_id: int = configs.getint("USER", "init_app_id", fallback=0)
current_vertical_app_id: int = configs.getint("USER", "init_app_id_v", fallback=0)



#Print debug messages
debug: bool = True

#constants
class InputStatus(Enum):
    NOTHING = 1
    SINGLE_PRESS = 2
    DOUBLE_PRESS = 3
    TRIPLE_PRESS = 4
    LONG_PRESS = 5
    ENCODER_INCREASE = 6
    ENCODER_DECREASE = 7
    
#Global variables
display_on: bool = True
input_disabled: bool = True

@dataclass()
class InputData:
    value: InputStatus = InputStatus.NOTHING
    horizontal: bool = True
    held: bool = False
    pressed: bool = False
    # Encoder detents are queued so fast turns do not get collapsed into a
    # single event by the ~10 Hz main loop. Positive = clockwise.
    encoder_events: deque = field(default_factory=deque)
    encoder_delta: int = 0

input: InputData = InputData()

# Wakes the main loop immediately when something changed (input, API data,
# artwork, display state). It waits on this instead of busy-polling.
wake_event: threading.Event = threading.Event()

# Monotonic change counter. Main compares snapshots instead of clearing a
# boolean, so a change arriving during a frame update is never lost.
change_counter: int = 0
_change_lock = threading.Lock()

def mark_changed() -> None:
    global change_counter
    with _change_lock:
        change_counter += 1
    wake_event.set()



vertical_app_list: list = []
