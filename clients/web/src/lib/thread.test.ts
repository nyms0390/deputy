import { describe, expect, it, vi } from "vitest"

import type { Pending, RunEvent } from "@/lib/api"
import records from "../../../../runtime/tests/fixtures/events-v8.json"
import { mergeSession } from "@/lib/logs"
import {
  actionShots,
  awaitingDesktop,
  buildThread,
  usedMemories,
  doingNow,
  lastAsked,
  openQuestion,
  stepFailed,
  unlogged,
  waitingFor,
  workedFor,
  type Step,
  type Task,
  type TaskEntry,
  isPlanLine,
  phasesOf,
} from "@/lib/thread"

vi.mock("@/lib/i18n", async () => {
  const { en } = await import("@/locales/en")
  return { t: () => en, locale: () => "en" }
})

// The runtime's shared fixture as the page reads it: a turn that hands a task over, the task's own log and the turn
// its end woke, as one session; without its plan and the user's attachments, which these tests are not about. All
// behavior comes from codes, not these display strings.
const [turnLog, taskLog, nextLog] = (records as { records: RunEvent[][] })
  .records
const fixture = mergeSession(
  [
    { id: "turn-1", events: turnLog },
    { id: "task-1", events: taskLog },
    { id: "turn-2", events: nextLog },
  ],
  true
).events.filter((event) => event.type !== "plan" && event.type !== "input")
describe("the user's attachments", () => {
  it("go with the message, from the first input that names them", () => {
    const [first] = (records as { records: RunEvent[][] }).records
    const thread = buildThread(first.filter((event) => event.type !== "plan"))
    expect(thread.attachments).toEqual([
      { file: "main-000-message.png", name: "報表.png" },
      { file: "main-000-message-2.pdf", name: "報表.pdf" },
    ])
    expect(buildThread(fixture).attachments).toEqual([])
  })
})

