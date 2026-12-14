import threading

from core import settings

try:
    import RPi.GPIO as GPIO
    HARDWARE_GPIO = True
except ImportError:
    GPIO = None
    HARDWARE_GPIO = False


class QuadratureDecoder:
    """Pure-Python quadrature decoder, independent of the GPIO backend.

    State encoding is ``(A << 1) | B``. The decoder counts only valid
    single-bit transitions, accumulates them, and emits one detent every
    ``steps_per_detent`` steps. This is robust against contact bounce (invalid
    two-bit jumps are ignored) and works from any starting phase.
    """

    TRANSITIONS = {
        (0, 1): 1,
        (1, 3): 1,
        (3, 2): 1,
        (2, 0): 1,
        (0, 2): -1,
        (2, 3): -1,
        (3, 1): -1,
        (1, 0): -1,
    }

    def __init__(self, steps_per_detent: int = 4, on_step=None, reverse: bool = False):
        self.steps_per_detent = max(1, int(steps_per_detent))
        self.on_step = on_step
        self.reverse = bool(reverse)
        self.last_state = None
        self.steps = 0
        self.direction = ""

    def reset(self, state: int) -> None:
        self.last_state = int(state)
        self.steps = 0

    def feed(self, state: int) -> int:
        """Feed a new A/B state. Returns the signed number of detents emitted."""
        state = int(state)
        if self.last_state is None:
            self.last_state = state
            return 0
        if state == self.last_state:
            return 0

        delta = self.TRANSITIONS.get((self.last_state, state), 0)
        self.last_state = state
        if self.reverse:
            delta = -delta
        if delta == 0:
            # Both bits changing is almost always bounce or a skipped state.
            return 0

        self.direction = "right" if delta > 0 else "left"
        self.steps += delta

        emitted = 0
        while self.steps >= self.steps_per_detent:
            self.steps -= self.steps_per_detent
            emitted += 1
        while self.steps <= -self.steps_per_detent:
            self.steps += self.steps_per_detent
            emitted -= 1

        if emitted and self.on_step:
            step = 1 if emitted > 0 else -1
            for _ in range(abs(emitted)):
                self.on_step(step)
        return emitted


if HARDWARE_GPIO:
    class Encoder:
        """Driver for the physical rotary encoder via RPi.GPIO (Raspberry Pi)."""

        def __init__(self, leftPin: int, rightPin: int):
            # referring to the pins by the "Broadcom SOC channel" number
            GPIO.setmode(GPIO.BCM)

            # define the Encoder switch Inputs
            self.leftPin: int = leftPin
            self.rightPin: int = rightPin

            # setup pins as input with pull-up resistors
            GPIO.setup(self.leftPin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
            GPIO.setup(self.rightPin, GPIO.IN, pull_up_down=GPIO.PUD_UP)

            self._lock = threading.Lock()
            self._decoder = QuadratureDecoder(
                steps_per_detent=settings.enc_steps_per_detent,
                on_step=self._emit_step,
                reverse=settings.enc_reverse,
            )
            # Start from the actual idle levels, not a hard-coded (0, 0).
            self._decoder.reset(self._read_state())

            # Hardware debounce per channel. Software counts the full
            # quadrature sequence below, so this only removes contact chatter.
            bouncetime = max(1, int(settings.enc_bouncetime))
            GPIO.add_event_detect(
                self.leftPin,
                GPIO.BOTH,
                callback=self.update,
                bouncetime=bouncetime,
            )
            GPIO.add_event_detect(
                self.rightPin,
                GPIO.BOTH,
                callback=self.update,
                bouncetime=bouncetime,
            )

        def _read_state(self) -> int:
            return (GPIO.input(self.leftPin) << 1) | GPIO.input(self.rightPin)

        def _emit_step(self, direction: int) -> None:
            if direction > 0:
                self.right()
            else:
                self.left()

        def update(self, channel):
            with self._lock:
                self._decoder.feed(self._read_state())

        def left(self):
            if settings.debug:
                print("Encoder left")
            settings.input.encoder_events.append(-1)
            settings.mark_changed()

        def right(self):
            if settings.debug:
                print("Encoder right")
            settings.input.encoder_events.append(1)
            settings.mark_changed()

        @property
        def current_direction(self) -> str:
            return self._decoder.direction

        def getDirection(self) -> str:
            return self.current_direction


    def make_encoder(leftPin: int, rightPin: int):
        """Factory that returns the hardware or the virtual encoder as appropriate."""
        return Encoder(leftPin, rightPin)

else:
    from core import virtual_input

    class Encoder:
        """
        Virtual rotary encoder used when RPi.GPIO is not importable
        (i.e. NOT running on a Raspberry Pi).

        The encoder is simulated with the keyboard ('a' left, 'd' right),
        see core/virtual_input.py for all simulated inputs.
        """

        def __init__(self, leftPin: int, rightPin: int):
            self.leftPin: int = leftPin
            self.rightPin: int = rightPin
            self.current_direction: str = ""
            # register keyboard hooks and start the listener thread
            virtual_input.register("encoder_left", self._left)
            virtual_input.register("encoder_right", self._right)
            virtual_input.start()

        def update(self, channel):
            # API-compatibility no-op: there is no hardware to poll here.
            pass

        def _left(self):
            self.left()

        def _right(self):
            self.right()

        def left(self):
            if settings.debug:
                print("Encoder left")
            self.current_direction = "left"
            settings.input.encoder_events.append(-1)
            settings.mark_changed()

        def right(self):
            if settings.debug:
                print("Encoder right")
            self.current_direction = "right"
            settings.input.encoder_events.append(1)
            settings.mark_changed()

        def getDirection(self) -> str:
            return self.current_direction

    def make_encoder(leftPin: int, rightPin: int):
        """Factory that returns the hardware or the virtual encoder as appropriate."""
        return Encoder(leftPin, rightPin)
