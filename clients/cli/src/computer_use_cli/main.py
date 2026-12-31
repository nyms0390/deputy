"""The `computer-use` command: send the agent a goal, follow its run, and answer it, through the runtime's API."""

import argparse
import json
import struct
import sys
import time
from datetime import datetime
from pathlib import Path

from computer_use_cli import render
from computer_use_cli.client import MAX_FILES, ApiError, Client, Follow, desktop_of

# Exit codes: the computer-use agent replied; `status --idle` found the runtime busy; the task ended another way, the
# desktop was not used, or the command could not run; the run was stopped.
REPLIED, BUSY, OTHER, STOPPED = 0, 1, 2, 130


def choices(main: list[str] | None, computer: list[str] | None) -> dict[str, dict[str, str]] | None:
    """The agents' models and efforts as `--main MODEL [EFFORT]` and `--computer MODEL [EFFORT]` give them."""
    agents = {}
    for agent, spec in (("main", main), ("computer", computer)):
        if spec:
            if len(spec) > 2:
                raise SystemExit(f"--{agent} takes a model and an optional effort, got: {' '.join(spec)}")
            agents[agent] = {"model": spec[0], **({"effort": spec[1]} if len(spec) == 2 else {})}
    return agents or None


def refused(error: ApiError, thread: str | None = None) -> int:
    """Say why a message was not taken."""
    reason, holder = error.body.get("reason"), error.body.get("run")
    if error.status == 409 and reason == "conversation":
        print(f"Not started: this conversation has a run in progress: {holder or 'one that is starting'}.",
              file=sys.stderr)
    elif error.status == 404 and thread:
        print(f"Conversation {thread} cannot be continued: it is missing or uses an unsupported log format.",
              file=sys.stderr)
    else:
        print(f"Not started: {error}", file=sys.stderr)
    return OTHER


def follow(client: Client, run: str) -> int:
    """Show what the session `run` began logs until it is quiet (its turns' and its tasks' logs), then the main agent's
    last reply and how its last desktop task ended, from that task's own log: one the user stopped wakes no turn to say
    so. Ctrl-C stops the conversation's session, and its end is still shown; a second Ctrl-C leaves without waiting."""
    feed, starts, end, desktop, stopping = Follow(client, run), {}, None, None, False
    while True:
        try:
            for log, event in feed.lines():
                kind = event.get("type")
                if kind == "start":
                    starts[log] = event
                task = starts.get(log, {}).get("kind") == "task"
                if kind == "end" and task:
                    print(f"      {starts[log]['agent']} {event['stop_reason']}: {starts[log]['goal']}", flush=True)
                    if starts[log]["agent"] == "computer":  # how the agent ended, or that it was stopped or failed
                        desktop = event.get("agent_stop_reason") or event["stop_reason"]
                elif (text := render.line(event)) is not None:
                    print(text, flush=True)
                if kind == "end" and not task:
                    end = event
            break
        except KeyboardInterrupt:
            if stopping:
                raise
            stopping = True
            print("\nStopping the run…", file=sys.stderr, flush=True)
            try:
                client.stop(feed.thread or run)
            except ApiError as error:
                if error.status != 409:  # 409: it had ended already
                    raise
    if end is None:
        print(f"\nThe run ended without saying how.\nRun: {run}", file=sys.stderr)
        return OTHER
    if stopping or end.get("stop_reason") == "cancelled":
        print(f"\nStopped.\nRun: {run}", file=sys.stderr)
        return STOPPED
    print(f"\nAgent: {end.get('summary', '')}")
    print(f"Desktop: {desktop or 'not used'}\nRun: {run}")
    return REPLIED if desktop == "replied" else OTHER


