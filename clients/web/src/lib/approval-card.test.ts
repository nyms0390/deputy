import { describe, expect, it } from "vitest"

import type { AllowEntry, Approval } from "@/lib/api"
import {
  addedBy,
  ALWAYS_ASK,
  answerOf,
  cardLines,
  entryFacts,
  fileRows,
  holderSent,
  holdersOf,
  offersAlways,
} from "@/lib/approval-card"
import { en } from "@/locales/en"
import { zhHant } from "@/locales/zh-Hant"

const LOCALES = [
  ["en", en.composer.approval],
  ["zh-Hant", zhHant.composer.approval],
] as const

const FOLDER = String.raw`C:\work\out`
const file = (name: string, older: boolean, named = false) => ({
  path: `${FOLDER}\\${name}`,
  older,
  named,
})
const step = (more: Partial<Approval> = {}): Approval => ({
  id: "a1",
  run: "r1",
  tool: "left_click",
  consequence: "Click on button “Submit” in “Order form”",
  screenshot: null,
  since: 0,
  decision: null,
  ...more,
})
const CLICK = {
  kind: "click",
  program: "chrome.exe",
  window: "Order form",
  role: "button",
  name: "Submit",
}
const COMMAND = { kind: "command", names: ["Remove-Item"], folder: FOLDER }

describe.each(LOCALES)("the card's two lines (%s)", (_, say) => {
  it("says the reviewer's sentence and the rule first, and what code read of the step second", () => {
    const { sentence, fact } = cardLines(
      step({ said: "It sends the order.", why: "It reaches other people." }),
      say
    )
    expect(sentence).toBe(
      `${say.reviewed("It sends the order.")} It reaches other people.`
    )
    expect(fact).toBe("Click on button “Submit” in “Order form”")
  })

  it("counts the older files the message does not name, in the page's own words", () => {
    const files = {
      listed: true,
      count: 4,
      files: [
        file("a.csv", true),
        file("b.csv", true),
        file("named.csv", true, true),
        file("new.csv", false),
      ],
    }
    const { sentence } = cardLines(step({ files, why: "runtime's" }), say)
    expect(sentence).toBe(say.olderFiles(2, 4))
    expect(sentence).toContain("2")
    // Of a list longer than the names sent, the page cannot count them: the runtime's reason stands.
    const capped = { ...files, count: 214 }
    expect(
      cardLines(step({ files: capped, why: "runtime's" }), say).sentence
    ).toBe("runtime's")
  })

  it("says so when the computer could not list the files, whatever else is told", () => {
    const files = { listed: false, count: null, files: [] }
    expect(cardLines(step({ files, said: "x", why: "y" }), say).sentence).toBe(
      say.unlisted
    )
  })

  it("names the computer in the fact while several are connected, and falls back to a plain sentence", () => {
    const { sentence, fact } = cardLines(step({ on: "Front desk" }), say)
    expect(sentence).toBe(say.plain)
    expect(fact).toContain("Front desk")
    expect(fact).toContain("Click on button “Submit” in “Order form”")
  })

  it("shows an entry field by field before it is saved", () => {
    expect(entryFacts(CLICK, say)?.facts).toEqual([
      [say.entry.clickOn, say.entry.element("button", "Submit")],
      [say.entry.window, "Order form"],
      [say.entry.program, "chrome.exe"],
    ])
    const two = { ...COMMAND, names: ["Get-ChildItem", "Copy-Item"] }
    expect(entryFacts(two, say)).toEqual({
      facts: [
        [say.entry.commands(2), "Get-ChildItem, Copy-Item"],
        [say.entry.runIn, FOLDER],
      ],
      note: say.entry.commandNote(2),
    })
    expect(
      entryFacts({ kind: "site", site: "https://a.example" }, say)
    ).toEqual({
      facts: [[say.entry.site, "https://a.example"]],
      note: say.entry.siteNote,
    })
    expect(entryFacts({ kind: "copy", folder: FOLDER }, say)?.facts).toEqual([
      [say.entry.copyInto, FOLDER],
    ])
  })

  it("offers no lasting answer for a step with no entry, or with one it cannot show", () => {
    const keeps = ["user", "project"]
    expect(holdersOf(step({ entry: null, keeps }), say)).toEqual([])
    expect(holdersOf(step({ keeps }), say)).toEqual([])
    expect(holdersOf(step({ entry: { kind: "new" }, keeps }), say)).toEqual([])
    expect(holdersOf(step({ entry: CLICK, keeps: [] }), say)).toEqual([])
    expect(
      holdersOf(step({ entry: CLICK, keeps: ["project", "user"] }), say)
    ).toEqual(["user", "project"])
    expect(holdersOf(step({ entry: COMMAND, keeps: ["user"] }), say)).toEqual([
      "user",
    ])
  })
})

