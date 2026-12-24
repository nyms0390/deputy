"""Each user's own skills, beside the built-in ones (middleware.skills): a folder per skill holding a SKILL.md and any
files its instructions point to, in the user's skills folder (config.Settings.skills_folder). A skill switched off
keeps its folder and holds an empty `.off` file.

The runtime writes a SKILL.md only when the user saves a proposal. A proposal is the main agent's (tools.skills): the
whole SKILL.md it would write, kept as a file of its own in the user's proposals folder, with the user's answer once
they gave one, so the conversation it was made in can show both."""

import fcntl
import json
import logging
import re
import shutil
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

import yaml
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from computer_use.files.local import atomic_write
from computer_use.middleware.skills import Skill, built_in, parse, parse_text, skill_at
from computer_use.routes import body

# A skill's name, as its folder is named: lowercase words joined by hyphens.
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_NAME = 64
# Every list of skills carries each description.
MAX_DESCRIPTION = 1024
# An agent that reads a skill gets its instructions whole.
MAX_INSTRUCTIONS = 20_000
# The systems a skill can be for (its frontmatter's "os"), as a computer's is named.
SYSTEMS = ("windows", "linux")
OFF = ".off"
PROPOSAL_ID = re.compile(r"[0-9a-f]{32}")

Decision = Literal["saved", "declined"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Proposal:
    """A skill the main agent proposed, new or changed, and what the user answered."""

    id: str
    name: str
    description: str
    os: str | None
    text: str  # the SKILL.md saving it writes
    before: str | None  # the SKILL.md it replaces; None for a new skill
    thread: str  # the conversation it was made in
    run: str  # the turn
    call: str  # the propose_skill call
    created: float
    decision: Decision | None = None
    decided: float | None = None


class Answered(Exception):
    """The proposal already has its answer."""


class Changed(Exception):
    """The skill is no longer as the proposal found it."""


def skill_text(name: str, description: str, instructions: str, os: str | None = None) -> str:
    """A SKILL.md: its frontmatter, then its instructions."""
    meta = {"name": name, "description": description, **({"os": os} if os else {})}
    front = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, width=1 << 16)
    return f"---\n{front}---\n\n{instructions.strip()}\n"


def apply_edits(text: str, edits: list[tuple[str, str]]) -> str:
    """`text` with each (old, new) applied in order; ValueError unless each old occurs exactly once when it applies."""
    for number, (old, new) in enumerate(edits, 1):
        found = text.count(old) if old else 0
        if found != 1:
            raise ValueError(f"edit {number}: its old_string occurs {found} times in the skill's instructions, not once")
        text = text.replace(old, new, 1)
    return text


class UserSkills:
    """One user's skills, in `folder`, and the proposals for them, in `proposals`. Read afresh each time: the user
    saves, switches and deletes them while the runtime runs, and may edit the files by hand."""

    def __init__(self, folder: Path, proposals: Path):
        self.folder, self.waiting = folder, proposals

    def path(self, name: str) -> Path:
        return self.folder / name / "SKILL.md"

    def saved(self) -> list[tuple[Skill, bool]]:
        """Every skill of the user's, with whether it is switched off. One a person broke by hand, or named as a
        built-in skill is, is left out with a warning, not stopping the run."""
        taken, found = built_in(), []
        for path in sorted(self.folder.glob("*/SKILL.md")) if self.folder.is_dir() else ():
            try:
                skill = skill_at(path)
            except (OSError, ValueError, yaml.YAMLError) as error:
                logger.warning("skipped a user skill: %s", error)
                continue
            if skill.name in taken or not NAME.fullmatch(skill.name):
                logger.warning("skipped a user skill: %s is not a name a user's skill can have", skill.name)
                continue
            if skill.os is not None and skill.os not in SYSTEMS:
                logger.warning("skipped a user skill: %s is for %r, not one of %s", skill.name, skill.os, ", ".join(SYSTEMS))
                continue
            found.append((skill, (path.parent / OFF).exists()))
        return found

    def listed(self) -> tuple[Skill, ...]:
        """The skills the agents are told of: those not switched off."""
        return tuple(skill for skill, off in self.saved() if not off)

    def read(self, name: str) -> str | None:
        """A skill's SKILL.md as it is, or None when the user has none of that name."""
        path = self.path(name)
        try:
            return path.read_text(encoding="utf-8") if NAME.fullmatch(name) and path.is_file() else None
        except (OSError, ValueError):
            return None

    def switch(self, name: str, off: bool) -> bool:
        """Switch a skill off or on; False when the user has none of that name."""
        if self.read(name) is None:
            return False
        marker = self.path(name).parent / OFF
        if off:
            marker.touch()
        else:
            marker.unlink(missing_ok=True)
        return True

    def delete(self, name: str) -> bool:
        """Delete a skill with its files; False when the user has none of that name."""
        if self.read(name) is None:
            return False
        shutil.rmtree(self.path(name).parent)
        return True

    def propose(self, name: str, description: str, os: str | None, text: str, before: str | None,
                thread: str, run: str, call: str) -> Proposal:
        proposal = Proposal(uuid.uuid4().hex, name, description, os, text, before, thread, run, call, time.time())
        self._put(proposal)
        return proposal

    def proposals(self) -> list[Proposal]:
        """Every proposal made to the user, newest first."""
        found = []
        for path in self.waiting.glob("*.json") if self.waiting.is_dir() else ():
            try:
                found.append(Proposal(**json.loads(path.read_text(encoding="utf-8"))))
            except (ValueError, TypeError):
                logger.warning("skipped a skill proposal that cannot be read: %s", path.name)
        return sorted(found, key=lambda each: each.created, reverse=True)

    def decide(self, id: str, decision: Decision) -> Proposal | None:
        """Answer a proposal once: saving writes its SKILL.md, replacing the one the skill had. None when the user has
        no such proposal; Answered when it has its answer; Changed when the skill is not as the proposal found it,
        which leaves the proposal unanswered."""
        if not PROPOSAL_ID.fullmatch(id):
            return None
        self.waiting.mkdir(parents=True, exist_ok=True)
        with (self.waiting / ".lock").open("a") as lock:  # the page and the command line may answer at once
            fcntl.flock(lock, fcntl.LOCK_EX)
            proposal = next((each for each in self.proposals() if each.id == id), None)
            if proposal is None:
                return None
            if proposal.decision is not None:
                raise Answered(proposal.decision)
            if decision == "saved":
                # Already as the proposal writes it: a save that was cut off before its answer was kept.
                if (now := self.read(proposal.name)) not in (proposal.before, proposal.text):
                    raise Changed(proposal.name)
                if now != proposal.text:
                    atomic_write(self.path(proposal.name), proposal.text.encode("utf-8"))
            answered = Proposal(**{**asdict(proposal), "decision": decision, "decided": time.time()})
            self._put(answered)
            return answered

    def _put(self, proposal: Proposal) -> None:
        self.waiting.mkdir(parents=True, exist_ok=True)
        atomic_write(self.waiting / f"{proposal.id}.json", json.dumps(asdict(proposal)).encode("utf-8"))


