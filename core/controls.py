import threading

from core import settings

try:
    from gpiozero import Button as _GpioButton
except ImportError:
    _GpioButton = None


class VirtualButton:
    """Drop-in replacement for gpiozero.Button on systems without GPIO.

    Provides the same attributes/flags that the code below relies on and lets
    the simulated input (see core.virtual_input) trigger the callbacks.
    """

    def __init__(
        self, num, pull_up=False, bounce_time=None, register_press=True, hold_time=None
    ):
        self.num = num
        self.pull_up = pull_up
        self.bounce_time = bounce_time
        self.hold_time = hold_time
        self.is_pressed = False
        self.is_active = False
        self.when_pressed = lambda: None
        self.when_released = lambda: None
        self.when_held = lambda: None
        if register_press:
            from core import virtual_input
            virtual_input.register("button_press", self._simulate_press)

    def _simulate_press(self):
        # Simulate a short tap: fire the press callback immediately and release
        # shortly after, so the click-counting state machine sees a release.
        self.is_pressed = True
        self.is_active = True
        release_timer = threading.Timer(0.05, self._simulate_release)
        release_timer.daemon = True
        release_timer.start()
        if self.when_pressed:
            self.when_pressed()

    def _simulate_release(self):
        self.is_pressed = False
        self.is_active = False
        if self.when_released:
            self.when_released()

    def close(self):
        pass


def _create_button(
    pin, pull_up=False, bounce_time=None, register_press=True, hold_time=None
):
    """Return a real gpiozero Button when possible, otherwise a virtual one."""
    if _GpioButton is not None:
        try:
            kwargs = {
                "pull_up": pull_up,
                "bounce_time": bounce_time or 0.1,
            }
            if hold_time is not None:
                kwargs["hold_time"] = hold_time
            return _GpioButton(pin, **kwargs)
        except Exception as e:
            print(
                "gpiozero Button for pin {} unavailable ({}); using virtual button".format(
                    pin, e
                )
            )
    return VirtualButton(
        pin,
        pull_up=pull_up,
        bounce_time=bounce_time,
        register_press=register_press,
        hold_time=hold_time,
    )


# A click must be released and then stay idle for this long to be counted.
# This keeps a held button from firing a click and then a long press.
CLICK_WINDOW = max(0.1, float(settings.click_window))
LONG_PRESS_TIME = max(0.2, float(settings.long_press_time))

_press_lock = threading.Lock()
_press_count = 0
_press_timer = None
_held_fired = False


def long_press():
    if settings.debug:
        print("Held")
    settings.input.held = not settings.input.held
    # Controls such as Spotify volume are only active in held mode.
    settings.input_disabled = not settings.input.held
    settings.mark_changed()


def _on_button_pressed():
    global _press_count, _press_timer, _held_fired
    with _press_lock:
        _press_count += 1
        _held_fired = False
        if _press_timer is not None:
            _press_timer.cancel()
            _press_timer = None
    settings.input.pressed = True
    settings.mark_changed()
    if settings.debug:
        print("Pressed")


def _on_button_released():
    global _press_timer
    settings.input.pressed = False
    settings.mark_changed()

    with _press_lock:
        if _held_fired:
            # The long press was already handled; do not emit a click too.
            return
        if _press_timer is not None:
            _press_timer.cancel()
        _press_timer = threading.Timer(CLICK_WINDOW, _finalize_presses)
        _press_timer.daemon = True
        _press_timer.start()


def _finalize_presses():
    global _press_count, _press_timer
    with _press_lock:
        count = _press_count
        _press_count = 0
        _press_timer = None
        if _held_fired:
            return

    if count == 1:
        settings.input.value = settings.InputStatus.SINGLE_PRESS
        label = "Single press"
    elif count == 2:
        settings.input.value = settings.InputStatus.DOUBLE_PRESS
        label = "Double press"
    elif count >= 3:
        settings.input.value = settings.InputStatus.TRIPLE_PRESS
        label = "Triple press"
    else:
        return

    settings.mark_changed()
    if settings.debug:
        print(label)


def _on_button_held():
    global _press_count, _press_timer, _held_fired
    with _press_lock:
        _held_fired = True
        _press_count = 0
        if _press_timer is not None:
            _press_timer.cancel()
            _press_timer = None
    long_press()


#setup rotary encoder button
enc_button = _create_button(
    settings.enc_switch,
    pull_up=settings.enc_switch_pull_up,
    bounce_time=0.05,
    hold_time=LONG_PRESS_TIME,
)

enc_button.when_pressed = _on_button_pressed
enc_button.when_released = _on_button_released
enc_button.when_held = _on_button_held


#setup tilt switch
TILT_SETTLE_TIME = max(0.1, float(settings.tilt_settle_time))
_tilt_lock = threading.Lock()
_tilt_timer = None

tiltSwitch = _create_button(
    settings.tilt, pull_up=True, bounce_time=0.1, register_press=False
)
tiltSwitch.when_pressed = lambda: _schedule_tilt()
tiltSwitch.when_released = lambda: _schedule_tilt()


def _schedule_tilt():
    global _tilt_timer
    with _tilt_lock:
        if _tilt_timer is not None:
            _tilt_timer.cancel()
        _tilt_timer = threading.Timer(TILT_SETTLE_TIME, _apply_tilt)
        _tilt_timer.daemon = True
        _tilt_timer.start()


def _apply_tilt():
    state = bool(tiltSwitch.is_pressed)
    if settings.input.horizontal != state:
        settings.input.horizontal = state
        settings.mark_changed()


def tilt():
    # Virtual input path: apply immediately.
    _apply_tilt()


# Read the initial orientation once the switch has settled.
_initial_tilt_timer = threading.Timer(TILT_SETTLE_TIME, _apply_tilt)
_initial_tilt_timer.daemon = True
_initial_tilt_timer.start()


# register the remaining simulated inputs with the virtual input handler
from core import virtual_input

def _virtual_held_toggle():
    long_press()

def _virtual_tilt_toggle():
    tiltSwitch.is_pressed = not tiltSwitch.is_pressed
    tilt()

virtual_input.register("held_toggle", _virtual_held_toggle)
virtual_input.register("tilt_toggle", _virtual_tilt_toggle)


#setup rotary encoder
from core.encoder import Encoder
encoder = Encoder(settings.enc_A, settings.enc_B)
