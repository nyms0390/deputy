"""Validate and dispatch every agent action through one controlled path.

Input requires agent ownership, a connected desktop and a screen matching the
last observation: the same windows where the input goes, and the same pixels. The control lock prevents takeover racing with dispatch.
Actions return a settled screenshot; interrupted input releases held keys and
buttons. Batches stop at the first failed or blocked action."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from functools import partial

from PIL import Image

from computer_use.computers import Combo, Computer, ComputerError, Frame, Layout, Point
from computer_use.events import ActionReason
from computer_use.desktop.actions import BATCHABLE, CLICKS
from computer_use.desktop.control import Control, ControlState, let_go
from computer_use.desktop.judge import ScreenJudge
from computer_use.desktop.keys import blocked_combo, parse_combos, parse_modifiers
from computer_use.prompts.computer import unchanged
from computer_use.desktop.screen import NOISE, Shot, capture, describe, diff, gray, lasting_diff, settle

# How long to wait after an action for a change that never comes (screen.settle); some keys say less.
SETTLE_SECONDS = 1.5
# Unchanged input prompts replanning; only repeated identical actions stop the task.
REPLAN_UNCHANGED = 3
STOP_REPEATS = 6
# How long to watch a screen that changed since the model saw it, so that what keeps moving on its own (marching
# ants, a spinner) is told apart from a change that stays.
MOVING_WATCH_SECONDS = 0.25
# Poll for reconnection and stop the task after the limit; rdp-session.sh reconnects RDP. It usually takes 8-27 s;
# the longest seen is 97 s (measured 2026-11-06).
RECONNECT_POLL_SECONDS = 1.0
RECONNECT_LIMIT_SECONDS = 120
# The session window appears before Windows has signed in and drawn the desktop: black and sign-in screens for 1.3-1.6 s
# (measured 2026-11-06). A sign-in screen looks like a still one, so waiting for the screen to settle would not do.
RECONNECT_SIGN_IN_SECONDS = 3.0
# Keys go wherever the focus is, so for them the screen has moved on only when a menu or dialog may have taken it.
# Measured at 1280x800 over RDP (2026-10-06): the smallest such change, the taskbar's two-item menu, is 2301 pixels;
# Windows redrawing the taskbar about a second after a window switch, well after the switch has settled, is 68-249.
FOCUS_CHANGE = 1000


@dataclass(frozen=True)
class ActionResult:
    ok: bool
    text: str
    frame: Frame | None = None
    changed: bool | None = None  # input meant to change the screen: whether the screen the model saw changed
    reason: ActionReason | None = None  # a deliberate refusal, distinct from input that failed or may have arrived


class Rejected(Exception):
    """An action that is not sent: a point outside the screen, an unknown key, or input the agent may not send."""


class Disconnected(Exception):
    """The desktop did not reconnect within RECONNECT_LIMIT_SECONDS."""

    def __init__(self, seconds: float):
        self.seconds = seconds
        super().__init__(f"the desktop did not reconnect within {seconds:g} seconds")


class Executor:
    def __init__(
        self, computer: Computer, control: Control, judge: ScreenJudge | None = None,
        layout: Callable[[], Awaitable[Layout | None]] | None = None,  # what tells its windows, if not the computer
    ):
        self.computer = computer
        self.control = control
        self.judge = judge
        self.layout = layout or computer.layout
        # The screen last given to the model, or one a batch step left for the next; its PNG made once asked for.
        self._shown: Frame | Image.Image | None = None
        self._seen: Image.Image | None = None  # that screen in gray, to compare later screens with
        self._windows: Layout | None = None  # the windows on that screen, where the desktop can tell
        self.shown_at: float | None = None  # when it was given, on the clock Control's `since` uses
        self.unchanged = 0  # input actions in a row that left that screen as it was
        self.repeats = 0  # of those, the latest action and its repeats right before it
        self._last_unchanged: str | None = None  # that action, as JSON
        self.approved = False  # the next action was approved on the screen it was decided from (middleware.approvals)
        self.approved_on: Image.Image | None = None  # the screen as the wait for that approval began, where it was seen
        # What looks at each action of a batch right before it is sent (the gate): why it must not run, or None.
        self.before: Callable[[str, dict], Awaitable[ActionResult | None]] | None = None
        self.unshown = False  # a call changed the screen without showing it; the next model call gets it first
        self.passing = False  # a batch step before the last runs: its screen goes to the next step, not the model
        self._actions: dict[str, Callable[..., Awaitable[ActionResult]]] = {
            "screenshot": self._screenshot,
            "zoom": self._zoom,
            **{name: partial(self._click, name) for name in CLICKS},
            "left_click_drag": self._drag,
            "mouse_move": self._move,
            "left_mouse_down": partial(self._mouse_button, True),
            "left_mouse_up": partial(self._mouse_button, False),
            "cursor_position": self._cursor_position,
            "scroll": self._scroll,
            "type": self._type,
            "key": self._key,
            "hold_key": self._hold_key,
            "wait": self._wait,
        }

    @property
    def stuck(self) -> bool:
        return self.repeats >= STOP_REPEATS

    def clear_unchanged(self) -> None:
        """Start counting afresh: the screen changed some other way, e.g. the user worked on it."""
        self.unchanged, self.repeats, self._last_unchanged = 0, 0, None

    def acted_unshown(self) -> None:
        """A tool call that acted on the computer without input or a screen, such as a file copy, has ended: its
        approval is spent, and the screen is shown before the next model call."""
        self.clear_unchanged()
        self.unshown, self.approved = True, False

    async def acted(self, text: str, draws: float | None = None) -> ActionResult:
        """What a tool call that acted on the computer without input, such as a command, says it did, with the screen
        after it: with `draws`, once what it opened has drawn, waited for at most that many seconds."""
        self.clear_unchanged()  # whatever it did, the screen the model saw is no longer the one to compare with
        try:
            return await self.observe(text, await self.settled(draws) if draws is not None else None)
        except ComputerError as error:
            return ActionResult(True, f"{text}\nNo screenshot: {error}")

    async def shown(self) -> Frame | None:
        """The screen the next action is checked against: the one last given to the model, or a batch step's."""
        if isinstance(self._shown, Image.Image):
            self._shown = await asyncio.to_thread(Frame.encode, self._shown)
        return self._shown

    async def observe(self, note: str, shot: Shot | None = None) -> ActionResult:
        """A note and the screen (fresh unless given), which the model decides its next action from."""
        image, self._seen = shot or await self._look()
        frame = await asyncio.to_thread(Frame.encode, image)
        self._shown, self.shown_at, self.unshown = frame, time.time(), False
        return ActionResult(True, describe(note, frame, await self.computer.status()), frame)

    async def _look(self, shot: Shot | None = None) -> Shot:
        """The screen to show next, with the windows on it kept to compare with. They are read first: one that opens
        meanwhile is then in the picture and not among them, which holds back the next input rather than letting it
        through. So a shot taken before is taken again, unless the desktop cannot tell its windows."""
        self._windows = await self.layout()
        return shot if shot is not None and self._windows is None else await capture(self.computer)

    async def _done(self, note: str, shot: Shot | None = None) -> ActionResult:
        """What an action did, with the screen it left: observed, or while `passing` only kept, as the next step
        compares with it and the model sees just the last step's."""
        if not self.passing:
            return await self.observe(note, shot)
        self._shown, self._seen = shot or await self._look()
        self.shown_at, self.unshown = time.time(), False
        return ActionResult(True, note)

    async def settled(self, seconds: float) -> Shot:
        """The screen once a change since the one last shown has drawn, waited for at most `seconds`."""
        if self._seen is None:
            return await self._look()
        return await self._look(await settle(self.computer, self._seen, seconds))

    async def wait_for_connection(self) -> float | None:
        """Block while the desktop is disconnected and until its session has drawn; return how long it was gone, or
        None if it never was. The backend reconnects on its own; Disconnected if it is not back within
        RECONNECT_LIMIT_SECONDS."""
        if (await self.computer.status()).connected:
            return None
        started = time.monotonic()
        while not (await self.computer.status()).connected:
            if time.monotonic() - started >= RECONNECT_LIMIT_SECONDS:
                raise Disconnected(RECONNECT_LIMIT_SECONDS)
            await asyncio.sleep(RECONNECT_POLL_SECONDS)
        gone = time.monotonic() - started
        await asyncio.sleep(RECONNECT_SIGN_IN_SECONDS)
        return gone

    def approve_next(self, since: Image.Image | None = None) -> None:
        """The next action was approved, by the user or the reviewer, on the screen it was decided from. `since`: the
        screen, in gray, as the wait for the approval began."""
        self.approved, self.approved_on = True, since

    async def run(self, name: str, args: dict, *, in_batch: bool = False) -> ActionResult:
        try:
            return await self._run(name, args, in_batch=in_batch)
        finally:  # an approval covers the one action it was given for
            self.approved = self.passing = False

    async def held(self) -> ActionResult | None:
        """Why the agent may not act now, as the result of what it tried; None if it may."""
        control = self.control.read()
        if blocked := self._control_blocked(control):
            return blocked
        if not (await self.computer.status()).connected:
            # Input would reach no desktop, and a screenshot would show none.
            return ActionResult(False, "Not executed: the desktop is disconnected.", reason="disconnected")
        return await self._held_back(control)

    async def _run(self, name: str, args: dict, *, in_batch: bool = False) -> ActionResult:
        action = self._actions.get(name)
        if action is None:
            return ActionResult(False, f"Unknown action {name!r}")
        if held := await self.held():
            return held
        try:
            action_args = {**args, "no_change_seconds": None} if in_batch and name == "key" else args
            result = await action(**action_args)
        except Rejected as error:
            return ActionResult(False, str(error))
        except ComputerError as error:
            return await self._failed(str(error))
        return self._count_unchanged(name, args, result)

    async def _failed(self, reason: str) -> ActionResult:
        """Input that failed, or may not have arrived: why, with the screen as it is now, so the model decides again
        from it. Only why when the screen cannot be seen either."""
        try:
            return replace(await self.observe(reason), ok=False)
        except ComputerError:
            return ActionResult(False, reason)

    async def run_batch(self, steps: Sequence[tuple[str, dict]]) -> ActionResult:
        """Several actions decided from one screenshot (see BATCHABLE), run one after another through `run`: each is
        sent once the one before has settled, and only if the screen still looks as it did then. The first that
        fails or is held back stops the rest. Returns what each did and the screen after the last."""
        if not steps:
            return ActionResult(False, "Nothing was sent: the batch has no actions.")
        if others := [name for name, _ in steps if name not in BATCHABLE]:
            return ActionResult(False, f"Nothing was sent: {', '.join(others)} cannot be part of a batch.")
        done: list[str] = []
        for number, (name, args) in enumerate(steps, 1):
            if self.before is not None and (kept := await self.before(name, args)) is not None:
                return _stopped(done, kept, len(steps))
            self.passing = number < len(steps)
            result = await self.run(name, args, in_batch=True)
            if not result.ok:
                return _stopped(done, result, len(steps))
            done.append(result.text)
        *earlier, last = done
        return replace(result, text="\n".join(_numbered([*map(_first_line, earlier), last])))

    def _count_unchanged(self, name: str, args: dict, result: ActionResult) -> ActionResult:
        """Keep count of input actions in a row that left the screen as the model saw it, and of the same one
        repeated; from REPLAN_UNCHANGED on, tell the model how many in a row have."""
        if result.changed is None:  # not input meant to change the screen
            return result
        if result.changed:
            self.clear_unchanged()
            return result
        action = json.dumps([name, args], sort_keys=True)
        self.repeats = self.repeats + 1 if action == self._last_unchanged else 1
        self.unchanged, self._last_unchanged = self.unchanged + 1, action
        if self.unchanged < REPLAN_UNCHANGED:
            return result
        return replace(result, text=f"{result.text}\n{unchanged(self.unchanged)}")

    async def _send(
        self, send: Callable[[], Awaitable[None]], note: str, points: Sequence[Point] = (), expect_change: bool = True,
        *, no_change_seconds: float | None = None,
    ) -> ActionResult:
        """Send input if the windows it goes to are still those the model saw, and the screen still looks the same
        (around `points`, where a pointer action lands, or anywhere for keys); return the screen once it is still."""
        seen, now = self._seen, await gray(self.computer)
        # The windows last: comparing the pictures can take seconds, in which one may open.
        if seen is not None and (await self._stale(seen, now, points) or await self._other_window(points)):
            # The model takes seconds to decide; an app that finished loading meanwhile can put something else under
            # the click, or in front of the window keys would go to.
            self.clear_unchanged()
            stale = "Not executed: the screen changed since your last screenshot. This is the current screen; decide again."
            return replace(await self.observe(stale), ok=False, reason="screenChanged")
        # Control changes only between actions: a takeover during the screen check holds this input back, and one
        # from now on waits until it is sent.
        async with self.control.locked() as control:
            if held_back := await self._held_back(control):
                return held_back
            try:
                await send()
            except (asyncio.CancelledError, Exception):
                # Stopped or failed partway, e.g. a drag between press and release: let go of what is still down.
                await let_go(self.computer)
                raise
        wait = SETTLE_SECONDS if no_change_seconds is None else min(no_change_seconds, SETTLE_SECONDS)
        shot = await self._look(await settle(self.computer, now, wait))
        if not expect_change:
            return await self._done(note, shot)
        after = shot[1]
        if await diff(now, after) < NOISE:
            # Windows panels can take seconds to open; without this the model repeats toggles like "win".
            note += (" The screen has not changed yet. If you expected it to change, it may still be loading: look again "
                     "before you repeat it.")
        result = await self._done(note, shot)
        return result if seen is None else replace(result, changed=await diff(seen, after) >= NOISE)

    def _control_blocked(self, control: ControlState) -> ActionResult | None:
        if control.allows_input("agent"):
            return None
        return ActionResult(False, "Not executed: the user has control of the desktop.", reason="userControl")

    async def _held_back(self, control: ControlState) -> ActionResult | None:
        """Why no input may be sent now, with the screen to decide again from when there is one; None if it may."""
        if blocked := self._control_blocked(control):
            return blocked
        if self.shown_at is not None and control.since > self.shown_at:
            # The user took over and gave control back while the model was deciding from an older screen. The
            # screen check in _send compares only the patch around a click, so it misses a change elsewhere.
            self.clear_unchanged()
            note = "Not executed: the user had control after your last screenshot. This is the current screen; decide again."
            return replace(await self.observe(note), ok=False, reason="userActed")
        return None

    async def _other_window(self, points: Sequence[Point]) -> bool:
        """Whether the input would reach another window than when the model saw the screen, approved or not: one that
        came to the front or, under a pointer target, one that opened or moved there; for keys, also whether the
        keyboard went elsewhere. No where the desktop could not say, then or now."""
        seen = self._windows
        if seen is None or (now := await self.layout()) is None:
            return False
        if _differ(seen.front, now.front):
            return True
        if not points:
            return seen.menu != now.menu or _differ(seen.focus, now.focus)
        # The points are pixels of the screenshot, which a desktop drawn at another size does not share.
        if not seen.size == now.size == (self._seen.width, self._seen.height):
            return False
        return any(seen.at(point) != now.at(point) for point in points)

    async def _stale(self, seen: Image.Image, now: Image.Image, points: Sequence[Point]) -> bool:
        """Whether the screen moved on from what the model saw: around the pointer targets or, for keys, enough for
        the focus to have moved. A change is watched for MOVING_WATCH_SECONDS, and what kept moving meanwhile does
        not count."""
        if not points and self.approved:
            # A wait for approval can change taskbar widgets or tooltips without moving the keyboard focus, so
            # approved keys are checked against the screen as that wait began, not as it is now: what changed while
            # the model decided still counts. Pointer targets are checked as always.
            if self.approved_on is None:
                return False
            now = self.approved_on
        least = NOISE if points else FOCUS_CHANGE
        if await diff(seen, now, points) < least:
            return False
        await asyncio.sleep(MOVING_WATCH_SECONDS)
        if await lasting_diff(seen, now, await gray(self.computer), points) < least:
            return False
        if points or self.judge is None or (shown := await self.shown()) is None:
            return True
        # A window animating on its own (a game's title, text printing) moves more than a menu would, yet it is the
        # same screen and the keys still mean what the model meant.
        return not await self.judge.same_screen(shown.png, (await self.computer.screenshot()).png)

    async def _target(self, point: Point | None) -> list[Point]:
        return [point if point is not None else await self.computer.cursor_position()]

    async def _point(self, coordinate: Sequence[int] | None) -> Point | None:
        if coordinate is None:
            return None
        screen = self._shown or await self.computer.image()
        x, y = coordinate
        if not (0 <= x < screen.width and 0 <= y < screen.height):
            raise Rejected(f"({x}, {y}) is outside the {screen.width}x{screen.height} screen")
        return x, y

    async def _screenshot(self) -> ActionResult:
        return await self.observe("Current screen.")

    async def _zoom(self, region: Sequence[int]) -> ActionResult:
        screen = await self.computer.image()
        x0, y0, x1, y1 = region
        if not (0 <= x0 < x1 <= screen.width and 0 <= y0 < y1 <= screen.height):
            raise Rejected(f"{region} is not a region inside the {screen.width}x{screen.height} screen")
        # An enlarged crop, not the screen: it does not change what the model has seen.
        crop, scale = await asyncio.to_thread(_enlarged, screen, (x0, y0, x1, y1))
        return ActionResult(True, f"Region ({x0}, {y0})-({x1}, {y1}) enlarged {scale:.1f}x.", crop)

    async def _click(self, name: str, coordinate: Sequence[int] | None = None, text: str | None = None) -> ActionResult:
        button, count, what = CLICKS[name]
        point, modifiers = await self._point(coordinate), _modifiers(text)
        note = f"{what} {_at(point)}{_holding(modifiers)}."
        click = partial(self.computer.click, point, button, count, modifiers)
        return await self._send(click, note, await self._target(point))

    async def _drag(
        self, start_coordinate: Sequence[int], coordinate: Sequence[int], text: str | None = None
    ) -> ActionResult:
        start, end, modifiers = await self._point(start_coordinate), await self._point(coordinate), _modifiers(text)
        note = f"Dragged from {start} to {end}{_holding(modifiers)}."
        return await self._send(lambda: self.computer.drag([start, end], modifiers), note, [start, end])

    async def _move(self, coordinate: Sequence[int]) -> ActionResult:
        point = await self._point(coordinate)
        note = f"Moved the pointer to {point}."
        return await self._send(lambda: self.computer.move(point), note, [point], expect_change=False)

    async def _mouse_button(self, down: bool) -> ActionResult:
        note = "Left button pressed." if down else "Left button released."
        press = partial(self.computer.mouse_button, down)
        return await self._send(press, note, await self._target(None), expect_change=not down)

    async def _cursor_position(self) -> ActionResult:
        x, y = await self.computer.cursor_position()
        return ActionResult(True, f"The pointer is at ({x}, {y}).")

    async def _scroll(
        self, scroll_direction: str, scroll_amount: int = 3, coordinate: Sequence[int] | None = None, text: str | None = None
    ) -> ActionResult:
        point, modifiers = await self._point(coordinate), _modifiers(text)
        note = f"Scrolled {scroll_direction} {scroll_amount} {_at(point)}{_holding(modifiers)}."
        scroll = partial(self.computer.scroll, point, scroll_direction, scroll_amount, modifiers)
        return await self._send(scroll, note, await self._target(point))

    async def _type(self, text: str) -> ActionResult:
        return await self._send(lambda: self.computer.type_text(text), f"Typed {len(text)} characters.")

    async def _key(self, text: str, repeat: int = 1, no_change_seconds: float | None = 0.8) -> ActionResult:
        sequence = _combos(text) * repeat
        note = f"Pressed {' '.join('+'.join(combo) for combo in sequence)}."
        # Only these single shortcuts use the shorter no-change wait; drawing still uses the usual quiet wait.
        if repeat != 1 or sequence not in ([["home"]], [["end"]], [["ctrl", "a"]]):
            no_change_seconds = None
        return await self._send(lambda: self.computer.press(sequence), note, no_change_seconds=no_change_seconds)

    async def _hold_key(self, text: str, duration: float) -> ActionResult:
        combos = _combos(text)
        if len(combos) != 1:
            raise Rejected("Hold one key or combo at a time")
        combo = combos[0]
        note = f"Held {'+'.join(combo)} for {duration:g} seconds."
        return await self._send(lambda: self.computer.hold(combo, duration), note)

    async def _wait(self, duration: float = 2.0) -> ActionResult:
        await asyncio.sleep(duration)
        return await self._done(f"Waited {duration:g} seconds.")



