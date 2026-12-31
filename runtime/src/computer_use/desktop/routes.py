"""The API's routes for the user's saved desktops (secrets go in, never out) and, for each connected one, its screen,
live view, control and the answer to a step of it awaiting approval."""

import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from computer_use.computers import ComputerError
from computer_use.desktop.control import Approval, ControlSyncError, DesktopBusy, hand_over
from computer_use.desktop.webrtc import ScreenShare
from computer_use.desktops import Desktop, Desktops, NotReset, Stopper, wait_connected
from computer_use.native.mcp import Connection
from computer_use.routes import body
from computer_use.storage.desktops import DESKTOP_ID, DesktopSpec, SealError, Secrets

MAX_NOTE = 1000
IN_USE = "another user is using this computer"
ANSWERED_FROM = ("web", "cli")

logger = logging.getLogger(__name__)


def desktop_routes(
    desktops: Desktops, share: ScreenShare, me: Callable[[Request], str],
    awaiting: Callable[[Request, Desktop], Awaitable[Approval | None]],
    stopper: Callable[[str], Callable[[], Awaitable[bool]] | None],
    limit_stopper: Stopper = lambda run: None,
) -> list[Route]:
    """`awaiting` says which step of a desktop the asker may answer, if the run with it is theirs; `stopper`, how to
    stop a task's run when its computer is taken back, if it runs in this process, and `limit_stopper` when its user's
    time with it ran out. A shared desktop whose hold ended is released before anyone may use it. Connecting, disconnecting and
    deleting a desktop take its run lock. Connecting one shared between users takes it for the asker; watching or
    controlling it is for the user who has it and is the one on it, and takes it for nobody. The user who saved it can
    take it back."""

    def id_of(request: Request) -> str:
        """The desktop the path names, as a saved one's id can be: it names folders."""
        id = request.path_params["desktop"]
        if not DESKTOP_ID.fullmatch(id):
            raise HTTPException(404, "no such computer")
        return id

    async def connected(request: Request, acting: bool = False) -> Desktop:
        """The asker's own desktop: another user's, connected under the same id or not, is not theirs to see. One
        shared between users is theirs while they have it and are the one on it; asking takes it for nobody, and only
        `acting` on it (not looking) counts as using it."""
        id, user = id_of(request), me(request)
        spec = await desktops.store.get(user, id)
        if spec is not None and spec.shared:
            await desktops.release(id, limit_stopper)  # before it is looked up: a release disconnects it
        desktop = await desktops.get(id)
        if desktop is None or spec is None:
            raise HTTPException(404, "this computer is not connected")
        if spec.shared:
            hold = desktops.hold(id).read()
            if hold is None or hold.user != user or desktops.occupant(id) not in (None, user):
                raise HTTPException(409, IN_USE)
            if acting:
                desktops.hold(id).take(user, name(request))
        return desktop

    async def held_by_another(request: Request, id: str) -> bool:
        """Whether another user has shared desktop `id` now, without taking it for the asker."""
        await desktops.release(id, limit_stopper)
        return (hold := desktops.hold(id).read()) is not None and hold.user != me(request)

    def name(request: Request) -> str:
        """Who the asker signed in as, which the user who saved a shared desktop sees while they have it."""
        return request.state.identity.name

    # --- saved desktops ---

    async def listed(request: Request) -> JSONResponse:
        items = await desktops.store.list(me(request))
        held = {each.id: hold for each in items
                if each.shared and (hold := desktops.hold(each.id).read()) and hold.user != me(request)}
        return JSONResponse({
            # Whose list it is: the browser that asked may be signed in as someone else than when it last did.
            "user": me(request),
            "items": [asdict(each) for each in items],
            "connected": [each.spec.id for each in await desktops.connected_of(me(request))],
            # Shared ones another user has: not the asker's to use until they leave them.
            "in_use": list(held),
            # Shared ones another user saved: theirs to change.
            "theirs": [each.id for each in items
                       if each.shared and me(request) not in await desktops.store.owners(each.id)],
            # Who has each the asker saved and another user has, once known: the one they would take it back from.
            "held_by": {id: hold.name for id, hold in held.items()
                        if hold.name and me(request) in await desktops.store.owners(id)},
        })

    async def save(request: Request) -> JSONResponse:
        data = await body(request)
        texts = {key: data.get(key, "") for key in ("name", "kind", "address", "username", "domain")}
        secrets = {key: data.get(key) for key in ("password", "tools_url")}
        if not all(isinstance(value, str) for value in texts.values()) \
                or not all(value is None or isinstance(value, str) for value in secrets.values()):
            raise HTTPException(400, "name, kind, address, username, domain, password and tools_url are text")
        shared = data.get("shared")  # left out, it stays as saved: the page's form does not send it
        before = None
        if DESKTOP_ID.fullmatch(request.path_params["desktop"]):
            before = await desktops.store.get(me(request), request.path_params["desktop"])
        if shared is None:
            shared = before is not None and before.shared
        if before is not None and before.shared and shared is False:
            if await held_by_another(request, before.id):
                # Unshared, it would be the owner's alone while the other user still drives it: they take it back first.
                return JSONResponse({"error": IN_USE, "reason": "in_use"}, 409)
            if desktops.reset_script is not None and desktops.occupant(before.id) not in (None, me(request)):
                # Unshared, nothing would clear it before its owner is on it: they connect it once first.
                return JSONResponse({"error": "another user's work is still on this computer: connect it once, which "
                                              "clears it, before you stop sharing it", "reason": "occupied"}, 409)
        spec = DesktopSpec(request.path_params["desktop"], **texts, shared=shared)
        try:
            if secrets["tools_url"]:
                Connection.from_url(secrets["tools_url"])  # its message names the shape, not the URL and its token
            saved = await desktops.store.save(me(request), spec, Secrets(**secrets))
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        if saved.shared and not (before is not None and before.shared):
            await desktops.share(me(request), saved.id)
        elif before is not None and before.shared and not saved.shared:
            desktops.unshare(saved.id)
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
        id, user = id_of(request), me(request)
        spec = await desktops.store.get(user, id)
        if spec is not None and spec.shared:  # theirs from here; they are the one on it once it is entered
            await desktops.release(id, limit_stopper)
            if (problem := desktops.not_started(spec)) is not None:  # nothing to take yet
                return JSONResponse({"error": problem}, 503)
            if desktops.hold(id).take(user, name(request)).user != user:
                return JSONResponse({"error": IN_USE}, 409)
        try:
            with desktops.lock(id):
                desktop = await desktops.connect(user, id)
                status = await wait_connected(desktop)  # signed in, or why not
        except DesktopBusy as error:
            return busy(error)
        except LookupError:
            raise HTTPException(404, "no such computer") from None
        except NotReset as error:  # not theirs: another user's work is still on it
            desktops.hold(id).clear()
            return JSONResponse({"error": f"this computer could not be cleared of the last user's work: {error}",
                                 "reason": "not_reset"}, 503)
        except (ComputerError, SealError) as error:
            return JSONResponse({"error": str(error)}, 503)
        return JSONResponse({"connected": id, "status": {"connected": status.connected, "detail": status.detail}})

    async def disconnect(request: Request) -> JSONResponse:
        id, user = id_of(request), me(request)
        spec = await desktops.store.get(user, id)
        if spec is None:
            raise HTTPException(404, "no such computer")
        if spec.shared:  # disconnecting a shared one gives it up: it is released for the next user
            await desktops.release(id, limit_stopper)
            hold = desktops.hold(id)
            if (now := hold.read()) is None:  # nobody has it: released already, and asking takes it for nobody
                return JSONResponse({"disconnected": id})
            if now.user != user:
                return JSONResponse({"error": IN_USE}, 409)
            if (holder := desktops.lock(id).holder()) is not None:
                return busy(DesktopBusy(holder.get("run"), holder.get("since")))
            hold.end()
            if not await desktops.release(id) and hold.ended() is not None:  # a task took it meanwhile
                return busy(DesktopBusy(None))
            return JSONResponse({"disconnected": id})
        try:
            with desktops.lock(id):
                await desktops.disconnect(id)
        except DesktopBusy as error:
            return busy(error)
        return JSONResponse({"disconnected": id})

    async def take_back(request: Request) -> JSONResponse:
        """The user who saved a shared desktop takes it from the user who has it: it is disconnected, so their live view
        closes and the taker gets onto it as anyone does (Desktops.enter), and a task of theirs running on it is
        stopped, only when asked to (`stop`): else 409 with reason "desktop"."""
        id, user = id_of(request), me(request)
        spec = await desktops.store.get(user, id)
        if spec is None:
            raise HTTPException(404, "no such computer")
        if not spec.shared or user not in await desktops.store.owners(id):
            raise HTTPException(403, "only the user who saved a shared computer takes it back")
        stop = (await body(request)).get("stop", False)
        if not isinstance(stop, bool):
            raise HTTPException(400, "stop is true or false")
        await desktops.release(id, limit_stopper)  # a hold that ended is nobody's to take back
        hold = desktops.hold(id)
        before = hold.read()
        if before is None or before.user == user:
            hold.take(user, name(request))
            return JSONResponse({"taken": id, "stopped": False})
        holder = desktops.lock(id).holder()
        stopping = None
        if holder is not None:
            if not stop:
                return busy(DesktopBusy(holder.get("run"), holder.get("since")))
            stopping = stopper(holder["run"]) if holder.get("run") else None
            if stopping is None:  # starting, or run by another process such as the eval's
                return JSONResponse({"error": "the task on this computer can't be stopped from here; try again soon",
                                     "reason": "desktop", "run": holder.get("run")}, 409)
        hold.give(user, name(request))  # first, so the task's end does not keep it for them, nor can they start another
        stopped = stopping is not None and await stopping()
        with contextlib.suppress(DesktopBusy), desktops.lock(id):  # busy: the releaser disconnects it soon after
            await desktops.vacate(id)
        # One user overriding another: on record in the runtime's log.
        logger.warning("%s took shared computer %s back from %s%s", name(request), id, before.name or before.user,
                       f", stopping task run {holder['run']}" if stopped else "")
        return JSONResponse({"taken": id, "stopped": stopped})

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
        user, signed_in, used, lost = me(request), name(request), None, None
        spec = await desktops.store.get(user, desktop.spec.id)
        if spec is not None and spec.shared:  # theirs while they use it; the view closes once another user has it
            hold = desktops.hold(spec.id)
            used = lambda: hold.take(user, signed_in)  # noqa: E731
            lost = lambda: (now := hold.read()) is not None and now.user != user  # noqa: E731
        answer = await share.answer(offer, desktop.computer, desktop.control, used, lost)
        return JSONResponse({"type": "answer", "sdp": answer})

    async def approve(request: Request) -> JSONResponse:
        """Approves or rejects the step awaiting approval, with an optional note. An approval with "always" also
        keeps the entry the step came with in the asker's allow list ("user", or true), or in that of the run's
        project ("project"). A takeover (…/control) answers it too."""
        desktop = await connected(request, acting=True)
        data = await body(request)
        id, decision, note = data.get("id"), data.get("decision"), data.get("message", "")
        by = data.get("by", "web")
        if not isinstance(id, str) or decision not in ("approve", "reject"):
            raise HTTPException(400, 'expected {"id": …, "decision": "approve" or "reject"}')
        if not isinstance(note, str) or len(note) > MAX_NOTE:
            raise HTTPException(400, f"message must be text of at most {MAX_NOTE} characters")
        if by not in ANSWERED_FROM:
            raise HTTPException(400, f"by must be one of {', '.join(ANSWERED_FROM)}")
        given = data.get("always")
        always = "user" if given is True else "" if given is None or given is False else given
        if always not in ("", "user", "project") or always and decision != "approve":
            raise HTTPException(400, 'always goes with an approval, and is true, "user" or "project"')
        pending = await awaiting(request, desktop)
        if pending is None or pending.id != id:
            return JSONResponse({"error": "this step is not awaiting approval"}, 409)
        if always and pending.entry is None:
            raise HTTPException(400, "this step has no entry to keep")
        if always and always not in pending.keeps:  # a run in no project has no project's list
            raise HTTPException(400, f'this run cannot keep the entry in "{always}": it can in '
                                     f'{" or ".join(pending.keeps) or "no list"}')
        if not desktop.approvals.decide(id, decision, note.strip(), by, always):
            return JSONResponse({"error": "this step is not awaiting approval"}, 409)
        return JSONResponse({"id": id, "decision": decision, **({"always": always} if always else {})})

    async def set_control(request: Request) -> JSONResponse:
        desktop = await connected(request, acting=True)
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
        Route("/api/desktops/{desktop}/take-back", take_back, methods=["POST"]),
        Route("/api/desktops/{desktop}/screen", screen),
        Route("/api/desktops/{desktop}/live", live, methods=["POST"]),
        Route("/api/desktops/{desktop}/control", set_control, methods=["POST"]),
        Route("/api/desktops/{desktop}/approval", approve, methods=["POST"]),
    ]