def send(client: Client, goal: str, args: argparse.Namespace, thread: str | None = None, project: str | None = None,
         attach: list[Path] | None = None) -> int:
    """Send a goal to the agent, with the files `attach` names, and follow the run it starts."""
    if attach and len(attach) > MAX_FILES:
        print(f"Not started: a message takes at most {MAX_FILES} files", file=sys.stderr)
        return OTHER
    try:
        attachments = [client.upload(file) for file in attach] if attach else None
    except OSError as error:
        print(f"Not started: cannot read {error.filename}: {error.strerror}", file=sys.stderr)
        return OTHER
    except ApiError as error:
        if error.status == 0:
            raise
        print(f"Not started: {error}", file=sys.stderr)
        return OTHER
    try:
        started = client.start(
            goal, thread=thread, project=project, max_steps=args.max_steps,
            computers=[args.desktop] if args.desktop else None,
            agents=choices(args.main, args.computer), commands=not args.no_commands, attachments=attachments,
            approvals=args.approvals,
        )
    except ApiError as error:
        if error.status == 0:
            raise
        return refused(error, thread)
    if "message" in started:
        print(f"Sent to the run in progress, {started['id']}.")
    return follow(client, started["id"])


def cmd_run(client: Client, args: argparse.Namespace) -> int:
    """A goal for the agent, naming the --desktop computer if given: the main agent judges what it needs, handing desktop
    work to the computer-use agent and checking the result."""
    return send(client, args.goal, args, thread=args.thread, project=args.project, attach=args.attach)


def cmd_resume(client: Client, args: argparse.Namespace) -> int:
    """Send a run's message again, in its conversation: the given run, or the latest."""
    run = args.run or next((each["latest"]["id"] for each in client.conversations(1)), None)
    if run is None:
        print("No runs in the supported log format to continue.", file=sys.stderr)
        return OTHER
    try:
        start = client.start_of(run)
    except (ApiError, StopIteration):
        print(f"{run} cannot be continued: it is missing or uses an unsupported log format.", file=sys.stderr)
        return OTHER
    print(f"Continuing {run} in its conversation {start['thread']}.")
    return send(client, start["goal"], args, thread=start["thread"])


def png_size(png: bytes) -> tuple[int, int]:
    return struct.unpack(">II", png[16:24])


