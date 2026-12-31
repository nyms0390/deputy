import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"

import { Permissions } from "@/components/settings/permissions"
import type { Status } from "@/lib/api"
import { en } from "@/locales/en"
import { zhHant } from "@/locales/zh-Hant"

const shown = vi.hoisted(() => ({ say: null as unknown }))
vi.mock("@/lib/i18n", () => ({
  useT: () => shown.say,
  t: () => shown.say,
  locale: () => "en",
}))
// The lists come from the server: here, one entry in each of the user's two, one of a project and one of the deployment.
vi.mock("@/lib/allow-lists", async (original) => {
  const saved = (
    id: string,
    list: string,
    site: string,
    project: string | null = null
  ) => ({
    id,
    list,
    project,
    added: 0,
    entry: { kind: "site", site },
  })
  return {
    ...(await original<typeof import("@/lib/allow-lists")>()),
    loadAllowed: async () => {},
    useAllowLists: () => ({
      entries: [
        saved("e1", "allow", "https://intranet.example"),
        saved("e2", "ask", "https://pay.example"),
        saved("e3", "allow", "https://orders.example", "p1"),
      ],
      deployment: [{ kind: "copy", folder: "C:\\Shared" }],
      failed: false,
    }),
  }
})
// The stored choices need a browser.
vi.mock("@/lib/choices", () => ({
  setApprovals: () => {},
  setCommands: () => {},
  setWebSearch: () => {},
  useChoices: () => ({ approvals: "ask", commands: false, web_search: true }),
}))

it("offers the choice of commands with no computer connected, and before the runtime answers", () => {
  shown.say = en
  const none = { desktops: [], running: [], web_search: false } as unknown
  for (const status of [none as Status, null]) {
    const page = renderToStaticMarkup(
      createElement(Permissions, { status, offline: status === null })
    )
    expect(page).toContain(en.settings.runCommands.label)
  }
})

it.each([
  ["en", en],
  ["zh-Hant", zhHant],
] as const)(
  "offers being asked or a report, not two ways of being asked, then both lists with their entries (%s)",
  (_, locale) => {
    shown.say = locale
    const page = renderToStaticMarkup(
      createElement(Permissions, { status: null, offline: true })
    )
    const { approvalModes, approvals, allow } = locale.settings
    const words = [
      approvals,
      approvalModes.ask.label,
      approvalModes.report.label,
      allow.title,
      allow.line.site("intranet.example"),
      allow.askTitle,
      allow.line.site("pay.example"),
      allow.deployment(1),
    ]
    // Each after the one before it, in the order a person reads the page.
    let from = 0
    for (const each of words) {
      const at = page.indexOf(each, from)
      expect(at, each).toBeGreaterThanOrEqual(0)
      from = at + each.length
    }
    expect(page.match(/role="radio"/g)).toHaveLength(2)
    expect(Object.keys(approvalModes)).toEqual(["ask", "report"])
    // The project's entry is not among the user's own.
    expect(page).not.toContain("orders.example")
    expect(page.match(/data-entry/g)).toHaveLength(2)
  }
)
