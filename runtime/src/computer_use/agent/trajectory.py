"""Append-only run log: model messages, usage, actions and screenshot files, kept by the run store.

A run records a turn of the main agent or a task it handed over. Main-agent events carry agent="main"; a task's
agent's are untagged. A thread is named after its first turn's id, and a session after the id of the turn that began
it."""

import base64
import uuid
from collections.abc import Callable, Sequence
from typing import Unpack

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage, message_to_dict

from computer_use.agent.failures import error_code
from computer_use.agent.catalog import MODELS
from computer_use.agent.usage import cost_breakdown, no_tokens, usage_of
from computer_use.events import NoteCode, NoteData, NoteEvent, PlanSnapshot
from computer_use.storage import FORMAT, MAIN, TASK, TURN, RunId, Runs
from computer_use.tools.common import extension_of, is_media, is_screenshot

Listener = Callable[[RunId, dict], None]  # called with a run's id and each event as it is written


def compacted(message: AIMessage) -> bool:
    """A reply whose call summarized the conversation first: it holds the provider's compaction block
    (OpenAI's encrypted item, or Anthropic's summary; one without a summary replaced nothing)."""
    return isinstance(message.content, list) and any(
        isinstance(block, dict) and block.get("type") == "compaction"
        and bool(block.get("content") or block.get("encrypted_content"))
        for block in message.content
    )


def text_of(message) -> str:
    if isinstance(message.content, str):
        return message.content
    return "\n".join(
        block["text"] for block in message.content if isinstance(block, dict) and block.get("type") == "text"
    )


