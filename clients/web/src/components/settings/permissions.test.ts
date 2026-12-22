import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"

import { Permissions } from "@/components/settings/permissions"
import type { Status } from "@/lib/api"
import { en } from "@/locales/en"

vi.mock("@/lib/i18n", () => ({ useT: () => en }))
// The stored choices need a browser.
vi.mock("@/lib/choices", () => ({
  setApprovals: () => {},
  setCommands: () => {},
  setWebSearch: () => {},
  useChoices: () => ({ approvals: "ask", commands: false, web_search: true }),
}))

it("offers the choice of commands with no computer connected, and before the runtime answers", () => {
  const none = { desktops: [], running: [], web_search: false } as unknown
  for (const status of [none as Status, null]) {
    const page = renderToStaticMarkup(
      createElement(Permissions, { status, offline: status === null })
    )
    expect(page).toContain(en.settings.runCommands.label)
  }
})
