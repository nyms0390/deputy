import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it, vi } from "vitest"

import { UnattendedReport } from "@/components/conversation/unattended-report"
import { ALWAYS_ASK } from "@/lib/approval-card"
import { tally, type HeldStep } from "@/lib/unattended"
import { en } from "@/locales/en"
import { zhHant } from "@/locales/zh-Hant"

const shown = vi.hoisted(() => ({ say: null as unknown }))
vi.mock("@/lib/i18n", () => ({ useT: () => shown.say, t: () => shown.say }))

const HELD: HeldStep[] = [
  {
    key: "c1:0",
    what: "Click on button “Submit” in “Order form”",
    why: "It sends the order to the supplier.",
    reviewed: true,
    entry: {
      kind: "click",
      program: "chrome.exe",
      window: "Order form",
      role: "button",
      name: "Submit",
    },
    files: null,
  },
  {
    key: "c2:0",
    what: "Press Delete",
    why: "It is on the always-ask list.",
    reviewed: false,
    entry: null,
    files: null,
  },
]
const COUNTS = tally({ steps: { safe: 31, review: 3, held: 2 } })
const text = (markup: string) => markup.replace(/<[^>]+>/g, " ")

describe("the report of a run nobody watched", () => {
  it.each([
    [
      "en",
      en,
      "2 steps were not run",
      "Nobody was watching",
      "Always allow…",
      "34 steps ran, none seen by a person",
    ],
    [
      "zh-Hant",
      zhHant,
      "有 2 個步驟沒有執行",
      "沒有人在場",
      "一律允許…",
      "執行了 34 個步驟，沒有人看過",
    ],
  ] as const)(
    "says how many steps were not run, each with its reason, and how many ran unseen (%s)",
    (_, say, title, nobody, always, ran) => {
      shown.say = say
      const markup = renderToStaticMarkup(
        createElement(UnattendedReport, { held: HELD, counts: COUNTS })
      )
      const read = text(markup)
      for (const words of [
        title,
        nobody,
        HELD[0].what,
        say.run.unattended.reviewed(HELD[0].why),
        HELD[1].what,
        HELD[1].why,
        ran,
      ])
        expect(read).toContain(words)
      // Only a step with an entry to keep can be allowed from here on.
      expect(read.split(always)).toHaveLength(2)
      // How each was settled stays folded until asked for.
      expect(markup).not.toContain("data-counts")
    }
  )

  it("offers no lasting answer for a step the always-ask list held, and saves nothing before the entry is shown", () => {
    shown.say = en
    const asked = { ...HELD[0], reviewed: false, why: ALWAYS_ASK }
    const markup = renderToStaticMarkup(
      createElement(UnattendedReport, { held: [asked], counts: null })
    )
    expect(text(markup)).not.toContain("Always allow…")
    // With an entry, the button is all there is until it is pressed: no list to save to at one click.
    const offered = renderToStaticMarkup(
      createElement(UnattendedReport, { held: [HELD[0]], counts: null })
    )
    expect(text(offered)).toContain("Always allow…")
    expect(offered).not.toContain("menu")
  })

  it("is the line of counts alone when every step ran, and nothing when there is nothing to tell", () => {
    shown.say = en
    const ran = renderToStaticMarkup(
      createElement(UnattendedReport, { held: [], counts: COUNTS })
    )
    expect(text(ran)).toContain("34 steps ran")
    expect(text(ran)).not.toContain("not run")
    expect(
      renderToStaticMarkup(
        createElement(UnattendedReport, { held: [], counts: null })
      )
    ).toBe("")
  })
})