class Trajectory:
    """A run's log as it is written: `open` makes the run in the store, then each method appends one event."""

    def __init__(self, store: Runs, run: RunId, listeners: Sequence[Listener] = ()):
        self.store = store
        self.run = run
        self.listeners = listeners
        # The task agent's actions, then the main agent's.
        self.actions, self.main_actions = 0, 0
        self.cut_calls = 0  # model calls a stop cut off, whose usage never came
        # Web searches the providers ran, by (agent name, model) as tokens are, billed per search on top of tokens; and
        # the US dollars per 1,000 searches each was priced at (None: unknown).
        self.searches: dict[tuple[str, str], int] = {}
        self.search_prices: dict[tuple[str, str], float | None] = {}
        # Tokens by (agent name, model), in the order first used; and the model and name each agent works with now.
        self.agent_tokens: dict[tuple[str, str], dict[str, int]] = {}
        self.models: dict[str | None, str] = {}
        self.names: dict[str | None, str] = {MAIN: MAIN}
        self.recorded: set[str] = set()  # ids of the messages written
        # The gate's work in this run: its steps by how each was settled ("allow" by holder too), the reviewer's calls
        # with their tokens, and the lookups made of the computer with the time they took in all and at most.
        self.settled: dict[str, int] = {}
        self.reviews = 0
        self.review_usage = no_tokens()
        self.lookups, self.unanswered, self.lookup_ms, self.lookup_max_ms = 0, 0, 0.0, 0.0
        self.files: set[str] = set()

    @classmethod
    async def open(cls, store: Runs, listeners: Sequence[Listener] = ()) -> "Trajectory":
        return cls(store, await store.create(), listeners)

    def _write(self, event: dict) -> None:
        event = self.store.append(self.run, event)
        for listener in self.listeners:
            listener(self.run, event)

    def _event(self, kind: str, agent: str | None, **fields) -> None:
        self._write({"type": kind, **({"agent": agent} if agent else {}), **fields})

    def start(
        self, goal: str, thread: str | None, model: str, main_model: str, computers: Sequence[str] = (),
        approvals: str = "ask", project: str | None = None, session: str | None = None, sent: float | None = None,
    ) -> None:
        """A turn's log. `goal` is the user's message that began the session, "" for a later turn. Both agents' models
        are recorded since a model's reasoning carries over only within its family; `computers` are the saved computers
        the message names, by id; `approvals` is how the user chose
        to have steps approved as the session started, which they may change while it works. `sent` is when a message that waited for this run came."""
        self._write({
            "type": "start", "v": FORMAT, "kind": TURN, "run": self.run, "thread": thread or self.run,
            "session": session or self.run, "goal": goal, "model": model, "main_model": main_model,
            "computers": list(computers), "approvals": approvals, "project": project, "user": self.store.user,
            **({"sent": sent} if sent is not None else {}),
        })

    def start_task(self, thread: str, session: str, parent: str, id: str, agent: str, brief: str, title: str,
                   holds: str | None = None) -> None:
        """A task's log, started by the turn `parent`; `id` is the task's id there, `holds` what it holds (a desktop)."""
        self._write({
            "type": "start", "v": FORMAT, "kind": TASK, "run": self.run, "thread": thread, "session": session,
            "parent": parent, "id": id, "agent": agent, "goal": brief, "title": title, "user": self.store.user,
            **({"holds": holds} if holds else {}),
        })

    def _named(self, agent: str | None, name: str) -> str:
        """Files are named after the action they come with: the main agent's apart from the task agent's."""
        return f"main-{self.main_actions:03d}-{name}" if agent == MAIN else f"{self.actions:03d}-{name}"

    def _free(self, name: str) -> str:
        """Reserves a free file name: two screenshots can share a step name."""
        free, n = name, 1
        while f"{free}.png" in self.files:
            n += 1
            free = f"{name}_{n}"
        self.files.add(f"{free}.png")
        return free

    async def _record(self, message: BaseMessage, name: str) -> dict:
        """The message as the model gets it, each image or file saved as a file named after `name`; names are reserved
        before any write. A message without an id gets one first, so the graph keeps it instead of assigning another.
        """
        message.id = message.id or str(uuid.uuid4())
        self.recorded.add(message.id)
        record = message_to_dict(message)
        content = record["data"].get("content")
        images = [index for index, block in enumerate(content) if is_media(block)] if isinstance(content, list) else []
        name = self._free(name) if images else name
        files = []
        for number, index in enumerate(images, 1):
            block = content[index]
            extension = extension_of(block)
            file = f"{name}.{extension}" if number == 1 else f"{name}-{number}.{extension}"
            self.files.add(file)
            files.append((file, base64.b64decode(block["base64"])))
            content[index] = {key: value for key, value in block.items() if key != "base64"} | {"file": file}
        for file, data in files:
            await self.store.put_file(self.run, file, data)
        return record

    async def input(self, message: BaseMessage, name: str, agent: str | None = None) -> None:
        """A message an agent was given; what the user attached to it is named for the page in `attachments`."""
        record = await self._record(message, self._named(agent, name))
        content = record["data"].get("content")
        attached = [
            {"file": block["file"], "name": block["filename"]}
            for block in (content if isinstance(content, list) else []) if is_media(block) and "filename" in block
        ]
        self._event("input", agent, message=record, **({"attachments": attached} if attached else {}))

    def uses(self, model: str, agent: str | None = None, name: str | None = None) -> None:
        """The model an agent works with from here on, by which its tokens are priced; a subagent is `name`d as in the
        settings."""
        self.models[agent] = model
        if name:
            self.names[agent] = name

    def _count(self, usage: dict[str, int], agent: str | None) -> None:
        key = (self.names.get(agent, ""), self.models.get(agent, ""))
        by_agent = self.agent_tokens.setdefault(key, no_tokens())
        for kind, count in usage.items():
            by_agent[kind] += count

    def usage(self) -> dict[str, int]:
        return {kind: sum(tokens[kind] for tokens in self.agent_tokens.values()) for kind in no_tokens()}

    def by_agent(self) -> list[dict]:
        """Each agent's tokens with each model, in the order first used, and what they cost (None without a known
        price)."""
        agents = []
        for key, tokens in self.agent_tokens.items():
            searches = self.searches.get(key, 0)
            if not any(tokens.values()) and not searches:
                continue
            name, model = key
            cost = cost_breakdown(tokens, MODELS[model].price) if model in MODELS else None
            entry = {"agent": name, "model": model, "usage": tokens, "cost": cost}
            if searches:
                entry["searches"] = searches
                price = self.search_prices.get(key)
                entry["cost"] = None if cost is None or price is None else cost | {"search": searches * price / 1000}
            agents.append(entry)
        return agents

    def end(self, stop_reason: str, summary: str, error: Exception | None = None, *, by: str | None = None,
            agent_stop_reason: str | None = None) -> None:
        """How the run ended, with the tokens used and, when prices are known and no call was cut off by a stop, what
        they cost. A failed run records the exception and its code; a task records who stopped it (`by`) and how its
        agent ended (`agent_stop_reason`), once it has."""
        agents = self.by_agent()
        costs = [each["cost"] for each in agents]
        kinds = ("input", "cached", "cache_write", "output", *(("search",) if self.searches else ()))
        cost = None if self.cut_calls or None in costs else {
            kind: sum(each.get(kind, 0) for each in costs) for kind in kinds
        }
        event = {
            "type": "end", "stop_reason": stop_reason, "summary": summary,
            "usage": self.usage(), "cost": cost, "agents": agents,
        }
        if self.searches:
            event["searches"] = sum(self.searches.values())
        if self.settled or self.reviews:
            event["gate"] = self.gate()
        if error is not None:
            event |= {"error": f"{type(error).__name__}: {error}", "error_code": error_code(error)}
        if by is not None:
            event["by"] = by
        if agent_stop_reason is not None:
            event["agent_stop_reason"] = agent_stop_reason
        self._write(event)

    def gate(self) -> dict:
        """What the gate did in this run: its steps by how each was settled, the reviewer's calls and what they cost
        (None without a known price), and the lookups made of the computer."""
        model = self.models.get(MAIN, "")
        cost = cost_breakdown(self.review_usage, MODELS[model].price) if model in MODELS else None
        return {
            "steps": dict(self.settled), "reviews": self.reviews, "review_usage": dict(self.review_usage),
            "review_cost": sum(cost.values()) if cost is not None else None, "lookups": self.lookups,
            "lookups_unanswered": self.unanswered, "lookup_ms": round(self.lookup_ms, 1),
            "lookup_max_ms": self.lookup_max_ms,
        }

    def note(self, text: str, code: NoteCode | None = None, **data: Unpack[NoteData]) -> None:
        event: NoteEvent = {"type": "note", "text": text, "code": code, "data": data}
        self._write(event)

    def title(self, text: str, usage: dict[str, int], seconds: float, model: str) -> None:
        """The title call's result and cost; it may arrive after the run has ended."""
        price = MODELS[model].price if model in MODELS else None
        self._write({"type": "title", "text": text, "usage": usage, "seconds": round(seconds, 2),
                     "model": model, "cost": cost_breakdown(usage, price) if price else None})

    def plan(self, snapshot: PlanSnapshot) -> None:
        """The conversation's plan as it stands; like a title, it may arrive after the turn has ended."""
        self._write({"type": "plan", **snapshot})

    def task(self, id: str, agent: str, brief: str, title: str, record: str) -> None:
        """A task started from this turn; the page shows it at work from its own log, `record`."""
        self._write({"type": "task", "state": "started", "id": id, "agent": agent, "brief": brief, "title": title,
                     "record": record})

    def message(self, id: str, text: str, sent: float, computers: Sequence[str] = ()) -> None:
        """A message the user sent while the run worked, logged once an agent has read it; `sent` is when it came, and
        `computers` the saved computers it names, by id."""
        self._write({"type": "message", "id": id, "text": text, "sent": sent,
                     **({"computers": list(computers)} if computers else {})})

    async def confirm(
        self, call: dict, args: dict, consequence: str, png: bytes | None, auto_review: bool = False, *,
        part: int | None = None, read: str = "", entry: dict | None = None, files: dict | None = None,
        waits: bool = False, why: str = "",
    ) -> str | None:
        """A step the gate keeps for the reviewer (`auto_review`) or the user; returns the screenshot's file name.
        `consequence` is the step in words, from what code gathered; `read`, what the runtime read off the computer
        about it; `entry`, the allow entry an answer of "always" would save; `files`, those it removes or replaces;
        `part`, its number in a batch; `waits`, the user is asked from here on; `why`, code's reason where code itself
        keeps the step for the user. Not a message the model saw, so it carries none."""
        screenshot = None
        if png is not None:
            screenshot = f"{self._free(self._named(None, 'confirm'))}.png"
            await self.store.put_file(self.run, screenshot, png)
        self._event(
            "confirm", None, id=call["id"], tool=call["name"], args=args, consequence=consequence,
            screenshot=screenshot, auto_review=auto_review, read=read, entry=entry, files=files, waits=waits,
            **({"why": why} if why else {}), **({"part": part} if part is not None else {}),
        )
        return screenshot

    def review(self, id: str, allow: bool, review: dict, part: int | None = None, waits: bool = False) -> None:
        """What the reviewer made of the step `id`. Its model is the main agent's, so its tokens count as the main
        agent's. One call reads several steps: its time and tokens come with the first of them. `waits`: the step
        did not pass, and the user is asked from here on."""
        usage = review.get("usage") or {}
        self._count(usage, MAIN)
        if "seconds" in review:
            self.reviews += 1
        for kind, count in usage.items():
            self.review_usage[kind] += count
        self._event("review", None, id=id, allow=allow, waits=waits, **review,
                    **({"part": part} if part is not None else {}))

    def searched(self, usage: dict[str, int], searches: int, price: float | None, agent: str | None = None) -> None:
        """A web_search call of `agent`, with its model: its tokens count as the agent's, and its searches too, which
        the provider bills apart from tokens, at `price` US dollars per 1,000 (None: unknown)."""
        self._count(usage, agent)
        key = (self.names.get(agent, ""), self.models.get(agent, ""))
        self.searches[key] = self.searches.get(key, 0) + searches
        self.search_prices[key] = price

    def decision(self, id: str, outcome: str, note: str = "", by: str = "", part: int | None = None,
                 always: str = "") -> None:
        """How the step `id` was answered: approved, declined (with what the user said), took_control, or held (not
        run, with nobody to ask); `by` is "web", "cli" or "auto" (the reviewer or code, with the reason as the note);
        `always`, whose allow list the user's approval added the step to."""
        self._event("decision", None, id=id, outcome=outcome, note=note, by=by,
                    **({"part": part} if part is not None else {}), **({"always": always} if always else {}))

    async def model(self, message: AIMessage, agent: str | None = None, cut: bool = False) -> None:
        """A model's reply. The part of one a stop cut off (`cut`) has no usage: its call was counted by `cut()`."""
        calls = [{"name": call["name"], "args": call["args"]} for call in message.tool_calls]
        usage = None if cut else usage_of(message)
        if usage is not None:
            self._count(usage, agent)
        record = await self._record(message, self._named(agent, "model"))
        model = {"model": self.models[agent]} if agent in self.models else {}
        self._event(
            "model", agent, text=message.text, tool_calls=calls, usage=usage, **model,
            **({"compacted": True} if compacted(message) else {}), message=record,
        )

    def cut(self) -> None:
        """A model call a stop cut off. The provider bills it, but a reply's usage comes only with its end, so the run's
        cost is not known."""
        self.cut_calls += 1

    async def action(self, call: dict, result: ToolMessage, agent: str | None = None, gate: Sequence[dict] = ()) -> None:
        """A tool call and its result. `gate`: how the gate settled each of its steps, one entry a step (an action of
        a batch each its own): {"how", "what", "lookups", "unanswered", "ms", "slowest"} (the lookups of the computer
        made for it, those that told nothing, the time they took in all and the longest of them), with "part" in a
        batch and "holder" for an allow entry."""
        for each in gate:
            how = f"allow_{each['holder']}" if each.get("holder") else each["how"]
            self.settled[how] = self.settled.get(how, 0) + 1
            self.lookups += each.get("lookups", 0)
            self.unanswered += each.get("unanswered", 0)
            self.lookup_ms += each.get("ms", 0.0)
            self.lookup_max_ms = max(self.lookup_max_ms, each.get("slowest", 0.0))
        # Numbered before the record is written: calls of one turn can finish while another writes.
        if agent == MAIN:
            self.main_actions += 1
            n = self.main_actions
        else:
            self.actions += 1
            n = self.actions
        record = await self._record(result, self._named(agent, call["name"]))
        content = record["data"]["content"]
        # A result can carry several images (view_image's files and pages): the first is the step's screen, as other
        # readers take it, and all of them are listed when there is more than one.
        shots = [block["file"] for block in content if is_screenshot(block)] if isinstance(content, list) else []
        artifact = result.artifact if isinstance(result.artifact, dict) else {}
        self._event(
            "action", agent,
            n=n,
            id=call["id"],
            tool=call["name"],
            args=call["args"],
            status=getattr(result, "status", "success"),
            reason=artifact.get("reason"),
            **({"answer": artifact["answer"]} if "answer" in artifact else {}),
            result=text_of(result),
            screenshot=shots[0] if shots else None,
            **({"screenshots": shots} if len(shots) > 1 else {}),
            **({"gate": list(gate)} if gate else {}),
            message=record,
        )
