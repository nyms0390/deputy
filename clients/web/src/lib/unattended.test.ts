import { describe, expect, it, vi } from "vitest"

import type { EndEvent, RunEvent, Settled } from "@/lib/api"
import { mergeSession } from "@/lib/logs"
import { buildThread } from "@/lib/thread"
import { ALWAYS_ASK } from "@/lib/approval-card"
import {
  allowable,
  gateOf,
  heldSteps,
  heldWhy,
  howPassed,
  listedBy,
  tally,
} from "@/lib/unattended"
import { en } from "@/locales/en"
import { zhHant } from "@/locales/zh-Hant"

// The conversation is built in English here; what these tests read is said in each language by name.
vi.mock("@/lib/i18n", async () => {
  const { en } = await import("@/locales/en")
  return { t: () => en, locale: () => "en" }
})

const FOLDER = String.raw`C:\work\out`
const SUBMIT = "Click on button “Submit” in “Order form”"
const DELETE = `Delete 3 files in “${FOLDER}”`
const CLICK = {
  kind: "click",
  program: "chrome.exe",
  window: "Order form",
  role: "button",
  name: "Submit",
}
const event = (part: object) => part as RunEvent
// A run nobody watched: the reviewer kept one step, the runtime kept another for its files, and a third was let
// through. Each is logged as the runtime writes it: asked about, reviewed where the reviewer read it, then answered.
const LOG: RunEvent[] = [
  event({ type: "start", v: 8, goal: "Order", approvals: "report", time: 1 }),
  event({
    type: "confirm",
    id: "c1",
    consequence: SUBMIT,
    auto_review: true,
    entry: CLICK,
    time: 2,
  }),
  event({ type: "review", id: "c1", allow: false, reason: "x", time: 3 }),
  event({
    type: "decision",
    id: "c1",
    outcome: "held",
    note: "It sends the order to the supplier.",
    by: "auto",
    time: 3,
  }),
  event({
    type: "confirm",
    id: "c2",
    part: 2,
    consequence: DELETE,
    auto_review: false,
    files: {
      listed: true,
      count: 3,
      files: [
        { path: `${FOLDER}\\a.csv`, older: true, named: false },
        { path: `${FOLDER}\\b.csv`, older: true, named: false },
        { path: `${FOLDER}\\c.csv`, older: false, named: false },
      ],
    },
    time: 4,
  }),
  event({
    type: "decision",
    id: "c2",
    part: 2,
    outcome: "held",
    note: "The runtime's reason.",
    by: "auto",
    time: 5,
  }),
  event({ type: "confirm", id: "c3", consequence: "Open", time: 6 }),
  event({ type: "review", id: "c3", allow: true, reason: "ok", time: 7 }),
  event({
    type: "decision",
    id: "c3",
    outcome: "approved",
    note: "ok",
    by: "auto",
    time: 7,
  }),
]

describe("the steps a run nobody watched did not run", () => {
  it("lists each one held back with what it was, why, and what would let it through; not one that ran", () => {
    const held = heldSteps(LOG)
    expect(held.map((step) => step.what)).toEqual([SUBMIT, DELETE])
    expect(held.map((step) => step.reviewed)).toEqual([true, false])
    expect(held[0].entry).toEqual(CLICK)
    expect(held[1].entry).toBeNull()
    expect(held[1].files?.files).toHaveLength(3)
  })

  it.each([
    [
      "en",
      en,
      "Auto review: It sends the order to the supplier.",
      "2 of these 3 files are older",
    ],
    [
      "zh-Hant",
      zhHant,
      "自動審查：It sends the order to the supplier.",
      "3 個檔案中有 2 個",
    ],
  ] as const)(
    "gives the reviewer's reason as the reviewer's, and counts the older files the message did not name (%s)",
    (_, say, reviewed, files) => {
      const [first, second] = heldSteps(LOG)
      expect(heldWhy(first, say)).toBe(reviewed)
      expect(heldWhy(second, say)).toContain(files)
    }
  )

  it("says the files could not be listed, and otherwise keeps the runtime's reason as written", () => {
    const [, second] = heldSteps(LOG)
    const unlisted = {
      ...second,
      files: { listed: false, count: null, files: [] },
    }
    expect(heldWhy(unlisted, en)).toBe(en.composer.approval.unlisted)
    expect(heldWhy({ ...second, files: null }, en)).toBe(
      "The runtime's reason."
    )
  })

  it("has an entry to always allow only where one would let the step through", () => {
    const say = en.composer.approval
    const [first, second] = heldSteps(LOG)
    expect(allowable(first, say)).toEqual(CLICK)
    expect(allowable(second, say)).toBeNull()
    // The "always ask" list held it: no allow list overrides that, so there is nothing to offer.
    const asked = { ...first, reviewed: false, why: ALWAYS_ASK }
    expect(allowable(asked, say)).toBeNull()
    expect(allowable({ ...first, entry: { kind: "unknown" } }, say)).toBeNull()
  })

  it("is kept with the conversation, which knows from its start that nobody watched", () => {
    const thread = buildThread(LOG)
    expect(thread.unattended).toBe(true)
    expect(thread.held.map((step) => step.what)).toEqual([SUBMIT, DELETE])
    const asked = buildThread([
      event({ type: "start", v: 8, goal: "Order", approvals: "ask", time: 1 }),
    ])
    expect(asked.unattended).toBe(false)
    expect(asked.held).toEqual([])
  })
})

