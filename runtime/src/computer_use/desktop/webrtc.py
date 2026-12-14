"""WebRTC video and pointer updates, with human input over a data channel.

Input requires user ownership. The browser draws the pointer separately from
video; models still receive lossless screenshots. TURN relays media when the
browser cannot reach the container's addresses."""

import asyncio
import fractions
import json
import logging
import os
import time
from collections import deque
from collections.abc import Callable

from aiortc import MediaStreamTrack, RTCConfiguration, RTCDataChannel, RTCPeerConnection, RTCSessionDescription
from aiortc import rtcrtpsender
from aiortc.codecs import get_encoder, h264, vpx
from av import CodecContext, VideoFrame
from PIL import Image

from computer_use.computers import Computer, ComputerClosed, Point
from computer_use.desktop.control import HOLD_FRESH_SECONDS, Control, release_input
from computer_use.desktop.keys import normalize_key

logger = logging.getLogger(__name__)

# Capture on screen changes, capped by ownership mode; a fixed polling tick adds latency.
WATCH_FPS = 30
# How often a shared desktop's connection looks up whether its viewer still has the desktop.
LOST_SECONDS = 5
CONTROL_FPS = 60
# Resend a still screen often for a moment after it changes, which keeps sparse updates moving through browser
# playback and lets the encoder sharpen the picture, then rarely: every resend is a full encode.
KEEPALIVE_SECONDS = 0.1
KEEPALIVE_RESENDS = 8
IDLE_KEEPALIVE_SECONDS = 1.0
TEXT_BATCH_SECONDS = 0.02
CLOCK_RATE = 90_000  # RTP's video clock
# Use a fixed bitrate on this local path: aiortc's REMB ramp repeatedly rebuilds the encoder.
# A deployment across a real network needs congestion control.
BITRATE = 3_000_000
for codec in (vpx, h264):
    codec.MIN_BITRATE = codec.DEFAULT_BITRATE = codec.MAX_BITRATE = BITRATE


class ScreenEncoder(vpx.Vp8Encoder):
    """aiortc's VP8 encoder with the settings libwebrtc uses to share a screen instead of aiortc's camera ones: no
    noise reduction, which smears small text, and blocks that barely change are skipped. aiortc 1.16 keeps a codec
    that is already open at the frame's size and bitrate, so this opens it with those settings."""

    def encode(self, frame: VideoFrame, force_keyframe: bool = False) -> tuple[list[bytes], int]:
        opened = self.codec and (self.codec.width, self.codec.height, self.codec.bit_rate)
        if opened != (frame.width, frame.height, self.target_bitrate):
            codec = self.codec = CodecContext.create("libvpx", "w")
            codec.width, codec.height = frame.width, frame.height
            codec.bit_rate = self.target_bitrate
            codec.pix_fmt = "yuv420p"
            codec.gop_size = 3000
            codec.qmin, codec.qmax = 2, 56
            codec.options = {
                # aiortc's: real time, a constant bitrate with a 1 s buffer
                "bufsize": str(self.target_bitrate),
                "cpu-used": "-6",
                "deadline": "realtime",
                "lag-in-frames": "0",
                "minrate": str(self.target_bitrate),
                "maxrate": str(self.target_bitrate),
                "overshoot-pct": "15",
                "undershoot-pct": "100",
                # libwebrtc's for a screen, where aiortc has 4 and 1. Not its screen-content-mode 2, which sharpened
                # nothing measurable and drops a frame that overshoots: aiortc still numbers the dropped frame, so
                # Chrome waited about 3 s for it, then asked for a keyframe (2026-10-06).
                "noise-sensitivity": "0",
                "static-thresh": "100",
            }
            codec.thread_count = vpx.number_of_threads(frame.width * frame.height, os.cpu_count() or 1)
        return super().encode(frame, force_keyframe)


# aiortc picks each sender's encoder through this name.
rtcrtpsender.get_encoder = lambda codec: (
    ScreenEncoder() if codec.mimeType.lower() == "video/vp8" else get_encoder(codec)
)

BUTTONS = ("left", "middle", "right")
DIRECTIONS = ("up", "down", "left", "right")


