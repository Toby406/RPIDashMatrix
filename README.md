# RPIDashMatrix

Raspberry Pi LED matrix dashboard (64x32). This setup is also fully runnable on a
regular PC - without a Pi, display hardware or rotary encoder - through
[RGBMatrixEmulator](https://github.com/ty-porter/RGBMatrixEmulator) and a
simulated (keyboard driven) input.

## Setup (development without Raspberry Pi)

    python3 -m venv .venv
    .venv/bin/pip install --upgrade pip
    .venv/bin/pip install -r requirements.txt

Create the (gitignored) secrets file once:

    cp keys.example.ini keys.ini

The app already runs fine with the empty template - fill in your Spotify
credentials only if you want to use the Spotify screen (see below).

> Note: `cutlet` (optional Japanese title Romanization) is skipped on Python
> versions for which its `fugashi`/MeCab dependency has no wheels (e.g. 3.15).
> Everything else works; Japanese titles are just shown unmodified.

## Run

    .venv/bin/python Main.py

The matrix opens in the browser at http://localhost:8888 (see
`emulator_config.json`). While the virtual input is active you can control the
"hardware" from the terminal:

| Key       | Effect                                          |
|-----------|-------------------------------------------------|
| `a` / `d` | rotate encoder left / right (e.g. switch app)   |
| `space`   | press the encoder button (tap twice/thrice for double/triple) |
| `g`       | toggle held state (simulates a long press)      |
| `h`       | toggle tilt switch                              |
| `q`       | quit                                            |

### Physical controls

- **Rotate**: switch apps.
- **Single press**: Spotify play/pause. On the Home screen it does nothing.
- **Double press**: Spotify next track.
- **Triple press**: open the Spotify device list.
- **Long press**: enter/exit adjust mode. While in adjust mode, rotate to
  change brightness (Home) or volume (Spotify). While adjusting Spotify
  volume, the progress bar is briefly replaced by a green volume bar.
- **Device list**: triple press to open it, rotate to select a device, single
  press to play there, double press to close, triple press to refresh. When
  Spotify has no active device, the screen shows
  a `3x: devices` hint instead of opening the list automatically.

The old press-and-rotate animation-speed control is gone.

### Headless machines

If there is no graphical browser available, set `"display_adapter": "terminal"`
in `emulator_config.json` to render the matrix directly in the terminal
instead of starting the web server. The keyboard controls above keep working.

## Spotify

1. Create an app at https://developer.spotify.com/dashboard and add this
   **Redirect URI** (it must match exactly):

       http://127.0.0.1:8080/callback

2. Put the app's client id and secret into `keys.ini`:

       [Spotify]
       client_id = ...
       client_secret = ...
       redirect_uri = http://127.0.0.1:8080/callback

   Environment variables take precedence over `keys.ini`, which is handy for
   services/containers: `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`,
   `SPOTIFY_REDIRECT_URI`.

3. Do the one-time login:

       .venv/bin/python spotify_login.py

   This opens the Spotify authorization page and captures the OAuth callback
   with a small local web server - nothing needs to be copy/pasted. Use
   `--force` to discard the token and log in again (e.g. another account).

4. Start the dashboard. On later runs the cached token is refreshed
   automatically. If the login is ever revoked, run `spotify_login.py` again;
   a running dashboard reconnects by itself.

### Where credentials are stored

* `keys.ini` is gitignored and the app restricts it to mode `0600`.
* The OAuth token is written to
  `$XDG_CONFIG_HOME/RPIDashMatrix/spotify_token.json`
  (default `~/.config/RPIDashMatrix/spotify_token.json`) with mode `0600`,
  independent of the working directory. Override the location with
  `SPOTIFY_TOKEN_FILE=/some/path.json` if needed.
* A token from older versions (`~/.cache/myapp/spotify_token.json`) is migrated
  automatically.

### Login from another machine (SSH)

The callback always goes to `127.0.0.1:8080`, so forward that port when
running the login over SSH:

    ssh -L 8080:127.0.0.1:8080 <user>@<pi>
    .venv/bin/python spotify_login.py

Then open the printed URL in the browser on your laptop. If the callback still
cannot reach the Pi (e.g. no tunnel), the login helper also offers a paste
fallback: copy the full URL you were redirected to and paste it into the
terminal.

## Departures