describe("v4 event projection", () => {
  it("groups background work, subtracts user control time and shows the main reply once", () => {
    const thread = buildThread(fixture)
    expect(thread.goal).toBe("Open the report")
    // The next turn's call summarized the conversation first: said where, before its reply.
    expect(thread.items.map((item) => item.kind)).toEqual([
      "commentary",
      "task",
      "compacted",
      "reply",
    ])
    const item = thread.items[1]
    expect(item.kind).toBe("task")
    if (item.kind !== "task") throw new Error("Expected task")
    expect(item.task).toMatchObject({
      started: 102,
      ended: 110,
      waited: 4,
      outcome: "done",
    })
    expect(workedFor(item.task, item.task.ended!)).toBe(4)
    expect(item.task.entries.at(-1)).toMatchObject({
      kind: "control",
      seconds: 4,
    })
    expect(item.task.entries[0]).toMatchObject({
      kind: "step",
      step: {
        action: {
          reason: "screenChanged",
          result: "The screen moved; decide again.",
        },
      },
    })
    expect(thread.screenshots).toEqual([
      { name: "task-1/001-left_click.png", label: "#1 Click" },
    ])
    expect(thread.thinking).toBe(false)
  })

  it("does not infer behavior from the runtime's prose", () => {
    const changed = fixture.map((event): RunEvent => {
      if (event.type === "note")
        return { ...event, text: "Completely revised wording" }
      if (event.type === "action")
        return { ...event, result: "Completely revised wording" }
      return event
    })
    const before = buildThread(fixture)
    const after = buildThread(changed)
    expect(after.items.map((item) => item.kind)).toEqual(
      before.items.map((item) => item.kind)
    )
    const work = after.items.find((item) => item.kind === "task")
    expect(work?.kind === "task" && work.task.waited).toBe(4)
  })

  it("localizes note parameters from structured data and keeps uncoded prose visible", () => {
    const thread = buildThread([
      fixture[0],
      {
        type: "note",
        code: "controlReturned",
        data: { seconds: 75 },
        text: "Changed wording",
        time: 101,
      },
      {
        type: "note",
        code: "gone",
        data: { seconds: 90 },
        text: "Changed wording",
        time: 101,
      },
      {
        type: "note",
        code: "stuck",
        data: { count: 5 },
        text: "Changed wording",
        time: 102,
      },
      {
        type: "note",
        code: "interrupted",
        data: { tool: "left_click" },
        text: "Changed wording",
        time: 103,
      },
      {
        type: "note",
        text: "Finished after this sentence, but only as free text.",
        time: 104,
      },
    ])
    expect(
      thread.items.map((item) => item.kind === "note" && item.text)
    ).toEqual([
      "Control is back (you had it for 1m 15s); the agent looks at the screen again and carries on.",
      "Stopped: the desktop didn't reconnect within 1m 30s.",
      "Stopped: the last 5 actions didn't change the screen.",
      "The last run stopped during left_click; whether that action happened is unknown.",
      "Finished after this sentence, but only as free text.",
    ])
  })

  it("rounds elapsed seconds for note text without losing wait accounting precision", () => {
    const seconds = 4.6789
    const returned: RunEvent = {
      type: "note",
      code: "controlReturned",
      data: { seconds },
      text: "Desktop resumed.",
      task: "t1",
      time: 109.6789,
    }
    const standalone = buildThread([fixture[0], returned])
    expect(standalone.items[0]).toMatchObject({
      kind: "note",
      text: "Control is back (you had it for 5s); the agent looks at the screen again and carries on.",
    })

    const thread = buildThread([
      ...fixture.slice(0, 8),
      returned,
      {
        type: "note",
        code: "reconnected",
        data: { seconds: 7.6789 },
        text: "Desktop reconnected.",
        task: "t1",
        time: 109.9,
      },
    ])
    const item = thread.items.at(-1)
    if (item?.kind !== "task") throw new Error("Expected task")
    expect(item.task.waited).toBe(seconds)
    expect(
      item.task.entries.find((entry) => entry.kind === "control")
    ).toMatchObject({ seconds })
    expect(item.task.entries.at(-1)).toMatchObject({
      kind: "offline",
      seconds: 7.6789,
    })
  })

  it("says where a task's call summarized its conversation, before that call's step", () => {
    const thread = buildThread([
      ...fixture.slice(0, 8),
      {
        type: "model",
        text: "Looking again.",
        tool_calls: [{ name: "screenshot", args: {} }],
        compacted: true,
        task: "t1",
        time: 109.5,
      },
    ])
    const item = thread.items.at(-1)
    if (item?.kind !== "task") throw new Error("Expected task")
    expect(item.task.entries.slice(-2)).toMatchObject([
      { kind: "compacted" },
      { kind: "step" },
    ])
    // Between groups: folding the one before does not hide it.
    expect(phasesOf(item.task.entries).at(-2)).toMatchObject({
      kind: "compacted",
    })
  })

  it("folds the desktop going and coming back into one line", () => {
    const gone = buildThread([
      ...fixture.slice(0, 8),
      {
        type: "note",
        code: "disconnected",
        text: "Desktop disconnected.",
        task: "t1",
        time: 109,
      },
    ])
    const back = buildThread([
      ...fixture.slice(0, 8),
      {
        type: "note",
        code: "disconnected",
        text: "Desktop disconnected.",
        task: "t1",
        time: 109,
      },
      {
        type: "note",
        code: "reconnected",
        data: { seconds: 75 },
        text: "Desktop reconnected.",
        task: "t1",
        time: 184,
      },
    ])
    const entries = (thread: ReturnType<typeof buildThread>) => {
      const item = thread.items.at(-1)
      if (item?.kind !== "task") throw new Error("Expected task")
      return item.task.entries.filter((entry) => entry.kind === "offline")
    }
    expect(entries(gone)).toEqual([
      { kind: "offline", key: "8", seconds: null },
    ])
    expect(entries(back)).toEqual([{ kind: "offline", key: "8", seconds: 75 }])
  })

  it("closes the desktop's line as given up when it does not come back in time", () => {
    const thread = buildThread([
      ...fixture.slice(0, 8),
      {
        type: "note",
        code: "disconnected",
        text: "Desktop disconnected.",
        task: "t1",
        time: 109,
      },
      {
        type: "note",
        code: "gone",
        data: { seconds: 60 },
        text: "Stopped: the desktop did not reconnect within 60 seconds.",
        task: "t1",
        time: 169,
      },
    ])
    const item = thread.items.at(-1)
    if (item?.kind !== "task") throw new Error("Expected task")
    expect(
      item.task.entries.filter(
        (entry) => entry.kind === "offline" || entry.kind === "note"
      )
    ).toEqual([{ kind: "offline", key: "8", seconds: 60, gaveUp: true }])
  })

  it("tracks open desktop waits and preserves an uncoded note verbatim", () => {
    const thread = buildThread([
      ...fixture.slice(0, 8),
      {
        type: "note",
        text: "The user has control. This is only free text.",
        task: "t1",
        time: 106,
      },
    ])
    const item = thread.items.at(-1)
    if (item?.kind !== "task") throw new Error("Expected running task")
    expect(awaitingDesktop(item.task)).toBe(true)
    expect(waitingFor(item.task)).toBe(105)
    expect(item.task.entries.at(-1)).toMatchObject({
      kind: "note",
      text: "The user has control. This is only free text.",
    })
    expect(workedFor(item.task, 109, waitingFor(item.task))).toBe(3)
  })

  it("lists every image of a step that has several, in order", () => {
    const thread = buildThread([
      ...fixture.slice(0, 3),
      {
        type: "action",
        agent: "main",
        n: 1,
        id: "look",
        tool: "view_image",
        args: { paths: ["a.pdf"], pages: [3, 4] },
        status: "success",
        result: "",
        screenshot: "001-view_image.png",
        screenshots: ["001-view_image.png", "001-view_image-2.png"],
        time: 102,
      },
    ])
    expect(thread.screenshots.map((shot) => shot.name)).toEqual([
      "001-view_image.png",
      "001-view_image-2.png",
    ])
    expect(actionShots(undefined)).toEqual([])
  })

  it("marks an unstarted handoff as held from its reason, regardless of result text", () => {
    const thread = buildThread([
      ...fixture.slice(0, 3),
      {
        type: "action",
        agent: "main",
        n: 1,
        id: "held",
        tool: "start_task",
        args: { agent: "computer", task: "Open the report" },
        status: "error",
        result: "Busy elsewhere",
        reason: "desktopBusy",
        screenshot: null,
        time: 102,
      },
    ])
    expect(thread.items.find((item) => item.kind === "held")).toMatchObject({
      kind: "held",
      reason: "desktopBusy",
      result: "Busy elsewhere",
    })
    expect(thread.items.map((item) => item.kind)).toEqual([
      "commentary",
      "held",
    ])
  })

  it("shows a task the runtime handed over itself where it started", () => {
    const thread = buildThread([
      fixture[0],
      {
        type: "model",
        agent: "main",
        text: "Sure.",
        tool_calls: [],
        time: 101,
      },
      {
        type: "task",
        state: "started",
        id: "t1",
        agent: "computer",
        brief: "open notepad",
        title: "open notepad",
        time: 102,
      },
      {
        type: "model",
        text: "",
        tool_calls: [{ name: "key", args: { text: "win" } }],
        task: "t1",
        time: 103,
      },
    ])
    const item = thread.items.find((each) => each.kind === "task")
    if (item?.kind !== "task") throw new Error("Expected task")
    expect(item.task).toMatchObject({
      agent: "computer",
      title: "open notepad",
      outcome: "running",
    })
    expect(item.task.entries).toHaveLength(1)
    expect(thread.items.at(-1)).toBe(item)
  })

  it("puts a skill the main agent proposed where it proposed it, and none for a proposal turned away", () => {
    const propose = (n: number, status: "success" | "error"): RunEvent => ({
      type: "action",
      agent: "main",
      n,
      id: `call-${n}`,
      tool: "propose_skill",
      args: { name: "invoice-entry", description: "Entering invoices." },
      status,
      result: "",
      screenshot: null,
      time: 100 + n,
    })
    const thread = buildThread([
      fixture[0],
      propose(1, "error"),
      propose(2, "success"),
      {
        type: "model",
        agent: "main",
        text: "Proposed.",
        tool_calls: [],
        time: 105,
      },
    ])
    expect(thread.items).toMatchObject([
      {
        kind: "skill",
        key: "skill-call-2",
        call: "call-2",
        name: "invoice-entry",
      },
      { kind: "reply", text: "Proposed." },
    ])
  })

  describe("memory", () => {
    const remember = (
      n: number,
      result: string,
      time: number,
      replaces?: string[]
    ): RunEvent => ({
      type: "action",
      agent: "main",
      n,
      id: `call-${n}`,
      tool: "remember",
      args: {
        note: `Note ${n}`,
        scope: "personal",
        ...(replaces && { replaces }),
      },
      status: "success",
      result,
      screenshot: null,
      time,
    })
    const said = (text: string, time: number, calls = false): RunEvent => ({
      type: "model",
      agent: "main",
      text,
      tool_calls: calls ? [{ name: "remember", args: {} }] : [],
      time,
    })

    it("shows what a run from before memories were notes remembered", () => {
      const old = remember(1, "Remembered as m1.", 102)
      const thread = buildThread([
        fixture[0],
        {
          ...old,
          args: { rule: "Rule 1", why: "", replaces: "m0" },
        } as RunEvent,
      ])
      expect(thread.items[0]).toMatchObject({
        memories: [{ id: "m1", text: "Rule 1" }],
        updated: true,
      })
    })

    it("puts a chip where the main agent remembered, before its reply, and hands no work over for it", () => {
      const thread = buildThread([
        fixture[0],
        said("", 101, true),
        remember(1, "Remembered as m1.", 102),
        remember(2, "Not remembered: this conversation is in no project.", 103),
        remember(3, "Remembered as m3.", 104, ["m0"]),
        said("Noted.", 105),
        { type: "message", id: "u1", text: "Also this", sent: 106, time: 106 },
        said("", 107, true),
        remember(4, "Remembered as m4.", 108, []),
      ])
      expect(thread.items.map((item) => item.kind)).toEqual([
        "memory",
        "reply",
        "message",
        "memory",
      ])
      expect(thread.items[0]).toMatchObject({
        memories: [
          { id: "m1", text: "Note 1" },
          { id: "m3", text: "Note 3" },
        ],
        updated: true,
      })
      expect(thread.items[3]).toMatchObject({
        memories: [{ id: "m4", text: "Note 4" }],
        updated: false,
      })
      expect(thread.tasks.size).toBe(0)
    })

    it("shows a step the main agent took with a tool of its own, and none for its other calls", () => {
      const ran = (
        n: number,
        tool: string,
        args: Record<string, unknown>
      ): RunEvent => ({
        type: "action",
        agent: "main",
        n,
        id: `call-${n}`,
        tool,
        args,
        status: "success",
        result: "Exit code 0.\n4\n",
        screenshot: null,
        time: 101 + n,
      })
      const thread = buildThread([
        fixture[0],
        said("", 101, true),
        ran(1, "bash", { script: "python3 add.py" }),
        ran(2, "read_conversation", { id: "r1" }),
        said("It is 4.", 105),
      ])
      expect(thread.items.map((item) => item.kind)).toEqual(["step", "reply"])
      expect(thread.items[0]).toMatchObject({
        step: { action: { tool: "bash", args: { script: "python3 add.py" } } },
      })
      expect(thread.tasks.size).toBe(0)
    })

    it("shows the notes a task opened with as one line in it", () => {
      const thread = buildThread([
        fixture[0],
        {
          type: "task",
          state: "started",
          id: "t1",
          agent: "computer",
          brief: "send it",
          title: "send it",
          time: 102,
        },
        {
          type: "note",
          text: "Opened with 2 notes from memory.",
          code: "memoryUsed",
          data: {
            rules: [
              { id: "m1", text: "Show me the draft first" },
              { id: "m2", text: "Use the work account" },
            ],
          },
          task: "t1",
          time: 102,
        },
      ])
      const item = thread.items.find((each) => each.kind === "task")
      if (item?.kind !== "task") throw new Error("Expected task")
      expect(item.task.entries).toEqual([
        {
          kind: "memory",
          key: "2",
          memories: [
            { id: "m1", text: "Show me the draft first" },
            { id: "m2", text: "Use the work account" },
          ],
        },
      ])
    })

    it("lists each note the run's tasks opened with once, in the order first given", () => {
      const started = (id: string, time: number): RunEvent => ({
        type: "task",
        state: "started",
        id,
        agent: "computer",
        brief: `task ${id}`,
        title: id,
        time,
      })
      const used = (
        task: string,
        rules: { id: string; text: string }[],
        time: number
      ): RunEvent => ({
        type: "note",
        text: `Opened with ${rules.length} notes from memory.`,
        code: "memoryUsed",
        data: { rules },
        task,
        time,
      })
      const thread = buildThread([
        fixture[0],
        started("t1", 102),
        used(
          "t1",
          [
            { id: "m1", text: "Show me the draft first" },
            { id: "m2", text: "Use the work account" },
          ],
          103
        ),
        started("t2", 104),
        used(
          "t2",
          [
            { id: "m2", text: "Use the work account" },
            { id: "m3", text: "Reply in English" },
          ],
          105
        ),
      ])
      expect(usedMemories(thread)).toEqual([
        { id: "m1", text: "Show me the draft first" },
        { id: "m2", text: "Use the work account" },
        { id: "m3", text: "Reply in English" },
      ])
      expect(usedMemories(buildThread(fixture))).toEqual([])
    })
  })

  it("does not treat an execution error as an intentionally held task", () => {
    const thread = buildThread([
      ...fixture.slice(0, 3),
      {
        type: "action",
        agent: "main",
        n: 1,
        id: "failure",
        tool: "start_task",
        args: { agent: "computer" },
        status: "error",
        result: "Not executed: unexpected exception",
        screenshot: null,
        time: 102,
      },
    ])
    expect(thread.items.at(-1)?.kind).toBe("task")
  })

  it("reads the gate's events of a task's log as the runtime writes them", () => {
    // The fixture's fourth log: a step the reviewer kept and the user approved, then a batch whose second action the
    // runtime held back for its files.
    const [turn, , , gateLog] = (records as { records: RunEvent[][] }).records
    const handed = turn.map((event) =>
      event.type === "task" ? { ...event, id: "t2", record: "task-2" } : event
    )
    const events = mergeSession(
      [
        { id: "turn-1", events: handed },
        { id: "task-2", events: gateLog },
      ],
      true
    ).events.filter((event) => event.type !== "plan" && event.type !== "input")
    const item = buildThread(events).items.find((each) => each.kind === "task")
    if (item?.kind !== "task") throw new Error("Expected task")
    const steps = item.task.entries.flatMap((entry) =>
      entry.kind === "step" ? [entry.step] : []
    )
    expect(steps.map((step) => step.approval)).toMatchObject([
      {
        id: "send-1",
        autoReview: true,
        reviewed: true,
        outcome: "approved",
        by: "web",
      },
      { id: "batch-1", autoReview: false, outcome: "held", by: "auto" },
    ])
    // What the runtime settled of each step comes with its action, under the names the page's types give them.
    const [sent, batch] = gateLog.filter((event) => event.type === "action")
    expect(sent.gate).toEqual([
      {
        how: "approved",
        what: 'Left click on button "Send" in "Weekly report - Mail"',
        lookups: 1,
        unanswered: 0,
        ms: 12.5,
        slowest: 12.5,
      },
    ])
    expect(batch.gate?.map((each) => [each.part, each.how])).toEqual([
      [1, "safe"],
      [2, "held"],
    ])
    const held = gateLog.find(
      (event) => event.type === "confirm" && event.part === 2
    )
    if (held?.type !== "confirm") throw new Error("Expected confirm")
    expect(held.files?.files.map((file) => file.older)).toEqual([true, false])
    expect(held.why).toContain("were there before this run")
  })

  it("waits for the user while a step is asked of them, and not while auto review looks at it first", () => {
    const asked = (
      id: string,
      autoReview: boolean,
      time: number
    ): RunEvent => ({
      type: "confirm",
      id,
      tool: "left_click",
      args: {},
      consequence: "Open report",
      screenshot: null,
      auto_review: autoReview,
      task: "t1",
      time,
    })
    const task = (events: RunEvent[]) => {
      const item = buildThread([...fixture.slice(0, 6), ...events]).items.at(-1)
      if (item?.kind !== "task") throw new Error("Expected task")
      return item.task
    }

    const reviewing = task([asked("approval", true, 104)])
    expect(reviewing.entries[0]).toMatchObject({
      step: { approval: { autoReview: true } },
    })
    expect(waitingFor(reviewing)).toBeNull()
    expect(waitingFor(task([asked("approval", false, 104)]))).toBe(104)
  })

  it("accounts for rejected auto review only from when it asks the user", () => {
    const thread = buildThread([
      ...fixture.slice(0, 6),
      {
        type: "confirm",
        id: "approval",
        tool: "left_click",
        args: {},
        consequence: "Open report",
        screenshot: null,
        auto_review: true,
        task: "t1",
        time: 104,
      },
      {
        type: "review",
        id: "approval",
        allow: false,
        reason: "Ask the user",
        task: "t1",
        time: 105,
      },
      {
        type: "decision",
        id: "approval",
        outcome: "declined",
        by: "web",
        note: "Leave it",
        task: "t1",
        time: 108,
      },
    ])
    const item = thread.items.at(-1)
    if (item?.kind !== "task") throw new Error("Expected task")
    expect(item.task.waited).toBe(3)
    expect(waitingFor(item.task)).toBeNull()
    expect(item.task.entries[0]).toMatchObject({
      kind: "step",
      step: { approval: { outcome: "declined", reviewed: true } },
    })
  })

  describe("a plan and the work done on it", () => {
    const step = (
      content: string,
      status: "pending" | "in_progress" | "completed"
    ) => ({ content, status })
    // The main agent handing a task over with its plan beside it, the task's one step, and the task's end.
    const handing = (
      at: number,
      task: string,
      todos: ReturnType<typeof step>[],
      said: string,
      result = "Done.",
      words = ""
    ): RunEvent[] => [
      {
        type: "model",
        agent: "main",
        text: said,
        tool_calls: [
          { name: "write_plan", args: { steps: [] } },
          { name: "start_task", args: { agent: "computer", task } },
        ],
        time: at,
      },
      {
        type: "action",
        agent: "main",
        n: 1,
        id: `p${at}`,
        tool: "write_plan",
        args: { steps: [] },
        status: "success",
        result: "Plan written.",
        screenshot: null,
        time: at,
      },
      {
        type: "plan",
        version: at,
        steps: todos.map(({ content, status }) => ({
          id: content,
          title: content,
          done_when: "",
          needs: [],
          status,
          tasks: [],
        })),
        time: at,
      },
      {
        type: "action",
        agent: "main",
        n: 2,
        id: `m${at}`,
        tool: "start_task",
        args: { agent: "computer", task },
        status: "success",
        result: "Started in the background.",
        screenshot: null,
        time: at,
      },
      {
        type: "task",
        state: "started",
        id: `t${at}`,
        agent: "computer",
        brief: task,
        title: "",
        time: at,
      },
      {
        type: "model",
        text: words,
        tool_calls: [{ name: "key", args: { text: "win" } }],
        task: `t${at}`,
        time: at + 1,
      },
      {
        type: "action",
        n: 1,
        task: `t${at}`,
        id: `k${at}`,
        tool: "key",
        args: { text: "win" },
        status: "success",
        result: "Pressed win.",
        screenshot: null,
        time: at + 2,
      },
      {
        type: "model",
        text: result,
        tool_calls: [],
        task: `t${at}`,
        time: at + 3,
      },
      {
        type: "task",
        state: "ended",
        id: `t${at}`,
        agent: "computer",
        brief: task,
        title: "",
        time: at + 4,
      },
    ]

    it("does not take the main agent's search of the other conversations for work handed over", () => {
      const thread = buildThread([
        fixture[0],
        {
          type: "model",
          agent: "main",
          text: "Let me look.",
          tool_calls: [
            { name: "search_conversations", args: { query: "notepad" } },
          ],
          time: 101,
        },
        {
          type: "action",
          agent: "main",
          n: 1,
          id: "c1",
          tool: "search_conversations",
          args: { query: "notepad" },
          status: "success",
          result: "No other conversation matches.",
          reason: null,
          screenshot: null,
          time: 102,
        },
        {
          type: "model",
          agent: "main",
          text: "None mention Notepad.",
          tool_calls: [],
          time: 103,
        },
      ] as RunEvent[])
      expect(thread.items.map((item) => item.kind)).toEqual([
        "commentary",
        "reply",
      ])
    })

    it("keeps a step reported done and a question as lines of their own, by the plan's name, among folded actions", () => {
      const planned: RunEvent = {
        type: "plan",
        version: 1,
        steps: [
          {
            id: "1",
            title: "Find the file",
            done_when: "",
            needs: [],
            status: "in_progress",
            tasks: ["t1"],
          },
        ],
        time: 90,
      }
      const called = (
        name: string,
        args: Record<string, unknown>,
        at: number
      ): RunEvent => ({
        type: "model",
        text: "",
        tool_calls: [{ name, args }],
        task: "t1",
        time: at,
      })
      const thread = buildThread([
        fixture[0],
        planned,
        {
          type: "task",
          state: "started",
          id: "t1",
          agent: "computer",
          brief: "B",
          title: "",
          time: 95,
        },
        called("key", { text: "win" }, 100),
        called("finish_step", { steps: ["1", "gone"] }, 101),
        called("ask", { question: "Which?" }, 102),
      ])
      const task = [...thread.tasks.values()][0]
      const parts = phasesOf(task.entries)
      expect(parts.map((part) => part.kind)).toEqual(["phase", "step", "step"])
      const [, finished, asked] = parts as Extract<
        TaskEntry,
        { kind: "step" }
      >[]
      expect(finished.step.finished).toEqual(["Find the file", "gone"])
      expect(isPlanLine(asked.step)).toBe(true)
      expect(doingNow(task)).toBe("Waiting for an answer")
    })

    it("takes a task's result from finish_step's reply, which ends it", () => {
      const thread = buildThread([
        fixture[0],
        {
          type: "task",
          state: "started",
          id: "t1",
          agent: "computer",
          brief: "B",
          title: "",
          time: 95,
        },
        {
          type: "model",
          text: "",
          tool_calls: [
            { name: "finish_step", args: { steps: ["1"], reply: "Saved it." } },
          ],
          task: "t1",
          time: 101,
        },
      ])
      expect([...thread.tasks.values()][0].result).toBe("Saved it.")
    })

    it("reads the plan from its newest snapshot, in any order of logs, not as work handed over", () => {
      const thread = buildThread([
        fixture[0],
        ...handing(
          100,
          "Find A",
          [step("A", "in_progress"), step("B", "pending")],
          "First A."
        ),
        {
          type: "plan",
          version: 1,
          steps: [
            {
              id: "old",
              title: "Older",
              done_when: "",
              needs: [],
              status: "pending",
              tasks: [],
            },
          ],
          time: 101,
        },
      ])
      expect(thread.plan?.steps).toEqual([
        step("A", "in_progress"),
        step("B", "pending"),
      ])
      expect(thread.items.filter((item) => item.kind === "task")).toHaveLength(
        1
      )
    })

    it("keeps tasks one after another apart, each where it was handed over, what was said between them between them", () => {
      const thread = buildThread([
        fixture[0],
        ...handing(
          100,
          "Find A",
          [step("A", "in_progress"), step("B", "pending")],
          "First A.",
          "A is 1."
        ),
        ...handing(
          120,
          "Find B",
          [step("A", "completed"), step("B", "in_progress")],
          "Now B.",
          "B is 2."
        ),
      ])
      expect(thread.plan?.steps).toEqual([
        step("A", "completed"),
        step("B", "in_progress"),
      ])
      expect(thread.items.some((item) => item.kind === "agents")).toBe(false)
      expect(
        thread.items.flatMap((item) =>
          item.kind === "task"
            ? [`task ${item.task.brief}`]
            : item.kind === "commentary"
              ? [`said ${item.text}`]
              : []
        )
      ).toEqual(["said First A.", "task Find A", "said Now B.", "task Find B"])
      expect(thread.tasks.size).toBe(2)
    })

    it("is not thinking once the main agent has told a task something, which ends its turn", () => {
      const told = (status: "success" | "error"): RunEvent[] => [
        ...handing(100, "Find A", [], "First A.").slice(0, 4),
        {
          type: "model",
          agent: "main",
          text: "",
          tool_calls: [{ name: "tell_task", args: { task_id: "t100" } }],
          time: 103,
        },
        {
          type: "action",
          agent: "main",
          n: 3,
          id: "tell",
          tool: "tell_task",
          args: { task_id: "t100" },
          status,
          result: "Told it.",
          screenshot: null,
          time: 103,
        },
      ]
      expect(buildThread([fixture[0], ...told("success")]).thinking).toBe(false)
      expect(buildThread([fixture[0], ...told("error")]).thinking).toBe(true)
    })

    it("follows agents at work at once by their ids, each with its own steps", () => {
      const at = (time: number, task: string, text: string): RunEvent => ({
        type: "model",
        text: "",
        tool_calls: [{ name: "key", args: { text } }],
        task,
        time,
      })
      const thread = buildThread([
        fixture[0],
        {
          type: "model",
          agent: "main",
          text: "Both at once.",
          tool_calls: [
            {
              name: "start_task",
              args: { agent: "computer", title: "A", task: "Open A" },
            },
            {
              name: "start_task",
              args: { agent: "coding", title: "B", task: "Add B" },
            },
          ],
          time: 101,
        },
        {
          type: "task",
          state: "started",
          id: "t1",
          agent: "computer",
          brief: "Open A",
          title: "",
          time: 102,
        },
        {
          type: "task",
          state: "started",
          id: "t2",
          agent: "coding",
          brief: "Add B",
          title: "",
          time: 102,
        },
        at(103, "t2", "b1"),
        at(104, "t1", "a1"),
        at(105, "t2", "b2"),
        {
          type: "task",
          state: "ended",
          id: "t2",
          agent: "coding",
          brief: "Add B",
          title: "",
          time: 106,
        },
      ])
      const item = thread.items.at(-1)
      if (item?.kind !== "agents") throw new Error("Expected agents")
      const keys = (task: Task) =>
        task.entries.map((entry) =>
          entry.kind === "step" ? entry.step.call?.args.text : entry.kind
        )
      expect(
        item.tasks.map((task) => [task.agent, task.outcome, keys(task)])
      ).toEqual([
        ["computer", "running", ["a1"]],
        ["coding", "done", ["b1", "b2"]],
      ])
      expect(item.tasks.map((task) => task.title)).toEqual(["A", "B"])
      expect(
        thread.items.filter((each) => each.kind === "commentary")
      ).toHaveLength(1)
    })

    it("keeps a task handed over in a later turn on a line of its own, after what was said meanwhile", () => {
      const started = (
        id: string,
        agent: string,
        brief: string,
        time: number
      ): RunEvent => ({
        type: "task",
        state: "started",
        id,
        agent,
        brief,
        title: "",
        time,
      })
      const thread = buildThread([
        fixture[0],
        {
          type: "model",
          agent: "main",
          text: "First A.",
          tool_calls: [
            {
              name: "start_task",
              args: { agent: "computer", title: "A", task: "Open A" },
            },
          ],
          time: 101,
        },
        started("t1", "computer", "Open A", 102),
        {
          type: "model",
          agent: "main",
          text: "Meanwhile B.",
          tool_calls: [
            {
              name: "start_task",
              args: { agent: "coding", title: "B", task: "Add B" },
            },
          ],
          time: 103,
        },
        started("t2", "coding", "Add B", 104),
      ])
      expect(
        thread.items.map((item) =>
          item.kind === "task" ? `task ${item.task.title}` : item.kind
        )
      ).toEqual(["commentary", "task A", "commentary", "task B"])
    })
  })
})

