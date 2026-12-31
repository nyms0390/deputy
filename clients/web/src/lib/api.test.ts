import { describe, expect, it, vi } from "vitest"

import {
  api,
  approvalFor,
  desktopFor,
  runningOf,
  shownDesktop,
  userSince,
  waitingOf,
  waitingsOf,
  waitingSession,
  workingDesktop,
  type DesktopStatus,
  type Status,
} from "@/lib/api"

it("sends the dispatcher's choices and keeps a queued message in its thread", async ({
  onTestFinished,
}) => {
  const send = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValue(Response.json({ id: "r", thread: "t", message: "m" }))
  onTestFinished(() => send.mockRestore())
  const choices = {
    agents: { main: { effort: "high" } },
    approvals: "report",
    commands: false,
    web_search: false,
    memory: { learn: false, use: true },
  } as const
  await api.start({
    choices,
    goal: "next",
    thread: "t",
    project: "p",
    queue: true,
    attachments: ["upload"],
    computers: ["pc"],
  })
  const [url, request] = send.mock.calls[0]
  expect([url, request?.method]).toEqual(["/api/runs", "POST"])
  expect(JSON.parse(String(request?.body))).toEqual({
    goal: "next",
    thread: "t",
    queue: true,
    attachments: ["upload"],
    computers: ["pc"],
    ...choices,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  })
})

const desktop = (part: Partial<DesktopStatus>) =>
  ({
    id: "pc",
    name: "PC",
    os: "windows",
    computer: { connected: true, detail: "", final: false },
    active: null,
    control: { owner: "agent", since: 100, reason: "" },
    approval: null,
    windows_tools: null,
    ...part,
  }) as DesktopStatus

// One computer connected: `part` is the status's, or that computer's.
const status = ({
  running = [],
  ...pc
}: Pick<Partial<Status>, "running"> & Partial<DesktopStatus>) =>
  ({ running, desktops: [desktop(pc)] }) as Status

describe("status selectors", () => {
  const running = status({
    running: [
      { run: "r1", thread: "t1" },
      { run: "r2", thread: "t2" },
    ] as Status["running"],
  })

  it("finds a run in progress by its id or its conversation", () => {
    expect(runningOf(running, { run: "r2" })?.thread).toBe("t2")
    expect(runningOf(running, { thread: "t1" })?.run).toBe("r1")
    expect(runningOf(running, { thread: "t3" })).toBeNull()
    expect(runningOf(null, { run: "r1" })).toBeNull()
  })

  it("finds the session waiting for the user by any of its logs", () => {
    const asking = {
      run: "r1",
      thread: "t1",
      turn: null,
      tasks: ["task-1"],
    } as Status["running"][number]
    const other = {
      run: "r2",
      thread: "t2",
      turn: "r2",
      tasks: [] as string[],
    } as Status["running"][number]
    const approval = { id: "a", run: "task-1" } as DesktopStatus["approval"]
    expect(waitingSession(status({ running: [other, asking], approval }))).toBe(
      asking
    )
    // A task asking the user to take over is the active log, not the session's.
    const takeover = status({
      running: [other, asking],
      active: "task-1",
      control: { owner: "user", since: 100, reason: "a password" },
    })
    expect(waitingOf(takeover)?.run).toBe("task-1")
    expect(waitingSession(takeover)).toBe(asking)
    expect(waitingSession(status({ running: [other], approval }))).toBeNull()
    expect(waitingSession(status({ running: [asking] }))).toBeNull()
    expect(waitingSession(null)).toBeNull()
  })

  it("says since when the user has had the desktop", () => {
    expect(userSince(desktop({}))).toBeNull()
    expect(
      userSince(desktop({ control: { owner: "user", since: 42, reason: "" } }))
    ).toBe(42)
    expect(userSince(null)).toBeNull()
  })

  it("gives the step one of a session's logs waits to have approved", () => {
    const approval = { id: "a", run: "task-1" } as DesktopStatus["approval"]
    const waiting = status({ approval })
    expect(approvalFor(waiting, ["turn-1", "task-1"])).toEqual({
      ...approval,
      desktop: "pc",
      on: null, // one computer: no need to say which
    })
    expect(approvalFor(waiting, ["turn-2"])).toBeNull()
    expect(approvalFor(waiting, [])).toBeNull()
  })
})