class ScreenTrack(MediaStreamTrack):
    """The screen as video: a frame each time the screen changes, at most CONTROL_FPS frames a second while the user
    has control and WATCH_FPS otherwise. Screen captures leave the pointer out; the page draws it (ScreenShare)."""

    kind = "video"

    def __init__(self, computer: Computer, control: Control):
        super().__init__()
        self.computer = computer
        self.control = control
        self.start: float | None = None
        self.due = 0.0
        self.seen = 0  # the screen's change count at the last frame (Computer.next_change)
        self.image: Image.Image | None = None  # the last capture, sent again while the screen stays as it was
        self.resends = 0  # times the last capture has been sent again

    async def recv(self) -> VideoFrame:
        changed = True
        if self.start is None:
            self.start = self.due = time.monotonic()
        else:
            self.due += 1 / (CONTROL_FPS if self.control.read().owner == "user" else WATCH_FPS)
            await asyncio.sleep(max(0.0, self.due - time.monotonic()))
            wait = KEEPALIVE_SECONDS if self.resends < KEEPALIVE_RESENDS else IDLE_KEEPALIVE_SECONDS
            seen, self.seen = self.seen, await self.computer.next_change(self.seen, wait)
            changed = self.seen != seen
            self.resends = 0 if changed else self.resends + 1
            self.due = max(self.due, time.monotonic())  # a late frame does not set off a burst to catch up
        while changed or self.image is None:
            try:
                self.image = await self.computer.image()
                break
            except Exception as error:  # e.g. the display is not up yet: keep the stream, try again
                logger.warning("live view capture failed: %s", error)
                await asyncio.sleep(1)
        frame = VideoFrame.from_image(self.image)
        frame.pts = round((self.due - self.start) * CLOCK_RATE)
        frame.time_base = fractions.Fraction(1, CLOCK_RATE)
        return frame