describe("a task's groups of steps and the step under way", () => {
  const task = (entries: TaskEntry[]) => ({ entries }) as Task
  const step = (key: string, part: Partial<Step>): TaskEntry => ({
    kind: "step",
    key,
    step: { key, thought: "", ...part },
  })
  const call = { name: "key", args: { text: "ctrl+s" } } as Step["call"]

  it("says the step asked for and not done yet, or that the agent thinks", () => {
    expect(doingNow(task([step("1", { call })]))).toBe("Press Ctrl+S")
    const done = { tool: "key", status: "success" } as Step["action"]
    expect(doingNow(task([step("1", { call, action: done })]))).toBe(
      "Thinking about the next step"
    )
    expect(doingNow(task([]))).toBe("Thinking about the next step")
  })

  it("still says a step done within its shortest time on show", () => {
    const done = { tool: "key", status: "success" } as Step["action"]
    const one = step("1", { call, action: done })
    expect(lastAsked(task([one]))).toBe("1")
    expect(lastAsked(task([step("1", {})]))).toBeNull()
    expect(doingNow(task([one]), "1")).toBe("Press Ctrl+S")
    // Held for another step, or the step under way after it: not said.
    expect(doingNow(task([one]), "0")).toBe("Thinking about the next step")
    const next = { name: "key", args: { text: "ctrl+p" } } as Step["call"]
    expect(doingNow(task([one, step("2", { call: next })]), "1")).toBe(
      "Press Ctrl+P"
    )
  })

  it("counts an error as a failure, not an action held back on purpose", () => {
    const action = (part: object) =>
      ({ tool: "key", status: "error", ...part }) as Step["action"]
    expect(stepFailed({ key: "1", thought: "", action: action({}) })).toBe(true)
    expect(
      stepFailed({
        key: "1",
        thought: "",
        action: action({ reason: "userControl" }),
      })
    ).toBe(false)
  })
})

