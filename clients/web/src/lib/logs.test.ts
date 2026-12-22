import { describe, expect, it, vi } from "vitest"

import {
  desktopFor,
  userSince,
  type DesktopStatus,
  type RunEvent,
} from "@/lib/api"
import records from "../../../../runtime/tests/fixtures/events-v7.json"
import { applyEventBatch, type EventState } from "@/lib/events"
import { mergeSession, sameLogs, type SessionLog } from "@/lib/logs"
import { buildThread, runningTask } from "@/lib/thread"

vi.mock("@/lib/i18n", async () => {
  const { en } = await import("@/locales/en")
  return { t: () => en, locale: () => "en" }
})

// The runtime's shared fixture: a turn that hands a task over, the task's own log, and the turn its end woke.
const [turn, task, next] = (records as { records: RunEvent[][] }).records
const logs: SessionLog[] = [
  { id: "turn-1", events: turn },
  { id: "task-1", events: task },
  { id: "turn-2", events: next },
]

describe("a session's logs", () => {
  it("end when its last log ended, a task after the turn that handed it over", () => {
    const { events } = mergeSession(logs.slice(0, 2), true)
    const end = events.at(-1)
    const taskEnd = task.findLast((event) => event.type === "end")
    expect(end?.type).toBe("end")
    expect(end?.time).toBe(taskEnd?.time)
  })

  it("show a task whose log ended in an error as failed", () => {
    const failed = task.map((event) =>
      event.type === "end" ? { ...event, stop_reason: "error" } : event
    ) as RunEvent[]
    const { events } = mergeSession(
      [logs[0], { id: "task-1", events: failed }, logs[2]],
      true
    )
    const { items } = buildThread(events)
    expect(items.find((item) => item.kind === "task")).toMatchObject({
      task: { outcome: "failed" },
    })
  })

  it("name the screenshots of a task by its log", () => {
    const { events } = mergeSession(logs, true)
    const action = events.find(
      (event) => event.type === "action" && event.task === "t1"
    )
    expect(action && "screenshot" in action && action.screenshot).toBe(
      "task-1/001-left_click.png"
    )
  })

  it("end only once the session is quiet and every log has ended", () => {
    const ended = (events: RunEvent[]) =>
      events.filter((event) => event.type === "end")
    expect(ended(mergeSession(logs, false).events)).toEqual([])
    // While the task works, the session goes on: the task is under way, nothing has ended.
    const working = mergeSession(
      [
        { id: "turn-1", events: turn },
        { id: "task-1", events: task.slice(0, -1) },
      ],
      true
    )
    expect(ended(working.events)).toEqual([])
    expect(runningTask(buildThread(working.events))?.brief).toBe(
      "Open the report"
    )
  })

  it("add up what every log used", () => {
    const cost = { input: 0.01, cached: 0, cache_write: 0, output: 0.02 }
    const usage = {
      input: 10,
      cached: 0,
      cache_write: 0,
      output: 2,
      reasoning: 0,
    }
    const priced = (events: RunEvent[]) =>
      events.map((event) =>
        event.type === "end"
          ? {
              ...event,
              cost,
              usage,
              agents: [{ agent: "main", model: "m", usage, cost }],
            }
          : event
      )
    const { events } = mergeSession(
      logs.map((log) => ({ ...log, events: priced(log.events as RunEvent[]) })),
      true
    )
    const end = events.at(-1)
    expect(end?.type).toBe("end")
    if (end?.type !== "end") return
    expect(end.cost?.output).toBeCloseTo(0.06)
    expect(end.usage.input).toBe(30)
    expect(end.agents).toEqual([
      {
        agent: "main",
        model: "m",
        usage: { ...usage, input: 30, output: 6 },
        cost: expect.anything(),
      },
    ])
  })

  it("add up every log's web searches, the run's and each agent's", () => {
    const cost = {
      input: 0,
      cached: 0,
      cache_write: 0,
      output: 0,
      search: 0.01,
    }
    const usage = {
      input: 1,
      cached: 0,
      cache_write: 0,
      output: 1,
      reasoning: 0,
    }
    const searched = (events: RunEvent[], searches: number) =>
      events.map((event) =>
        event.type === "end"
          ? {
              ...event,
              cost,
              usage,
              searches,
              agents: [{ agent: "main", model: "m", usage, cost, searches }],
            }
          : event
      )
    const { events } = mergeSession(
      logs.map((log, at) => ({
        ...log,
        events: searched(log.events as RunEvent[], at + 1),
      })),
      true
    )
    const end = events.at(-1)
    if (end?.type !== "end") throw new Error("no end")
    expect(end.searches).toBe(6)
    expect(end.agents[0].searches).toBe(6)
    expect(end.cost?.search).toBeCloseTo(0.03)
  })

  it("a task's log read alone says what the task is", () => {
    const { events } = mergeSession(
      [{ id: "task-1", events: task.slice(0, -1) }],
      false
    )
    expect(runningTask(buildThread(events))).toMatchObject({
      agent: "computer",
      brief: "Open the report",
    })
  })

  it("a task under way finds the computer it uses by its own log, whichever is shown", () => {
    const { events } = mergeSession(
      [{ id: "task-1", events: task.slice(0, -1) }],
      false
    )
    const record = runningTask(buildThread(events))?.record
    expect(record).toBe("task-1")
    // The user has taken the other computer; this task's is still the agent's.
    const desktops = [
      { id: "b", active: "task-9", control: { owner: "user", since: 42 } },
      { id: "a", active: "task-1", control: { owner: "agent", since: 0 } },
    ] as DesktopStatus[]
    const own = desktopFor({ desktops }, [record!])
    expect(own?.id).toBe("a")
    expect(userSince(own)).toBeNull()
  })

  it("map the replies seen being written to their places", () => {
    const { streamed } = mergeSession(
      [
        { id: "turn-1", events: turn },
        { id: "task-1", events: task },
        { id: "turn-2", events: next, streamed: new Set([1]) },
      ],
      true
    )
    const { events } = mergeSession(logs, true)
    expect([...streamed].map((at) => events[at].type)).toEqual(["model"])
  })
})