def skill_routes(skills: Callable[[Request], UserSkills]) -> list[Route]:
    """The API for the asker's own skills and the proposals made to them. Another user's are as missing as ones never
    written."""

    def shown(skill: Skill, off: bool) -> dict:
        return {"name": skill.name, "description": skill.description, "os": skill.os, "off": off,
                "instructions": parse(skill.folder / "SKILL.md")[1]}

    def parts(text: str | None) -> dict | None:
        """What a page shows of a SKILL.md; None for none, or one broken by hand."""
        try:
            meta, instructions = parse_text(text or "")
        except (ValueError, yaml.YAMLError):
            return None
        return {"description": " ".join(str(meta.get("description", "")).split()), "os": meta.get("os"),
                "instructions": instructions}

    def proposed(proposal: Proposal, own: UserSkills) -> dict:
        """A proposal with what a page shows of it: its instructions, the skill as it found it (`was`), and whether an
        unanswered one can no longer be saved, the skill having changed since (`changed`)."""
        return {
            **asdict(proposal),
            "instructions": (parts(proposal.text) or {}).get("instructions", ""),
            "was": parts(proposal.before),
            "changed": proposal.decision is None and own.read(proposal.name) not in (proposal.before, proposal.text),
        }

    async def listed(request: Request) -> JSONResponse:
        own = skills(request)
        return JSONResponse({
            "skills": [shown(skill, off) for skill, off in own.saved()],
            "proposals": [proposed(proposal, own) for proposal in own.proposals()],
        })

    async def switch(request: Request) -> JSONResponse:
        off = (await body(request)).get("off")
        if not isinstance(off, bool):
            raise HTTPException(400, "off must be true or false")
        name = request.path_params["name"]
        if not skills(request).switch(name, off):
            raise HTTPException(404, "no such skill")
        return JSONResponse({"name": name, "off": off})

    async def delete(request: Request) -> JSONResponse:
        name = request.path_params["name"]
        if not skills(request).delete(name):
            raise HTTPException(404, "no such skill")
        return JSONResponse({"deleted": name})

    async def decide(request: Request) -> JSONResponse:
        decision = (await body(request)).get("decision")
        if decision not in ("saved", "declined"):
            raise HTTPException(400, "decision must be saved or declined")
        try:
            answered = skills(request).decide(request.path_params["id"], decision)
        except Answered as already:
            return JSONResponse({"error": f"this proposal was already {already.args[0]}"}, 409)
        except Changed as changed:
            return JSONResponse(
                {"error": f"the skill {changed.args[0]} changed since this was proposed; decline it and ask again"}, 409)
        if answered is None:
            raise HTTPException(404, "no such proposal")
        return JSONResponse(asdict(answered))

    return [
        Route("/api/skills", listed),
        Route("/api/skills/proposals/{id}", decide, methods=["POST"]),
        Route("/api/skills/{name}", switch, methods=["PATCH"]),
        Route("/api/skills/{name}", delete, methods=["DELETE"]),
    ]
