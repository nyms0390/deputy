import { describe, expect, it, vi } from "vitest"

import {
  changedLines,
  decideSkill,
  deleteSkill,
  loadSkills,
  skillLines,
  useSkills,
  type Proposal,
  type Skill,
} from "@/lib/skills"

// Outside a component, the store's hook reads the value as it is.
vi.mock("react", () => ({
  useSyncExternalStore: (_: unknown, get: () => unknown) => get(),
}))

const BEFORE = [
  "## Opening the ledger",
  "",
  "Open the ledger from the Finance folder.",
  "",
  "## Entering an invoice",
  "",
  "1. Pick the supplier.",
  "2. Enter the amount including tax.",
  "3. Keep the letter prefix.",
  "",
  "## When done",
  "",
  "Save.",
].join("\n")
const AFTER = BEFORE.replace(
  "2. Enter the amount including tax.",
  "2. Enter the amount before tax."
)

const marks = { same: " ", added: "+", removed: "-" }
const drawn = (lines: ReturnType<typeof skillLines>) =>
  lines.map((line) => `${marks[line.kind]} ${line.text}`)

describe("skillLines", () => {
  it("shows a new skill's lines as they are, without the empty ones", () => {
    expect(drawn(skillLines(null, "## Title\n\nOne.  \nTwo.\n"))).toEqual([
      "+ ## Title",
      "+ One.",
      "+ Two.",
    ])
  })

  it("puts a changed line's old words before its new ones, among the lines kept", () => {
    expect(drawn(skillLines(BEFORE, AFTER))).toEqual([
      "  ## Opening the ledger",
      "  Open the ledger from the Finance folder.",
      "  ## Entering an invoice",
      "  1. Pick the supplier.",
      "- 2. Enter the amount including tax.",
      "+ 2. Enter the amount before tax.",
      "  3. Keep the letter prefix.",
      "  ## When done",
      "  Save.",
    ])
  })

  it("marks lines added at the end and lines taken out", () => {
    expect(
      drawn(skillLines("One.\nTwo.\nThree.", "One.\nThree.\nFour."))
    ).toEqual(["  One.", "- Two.", "  Three.", "+ Four."])
  })

  it("compares only what lies between a shared start and end, however long they are", () => {
    const long = Array.from({ length: 20000 }, (_, index) => `Line ${index}.`)
    const lines = skillLines(
      [...long, "Old.", ...long].join("\n"),
      [...long, "New.", "More.", ...long].join("\n")
    )
    expect(lines).toHaveLength(40003)
    expect(drawn(lines.slice(19999, 20004))).toEqual([
      "  Line 19999.",
      "- Old.",
      "+ New.",
      "+ More.",
      "  Line 0.",
    ])
  })

  it("keeps a line's indent, which is part of what is saved", () => {
    expect(drawn(skillLines("- One\n  - Two", "- One\n    - Two"))).toEqual([
      "  - One",
      "-   - Two",
      "+     - Two",
    ])
  })

  it("keeps every line of both when nothing is shared", () => {
    expect(drawn(skillLines("Old.", "New."))).toEqual(["- Old.", "+ New."])
  })
})

describe("changedLines", () => {
  it("keeps a change with the line before and after it, and counts the rest", () => {
    const { shown, hidden } = changedLines(skillLines(BEFORE, AFTER))
    expect(shown.map((line) => line && line.text)).toEqual([
      "1. Pick the supplier.",
      "2. Enter the amount including tax.",
      "2. Enter the amount before tax.",
      "3. Keep the letter prefix.",
    ])
    expect(hidden).toBe(5)
  })

  it("leaves a gap between two changes that lines left out separate", () => {
    const after = AFTER.replace("Save.", "Save, then report.")
    const { shown, hidden } = changedLines(skillLines(BEFORE, after))
    expect(shown.map((line) => line && line.text)).toEqual([
      "1. Pick the supplier.",
      "2. Enter the amount including tax.",
      "2. Enter the amount before tax.",
      "3. Keep the letter prefix.",
      "## When done",
      "Save.",
      "Save, then report.",
    ])
    expect(hidden).toBe(3)
    const far = changedLines(
      skillLines("A.\nB.\nC.\nD.\nE.\nF.", "a.\nB.\nC.\nD.\nE.\nf.")
    )
    expect(far.shown.map((line) => line && line.text)).toEqual([
      "A.",
      "a.",
      "B.",
      null,
      "E.",
      "F.",
      "f.",
    ])
    expect(far.hidden).toBe(2)
  })

  it("shows nothing of instructions a change left as they were", () => {
    expect(changedLines(skillLines(BEFORE, BEFORE))).toEqual({
      shown: [],
      hidden: 8,
    })
  })
})

describe("the page's list", () => {
  const skill: Skill = {
    name: "invoice-entry",
    description: "Entering invoices.",
    os: null,
    off: false,
    instructions: "Open the ledger.",
  }
  const proposal: Proposal = {
    id: "p1",
    name: "ticket-callback",
    description: "Calling back.",
    os: null,
    instructions: "Call.",
    was: null,
    before: null,
    thread: "t1",
    call: "c1",
    created: 1,
    decision: null,
    changed: false,
  }
  it("shows an answer and a deletion at once, though the list does not load after them", async ({
    onTestFinished,
  }) => {
    let down = false
    const sent = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (path, init) => {
        const method = init?.method ?? "GET"
        if (method === "GET")
          return down
            ? Response.json({ error: "down" }, { status: 502 })
            : Response.json({ skills: [skill], proposals: [proposal] })
        if (method === "POST")
          return Response.json({ id: "p1", decision: "saved" })
        return Response.json({ deleted: String(path) })
      })
    onTestFinished(() => sent.mockRestore())
    await loadSkills()
    down = true

    await decideSkill("p1", "saved")
    await deleteSkill("invoice-entry")

    const current = useSkills()
    expect(current.proposals.map((each) => each.decision)).toEqual(["saved"])
    expect(current.skills).toEqual([])
    expect(current.failed).toBe(true)
  })
})