describe("the file list", () => {
  it("puts the older files first and keeps a short list unfolded", () => {
    const rows = fileRows({
      listed: true,
      count: 3,
      files: [file("new.csv", false), file("a.csv", true), file("b.csv", true)],
    })
    expect(rows.older.map((each) => each.path)).toEqual([
      `${FOLDER}\\a.csv`,
      `${FOLDER}\\b.csv`,
    ])
    expect(rows.made.map((each) => each.path)).toEqual([`${FOLDER}\\new.csv`])
    expect(rows).toMatchObject({ count: 3, more: 0, foldMade: false })
  })

  it("folds the files the task made once the list is long, and counts those not sent by name", () => {
    const files = [
      ...Array.from({ length: 40 }, (_, n) => file(`old-${n}.pdf`, true)),
      ...Array.from({ length: 10 }, (_, n) => file(`new-${n}.csv`, false)),
    ]
    const rows = fileRows({ listed: true, count: 214, files })
    expect(rows.older).toHaveLength(40)
    expect(rows.made).toHaveLength(10)
    expect(rows).toMatchObject({ count: 214, more: 164, foldMade: true })
    // Nothing to fold when the task made none of them.
    expect(
      fileRows({ listed: true, count: 40, files: files.slice(0, 40) }).foldMade
    ).toBe(false)
  })
})

describe("the answers the card gives", () => {
  const saved = (id: string, more: Partial<AllowEntry> = {}): AllowEntry => ({
    id,
    list: "allow",
    project: null,
    entry: CLICK,
    added: 1,
    ...more,
  })

  it("takes for Undo the entry the answer added, by its id: never one that was there before", () => {
    // The same entry in another project (newer) and in the user's list (older), both there before the answer.
    const before = new Set(["mine", "other-project"])
    const after = [
      saved("mine"),
      saved("other-project", { project: "p2", added: 9 }),
      saved("added", { project: "p1", added: 5 }),
      saved("asked", { list: "ask", added: 9 }),
    ]
    expect(addedBy(before, after, "project", CLICK)?.id).toBe("added")
    // The server kept the step's entry in its own spelling: still the one this answer added.
    const respelled = saved("kept", {
      entry: { ...CLICK, window: "ORDER FORM" },
    })
    expect(addedBy(before, [...after, respelled], "user", CLICK)?.id).toBe(
      "kept"
    )
  })

  it("has nothing to undo when the entry was on the list already", () => {
    const before = new Set(["mine", "other-project"])
    const after = [saved("mine"), saved("other-project", { project: "p2" })]
    expect(addedBy(before, after, "user", CLICK)).toBeNull()
    expect(addedBy(before, after, "project", CLICK)).toBeNull()
    // An entry of another kind added meanwhile, elsewhere, is not this answer's.
    const elsewhere = saved("site", {
      entry: { kind: "site", site: "https://a.example" },
    })
    expect(addedBy(before, [...after, elsewhere], "user", CLICK)).toBeNull()
  })

  it.each(LOCALES)(
    "offers no lasting answer for a step the always-ask list holds (%s)",
    (_, say) => {
      const held = step({
        entry: CLICK,
        keeps: ["user", "project"],
        why: ALWAYS_ASK,
      })
      expect(holdersOf(held, say)).toEqual([])
      const open = step({
        entry: CLICK,
        keeps: ["user", "project"],
        why: "Another reason.",
      })
      expect(holdersOf(open, say)).toEqual(["user", "project"])
    }
  )

  it("offers Always allow… only with a list to save to, and not while the entry is open or a decline is written", () => {
    expect(offersAlways(["user"], false, false)).toBe(true)
    expect(offersAlways([], false, false)).toBe(false)
    expect(offersAlways(["user"], true, false)).toBe(false)
    expect(offersAlways(["user", "project"], false, true)).toBe(false)
  })

  it("saves to the list chosen, or to the step's first when the one chosen is not the step's", () => {
    expect(holderSent(["user", "project"], "project")).toBe("project")
    expect(holderSent(["user", "project"], "user")).toBe("user")
    expect(holderSent(["project"], "user")).toBe("project")
    expect(holderSent([], "user")).toBeUndefined()
  })

  it("sends the step's own id, and always only with an approval of a step that has an entry", () => {
    const asked = { id: "a7", entry: CLICK }
    expect(answerOf(asked, "approve", "", "project")).toEqual({
      id: "a7",
      decision: "approve",
      note: "",
      always: "project",
    })
    expect(answerOf(asked, "reject", "not this one", "project")).toEqual({
      id: "a7",
      decision: "reject",
      note: "not this one",
      always: undefined,
    })
    expect(
      answerOf({ id: "a8", entry: null }, "approve", "", "user").always
    ).toBeUndefined()
    expect(answerOf(asked, "approve", "").always).toBeUndefined()
  })
})