class ScreenShare:
    """The page's WebRTC connections, each to one desktop: its screen and the agent's pointer out, the user's input in
    while they have control."""

    def __init__(self):
        self.peers: set[RTCPeerConnection] = set()
        self._tasks: set[asyncio.Task] = set()

    async def answer(self, offer: str, computer: Computer, control: Control,
                     used: Callable[[], object] | None = None, lost: Callable[[], bool] | None = None) -> str:
        """Accept the page's SDP offer for `computer` and return the answer, with every local candidate in it. For a
        desktop shared between users, `used` is called as the viewer's input arrives, at most once in
        HOLD_FRESH_SECONDS, and the connection closes once `lost` says the desktop is another user's."""
        # No ICE servers: aiortc would otherwise ask Google's STUN server. The browser brings the TURN server.
        peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.peers.add(peer)

        @peer.on("connectionstatechange")
        async def on_state() -> None:
            if peer.connectionState in ("failed", "closed"):
                self.peers.discard(peer)
                await peer.close()

        @peer.on("datachannel")
        def on_channel(channel: RTCDataChannel) -> None:
            self._take_input(channel, computer, control, used)
            self._report_pointer(channel, computer, control)

        if lost is not None:
            self._close_once(peer, lost)

        await peer.setRemoteDescription(RTCSessionDescription(sdp=offer, type="offer"))
        for transceiver in peer.getTransceivers():
            if transceiver.kind == "video":
                peer.addTrack(ScreenTrack(computer, control))
        await peer.setLocalDescription(await peer.createAnswer())
        return peer.localDescription.sdp

    def _close_once(self, peer: RTCPeerConnection, lost: Callable[[], bool]) -> None:
        """Close the connection once `lost`, looked up every LOST_SECONDS: its viewer no longer has the desktop."""

        async def watch() -> None:
            while peer.connectionState not in ("failed", "closed"):
                await asyncio.sleep(LOST_SECONDS)
                if lost():
                    self.peers.discard(peer)
                    await peer.close()
                    return

        watcher = asyncio.ensure_future(watch())
        self._tasks.add(watcher)
        watcher.add_done_callback(self._tasks.discard)

    def _take_input(self, channel: RTCDataChannel, computer: Computer, control: Control,
                    used: Callable[[], object] | None = None) -> None:
        """Apply a channel's events in order. Pointer moves arrive faster than they can be applied, so a move
        still waiting is replaced by the next one."""
        waiting: deque[dict] = deque()
        ready = asyncio.Event()
        told = -HOLD_FRESH_SECONDS  # when `used` last heard of input, on the monotonic clock

        def on_message(message: str | bytes) -> None:
            try:
                event = json.loads(message)
            except ValueError:
                return
            if not isinstance(event, dict):
                return
            state = control.read()
            if not state.allows_input("user"):
                return
            nonlocal told
            if used is not None and time.monotonic() - told >= HOLD_FRESH_SECONDS:
                told = time.monotonic()
                used()
            event["_control_since"] = state.since
            if event.get("type") == "move" and waiting and waiting[-1].get("type") == "move":
                waiting[-1] = event
            else:
                waiting.append(event)
            ready.set()

        async def apply_all() -> None:
            try:
                while True:
                    await ready.wait()
                    ready.clear()
                    while waiting:
                        event = waiting.popleft()
                        if event.get("type") == "text" and isinstance(event.get("text"), str):
                            # One IME/dictation burst may arrive a character at a time. Send the burst once;
                            # never merge across a key or pointer event, which may change the insertion point.
                            parts = [event["text"]]
                            while True:
                                while (waiting and waiting[0].get("type") == "text"
                                       and waiting[0].get("_control_since") == event.get("_control_since")
                                       and isinstance(waiting[0].get("text"), str)):
                                    parts.append(waiting.popleft()["text"])
                                if waiting:
                                    break
                                ready.clear()
                                try:
                                    await asyncio.wait_for(ready.wait(), TEXT_BATCH_SECONDS)
                                except TimeoutError:
                                    break
                            event = {"type": "text", "text": "".join(parts), "_control_since": event["_control_since"]}
                        await self.apply(event, computer, control)
            finally:  # the page went away: a key or button the user still held would stay down on the desktop
                await release_input(control, computer, "user")

        worker = asyncio.ensure_future(apply_all())
        self._tasks.add(worker)
        worker.add_done_callback(self._tasks.discard)
        channel.on("message", on_message)
        channel.on("close", worker.cancel)

    def _report_pointer(self, channel: RTCDataChannel, computer: Computer, control: Control) -> None:
        """Tell the page on the channel where the agent's pointer is whenever it moves, looked up WATCH_FPS times a
        second, and null while the user has control (the page draws theirs at their mouse). Screen captures leave the
        pointer out, and the page draws it sharper than the video could, at one size and in its theme."""

        async def report() -> None:
            sent: Point | None = None  # what the page last heard; it starts with nothing to draw
            while True:
                await asyncio.sleep(1 / WATCH_FPS)
                point = None
                try:
                    here = await computer.cursor_position()
                except ComputerClosed:  # disconnected: closing the channel has the page connect to it afresh
                    channel.close()
                    return
                except Exception:  # e.g. the display is not up yet: nothing to draw
                    here = None
                if control.read().owner != "user":
                    point = here
                if point != sent and channel.readyState == "open":
                    channel.send(json.dumps({"type": "pointer", "point": point}))
                    sent = point

        reporter = asyncio.ensure_future(report())
        self._tasks.add(reporter)
        reporter.add_done_callback(self._tasks.discard)
        channel.on("close", reporter.cancel)

    async def apply(self, event: dict, computer: Computer, control: Control) -> None:
        before = control.read()
        if not before.allows_input("user") or event.get("_control_since", before.since) != before.since:
            return
        async with control.locked() as state:
            if not state.allows_input("user") or state.since != before.since:
                return
            try:
                match event:
                    case {"type": "move", "x": int(x), "y": int(y)}:
                        await computer.move((x, y), settle=False)
                    case {"type": "button", "button": str(button), "down": bool(down)} if button in BUTTONS:
                        await computer.mouse_button(down, button)
                    case {"type": "wheel", "direction": str(direction), "x": int(x), "y": int(y)} if direction in DIRECTIONS:
                        await computer.scroll((x, y), direction, 1, [])
                    case {"type": "key", "key": str(key), "down": bool(down)}:
                        await computer.key_state(normalize_key(key), down)
                    case {"type": "text", "text": str(text)} if text:
                        await computer.type_text(text)
            except Exception as error:  # an unknown key or a failed input: drop it, keep the channel
                logger.warning("live view input %s failed: %s", event.get("type"), error)

    async def close(self) -> None:
        try:
            results = await asyncio.gather(*(peer.close() for peer in tuple(self.peers)), return_exceptions=True)
            for result in results:
                if isinstance(result, BaseException):
                    raise result
        finally:
            self.peers.clear()
            tasks = tuple(self._tasks)
            for task in tasks:
                if not task.cancelling():
                    task.cancel()
            # Input workers release held keys before the computer's connections are closed.
            await asyncio.gather(*tasks, return_exceptions=True)