describe("a browser step of a task", () => {
  const said = (
    tool: string,
    args: Record<string, unknown>,
    time: number
  ): RunEvent => ({
    type: "model",
    task: "t1",
    text: "",
    tool_calls: [{ name: tool, args }],
    time,
  })
  const did = (
    tool: string,
    args: Record<string, unknown>,
    result: string,
    n: number
  ): RunEvent => ({
    type: "action",
    task: "t1",
    n,
    id: `call-${n}`,
    tool,
    args,
    status: "success",
    result,
    screenshot: `${n}.png`,
    time: 102 + n,
  })
  const page = (name: string) =>
    `## Latest page snapshot\nuid=1_2 button "${name}"`
  const click = { uid: "1_2" }
  const events: RunEvent[] = [
    {
      type: "task",
      state: "started",
      id: "t1",
      agent: "computer",
      brief: "Sign in",
      title: "",
      time: 101,
    },
    did("browser_take_snapshot", {}, page("Sign in"), 1),
    did("browser_evaluate_script", {}, page("Not this"), 2),
    said("browser_click", click, 105),
  ]

  it("names what it acts on from the page as the agent read it, under way and done", () => {
    const [task] = buildThread(events).tasks.values()
    expect(doingNow(task)).toBe("Click “Sign in”")
    const thread = buildThread([
      ...events,
      did("browser_click", click, page("Sign out"), 3),
    ])
    expect(thread.screenshots.at(-1)?.label).toBe("#3 Click “Sign in”")
    const last = [...thread.tasks.values()][0].entries.at(-1)
    expect(last).toMatchObject({ step: { targets: ["Sign in"] } })
  })
})

