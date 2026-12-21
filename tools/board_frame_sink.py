#!/usr/bin/env python3
"""Show frames read from stdin on the LED matrix: the receiver at the display end of `omni.app.frame_stream`.

Runs on the board, as root, under the system Python that has the rgbmatrix bindings, so it stays compatible with
Python 3.9. The conversation (the wire, the replies, the watchdog) is `omni/app/receiver.py`, which this loads by
its path: from ``omni/app/receiver.py`` beside this file (the board's ``~/omni`` holds a copy of the repo's
``omni/``), else from the repo this file is in. It says it's ready, shows each frame and acknowledges it once it's
on the panel, keeps at most one frame waiting (a newer one replaces it), ignores frames from a session older than
the newest it has heard or from one it has blanked, and blanks the panel, saying so, once an app that sends
heartbeats has sent neither a frame nor a heartbeat for 8 seconds, even while the frame is unchanged. A frame drawn
while its session ended, or while the watchdog fired, never goes up. An older app (``OMN2`` or ``OMNF`` frames, no
heartbeats) is served as before, without the watchdog. The panel blanks when the stream ends, and on SIGTERM or
SIGHUP, which end the sink cleanly.

It is the panel's only display process: before it opens the matrix it takes the panel's lock
(``/run/lock/omni-board-sink.lock``), stopping the sink that held it, as `omni/app/sink_lock.py` (loaded the same
way) says. The newest sink wins, and it says on stderr which one it replaced.

    python -m omni.app --profile quad_128x64 --sink-command "ssh omni-board sudo python3 omni/board_frame_sink.py"

The matrix defaults match the reference 2x2 board (four 64x32 panels in a U, on an Adafruit HAT). A family board
drives its panels from an Adafruit Triple Bonnet, one row of panels a port, on its first two ports at most: the third
is reserved, which keeps BCM26 free for the RESET button. A quad there is two chains of two, with no pixel mapper:

    sudo python3 board_frame_sink.py --gpio-mapping regular --chain 2 --parallel 2 --pixel-mapper ''

Its panels may need a panel type (``--panel-type FM6126A``, or ``FM6127``) to light at all. The settings are checked,
and the bindings asked whether they take them, before the sink takes the panel.
"""

import argparse
import importlib.util
import os
import secrets
import signal
import sys
import threading
import time

from PIL import Image
from rgbmatrix import RGBMatrix, RGBMatrixOptions

PANEL_TYPES = ("FM6126A", "FM6127")  # the panel initializations the driver knows; most panels need none
MAX_PARALLEL = 2  # the Triple Bonnet's third port is reserved, for the RESET button's pin
MULTI_PORT_MAPPINGS = ("regular",)  # the Triple Bonnet's mapping; the single-port HATs have no second chain