def _differ(seen: int | None, now: int | None) -> bool:
    """Whether these are two windows; with none named, as while one gives way to the next, there is nothing to tell."""
    return seen is not None and now is not None and seen != now


def _modifiers(text: str | None) -> list[str]:
    try:
        return parse_modifiers(text)
    except ValueError as error:
        raise Rejected(str(error)) from error


def _combos(text: str) -> list[list[str]]:
    try:
        combos = parse_combos(text)
    except ValueError as error:
        raise Rejected(str(error)) from error
    if reason := blocked_combo(combos):
        raise Rejected(f"Not allowed: {reason}")
    return combos


def _stopped(done: list[str], failed: ActionResult, total: int) -> ActionResult:
    """A batch stopped at an action that failed or was held back: why, then what was sent before it and what was
    left out, then the screen that came with the failure, if any."""
    reason, _, screen = failed.text.partition("\n")
    number = len(done) + 1
    lines = [f"Stopped at action {number} of {total}: {reason}" if done else reason]
    lines += _numbered(map(_first_line, done))
    if number + 1 == total:
        lines.append(f"Action {total} was not sent.")
    elif number < total:
        lines.append(f"Actions {number + 1} to {total} were not sent.")
    # A later refusal does not mean the whole batch was held back: earlier actions already reached the desktop.
    return replace(failed, text="\n".join([*lines, screen] if screen else lines), reason=failed.reason if not done else None)


def _first_line(text: str) -> str:
    return text.split("\n", 1)[0]


def _numbered(lines) -> list[str]:
    return [f"{number}. {line}" for number, line in enumerate(lines, 1)]


def _at(point: Point | None) -> str:
    return "at the pointer" if point is None else f"at ({point[0]}, {point[1]})"


def _holding(modifiers: Combo) -> str:
    return f" holding {'+'.join(modifiers)}" if modifiers else ""


def _enlarged(screen: Image.Image, box: tuple[int, int, int, int]) -> tuple[Frame, float]:
    """The region of the screen enlarged as far as it fits the screen, and by how much."""
    image = screen.crop(box)
    scale = max(1.0, min(screen.width / image.width, screen.height / image.height))
    image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    return Frame.encode(image), scale
