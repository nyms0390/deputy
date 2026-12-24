import { createElement } from "react"
import { renderToString } from "react-dom/server"
import { afterEach, beforeEach, expect, it, vi } from "vitest"

import { useConversationActions } from "@/hooks/use-conversation-actions"
import { openRun, runFromHash } from "@/lib/route"
import { en } from "@/locales/en"

vi.mock("@/lib/i18n", () => ({ useT: () => en, t: () => en }))
vi.mock("@/lib/choices", () => ({ currentChoices: () => ({}) }))

beforeEach(() => {
  const address = new URL("http://localhost/") // sets its hash as a browser's location does
  vi.stubGlobal("window", { location: address })
  vi.stubGlobal("fetch", async () => Response.json({}))
})
afterEach(() => vi.unstubAllGlobals())

/** The actions as the page has them with `thread` open. */
function actionsWith(thread: string) {
  let actions: ReturnType<typeof useConversationActions> | undefined
  function Page() {
    actions = useConversationActions({
      thread,
      project: null,
      status: null,
      shown: null,
      liveOpen: false,
      open: openRun,
      showLive: () => {},
      refreshStatus: () => {},
      confirmControl: () => {},
      refreshConversations: async () => {},
    })
    return null
  }
  renderToString(createElement(Page))
  return actions!
}

// A deleted conversation is erased only once its undo notice closes, seconds after the page left it.
it.each([
  ["stays on a conversation opened since", "new", "new"],
  ["leaves the deleted conversation if it was opened again", "old", null],
])("%s", async (_, openNow, after) => {
  openRun("old")
  const { remove } = actionsWith("old")
  openRun(openNow)
  expect(await remove("old")).toBe(true)
  expect(runFromHash()).toBe(after)
})