The departure screen uses the open [Transitous](https://transitous.org/)
MOTIS API and shows the next matching departure plus a green/yellow/red
urgency scale. Non-secret settings go in `config.ini`:

```ini
[DEPARTURES]
url = https://api.transitous.org/api
line = 4
direction = Garbsen
walk_minutes = 5
refresh_seconds = 30
```

The private stop name/ID go in `keys.ini` (gitignored) or environment
variables `DEPARTURE_STATION_NAME` / `DEPARTURE_STATION_ID`:

```ini
[DEPARTURES]
station_name =
station_id =
```

The scale uses `walk_minutes` as the hard limit:

- **Green**: departure in at least `walk_minutes + 3`
- **Yellow**: `walk_minutes` to `walk_minutes + 3`
- **Red**: less than `walk_minutes`

If station lookup fails, put the Transitous/MOTIS stop ID into `station_id`
in `keys.ini` and restart. Transitous data sources and attribution:
https://transitous.org/sources/

The app runs in the normal app rotation and can be selected from Home
Assistant.

## Home Assistant

This repository ships a small Home Assistant custom integration that talks to
the dashboard's local HTTP API. No extra broker and no YAML required.

1. The HTTP API is enabled in `config.ini`:

       [HTTP]
       enabled = true
       host = 0.0.0.0
       port = 8081

   Optionally protect it with a shared token in `keys.ini` (gitignored) or via
   the `HTTP_TOKEN` environment variable:

       [HTTP]
       token = some-long-random-string

2. Copy the integration into your Home Assistant config directory and restart
   Home Assistant:

       cp -r custom_components/rpidashmatrix <HA config>/custom_components/

   Or deploy it over SSH from this machine:

       ./deploy_homeassistant.sh                      # dietpi@192.168.1.244
       ./deploy_homeassistant.sh user@host /path/to/config

   The script auto-detects common HA config directories (including DietPi's
   `/mnt/dietpi_userdata/homeassistant`) and copies only
   `custom_components/rpidashmatrix`. On DietPi the config is owned by the
   `homeassistant` user, so the script automatically uses `sudo` for the
   install and fixes ownership; you may be prompted for the `dietpi` password.
   The transfer uses tar over SSH, so it works even if the remote host has no
   `scp`/`sftp-server` installed. Use `HA_RESTART=1` to also restart
   `home-assistant.service`:

       HA_RESTART=1 ./deploy_homeassistant.sh

   If you use [HACS](https://hacs.xyz/), add this repository as a custom
   repository and install **RPI Dash Matrix** instead.

3. In Home Assistant go to **Settings → Devices & Services → Add Integration**,
   search for **RPI Dash Matrix**, and enter the dashboard's IP, port `8081`,
   and the token if you set one.

4. HA creates a device **RPI Dash Matrix** with a **Display** light entity.
   Brightness `0-100` maps to the panel brightness; turning it off blanks the
   panel, turning it on restores the last brightness.

The integration polls every 10 seconds and refreshes immediately after a
command. The dashboard must be reachable from the HA host; a DHCP reservation
or static IP is recommended.

HTTP API endpoints (token via `X-API-Token` header when configured):

| Endpoint | Method | Body |
|----------|--------|------|
| `/api/state` | GET | – |
| `/api/health` | GET | – |
| `/api/display` | POST | `{"on": true}` |
| `/api/brightness` | POST | `{"brightness": 42}` |
| `/api/on` / `/api/off` | POST | – |
| `/api/app` | POST | `{"app": "Departures"}` |
| `/api/apps` | GET | – |

### Workday schedule

The integration creates a **Active app** select entity with the options
`Home`, `Spotify`, and `Departures`. Use a normal Home Assistant automation:

```yaml
automation:
  - alias: Show departures before work
    triggers:
      - trigger: time
        at: "07:00:00"
    conditions:
      - condition: state
        entity_id: binary_sensor.workday
        state: "on"
    actions:
      - action: select.select_option
        target:
          entity_id: select.rpi_dash_matrix_active_app
        data:
          option: "Departures"

  - alias: Leave departures after work window
    triggers:
      - trigger: time
        at: "09:00:00"
    conditions:
      - condition: state
        entity_id: binary_sensor.workday
        state: "on"
    actions:
      - action: select.select_option
        target:
          entity_id: select.rpi_dash_matrix_active_app
        data:
          option: "Home"
```

## Performance / power

The dashboard is built around background threads and an event-driven main loop:

* Encoder/button/HTTP/artwork/API changes wake the main loop immediately.
* The frame is only pushed to the matrix when it actually changed.
* Idle timeout is 1 s (5 s while the panel is blanked); 10 Hz is used only
  while text is scrolling.
* Spotify polling is adaptive: 2 s while playing, 5 s while paused, 15 s when
  the Spotify screen is inactive or the panel is blanked.
* Network, artwork, button timers and the HTTP API all run off the main thread.

On the development machine the idle process stays around 0% CPU; the same
event-driven loop runs on the Pi.

## Raspberry Pi

Nothing changes on the real Pi: `RPi.GPIO` and `gpiozero` are used
automatically when available, and `core/display.py` falls back to the real
`rgbmatrix` library as soon as the `rpi-rgb-led-matrix` submodule is built.

### Panel initialization (`reset.py`)

Some HUB75 panels use FM6126A/FM6127 driver chips that need a small
configuration-register init sequence before they show anything. The old
`reset.py` script bit-banged that sequence manually on every boot.

The rgbmatrix library implements the same sequence for `FM6126A` and `FM6127`.
Set it in `config.ini`:

```ini
[DISPLAY]
panel_type = FM6126A
```

The library now sends the init sequence automatically when the matrix is
created, so `reset.py` is normally no longer needed. `reset.py` is kept as a
troubleshooting fallback for panels whose chain configuration differs; run it
before `Main.py` if you ever need it. Use `FM6127` for FM6127 panels, or leave
`panel_type` blank to skip initialization.

### Encoder

The physical encoder is decoded as a quadrature sequence with its initial
state read from the pins at startup. Detents are queued, so fast turns are
applied in batches instead of being collapsed by the main loop.

The button uses a non-blocking click state machine. A long press toggles held
mode; while held, turning the encoder changes brightness on the Home screen and
volume/animation speed on Spotify.

Tuning knobs live in `config.ini`:

```ini
[CONTROLS]
; hardware debounce in ms (1-5 typical)
enc_bouncetime = 1
; use 2 for encoders that click every half cycle
enc_steps_per_detent = 4
; try true if the push button is unreliable
enc_switch_pull_up = false
; flip if the encoder turns the wrong way
enc_reverse = false
; seconds
long_press_time = 0.5
; double/triple click window in seconds
click_window = 0.3
; wait this long for the tilt switch to settle
tilt_settle_time = 0.4
```

If the knob moves in the wrong direction set `enc_reverse = true` (or swap
`enc_A` and `enc_B` in `[PINS]`). The tilt switch uses a 0.1 s bounce filter
plus the `tilt_settle_time` window, so table bumps don't flip the screen.