describe("a question to the user", () => {
  const asked = (
    n: number,
    status: "success" | "error" = "success"
  ): RunEvent => ({
    type: "action",
    agent: "main",
    n,
    id: `ask-${n}`,
    tool: "ask_user",
    args: {
      question: `Question ${n}`,
      options: [{ label: "A", reason: "Newer." }, { reason: "No label." }],
      suggestion: "The second",
    },
    status,
    result: "Shown to the user.",
    screenshot: null,
    time: n,
  })
  const said: RunEvent = {
    type: "message",
    id: "m",
    text: "A",
    sent: 9,
    time: 9,
  }

  it("is open, with its options, and stops the thinking row", () => {
    const thread = buildThread([asked(1)])
    expect(openQuestion(thread)).toMatchObject({
      question: "Question 1",
      options: [{ label: "A", reason: "Newer." }],
      suggestion: "The second",
    })
    expect(thread.thinking).toBe(false)
  })

  it("takes only what the log does not have yet as an answer on its way", () => {
    const before: RunEvent = {
      type: "message",
      id: "b",
      text: "Ask me",
      sent: 0,
      time: 0,
    }
    const thread = buildThread([before, asked(1)])
    const read = { id: "b", text: "Ask me" } as Pending
    const sent = { id: "c", text: "A" } as Pending
    expect(unlogged(thread, [read])).toEqual([])
    expect(unlogged(thread, [read, sent])).toEqual([sent])
    expect(openQuestion(thread)?.question).toBe("Question 1")
  })

  it("says when several options may be chosen", () => {
    const event = asked(1)
    if (event.type !== "action") throw new Error("not an action")
    const many: RunEvent = {
      ...event,
      args: { ...event.args, multiple: true },
    }
    expect(openQuestion(buildThread([many]))?.multiple).toBe(true)
    expect(openQuestion(buildThread([event]))?.multiple).toBe(false)
  })

  it("closes with the user's next message and keeps the answer with the question", () => {
    const thread = buildThread([asked(1), said])
    expect(openQuestion(thread)).toBeUndefined()
    expect(thread.items.map((item) => item.kind)).toEqual(["question"])
    expect(thread.items[0]).toMatchObject({
      answered: true,
      answer: { id: "m", text: "A" },
    })
  })

  it("leaves a later message as a message of its own", () => {
    const later: RunEvent = {
      type: "message",
      id: "n",
      text: "B",
      sent: 10,
      time: 10,
    }
    const thread = buildThread([asked(1), said, later])
    expect(thread.items.map((item) => item.kind)).toEqual([
      "question",
      "message",
    ])
  })

  it("gives way to the next question, which takes its place", () => {
    const thread = buildThread([asked(1), asked(2)])
    expect(openQuestion(thread)?.question).toBe("Question 2")
    expect(
      thread.items.filter((item) => item.kind === "question")
    ).toHaveLength(1)
  })

  it("is not answered by a message sent before it was asked", () => {
    const early: RunEvent = {
      type: "message",
      id: "e",
      text: "Remind me too",
      sent: 0.5,
      time: 2,
    }
    const thread = buildThread([asked(1), early])
    expect(openQuestion(thread)?.question).toBe("Question 1")
    expect(thread.items.map((item) => item.kind)).toEqual([
      "question",
      "message",
    ])
  })

  it("keeps its key when an earlier event comes in late", () => {
    const earlier: RunEvent = {
      type: "note",
      text: "A step read late",
      code: null,
      data: {},
      time: 0,
    }
    const key = (events: RunEvent[]) => openQuestion(buildThread(events))?.key
    expect(key([earlier, asked(1)])).toBe(key([asked(1)]))
  })

  it("is not several answers without options to choose", () => {
    const event = asked(1)
    if (event.type !== "action") throw new Error("not an action")
    const empty: RunEvent = {
      ...event,
      args: { question: "Which?", multiple: true },
    }
    expect(openQuestion(buildThread([empty]))?.multiple).toBe(false)
  })

  it("is not shown when the call failed", () => {
    expect(openQuestion(buildThread([asked(1, "error")]))).toBeUndefined()
  })
})

describe("the computers a message names", () => {
  it("come by id with the goal and with each message sent while it worked", () => {
    const thread = buildThread([
      {
        type: "start",
        v: 8,
        goal: "@Linux 2 上開終端機",
        computers: ["lab"],
        time: 1,
      },
      {
        type: "message",
        id: "u1",
        text: "@Linux 二號 也是",
        sent: 2,
        time: 2,
        computers: ["lab2"],
      },
    ])
    expect(thread.computers).toEqual(["lab"])
    expect(thread.items).toEqual([
      expect.objectContaining({ kind: "message", computers: ["lab2"] }),
    ])
  })
})
