import { createElement } from "react"
import { renderToString } from "react-dom/server"
import { afterEach, beforeEach, expect, it, vi } from "vitest"

import { notify } from "@/components/notice"
import { useSharedGone } from "@/hooks/use-shared-gone"
import type { SavedComputer } from "@/lib/api"
import { en } from "@/locales/en"

// Rendered on no page, a component's effects would not run: here they run as it renders.
vi.mock("react", async (original) => ({
  ...(await original<typeof import("react")>()),
  useEffect: (effect: () => void) => effect(),
}))
vi.mock("@/lib/i18n", () => ({ useT: () => en }))
vi.mock("@/components/notice", () => ({ notify: vi.fn() }))

beforeEach(() => {
  const kept = new Map<string, string>()
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => kept.get(key) ?? null,
    setItem: (key: string, value: string) => kept.set(key, value),
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.mocked(notify).mockClear()
})

const lab = { id: "lab", name: "Lab" } as SavedComputer
const shared = { ...lab, theirs: true }

/** What the page says as it opens for `user`, whose computers are `saved`. */
function said(user: string, saved: SavedComputer[]) {
  vi.mocked(notify).mockClear()
  function Page() {
    useSharedGone(saved, user)
    return null
  }
  renderToString(createElement(Page))
  return vi.mocked(notify).mock.calls.map(([{ text }]) => text)
}

it("says once that a computer shared with the user is gone", () => {
  expect(said("bob", [shared])).toEqual([])
  expect(said("bob", [])).toEqual([en.settings.computer.sharedGone("Lab")])
  expect(said("bob", [])).toEqual([])
})

it("does not take another user of the same browser for a computer gone", () => {
  expect(said("bob", [shared])).toEqual([])
  expect(said("alice", [lab])).toEqual([]) // hers: shared with bob, not with her
  expect(said("bob", [])).toEqual([en.settings.computer.sharedGone("Lab")])
})
