"""The board's display process (`tools/board_frame_sink.py`): its panel loop, run for real but for the hardware.

A fake ``rgbmatrix`` stands in for the LED bindings, an OS pipe carries the app's messages to the sink, and its
replies go to a writer the test can hold shut, as a reply path that isn't draining is. The receiver is the repo's
``omni/app/receiver.py``, loaded by its path as the sink loads it on the board, with a watchdog short enough to fire
within a test. The matrix can hold up the drawing of a frame into its canvas, or its swap onto the panel, so a test
can say what the app sends meanwhile.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import sys
import threading
import time
import types
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PIL import Image

SINK = Path(__file__).resolve().parent.parent / "tools" / "board_frame_sink.py"
WATCHDOG = 0.25  # seconds: a watchdog that fires within a test (the board's is 8)
QUIET = 60.0  # a watchdog that never fires within a test
SETTLE = 0.1  # seconds for a thread that should be held up to show it isn't


def _until(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.002)


class _Canvas:
    """A frame canvas: the pixels set on it, once its matrix lets the drawing finish."""

    def __init__(self, matrix: _Matrix) -> None:
        self._matrix = matrix
        self.pixels = b""

    def SetImage(self, image: Image.Image) -> None:  # noqa: N802 - the library's name
        self._matrix.drawing.set()
        self._matrix.draw.wait()
        self.pixels = image.tobytes()
        self._matrix.drawing.clear()


class _Matrix:
    """The LED matrix: what the panel shows (a frame's first red byte; None while it's blank) and each frame swapped
    onto it. Shutting `draw` holds up the drawing of a frame into its canvas, `swap` its swap onto the panel."""

    def __init__(self) -> None:
        self.panel: int | None = None
        self.swapped: list[int] = []
        self.draw, self.swap = threading.Event(), threading.Event()
        self.draw.set()
        self.swap.set()
        self.drawing, self.swapping = threading.Event(), threading.Event()

    def CreateFrameCanvas(self) -> _Canvas:  # noqa: N802 - the library's name
        return _Canvas(self)

    def SwapOnVSync(self, canvas: _Canvas) -> _Canvas:  # noqa: N802 - the library's name
        self.swapping.set()
        self.swap.wait()
        self.panel = canvas.pixels[0]
        self.swapped.append(canvas.pixels[0])
        self.swapping.clear()
        return _Canvas(self)

    def Clear(self) -> None:  # noqa: N802 - the library's name
        self.panel = None


class _Replies:
    """The sink's stdout: the lines it wrote, each write waiting while the test holds it shut."""

    def __init__(self) -> None:
        self.open = threading.Event()
        self.open.set()
        self._lock = threading.Lock()  # one writer at a time, as a buffered stream has
        self.lines: list[str] = []

    def write(self, data: bytes) -> int:
        with self._lock:
            self.open.wait()
            self.lines.append(data.decode("ascii").strip())
        return len(data)

    def flush(self) -> None:
        pass


class _Board:
    """The sink's loop on a thread of its own, and the app's end of the pipe to it."""

    def __init__(self, sink: types.ModuleType, watchdog: float) -> None:
        self.protocol = sink.load("receiver")
        self.matrix = _Matrix()
        self.replies = _Replies()
        read_end, self._app = os.pipe()
        self._messages = os.fdopen(read_end, "rb", buffering=0)
        self._open = True
        protocol = types.SimpleNamespace(
            Receiver=lambda boot: self.protocol.Receiver(boot, watchdog=watchdog),
            read_message=self.protocol.read_message,
            OutOfSync=self.protocol.OutOfSync,
        )
        self._thread = threading.Thread(
            target=sink.show, args=(protocol, self.matrix, self._messages, self.replies), daemon=True
        )
        self._thread.start()
        _until(lambda: len(self.replies.lines) >= 2)  # it's ready

    def frame(self, session: int, frame_id: int, red: int) -> None:
        """The app sends a 2x1 frame of ``session``, all its bytes ``red``."""
        os.write(self._app, self.protocol.encode_session_frame(session, frame_id, 2, 1, bytes([red]) * 6))

    def beat(self, session: int) -> None:
        os.write(self._app, self.protocol.encode_heartbeat(session))

    @property
    def said(self) -> list[str]:
        """What the sink said after it was ready."""
        return self.replies.lines[2:]

    def end(self) -> None:
        """The app's stream ends, and with it the sink's loop: anything held up is let go first."""
        for event in (self.matrix.draw, self.matrix.swap, self.replies.open):
            event.set()
        if self._open:
            os.close(self._app)
            self._open = False
        self._thread.join(5)
        assert not self._thread.is_alive()
        self._messages.close()


