import { afterEach, describe, expect, it, vi } from "vitest"

import {
  entryLine,
  entryOf,
  entryProblem,
  entryUnder,
  listed,
} from "@/lib/allow-lists"
import type { AllowEntry } from "@/lib/api"
import { en } from "@/locales/en"
import { zhHant } from "@/locales/zh-Hant"

const FOLDER = String.raw`C:\work\reports`
const CLICK = {
  kind: "click",
  program: "chrome.exe",
  window: "Order form",
  role: "button",
  name: "Submit",
}
const COMMAND = {
  kind: "command",
  names: ["Get-ChildItem", "Copy-Item"],
  folder: FOLDER,
}

describe.each([
  ["en", en.settings.allow],
  ["zh-Hant", zhHant.settings.allow],
] as const)("an entry's row (%s)", (_, say) => {
  it("says the entry in the sentence its approval card showed", () => {
    expect(entryLine(CLICK, say)).toBe(
      say.line.click("button", "Submit", "Order form")
    )
    expect(entryLine(COMMAND, say)).toBe(
      say.line.command("Get-ChildItem, Copy-Item", FOLDER)
    )
    expect(entryLine({ kind: "site", site: "https://pay.example" }, say)).toBe(
      say.line.site("pay.example")
    )
    // A site reached without encryption keeps its scheme: it is another site.
    expect(
      entryLine({ kind: "site", site: "http://pay.example:8080" }, say)
    ).toContain("http://pay.example:8080")
    expect(entryLine({ kind: "copy", folder: FOLDER }, say)).toBe(
      say.line.copy(FOLDER)
    )
    for (const line of [entryLine(CLICK, say), entryLine(COMMAND, say)])
      expect(line).toMatch(/Submit|Copy-Item/)
  })

  it("says under it how much it covers and when it was added", () => {
    expect(entryUnder(CLICK, "3 days ago", say)).toBe(
      `chrome.exe · ${say.added("3 days ago")}`
    )
    expect(entryUnder(COMMAND, null, say)).toBe(say.under.command)
    expect(
      entryUnder({ kind: "site", site: "https://x.example" }, null, say)
    ).toBe(say.under.site)
    expect(entryUnder({ kind: "copy", folder: FOLDER }, null, say)).toBe(
      say.under.copy
    )
  })
})

describe("the form that adds an entry", () => {
  it("makes a command's entry from names split at commas, and nothing while a field is empty", () => {
    expect(
      entryOf("command", {
        names: " Get-ChildItem , Copy-Item,",
        folder: ` ${FOLDER} `,
      })
    ).toEqual(COMMAND)
    expect(entryOf("command", { names: " , ", folder: FOLDER })).toBeNull()
    expect(entryOf("command", { names: "Get-Date" })).toBeNull()
  })

  it("asks every field of a click, and one of a site or a copy", () => {
    const fields = {
      program: "chrome.exe",
      window: "Order form",
      role: "button",
      name: "Submit",
    }
    expect(entryOf("click", fields)).toEqual(CLICK)
    expect(entryOf("click", { ...fields, name: "  " })).toBeNull()
    expect(entryOf("site", { site: "https://pay.example" })).toEqual({
      kind: "site",
      site: "https://pay.example",
    })
    expect(entryOf("copy", { folder: FOLDER, names: "left over" })).toEqual({
      kind: "copy",
      folder: FOLDER,
    })
  })
})

it("lists the user's own entries apart from a project's, the latest first", () => {
  const saved = (id: string, more: Partial<AllowEntry>): AllowEntry => ({
    id,
    list: "allow",
    project: null,
    entry: CLICK,
    added: 1,
    ...more,
  })
  const entries = [
    saved("old", { added: 1 }),
    saved("ask", { list: "ask", added: 2 }),
    saved("project", { project: "p1", added: 3 }),
    saved("new", { added: 4 }),
  ]
  expect(listed(entries, "allow").map((each) => each.id)).toEqual([
    "new",
    "old",
  ])
  expect(listed(entries, "ask").map((each) => each.id)).toEqual(["ask"])
  expect(listed(entries, "allow", "p1").map((each) => each.id)).toEqual([
    "project",
  ])
  expect(listed(entries, "allow", "p2")).toEqual([])
})

