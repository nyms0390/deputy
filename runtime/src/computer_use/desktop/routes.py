"""The API's routes for the user's saved desktops (secrets go in, never out) and, for each connected one, its screen,
live view, control and the answer to a step of it awaiting approval."""

from collections.abc import Awaitable, Callable
from dataclasses import asdict

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from computer_use.computers import ComputerError
from computer_use.desktop.control import Approval, ControlSyncError, DesktopBusy, hand_over
from computer_use.desktop.webrtc import ScreenShare
from computer_use.desktops import Desktop, Desktops, wait_connected
from computer_use.native.mcp import Connection
from computer_use.routes import body
from computer_use.storage.desktops import DESKTOP_ID, DesktopSpec, SealError, Secrets

MAX_NOTE = 1000
ANSWERED_FROM = ("web", "cli")


def desktop_routes(
    desktops: Desktops, share: ScreenShare, me: Callable[[Request], str],
    awaiting: Callable[[Request, Desktop], Awaitable[Approval | None]],
) -> list[Route]:
    """`awaiting` says which step of a desktop the asker may answer, if the run with it is theirs. Connecting,
    disconnecting and deleting a desktop take its run lock."""

    def id_of(request: Request) -> str:
        """The desktop the path names, as a saved one's id can be: it names folders."""
        id = request.path_params["desktop"]
        if not DESKTOP_ID.fullmatch(id):
            raise HTTPException(404, "no such computer")
        return id

    async def connected(request: Request) -> Desktop:
        """The asker's own desktop: another user's, connected under the same id or not, is not theirs to see."""
        id = id_of(request)
        desktop = await desktops.get(id)
        if desktop is None or await desktops.store.get(me(request), id) is None:
            raise HTTPException(404, "this computer is not connected")
        return desktop

    # --- saved desktops ---

    async def listed(request: Request) -> JSONResponse:
        return JSONResponse({
            "items": [asdict(each) for each in await desktops.store.list(me(request))],
            "connected": [each.spec.id for each in await desktops.connected_of(me(request))],
        })

    async def save(request: Request) -> JSONResponse:
        data = await body(request)
        texts = {key: data.get(key, "") for key in ("name", "kind", "address", "username", "domain")}
        secrets = {key: data.get(key) for key in ("password", "tools_url")}
        if not all(isinstance(value, str) for value in texts.values()) \
                or not all(value is None or isinstance(value, str) for value in secrets.values()):
            raise HTTPException(400, "name, kind, address, username, domain, password and tools_url are text")
        spec = DesktopSpec(request.path_params["desktop"], **texts)
        try:
            if secrets["tools_url"]:
                Connection.from_url(secrets["tools_url"])  # its message names the shape, not the URL and its token
            saved = await desktops.store.save(me(request), spec, Secrets(**secrets))
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return JSONResponse(asdict(saved))

    async def delete(request: Request) -> JSONResponse:
        id = id_of(request)
        try:
            deleted = await desktops.delete(me(request), id)
        except DesktopBusy as error:
            return busy(error)
        except ComputerError as error:
            return JSONResponse({"error": str(error)}, 409)
        if not deleted:
            raise HTTPException(404, "no such computer")
        return JSONResponse({"deleted": id})

    def busy(error: DesktopBusy) -> JSONResponse:
        return JSONResponse({"error": "a run is using the computer", "reason": "desktop", "run": error.run}, 409)

    async def connect(request: Request) -> JSONResponse:
        id = id_of(request)
        try:
            with desktops.lock(id):
                desktop = await desktops.connect(me(request), id)
                status = await wait_connected(desktop)  # signed in, or why not
        except DesktopBusy as error:
            return busy(error)
        except LookupError:
            raise HTTPException(404, "no such computer") from None
        except (ComputerError, SealError) as error:
            return JSONResponse({"error": str(error)}, 503)
        return JSONResponse({"connected": id, "status": {"connected": status.connected, "detail": status.detail}})

    async def disconnect(request: Request) -> JSONResponse:
        id = id_of(request)
        if await desktops.store.get(me(request), id) is None:
            raise HTTPException(404, "no such computer")
        try:
            with desktops.lock(id):
                await desktops.disconnect(id)
        except DesktopBusy as error:
            return busy(error)
        return JSONResponse({"disconnected": id})

    # --- a connected desktop ---

    async def screen(request: Request) -> Response:
        desktop = await connected(request)
        try:
            frame = await desktop.computer.screenshot()
        except Exception as error:  # e.g. no display: the desktop is unreachable
            return JSONResponse({"error": f"{type(error).__name__}: {error}"}, 503)
        return Response(frame.png, media_type="image/png", headers={"Cache-Control": "no-store"})

    async def live(request: Request) -> JSONResponse:
        """WebRTC signalling: the page's offer in, the answer out, each with all its candidates."""
        desktop = await connected(request)
        offer = (await body(request)).get("sdp")
        if not isinstance(offer, str):
            raise HTTPException(400, "expected an SDP offer")
        return JSONResponse({"type": "answer", "sdp": await share.answer(offer, desktop.computer, desktop.control)})

    async def approve(request: Request) -> JSONResponse:
        """Approves or rejects the step awaiting approval, with an optional note. A takeover (…/control) answers it
        too."""
        desktop = await connected(request)
        data = await body(request)
        id, decision, note = data.get("id"), data.get("decision"), data.get("message", "")
        by = data.get("by", "web")
        if not isinstance(id, str) or decision not in ("approve", "reject"):
            raise HTTPException(400, 'expected {"id": …, "decision": "approve" or "reject"}')
        if not isinstance(note, str) or len(note) > MAX_NOTE:
            raise HTTPException(400, f"message must be text of at most {MAX_NOTE} characters")
        if by not in ANSWERED_FROM:
            raise HTTPException(400, f"by must be one of {', '.join(ANSWERED_FROM)}")
        pending = await awaiting(request, desktop)
        if pending is None or pending.id != id or not desktop.approvals.decide(id, decision, note.strip(), by):
            return JSONResponse({"error": "this step is not awaiting approval"}, 409)
        return JSONResponse({"id": id, "decision": decision})

    async def set_control(request: Request) -> JSONResponse:
        desktop = await connected(request)
        data = await body(request)
        owner, by = data.get("owner"), data.get("by", "web")
        if owner not in ("agent", "user"):
            raise HTTPException(400, 'owner must be "agent" or "user"')
        reason = f"taken over from {by}" if owner == "user" else f"returned from {by}"
        # Answers once the agent's action in flight is sent, so a page that has taken over is not raced by it.
        try:
            return JSONResponse(asdict(await hand_over(desktop.control, desktop.computer, owner, reason)))
        except ControlSyncError as error:
            return JSONResponse({"error": str(error)}, 503)

    return [
        Route("/api/desktops", listed),
        Route("/api/desktops/{desktop}", save, methods=["PUT"]),
        Route("/api/desktops/{desktop}", delete, methods=["DELETE"]),
        Route("/api/desktops/{desktop}/connect", connect, methods=["POST"]),
        Route("/api/desktops/{desktop}/disconnect", disconnect, methods=["POST"]),
        Route("/api/desktops/{desktop}/screen", screen),
        Route("/api/desktops/{desktop}/live", live, methods=["POST"]),
        Route("/api/desktops/{desktop}/control", set_control, methods=["POST"]),
        Route("/api/desktops/{desktop}/approval", approve, methods=["POST"]),
    ]
