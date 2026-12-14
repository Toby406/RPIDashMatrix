"""
Virtual input simulation for running without Raspberry Pi hardware.

When RPi.GPIO and gpiozero are not usable on the development machine, the
rotary encoder, the button and the tilt switch are simulated through the
keyboard. A background daemon thread watches stdin; when run in a real
terminal the terminal is switched to "cbreak" mode so single key presses
work without pressing Enter (the terminal settings are restored on exit,
Ctrl-C still works).

Controls
    a / d     -> rotate encoder left / right (e.g. switch between apps)
    <space>   -> press the encoder button (single tap)
    g         -> toggle the "held" state (simulates a long press of the button)
    h         -> toggle the tilt switch
    q         -> quit the program
"""

import atexit
import os
import signal
import sys
import threading
import time

try:
    import termios
    import tty
except ImportError:  # e.g. Windows
    termios = None
    tty = None

_handlers = {
    "encoder_left": None,
    "encoder_right": None,
    "button_press": None,
    "held_toggle": None,
    "tilt_toggle": None,
}

_started = False
_lock = threading.Lock()

KEY_HELP = (
    "\nVirtual input active (running without Raspberry Pi hardware):\n"
    "    a / d     - rotate encoder left / right (e.g. switch app)\n"
    "    <space>   - press the encoder button\n"
    "    g         - toggle held state (simulates long press)\n"
    "    h         - toggle tilt switch\n"
    "    q         - quit\n"
)


def register(action: str, handler) -> None:
    """Register a handler to be called for a simulated input action."""
    if action in _handlers:
        _handlers[action] = handler


def _dispatch(ch: str) -> None:
    if ch == "a":
        if _handlers["encoder_left"]:
            _handlers["encoder_left"]()
    elif ch == "d":
        if _handlers["encoder_right"]:
            _handlers["encoder_right"]()
    elif ch in (" ", "\n", "\r"):
        if _handlers["button_press"]:
            _handlers["button_press"]()
    elif ch == "g":
        if _handlers["held_toggle"]:
            _handlers["held_toggle"]()
    elif ch == "h":
        if _handlers["tilt_toggle"]:
            _handlers["tilt_toggle"]()
    elif ch == "q":
        # Use the normal Ctrl-C path so that the terminal is restored and
        # everything shuts down gracefully.
        os.kill(os.getpid(), signal.SIGINT)


def _listen() -> None:
    # Switch to cbreak mode for single-key input when possible.
    fd = None
    old_attrs = None
    cbreak = False
    if termios is not None and sys.stdin.isatty():
        try:
            fd = sys.stdin.fileno()
            old_attrs = termios.tcgetattr(fd)
            tty.setcbreak(fd)
            cbreak = True
        except Exception:
            cbreak = False

    if cbreak:
        def _restore():
            try:
                if old_attrs is not None:
                    termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)
            except Exception:
                pass
        atexit.register(_restore)

    def _get_char() -> str:
        if cbreak and hasattr(sys.stdin, "buffer"):
            return sys.stdin.buffer.read(1).decode("utf-8", "ignore")
        return sys.stdin.read(1)

    while True:
        try:
            char = _get_char()
            if not char:
                time.sleep(0.1)
                continue
            _dispatch(char.lower())
        except KeyboardInterrupt:
            break
        except SystemExit:
            raise
        except Exception:
            # e.g. stdin closed, invalid char, etc. - keep trying.
            time.sleep(0.05)


def start() -> None:
    """Start the virtual input listener (idempotent, daemon thread)."""
    global _started
    with _lock:
        if _started:
            return
        _started = True
    print(KEY_HELP)
    thread = threading.Thread(target=_listen, name="virtual-input", daemon=True)
    thread.start()