@pytest.fixture
def sink() -> Iterator[types.ModuleType]:
    """The sink, loaded by its path with a fake ``rgbmatrix`` in place of the LED bindings."""
    fake = types.ModuleType("rgbmatrix")
    vars(fake).update(RGBMatrix=_Matrix, RGBMatrixOptions=types.SimpleNamespace)
    saved = {name: sys.modules.get(name) for name in ("rgbmatrix", "omni_receiver", "omni_sink_lock")}
    sys.modules["rgbmatrix"] = fake
    spec = importlib.util.spec_from_file_location("board_frame_sink", SINK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    for name, module_before in saved.items():
        if module_before is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = module_before


@pytest.fixture
def start(sink: types.ModuleType) -> Iterator[Callable[[float], _Board]]:
    """Start the sink's loop with a watchdog of so many seconds; it's ended after the test, whatever happened."""
    boards: list[_Board] = []

    def started(watchdog: float) -> _Board:
        boards.append(_Board(sink, watchdog))
        return boards[-1]

    yield started
    for board in boards:
        board.end()


# The watchdog and the frame waiting.


def test_a_frame_waiting_when_the_watchdog_fires_goes_with_the_panel(start: Callable[[float], _Board]) -> None:
    board = start(WATCHDOG)
    board.replies.open.clear()  # the reply path stops draining: the loop is held up writing its next reply
    board.frame(1, 1, 21)
    _until(lambda: board.matrix.swapped == [21])
    board.frame(1, 2, 22)  # it waits while the loop is held up
    time.sleep(2 * WATCHDOG)  # and the app says nothing more
    board.replies.open.set()
    _until(lambda: "BLANK 1" in board.said)
    board.end()
    assert board.said == ["SHOWN 1 1", "BLANK 1"]
    assert board.matrix.swapped == [21] and board.matrix.panel is None


def test_a_frame_still_being_drawn_when_the_watchdog_fires_never_goes_up(start: Callable[[float], _Board]) -> None:
    board = start(WATCHDOG)
    board.frame(1, 1, 31)
    _until(lambda: "SHOWN 1 1" in board.said)
    board.matrix.draw.clear()
    board.frame(1, 2, 32)
    _until(board.matrix.drawing.is_set)  # taken, and being drawn into the canvas
    time.sleep(2 * WATCHDOG)  # the app says nothing more
    board.matrix.draw.set()
    _until(lambda: "BLANK 1" in board.said)
    board.end()
    assert board.said == ["SHOWN 1 1", "BLANK 1"]
    assert board.matrix.swapped == [31] and board.matrix.panel is None


# The session.


def test_a_frame_whose_session_ended_while_it_was_drawn_is_never_swapped_or_acknowledged(
    start: Callable[[float], _Board],
) -> None:
    board = start(QUIET)
    board.frame(1, 1, 11)
    _until(lambda: "SHOWN 1 1" in board.said)
    board.matrix.draw.clear()
    board.frame(1, 2, 12)
    _until(board.matrix.drawing.is_set)
    board.beat(2)  # the app has moved on to a new session meanwhile
    _until(lambda: "ALIVE 2" in board.said)
    board.matrix.draw.set()
    board.frame(2, 3, 23)
    _until(lambda: "SHOWN 2 3" in board.said)
    assert board.said == ["SHOWN 1 1", "ALIVE 2", "SHOWN 2 3"]
    assert board.matrix.swapped == [11, 23]


def test_a_session_heard_while_a_frame_is_swapped_is_taken_in_after_the_swap(
    start: Callable[[float], _Board],
) -> None:
    board = start(QUIET)
    board.matrix.swap.clear()
    board.frame(1, 1, 51)
    _until(board.matrix.swapping.is_set)
    board.beat(2)
    time.sleep(SETTLE)
    assert board.said == []  # the new session waits for the swap of the frame it found current
    board.matrix.swap.set()
    _until(lambda: len(board.said) == 2)
    assert sorted(board.said) == ["ALIVE 2", "SHOWN 1 1"]
    board.frame(1, 2, 52)  # session 1 is over now
    board.frame(2, 3, 53)
    _until(lambda: "SHOWN 2 3" in board.said)
    assert board.matrix.swapped == [51, 53] and "SHOWN 1 2" not in board.said


def test_a_session_the_watchdog_blanked_is_over_and_the_next_one_is_shown(start: Callable[[float], _Board]) -> None:
    board = start(WATCHDOG)
    board.frame(1, 1, 41)
    _until(lambda: "SHOWN 1 1" in board.said)
    _until(lambda: "BLANK 1" in board.said)  # the link stalls: no frame, no heartbeat
    board.frame(1, 2, 42)  # held up in the link during the stall, delivered as it recovers
    board.beat(1)
    board.beat(2)  # the app heard the blank, and moved on
    _until(lambda: "ALIVE 2" in board.said)
    board.frame(2, 3, 43)
    _until(lambda: "SHOWN 2 3" in board.said)
    assert board.said[:4] == ["SHOWN 1 1", "BLANK 1", "ALIVE 2", "SHOWN 2 3"]
    assert board.matrix.swapped == [41, 43]


# The panel's settings.


class _Options:
    """Bindings' options that can take a panel type, as hzeller's newer bindings' can. Reading one that was never set
    crashes those bindings (a null string), so it fails the test here."""

    _panel_type: str | None = None

    @property
    def panel_type(self) -> str:
        assert self._panel_type is not None, "read a panel type that was never set: the bindings crash on that"
        return self._panel_type

    @panel_type.setter
    def panel_type(self, value: str) -> None:
        self._panel_type = value


def test_the_reference_boards_settings_are_as_before(sink: types.ModuleType) -> None:
    options = sink.matrix_options(sink.parse([]))
    assert (options.hardware_mapping, options.rows, options.cols) == ("adafruit-hat-pwm", 32, 64)
    assert (options.chain_length, options.parallel, options.pixel_mapper_config) == (4, 1, "U-mapper")
    assert (options.brightness, options.gpio_slowdown, options.pwm_bits) == (100, 3, 6)
    assert not hasattr(options, "panel_type")  # the reference board's bindings are never asked for one


def test_a_family_quad_is_two_chains_of_two_with_no_mapper(
    sink: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sink, "RGBMatrixOptions", _Options)
    argv = ["--gpio-mapping", "regular", "--chain", "2", "--parallel", "2", "--pixel-mapper", "", "--brightness", "5"]
    options = sink.matrix_options(sink.parse(argv))
    assert (options.hardware_mapping, options.chain_length, options.parallel) == ("regular", 2, 2)
    assert (options.pixel_mapper_config, options.brightness, options._panel_type) == ("", 5, None)  # none set


@pytest.mark.parametrize("panel_type", ["FM6126A", "FM6127"])
def test_a_panel_type_is_set_when_its_given(
    sink: types.ModuleType, monkeypatch: pytest.MonkeyPatch, panel_type: str
) -> None:
    monkeypatch.setattr(sink, "RGBMatrixOptions", _Options)
    assert sink.matrix_options(sink.parse(["--panel-type", panel_type])).panel_type == panel_type


@pytest.mark.parametrize(
    ("argv", "why"),
    [
        (["--parallel", "3"], "argument --parallel: invalid choice"),  # the third port is reserved
        (["--parallel", "2"], "needs a mapping with more than one port, not adafruit-hat-pwm"),
        (["--gpio-mapping", "adafruit-hat", "--parallel", "2"], "not adafruit-hat"),
        (["--panel-type", "FM6128"], "argument --panel-type: invalid choice"),
        (["--brightness", "0"], "0 isn't 1-100"),
        (["--brightness", "101"], "101 isn't 1-100"),
    ],
)
def test_settings_the_sink_cant_run_are_refused(
    sink: types.ModuleType, capsys: pytest.CaptureFixture[str], argv: list[str], why: str
) -> None:
    with pytest.raises(SystemExit) as stopped:
        sink.parse(argv)
    assert stopped.value.code == 2
    assert why in capsys.readouterr().err


def test_bindings_that_cant_take_a_panel_type_stop_the_sink(sink: types.ModuleType) -> None:
    with pytest.raises(SystemExit, match=r"can't set a panel type \(FM6127\)"):
        sink.matrix_options(sink.parse(["--panel-type", "FM6127"]))


@pytest.mark.parametrize("argv", [["--parallel", "2"], ["--panel-type", "FM6127"]])
def test_a_sink_that_cant_run_takes_nothing(
    sink: types.ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    loaded: list[str] = []
    monkeypatch.setattr(sink, "load", loaded.append)
    monkeypatch.setattr(sys, "argv", ["board_frame_sink.py", *argv])
    with pytest.raises(SystemExit):
        sink.main()
    capsys.readouterr()
    assert loaded == []  # neither the receiver nor the panel's lock: no sink it could replace is stopped


# The board's Python.


def test_the_sink_is_python_3_9() -> None:
    ast.parse(SINK.read_text(), feature_version=(3, 9))