describe("a task whose log comes before its turn hands it over", () => {
  it("waits for the hand-over, which places it after what the main agent said", () => {
    const handedAt = turn.findIndex((event) => event.type === "task")
    const early = mergeSession(
      [
        { id: "turn-1", events: turn.slice(0, handedAt) },
        { id: "task-1", events: task },
      ],
      false
    )
    expect(
      early.events.some((event) => event.type === "task" || event.task)
    ).toBe(false)
    const later = buildThread(mergeSession(logs, true).events)
    expect(later.items.map((item) => item.kind)).toEqual([
      "commentary",
      "task",
      "compacted", // the next turn's call summarized the conversation first
      "reply",
    ])
  })
})

describe("sameLogs", () => {
  it("keeps the logs through a frame of the reply being written, and not once an event comes", () => {
    const state: EventState = {
      events: turn,
      draft: "",
      final: false,
      streamed: new Set(),
    }
    const of = (stream: EventState): SessionLog[] => [
      { id: "turn-1", events: stream.events, streamed: stream.streamed },
    ]
    const last = of(state)
    const writing = applyEventBatch(state, [{ draft: "Hel", whole: false }])
    const logged = applyEventBatch(writing, [{ event: turn[0] }])

    expect(writing.draft).toBe("Hel")
    expect(sameLogs(last, of(writing))).toBe(last)
    expect(sameLogs(last, of(logged))).not.toBe(last)
    expect(
      sameLogs(last, [...of(writing), { id: "task-1", events: task }])
    ).not.toBe(last)
    expect(sameLogs(undefined, last)).toBe(last)
  })
})