def load(name):
    """`omni/app/<name>.py`, loaded on its own: the ``omni`` package needs a newer Python than the board's."""
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (
        os.path.join(here, "omni", "app", name + ".py"),
        os.path.join(here, "..", "omni", "app", name + ".py"),
    ):
        if os.path.exists(path):
            spec = importlib.util.spec_from_file_location("omni_" + name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules["omni_" + name] = module  # its dataclasses look their module up
            spec.loader.exec_module(module)
            return module
    raise SystemExit(f"board_frame_sink: omni/app/{name}.py isn't beside it; copy it from the repo")


def say(stream, replies):
    """Tell the app something. An app that isn't listening (an older one) doesn't stop the panel."""
    try:
        for reply in replies:
            stream.write(reply.line())
        stream.flush()
    except OSError:
        pass


def matrix_options(args):
    """The driver's options for ``args``. Stops the sink if the bindings can't take a panel type it was given."""
    options = RGBMatrixOptions()
    options.hardware_mapping = args.gpio_mapping
    options.rows = args.rows
    options.cols = args.cols
    options.chain_length = args.chain
    options.parallel = args.parallel
    options.pixel_mapper_config = args.pixel_mapper
    options.gpio_slowdown = args.slowdown
    options.pwm_bits = args.pwm_bits
    options.brightness = args.brightness
    if hasattr(options, "limit_refresh_rate_hz"):
        options.limit_refresh_rate_hz = args.limit_refresh
    if args.panel_type is not None:
        if not hasattr(type(options), "panel_type"):  # never read an unset one: the bindings crash on it
            raise SystemExit(f"board_frame_sink: these rgbmatrix bindings can't set a panel type ({args.panel_type})")
        options.panel_type = args.panel_type
    return options


def percent(text):
    """A brightness, 1-100 as the driver takes it."""
    value = int(text)
    if not 1 <= value <= 100:
        raise argparse.ArgumentTypeError(f"{value} isn't 1-100")
    return value


def parse(argv):
    """The sink's settings from its command line, checked: it exits with a usage error on any it can't run."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--brightness", type=percent, default=100, help="1-100")
    parser.add_argument("--gpio-mapping", default="adafruit-hat-pwm")
    parser.add_argument("--rows", type=int, default=32)
    parser.add_argument("--cols", type=int, default=64)
    parser.add_argument("--chain", type=int, default=4)
    parser.add_argument(
        "--parallel",
        type=int,
        default=1,
        choices=range(1, MAX_PARALLEL + 1),
        help="chains of panels, one a port (the Triple Bonnet's third port is reserved)",
    )
    parser.add_argument("--pixel-mapper", default="U-mapper", help="'' for none")
    parser.add_argument("--panel-type", choices=PANEL_TYPES, help="only for panels that stay dark without one")
    parser.add_argument("--slowdown", type=int, default=3)
    parser.add_argument("--pwm-bits", type=int, default=6)
    parser.add_argument("--limit-refresh", type=int, default=128)
    args = parser.parse_args(argv)
    if args.parallel > 1 and args.gpio_mapping not in MULTI_PORT_MAPPINGS:
        parser.error(f"--parallel {args.parallel} needs a mapping with more than one port, not {args.gpio_mapping}")
    return args


def main():
    options = matrix_options(parse(sys.argv[1:]))  # before the panel's lock: a sink that can't run takes nothing
    protocol = load("receiver")
    panel = load("sink_lock")
    for stop_signal in panel.STOP_SIGNALS:
        signal.signal(stop_signal, panel.stop)
    try:
        lock = panel.open_lock()  # held, by this process, until it exits
        replaced = panel.take_panel(lock, panel.SystemHost(), os.getpid()).line()
    except panel.Stopped:
        return  # a newer sink stopped this one before it opened the matrix
    except panel.PanelUnavailable as exc:
        raise SystemExit(f"board_frame_sink: {exc}") from None
    if replaced:
        sys.stderr.write(replaced)
    matrix = None
    try:
        matrix = RGBMatrix(options=options)
        show(protocol, matrix, sys.stdin.buffer, sys.stdout.buffer)
    except KeyboardInterrupt:
        pass
    except panel.Stopped as stopped:
        sys.stderr.write(f"board_frame_sink: stopping on {stopped.by.name}\n")
    finally:
        if matrix is not None:
            matrix.Clear()
    matrix = None  # the library stops its refresh thread as it lets go of the matrix
    leave()


def leave():
    """End the process without the interpreter's own exit. The frames thread may still be blocked reading stdin
    (after a signal or Ctrl-C), and that exit aborts on a daemon thread holding stdin's lock."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except OSError:
            pass
    os._exit(0)


def show(protocol, matrix, messages, replies):
    """Show the app's frames, read from ``messages``, on ``matrix`` until its stream ends, answering on ``replies``."""
    canvas = matrix.CreateFrameCanvas()
    receiver = protocol.Receiver(secrets.token_hex(8))
    changed = threading.Condition()
    ended = []

    def read():
        """Read the app's messages on a thread of its own, so a frame waiting never holds up the panel."""
        try:
            while True:
                message = protocol.read_message(messages)
                if message is None:
                    break
                with changed:
                    said = receiver.heard(message, time.monotonic())
                    changed.notify()
                say(replies, said)
        except protocol.OutOfSync:
            sys.stderr.write("board_frame_sink: lost frame sync, stopping\n")
        finally:
            with changed:
                ended.append(True)
                changed.notify()

    say(replies, receiver.hello())
    threading.Thread(target=read, name="frames", daemon=True).start()
    while True:
        with changed:
            deadline = receiver.deadline()
            timeout = max(deadline - time.monotonic(), 0.0) if deadline is not None else None
            changed.wait_for(lambda: receiver.waiting or ended, timeout)
            blank = receiver.expired(time.monotonic())  # first: a frame waiting when it fires goes with the panel
            frame = receiver.take()
        blank_panel(matrix, replies, blank)
        if frame is None:
            if ended:
                break
            continue
        canvas.SetImage(Image.frombytes("RGB", (frame.width, frame.height), frame.pixels))
        said = []
        # The frame is drawn outside the lock, so the app's messages keep coming in meanwhile: a newer session, or
        # the watchdog's deadline, may have come by the time it's drawn. So it's looked at again under the lock,
        # and swapped under it too, so nothing can come between that look and the panel. A message heard during
        # the swap waits for it: one refresh at most.
        with changed:
            blank = receiver.expired(time.monotonic())
            if receiver.stands(frame):
                canvas = matrix.SwapOnVSync(canvas)
                said = receiver.swapped(frame)
        blank_panel(matrix, replies, blank)
        say(replies, said)


def blank_panel(matrix, replies, blank):
    """Blank the panel, and say so, when the watchdog has fired (``blank`` holds its word)."""
    if blank:
        matrix.Clear()
        say(replies, blank)


if __name__ == "__main__":
    main()
