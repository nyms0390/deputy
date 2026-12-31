import { beforeEach, describe, expect, it, vi } from "vitest"

import { noticeAllowed, showAllowed } from "@/components/composer/allow-notice"
import type { AllowEntry } from "@/lib/api"
import { en } from "@/locales/en"

type Notice = { text: string; action?: string; onAction?: () => Promise<void> }
const page = vi.hoisted(() => ({
  entries: [] as unknown[],
  removed: [] as string[],
  notices: [] as unknown[],
  errors: [] as string[],
}))
vi.mock("@/lib/i18n", async () => {
  const { en } = await import("@/locales/en")
  return { t: () => en, useT: () => en, locale: () => "en" }
})
vi.mock("@/components/notice", () => ({
  notify: (notice: unknown) => page.notices.push(notice),
  showError: (text: string) => page.errors.push(text),
}))
vi.mock("@/lib/api", () => ({
  api: { allowed: async () => ({ entries: page.entries }) },
}))
vi.mock("@/lib/allow-lists", () => ({
  removeAllowed: async (saved: { id: string }) => {
    if (saved.id === "gone") throw new Error("no such entry")
    page.removed.push(saved.id)
  },
}))

const CLICK = {
  kind: "click",
  program: "chrome.exe",
  window: "Order form",
  role: "button",
  name: "Submit",
}
const saved = (
  id: string,
  project: string | null = null,
  added = 1
): AllowEntry => ({
  id,
  list: "allow",
  project,
  entry: CLICK,
  added,
})
const last = () => page.notices.at(-1) as Notice
const say = en.composer.approval

describe("the notice after an always answer", () => {
  beforeEach(() => {
    Object.assign(page, { entries: [], removed: [], notices: [], errors: [] })
  })

  it("offers Undo for the entry the answer added, and Undo removes that id and no other", async () => {
    // The same entry was in the user's list and in another project's before; the answer added the third.
    page.entries = [
      saved("mine"),
      saved("theirs", "p2", 9),
      saved("added", "p1", 5),
    ]
    await noticeAllowed("project", CLICK, new Set(["mine", "theirs"]), 1, 0)
    expect(last().text).toBe(say.saved.project)
    expect(last().action).toBe(say.undo)
    await last().onAction!()
    expect(page.removed).toEqual(["added"])
  })

  it("offers no Undo and says the entry was already on the list when the answer added nothing", async () => {
    page.entries = [saved("mine"), saved("theirs", "p2")]
    await noticeAllowed("user", CLICK, new Set(["mine", "theirs"]), 2, 0)
    expect(last().text).toBe(say.already.user)
    expect(last().action).toBeUndefined()
    expect(last().onAction).toBeUndefined()
    expect(page.removed).toEqual([])
  })

  it("offers no Undo when what the lists held before the answer is not known", async () => {
    page.entries = [saved("mine")]
    await noticeAllowed("user", CLICK, null, 1, 0)
    expect(last().text).toBe(say.saved.user)
    expect(last().onAction).toBeUndefined()
  })

  it("tells who showed it once the entry is taken back, and says so when it could not be", async () => {
    let undone = 0
    showAllowed("user", saved("added"), false, () => undone++)
    await last().onAction!()
    expect(page.removed).toEqual(["added"])
    expect(undone).toBe(1)
    showAllowed("user", saved("gone"), false, () => undone++)
    await last().onAction!()
    expect(undone).toBe(1)
    expect(page.errors).toEqual([say.undoFailed])
  })
})