describe("a task's computer", () => {
  // The task works on A; the user has taken B, whose tab the panel shows.
  const a = desktop({ id: "a", active: "task-1" })
  const b = desktop({
    id: "b",
    active: "task-2",
    control: { owner: "user", since: 42, reason: "taken over from web" },
    computer: { connected: false, detail: "gone", final: false },
  })
  const two = { running: [], desktops: [a, b] } as unknown as Status

  it("is its own, whichever tab is shown", () => {
    expect(shownDesktop(two, "b", null)).toBe(b)
    const own = desktopFor(two, ["task-1"])
    expect(own).toBe(a)
    expect(userSince(own)).toBeNull()
    expect(own?.computer.connected).toBe(true)
  })

  it("is none for a log that has no computer", () => {
    expect(desktopFor(two, ["task-3"])).toBeNull()
    expect(desktopFor(two, [])).toBeNull()
    expect(desktopFor(null, ["task-1"])).toBeNull()
  })

  it("is the one shown while no tab is chosen, then the first", () => {
    const session = { run: "r1", thread: "t1", turn: "r1", tasks: ["task-2"] }
    const working = { ...two, running: [session] } as unknown as Status
    expect(shownDesktop(working, null, "t1")).toBe(b)
    expect(shownDesktop(working, "gone", "t2")).toBe(a)
    expect(shownDesktop({ ...two, desktops: [] }, null, null)).toBeNull()
  })

  it("works on the one its session's task has, none otherwise", () => {
    const session = { run: "r1", thread: "t1", turn: "r1", tasks: ["task-2"] }
    const working = { ...two, running: [session] } as unknown as Status
    expect(workingDesktop(working, "t1")).toBe(b)
    expect(workingDesktop(working, "t2")).toBeNull()
    expect(workingDesktop(working, null)).toBeNull()
  })
})

describe("waitingOf", () => {
  const taken = (reason: string) =>
    waitingOf(
      status({
        active: "r1",
        control: { owner: "user", since: 100, reason },
      })
    )

  it("waits for the user only when the agent asked them to take over", () => {
    expect(taken("Please sign in.")).toMatchObject({
      for: "takeover",
      reason: "Please sign in.",
      desktop: "pc",
    })
    expect(taken("taken over from web")).toBeNull()
    expect(taken("taken over from cli")).toBeNull()
  })
})

describe("waitingsOf", () => {
  it("lists every computer's wait, so a later one is not hidden by an earlier", () => {
    const control = { owner: "agent", since: 0, reason: "" }
    const both = {
      running: [],
      desktops: [
        {
          id: "a",
          name: "A",
          active: "r1",
          control,
          approval: { id: "s1", run: "r1", consequence: "Send it" },
        },
        {
          id: "b",
          name: "B",
          active: "r2",
          control: { owner: "user", since: 5, reason: "Please sign in." },
          approval: null,
        },
      ],
    } as unknown as Status
    expect(waitingsOf(both).map((each) => [each.desktop, each.for])).toEqual([
      ["a", "approval"],
      ["b", "takeover"],
    ])
  })
})

it("answers a step under its own id, and names the list an always answer keeps its entry in", async ({
  onTestFinished,
}) => {
  const send = vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async () =>
      Response.json({ id: "a1", decision: "approve" })
    )
  onTestFinished(() => send.mockRestore())
  const sent = () => {
    const [path, init] = send.mock.calls
      .filter(([path]) => String(path).endsWith("/approval"))
      .at(-1)!
    expect(String(path)).toContain("pc")
    return JSON.parse(String(init?.body))
  }

  await api.approval("pc", "a1", "approve")
  expect(sent()).toEqual({ id: "a1", decision: "approve", message: "" })
  await api.approval("pc", "a2", "approve", "", "project")
  expect(sent()).toEqual({
    id: "a2",
    decision: "approve",
    message: "",
    always: "project",
  })
  await api.approval("pc", "a3", "reject", "use the other form")
  expect(sent()).toEqual({
    id: "a3",
    decision: "reject",
    message: "use the other form",
  })
})

it("keeps an entry in the list it is added to, a project's with its id, and removes one by its id", async ({
  onTestFinished,
}) => {
  const send = vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async () => Response.json({ id: "e1" }))
  onTestFinished(() => send.mockRestore())
  const last = () => {
    const [path, init] = send.mock.calls
      .filter(([path]) => String(path).startsWith("/api/allow"))
      .at(-1)!
    return [
      String(path),
      init?.method ?? "GET",
      init?.body ? JSON.parse(String(init.body)) : null,
    ]
  }
  const entry = { kind: "site", site: "https://pay.example" }

  await api.addAllowed(entry, "ask")
  expect(last()).toEqual(["/api/allow", "POST", { entry, list: "ask" }])
  await api.addAllowed(entry, "allow", "p1")
  expect(last()).toEqual([
    "/api/allow",
    "POST",
    { entry, list: "allow", project: "p1" },
  ])
  await api.removeAllowed("e1")
  expect(last()).toEqual(["/api/allow/e1", "DELETE", null])
  await api.allowed()
  expect(last()).toEqual(["/api/allow", "GET", null])
})
