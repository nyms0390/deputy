"""A run's events as lines on the terminal, as they come."""

import json

# How the user answered a step awaiting approval.
DECIDED = {"approved": "Approved.", "declined": "Declined", "took_control": "You took the desktop to do it yourself.",
           "held": "Not run: nobody is watching this run to approve it."}
# What a step that waits for the user says after itself.
ANSWER = ("Answer on the web page, or run `computer-use approve` (with `--always` to keep allowing it) or "
          "`computer-use reject --message \"…\"`.")
MAIN = "main"
# Files of a step that are listed by name; with more, the count says the rest.
MOST_FILES = 20


def step_lines(step: dict) -> list[str]:
    """What the runtime gathered of a step someone is asked about, a line each: why it waits, what the reviewer said
    of it, the text it carries (a command, what it types), the files it removes or replaces, and what was read off
    the computer. `step` is an approval as the status lists it, or a run's confirm event."""
    lines = [f"  Why: {step['why']}"] if step.get("why") else []
    lines += [f"  The reviewer says: {step['said']}"] if step.get("said") else []
    if step.get("text"):
        lines.append(f"  Its text: {step['text']}")
    elif step.get("args"):
        lines.append(f"  The call: {step.get('tool', '')} {json.dumps(shown_args(step['args']), ensure_ascii=False)}")
    files = step.get("files")
    if files and not files.get("listed"):
        lines.append("  Files: it removes or replaces files, and which ones could not be listed.")
    elif files:
        named = [f"{each['path']} ({'there before this run' if each['older'] else 'made during this run'})"
                 for each in files["files"][:MOST_FILES]]
        more = files["count"] - len(named)
        lines.append(f"  Files it removes or replaces ({files['count']}): " + ", ".join(named)
                     + (f" and {more} more" if more > 0 else ""))
    lines += [f"  Read off the computer: {step['read']}"] if step.get("read") else []
    return lines


def shown_args(args: dict) -> dict:
    """An action's arguments as people read them: without those left empty."""
    shown = {key: value for key, value in args.items() if value is not None}
    if isinstance(shown.get("actions"), list):
        shown["actions"] = [
            {key: value for key, value in step.items() if value is not None} if isinstance(step, dict) else step
            for step in shown["actions"]
        ]
    return shown


def asked(args: dict) -> str:
    """The main agent's question, its recommended option marked; a next message answers it."""
    multiple = args.get("multiple")
    options = [
        f"  {n}. {option['label']}{' (recommended)' if n == 1 and not multiple else ''}: {option['reason']}"
        for n, option in enumerate(args.get("options") or [], 1)
    ]
    return "\n".join([f"The agent asks{' (choose any)' if multiple else ''}: {args['question']}", *options])


def line(event: dict) -> str | None:
    """What the terminal shows of one event, or None for one it does not show."""
    main = event.get("agent") == MAIN
    match event.get("type"):
        case "note":
            return event["text"]
        case "message":
            return f"      user: {event['text']}"
        case "title":
            return f"      title: {event['text']}"
        case "task":
            return f"      {event['agent']} {event['state']}: {event['brief']}"
        case "model" if event.get("compacted"):
            said = event.get("text", "").strip()
            return "\n".join(["      summarized the conversation so far to make room",
                              *([f"      {'main' if main else 'model'}: {said}"] if said else [])])
        case "model" if event.get("text", "").strip():
            return f"      {'main' if main else 'model'}: {event['text'].strip()}"
        case "action" if main and event["tool"] == "ask_user" and event["status"] == "success":
            return asked(event["args"])
        case "action":
            args = json.dumps(shown_args(event["args"]), ensure_ascii=False)
            outcome = "" if event["status"] == "success" else f"  -> {event['result']}"
            number = f"m{event['n']}" if main else str(event["n"])
            return f"[{number:>3}] {event['tool']} {args}{outcome}"
        case "confirm" if event.get("waits"):
            return "\n".join([f"A step waits for your approval: {event['consequence']}", *step_lines(event), ANSWER])
        case "confirm":  # nobody is asked: said now, so that what is said of it next has its step
            # The reviewer reads only a step kept for it; the others, the runtime holds by its own rules.
            kept = "The reviewer reads a step" if event.get("auto_review") else "The runtime holds a step"
            return "\n".join([f"      {kept}: {event['consequence']}", *(f"      {each}" for each in step_lines(event))])
        case "review":
            verdict = "lets it through" if event["allow"] else "does not let it through"
            rule = f" ({event['rule'].replace('_', ' ')})" if event.get("rule") else ""
            said = f"      The reviewer {verdict}{rule}: {event.get('reason') or event.get('error', '')}"
            return f"{said}\nThis step waits for your approval. {ANSWER}" if event.get("waits") else said
        case "decision" if event.get("outcome") == "held":
            return f"      {' '.join(filter(None, [DECIDED['held'], event.get('note')]))}"
        case "decision" if event.get("by") != "auto":
            said = f": {event['note']}" if event.get("note") else ""
            kept = f" Kept in the {event['always']}'s allow list." if event.get("always") else ""
            return f"      {DECIDED.get(event['outcome'], event['outcome'])}{said}{kept}"
    return None