describe("how a run's steps were settled", () => {
  const STEPS = {
    safe: 31,
    file: 2,
    allow_project: 5,
    allow_deployment: 1,
    review: 3,
    reused: 3,
    held: 2,
  }
  const end = (gate?: object) =>
    ({ type: "end", stop_reason: "replied", gate }) as unknown as EndEvent

  it("counts the steps that ran and those among them that did more than look", () => {
    const counts = tally({ steps: STEPS })!
    expect(counts).toMatchObject({
      ran: 45,
      safe: 31,
      acted: 14,
      listed: 6,
      asked: 0,
      held: 2,
    })
    expect(
      en.run.unattended.ran(
        counts.ran,
        counts.safe,
        counts.acted,
        counts.approved
      )
    ).toBe(
      "45 steps ran, none seen by a person: 31 only looked or read, 14 acted"
    )
    expect(listedBy(counts, en.run.unattended)).toBe(
      "this project 5, this deployment 1"
    )
    expect(listedBy(counts, zhHant.run.unattended)).toBe(
      "這個專案 5、這個部署 1"
    )
  })

  it("counts a person's answers as asked, and says how many steps a person approved", () => {
    const counts = tally({
      steps: {
        safe: 4,
        approved: 2,
        declined: 1,
        took_control: 1,
        allow_user: 1,
      },
    })!
    expect(counts).toMatchObject({ ran: 7, acted: 3, asked: 4, approved: 2 })
    expect(en.run.unattended.ran(7, 4, 3, 2)).toContain(
      "2 approved by a person"
    )
    expect(listedBy(counts, en.run.unattended)).toBe("yours 1")
  })

  it("has nothing to count for a log that kept no steps", () => {
    expect(tally(undefined)).toBeNull()
    expect(tally({ reviews: 0 })).toBeNull()
    expect(gateOf([end(), end()])).toBeUndefined()
  })

  it("adds up a session's logs, where a task's steps are counted in the task's own log", () => {
    const whole = gateOf([
      end({ steps: { safe: 2 } }),
      end({ steps: { safe: 29, held: 2, allow_project: 5 } }),
      end(),
    ])
    expect(whole).toEqual({ steps: { safe: 31, held: 2, allow_project: 5 } })
    const start = (kind: string, more: object = {}) =>
      event({ type: "start", v: 8, kind, goal: "g", time: 1, ...more })
    const merged = mergeSession(
      [
        {
          id: "turn",
          events: [
            start("turn"),
            event({
              type: "task",
              state: "started",
              id: "k",
              agent: "computer",
              brief: "b",
              title: "t",
              record: "task",
              time: 2,
            }),
            { ...end({ steps: { safe: 1 } }), time: 9 },
          ],
        },
        {
          id: "task",
          events: [
            start("task", { parent: "turn", id: "k", agent: "computer" }),
            { ...end({ steps: { safe: 3, held: 1 } }), time: 8 },
          ],
        },
      ],
      true
    ).events.at(-1)
    expect(merged?.type === "end" && tally(merged.gate)).toMatchObject({
      safe: 4,
      held: 1,
    })
  })
})

describe("what a step's line says of how it passed", () => {
  const settled = (how: string, holder?: string): Settled =>
    ({ how, what: "Click on button “Save”", holder }) as Settled

  it.each([
    ["en", en.run.settled, "You always allow this: click on button “Save”"],
    ["zh-Hant", zhHant.run.settled, "你一律允許這一步：Click on button “Save”"],
  ] as const)("names whose allow list let it through (%s)", (_, say, own) => {
    expect(howPassed([settled("allow", "user")], false, say)).toEqual([own])
    expect(howPassed([settled("allow", "project")], false, say)).toEqual([
      say.project,
    ])
    expect(howPassed([settled("allow", "deployment")], false, say)).toEqual([
      say.deployment,
    ])
  })

  it("says the file rule, a repeat of a reviewed step, and why a held step did not run", () => {
    const say = en.run.settled
    expect(howPassed([settled("file")], false, say)).toEqual([say.file])
    expect(howPassed([settled("reused")], false, say)).toEqual([say.reused])
    expect(howPassed([settled("held")], true, say)).toEqual([
      "Not run: auto review did not pass it, and nobody was watching",
    ])
    expect(howPassed([settled("held")], false, say)).toEqual([
      "Not run: nobody was watching to approve it",
    ])
  })

  it("says nothing more for a safe step, one a person answered, or one the reviewer passed", () => {
    const say = en.run.settled
    for (const how of [
      "safe",
      "approved",
      "declined",
      "review",
      "took_control",
    ])
      expect(howPassed([settled(how)], false, say)).toEqual([])
    expect(howPassed(undefined, false, say)).toEqual([])
    // A batch says each way once.
    expect(
      howPassed([settled("safe"), settled("file"), settled("file")], false, say)
    ).toEqual([say.file])
  })
})
