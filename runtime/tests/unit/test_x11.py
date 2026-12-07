import asyncio
from types import SimpleNamespace

import pytest
from Xlib import X

from computer_use.computers import ComputerError, x11
from computer_use.computers.x11 import X11Computer, xdotool_combo
from computer_use.desktop.keys import parse_combos


class RecordingX11(X11Computer):
    def __init__(self):
        super().__init__(":1")
        self.commands: list[tuple] = []
        self.pointer = (0, 0)

    async def cursor_position(self):
        return self.pointer

    async def _run(self, *args, timeout=None):
        self.commands.append(args)


def test_plain_x_keys_keep_their_own_keysyms():
    combos = parse_combos("Tab shift+Tab Escape Delete win")
    assert [xdotool_combo(combo) for combo in combos] == ["Tab", "shift+Tab", "Escape", "Delete", "super"]


class Keyboard:
    """An X keyboard map with codes 8-20: 10 is "a", 11 is space, the others empty."""

    def __init__(self):
        self.display = SimpleNamespace(info=SimpleNamespace(min_keycode=8, max_keycode=20))
        self.map = {code: (0, 0) for code in range(8, 21)}
        self.map[10], self.map[11] = (ord("a"), ord("A")), (ord(" "), ord(" "))
        self.events: list[tuple] = []  # what reached the display, in order: binds and key presses

    def get_keyboard_mapping(self, first, count):
        return [self.map[code] for code in range(first, first + count)]

    def change_keyboard_mapping(self, code, syms):
        self.map[code] = syms[0]
        self.events.append(("bind", code))

    def sync(self):
        pass

    def xtest_fake_input(self, kind, code, x=0, y=0):
        if kind == X.KeyPress:
            self.events.append(("press", code, self.map[code][0]))


class KeyboardX11(RecordingX11):
    def __init__(self):
        super().__init__()
        self.keyboard = Keyboard()

    def _lasting(self):
        self._xtest = self.keyboard
        return self.keyboard


def typed(keyboard: Keyboard) -> str:
    return "".join(chr(sym) if sym < 0x01000000 else chr(sym - 0x01000000) for kind, *rest in keyboard.events
                   if kind == "press" for code, sym in [rest])


def test_text_is_bound_to_keys_of_its_own_before_any_is_pressed(monkeypatch):
    monkeypatch.setattr(x11, "REBOUND_SECONDS", 0)
    monkeypatch.setattr(x11, "TYPE_KEY_SECONDS", 0)
    computer = KeyboardX11()
    asyncio.run(computer.type_text("體體 a繁A"))
    events = computer.keyboard.events
    assert typed(computer.keyboard) == "體體 a繁A"
    first_press = next(n for n, event in enumerate(events) if event[0] == "press")
    assert all(event[0] == "bind" for event in events[:first_press]) and first_press == 3  # 體, 繁, A: once each
    assert all(event[0] == "press" for event in events[first_press:])  # no key rebound while text is typed


def test_text_longer_than_the_free_keys_goes_in_batches_and_lines_end_with_enter(monkeypatch):
    monkeypatch.setattr(x11, "REBOUND_SECONDS", 0)
    monkeypatch.setattr(x11, "TYPE_KEY_SECONDS", 0)
    computer = KeyboardX11()  # 11 free codes
    text = "零一二三四五六七八九十百千萬億"
    asyncio.run(computer.type_text(text + "\n" + text))
    assert typed(computer.keyboard) == text + text
    assert ("xdotool", "key", "--delay", "12", "Return") in computer.commands


def test_a_move_goes_straight_to_the_point():
    x11 = RecordingX11()
    asyncio.run(x11.move((10, 20)))
    assert x11.commands == [("xdotool", "mousemove", "--sync", "10", "20")]


def test_a_closed_computer_sends_and_sees_nothing_more():
    # Its display may be another desktop's once it was disconnected, as a live view may still hold it.
    closed = X11Computer(":1")
    asyncio.run(closed.close())
    with pytest.raises(ComputerError, match="closed"):
        asyncio.run(closed.press([["enter"]]))
    with pytest.raises(ComputerError, match="closed"):
        closed._capture()
    assert asyncio.run(closed.next_change(4, 0.01)) == 4