def cmd_observe(client: Client, args: argparse.Namespace) -> int:
    desktop = desktop_of(client.status(), args.desktop)
    try:
        png = client.screen(desktop["id"])
    except ApiError as error:
        if error.status == 0:
            raise
        print(f"No screenshot: {error}", file=sys.stderr)
        return OTHER
    width, height = png_size(png)
    out = Path(args.out or f"observations/{datetime.now():%Y%m%d-%H%M%S}.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(png)
    print(f"Screen {width}x{height}. {desktop['computer']['detail']}.")
    print(f"Screenshot saved to {out}")
    return 0


def cmd_takeover(client: Client, args: argparse.Namespace) -> int:
    client.control(desktop_of(client.status(), args.desktop)["id"], "user")
    print("You have control; the agent sends no actions until you return it.\nUse the desktop in the web page's live "
          "view. Run `computer-use return` when you are done.")
    return 0


def cmd_return(client: Client, args: argparse.Namespace) -> int:
    client.control(desktop_of(client.status(), args.desktop)["id"], "agent")
    print("Control returned to the agent; it re-observes before acting.")
    return 0


def answer(client: Client, decision: str, note: str, desktop: str | None, always: str | None = None) -> int:
    """Answer the step a run waits for the user to approve on the desktop, as the web page does."""
    on = desktop_of(client.status(), desktop)
    pending = on.get("approval")
    if pending is not None and always and not pending.get("entry"):
        print(f"Nothing names this step for an allow list, so it can only be approved once: {pending['consequence']}",
              file=sys.stderr)
        return OTHER
    answered = {}
    if pending is not None:
        try:
            answered = client.answer(on["id"], pending["id"], decision, note.strip(), always=always)
        except ApiError as error:
            if error.status == 400 and always:  # nowhere to keep it, as in a run that is in no project
                print(f"Not approved, as the entry cannot be kept: {error}", file=sys.stderr)
                return OTHER
            if error.status != 409:  # 409: answered meanwhile, or no longer waiting
                raise
            pending = None
    if pending is None:
        print("No step is waiting for your approval.", file=sys.stderr)
        return OTHER
    print(f"{'Approved' if decision == 'approve' else 'Declined'}: {pending['consequence']}")
    # What was kept is what the runtime answers that it kept, not what was asked for.
    if kept := answered.get("always"):
        print(f"Kept in the {kept}'s allow list: {entry_line(pending['entry'])}")
    elif always:
        print("The runtime did not say that it kept the step in an allow list.", file=sys.stderr)
    return 0


def cmd_approve(client: Client, args: argparse.Namespace) -> int:
    return answer(client, "approve", "", args.desktop, args.always)


def entry_line(entry: dict) -> str:
    """An allow entry in a line: its kind, then each thing it names."""
    return f"{entry['kind']} " + ", ".join(
        f"{field}={' '.join(value) if isinstance(value, list) else value}"
        for field, value in entry.items() if field != "kind"
    )


def cmd_allow(client: Client, args: argparse.Namespace) -> int:
    """List the steps that run unasked (*), by the user's own list, a project's or the deployment's, and those always
    asked (?), each by the id --remove takes; or add an entry, given as JSON, or remove one."""
    if args.remove:
        client.disallow(args.remove)
        print(f"Removed {args.remove}.")
        return 0
    if args.add:
        try:
            entry = json.loads(args.add)
        except ValueError:
            print("--add takes an entry as JSON, e.g. '{\"kind\": \"site\", \"site\": \"https://example.com\"}'.",
                  file=sys.stderr)
            return OTHER
        saved = client.allow(entry, "ask" if args.ask else "allow", args.project)
        print(f"Kept {saved['id']}: {entry_line(saved['entry'])}")
        return 0
    listed = client.allowed()
    for each in listed["entries"]:
        where = f" (project {each['project']})" if each["project"] else ""
        print(f"{'?' if each['list'] == 'ask' else '*'} {each['id']}{where}  {entry_line(each['entry'])}")
    for entry in listed["deployment"]:
        print(f"* (deployment)  {entry_line(entry)}")
    if not listed["entries"] and not listed["deployment"]:
        print("No entries.")
    return 0


def cmd_reject(client: Client, args: argparse.Namespace) -> int:
    return answer(client, "reject", args.message, args.desktop)


def cmd_status(client: Client, args: argparse.Namespace) -> int:
    status = client.status()
    if not status["desktops"]:
        print("No computer is connected.")
    for desktop in status["desktops"]:
        control = desktop["control"]
        why = f" ({control['reason']})" if control.get("reason") else ""
        print(f"{desktop['id']}: {desktop['computer']['detail']}; {control['owner']} has control{why}; "
              f"used by {desktop['active'] or 'no run'}.")
        if approval := desktop.get("approval"):
            print(f"  Waiting for your approval: {approval['consequence']}")
            for each in render.step_lines(approval):
                print(f"  {each}")
            keeps = approval.get("keeps") or []
            if approval.get("entry") and "user" in keeps:
                project = " (`--always project`: in the list of the run's project)" if "project" in keeps else ""
                print(f"  `approve --always` would keep allowing: {entry_line(approval['entry'])}{project}")
    for item in status["running"]:
        print(f"Running: {item['run']} in conversation {item['thread']}.")
    busy = status["running"] or any(each["active"] or each["control"]["owner"] != "agent" for each in status["desktops"])
    return BUSY if args.idle and busy else 0


def cmd_desktops(client: Client, args: argparse.Namespace) -> int:
    listed = client.desktops()
    for each in listed["items"]:
        mark = "*" if each["id"] in listed["connected"] else " "
        saved = ", password saved" if each["has_password"] else ""
        shared = "" if not each.get("shared") else ", shared, in use" if each["id"] in listed.get("in_use", ()) \
            else ", shared"
        print(f"{mark} {each['id']}: {each['name']} ({each['kind']} {each['address']}{saved}{shared})")
    print(f"Connected: {', '.join(listed['connected']) or 'none'}")
    return 0


def cmd_save_desktop(client: Client, args: argparse.Namespace) -> int:
    """Save a computer. Its secrets are read from stdin, never taken as arguments: with --password, the password on
    the first line; with --tools-url, the Windows Tools URL on the next."""
    fields = {key: value for key, value in (
        ("name", args.name), ("kind", args.kind), ("address", args.address), ("username", args.user),
        ("domain", args.domain)) if value is not None}
    if args.shared is not None:
        fields["shared"] = args.shared
    if args.password:
        fields["password"] = sys.stdin.readline().rstrip("\n")
    if args.tools_url:
        fields["tools_url"] = sys.stdin.readline().strip()
    saved = client.save_desktop(args.id, fields)
    print(f"Saved {saved['id']}: {saved['name']}.")
    return 0


def cmd_connect(client: Client, args: argparse.Namespace) -> int:
    connected = client.connect(args.id)
    status = connected["status"]
    if status["connected"]:
        print(f"Connected {connected['connected']}.")
        return 0
    print(f"{connected['connected']} did not connect: {status['detail']}")
    return 1


def cmd_disconnect(client: Client, args: argparse.Namespace) -> int:
    client.disconnect(args.id)
    print(f"Disconnected {args.id}.")
    return 0


def cmd_skills(client: Client, args: argparse.Namespace) -> int:
    """List the user's skills and the proposals awaiting their answer, by the id save-skill and decline-skill take;
    with --show, print one whole: a skill's instructions, or the SKILL.md a proposal would write. --off, --on and
    --delete change one skill instead."""
    for name, change, done in ((args.off, lambda name: client.switch_skill(name, True), "Switched off"),
                               (args.on, lambda name: client.switch_skill(name, False), "Switched on"),
                               (args.delete, client.delete_skill, "Deleted")):
        if name:
            change(name)
            print(f"{done} {name}.")
            return 0
    listed = client.skills()
    waiting = [each for each in listed["proposals"] if each["decision"] is None]
    if args.show:
        text = next((each["instructions"] for each in listed["skills"] if each["name"] == args.show), None)
        text = text or next((each["text"] for each in listed["proposals"] if each["id"] == args.show), None)
        if text is None:
            print(f"No skill or proposal {args.show}.", file=sys.stderr)
            return OTHER
        print(text)
        return 0
    for each in listed["skills"]:
        system = f" ({each['os']})" if each["os"] else ""
        print(f"{'-' if each['off'] else '*'} {each['name']}{system}: {each['description']}")
    for each in waiting:
        print(f"? {each['id']}  {'change' if each['before'] is not None else 'new'} {each['name']}: {each['description']}")
    if not listed["skills"] and not waiting:
        print("No skills.")
    return 0


def answer_skill(decision: str, done: str):
    def command(client: Client, args: argparse.Namespace) -> int:
        answered = client.decide_skill(args.id, decision)
        print(f"{done} {answered['name']}.")
        return 0
    return command


def cmd_agents(client: Client, args: argparse.Namespace) -> int:
    """List every agent at work, in every conversation, by the log `stop` takes: which agent, for how long, and the
    task it was handed."""
    rows = []
    for item in client.status()["running"]:
        for task in item.get("tasks", []):
            start = client.start_of(task)
            seconds = int(time.time() - start["time"])
            rows.append((task, start.get("agent", ""), f"{seconds // 60}:{seconds % 60:02d}",
                         start.get("title") or start.get("goal", "")))
    if not rows:
        print("No agent at work.")
    for task, agent, elapsed, title in rows:
        print(f"{task}  {agent:<8} {elapsed:>5}  {title}")
    return 0


def cmd_stop(client: Client, args: argparse.Namespace) -> int:
    """Stop one agent at work, by its log as `agents` lists it; the others and the main agent go on."""
    try:
        client.stop_run(args.run)
    except ApiError as error:
        if error.status != 409:
            raise
        print(f"Not in progress: {args.run}", file=sys.stderr)
        return OTHER
    print(f"Stopped {args.run}.")
    return 0


def cmd_export(client: Client, args: argparse.Namespace) -> int:
    """Write the logs of the session a run began, its turns' and its tasks', each in a folder of its own."""
    events, files = client.export_session(args.run, Path(args.folder))
    print(f"Wrote {args.run} to {args.folder}: {len(events)} events, {len(files)} files.")
    return 0


COMMANDS = {
    "run": cmd_run,
    "resume": cmd_resume,
    "observe": cmd_observe,
    "takeover": cmd_takeover,
    "return": cmd_return,
    "approve": cmd_approve,
    "reject": cmd_reject,
    "allow": cmd_allow,
    "status": cmd_status,
    "desktops": cmd_desktops,
    "save-desktop": cmd_save_desktop,
    "connect": cmd_connect,
    "disconnect": cmd_disconnect,
    "skills": cmd_skills,
    "save-skill": answer_skill("saved", "Saved"),
    "decline-skill": answer_skill("declined", "Declined"),
    "agents": cmd_agents,
    "stop": cmd_stop,
    "export": cmd_export,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="computer-use", description="Drive a computer-use runtime over its API.")
    parser.add_argument("--api", help="the runtime's API (default: $CU_API_URL, else http://127.0.0.1:8000)")
    sub = parser.add_subparsers(dest="command", required=True)

    def runs(command: argparse.ArgumentParser) -> None:
        command.add_argument("--max-steps", type=int, help="model call limit per desktop task (default: the runtime's)")
        command.add_argument("--main", nargs="+", metavar="MODEL [EFFORT]", help="the main agent's model and effort")
        command.add_argument("--computer", nargs="+", metavar="MODEL [EFFORT]",
                             help="the computer-use agent's model and effort")
        command.add_argument("--no-commands", action="store_true",
                             help="the agent works by mouse and keyboard only, with no command or browser tool; "
                                  "the runtime still asks the computer about each step before it runs (what is "
                                  "under the pointer, which files a key would remove), which on Windows can start "
                                  "its shell there")
        command.add_argument("--approvals", choices=("ask", "auto", "report"),
                             help="how steps are approved: ask (the default) and auto both ask you for each step "
                                  "neither the runtime's lists nor its reviewer let through; report is for a run "
                                  "nobody watches, where such a step is not run and the run's report lists it")
        command.add_argument("--desktop", metavar="ID",
                             help="a saved computer the goal names, connected as a task needs it (default: none "
                                  "named; with several saved, the agent names one)")

    run = sub.add_parser("run", help="Send the agent a goal, mostly one for the desktop, and follow it")
    run.add_argument("goal")
    run.add_argument("--thread", help="an earlier run's conversation to continue with this goal")
    run.add_argument("--project", help="the project the web page lists the conversation under, e.g. eval")
    run.add_argument("--attach", action="append", type=lambda path: Path(path).expanduser(), metavar="FILE",
                     help=f"a file to send with the goal; repeat for more, up to {MAX_FILES}")
    runs(run)
    resume = sub.add_parser("resume", help="Send a run's message again, in its conversation")
    resume.add_argument("run", nargs="?", help="the run's id (default: the latest)")
    runs(resume)
    def on(command: argparse.ArgumentParser) -> argparse.ArgumentParser:
        command.add_argument("--desktop", metavar="ID", help="the connected computer (default: the only one)")
        return command

    observe = on(sub.add_parser("observe", help="Save a screenshot of the desktop"))
    observe.add_argument("--out", help="where to save it (default: observations/<time>.png)")
    on(sub.add_parser("takeover", help="Take control of the desktop; the agent stops acting"))
    on(sub.add_parser("return", help="Return control to the agent"))
    approve = on(sub.add_parser("approve", help="Approve the step that waits for your approval"))
    approve.add_argument("--always", nargs="?", const="user", choices=("user", "project"),
                         help="also keep the step in your allow list, or in that of the run's project, so that the "
                              "same step later runs unasked")
    reject = on(sub.add_parser("reject", help="Decline the step that waits for your approval"))
    reject.add_argument("--message", default="", help="why, or what to do instead; the agent reads it")
    status = sub.add_parser("status", help="Who has each connected computer and which runs are going")
    status.add_argument("--idle", action="store_true",
                        help="exit 1 unless no run is going and the agent has control: safe to restart the runtime")
    sub.add_parser("desktops", help="List the saved computers and which are connected")
    save = sub.add_parser("save-desktop", help="Save a computer the agent can work on")
    save.add_argument("id", help="lowercase letters, digits and dashes, e.g. office-pc")
    save.add_argument("--name")
    save.add_argument("--kind", choices=["rdp", "x11"])
    save.add_argument("--address", help="rdp: host[:port]; x11: the display, e.g. :99")
    save.add_argument("--user")
    save.add_argument("--domain")
    save.add_argument("--shared", action=argparse.BooleanOptionalAction,
                      help="offer it to every user, one at a time (default: as it was saved)")
    save.add_argument("--password", action="store_true", help="read the password from stdin")
    save.add_argument("--tools-url", action="store_true",
                      help="read the Windows Tools URL from stdin, after the password when both are given")
    connect = sub.add_parser("connect", help="Connect a saved computer")
    connect.add_argument("id")
    disconnect = sub.add_parser("disconnect", help="Disconnect a connected computer")
    disconnect.add_argument("id")
    allow = sub.add_parser("allow", help="List the steps that run unasked (*) and those always asked (?)")
    allow.add_argument("--add", metavar="JSON", help="keep an entry: a click (program, window, role, name), a command "
                                                     "(names, folder), a site (site) or a copy (folder)")
    allow.add_argument("--ask", action="store_true", help="with --add: always ask for this step instead")
    allow.add_argument("--project", metavar="ID", help="with --add: for the runs of this project only")
    allow.add_argument("--remove", metavar="ID", help="remove an entry, by the id the list shows")
    skills = sub.add_parser("skills", help="List your skills (- is switched off) and the proposals waiting for you (?)")
    one = skills.add_mutually_exclusive_group()
    one.add_argument("--show", metavar="NAME_OR_ID", help="print a skill's instructions, or what a proposal would write")
    one.add_argument("--off", metavar="NAME", help="switch a skill off: the agents are not told of it")
    one.add_argument("--on", metavar="NAME", help="switch a skill back on")
    one.add_argument("--delete", metavar="NAME", help="delete a skill with its files")
    sub.add_parser("save-skill", help="Save the skill a proposal shows").add_argument("id", help="as skills lists it")
    sub.add_parser("decline-skill", help="Decline a skill proposal").add_argument("id", help="as skills lists it")
    sub.add_parser("agents", help="List the agents at work, by the id stop takes")
    stop = sub.add_parser("stop", help="Stop one agent at work; the others and the main agent go on")
    stop.add_argument("run", help="the agent's id, as agents lists it")
    export = sub.add_parser("export", help="Save a run's record and screenshots to a folder")
    export.add_argument("run")
    export.add_argument("folder")
    return parser


def main(argv: list[str] | None = None, client: Client | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command](client or Client(args.api), args)
    except (ApiError, ValueError) as error:
        print(f"{error}", file=sys.stderr)
        return OTHER
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return STOPPED


if __name__ == "__main__":
    sys.exit(main())