describe("the approval mode the page keeps", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.resetModules()
  })
  const choicesWith = async (stored: string | null) => {
    const kept = new Map<string, string>(stored ? [["approvals", stored]] : [])
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => kept.get(key) ?? null,
      setItem: (key: string, value: string) => void kept.set(key, value),
      removeItem: (key: string) => void kept.delete(key),
    })
    vi.stubGlobal("addEventListener", () => {})
    vi.resetModules()
    return { choices: await import("@/lib/choices"), kept }
  }

  it("reads an earlier page's auto review as being asked, and keeps the report mode", async () => {
    expect((await choicesWith("auto")).choices.currentChoices().approvals).toBe(
      "ask"
    )
    expect((await choicesWith(null)).choices.currentChoices().approvals).toBe(
      "ask"
    )
    expect(
      (await choicesWith("report")).choices.currentChoices().approvals
    ).toBe("report")
  })

  it("sends the mode chosen with the next message, and remembers it", async () => {
    const { choices, kept } = await choicesWith(null)
    choices.setApprovals("report")
    expect(choices.currentChoices().approvals).toBe("report")
    expect(kept.get("approvals")).toBe("report")
    choices.setApprovals("ask")
    expect(choices.currentChoices().approvals).toBe("ask")
    expect(kept.has("approvals")).toBe(false)
  })
})

describe("a site typed into the form", () => {
  it("is saved as the one address the runtime compares, however it was typed", () => {
    for (const typed of [
      "pay.example",
      "https://pay.example",
      "https://pay.example/",
      "  HTTPS://Pay.Example/checkout?step=2#top ",
      "pay.example/checkout",
    ])
      expect(entryOf("site", { site: typed })).toEqual({
        kind: "site",
        site: "https://pay.example",
      })
    expect(entryOf("site", { site: "http://intranet.example:8080/x" })).toEqual(
      {
        kind: "site",
        site: "http://intranet.example:8080",
      }
    )
  })

  it("is refused when it is no address, and the form says which field keeps it from being saved", () => {
    for (const typed of [
      "the pay site",
      "ftp://files.example",
      "file:///C:/x",
      "https://",
    ])
      expect(entryProblem("site", { site: typed })).toEqual({
        field: "site",
        problem: "site",
      })
    expect(entryOf("site", { site: "the pay site" })).toBeNull()
    expect(entryProblem("site", { site: " " })).toEqual({
      field: "site",
      problem: "missing",
    })
    expect(entryProblem("command", { names: "Get-Date", folder: "" })).toEqual({
      field: "folder",
      problem: "missing",
    })
    expect(entryProblem("command", { names: " , ", folder: "C:\\x" })).toEqual({
      field: "names",
      problem: "missing",
    })
    expect(
      entryProblem("command", { names: "Get-Date", folder: "C:\\x" })
    ).toBeNull()
  })

  it.each([
    ["en", en.settings.allow],
    ["zh-Hant", zhHant.settings.allow],
  ] as const)(
    "reads differently in its row when it was kept in a spelling that matches nothing (%s)",
    (_, say) => {
      const live = { kind: "site", site: "https://pay.example" }
      const plain = { kind: "site", site: "http://pay.example" }
      const dead = { kind: "site", site: "pay.example" }
      expect(entryUnder(live, null, say)).toBe(say.under.site)
      expect(entryUnder(dead, null, say)).toBe(say.under.siteDead)
      expect(
        entryUnder({ kind: "site", site: "https://pay.example/" }, null, say)
      ).toBe(say.under.siteDead)
      // The scheme shows where it is not the usual one.
      expect(entryLine(live, say)).not.toContain("https://")
      expect(entryLine(plain, say)).toContain("http://pay.example")
    }
  )
})
