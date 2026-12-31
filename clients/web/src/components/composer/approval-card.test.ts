import { createElement } from "react"
import { renderToString } from "react-dom/server"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { StepDetail } from "@/components/composer/approval-card"
import { QuestionRow } from "@/components/composer/question-row"
import type { Approval } from "@/lib/api"
import { cardLines } from "@/lib/approval-card"
import { en } from "@/locales/en"
import { zhHant } from "@/locales/zh-Hant"

const shown = vi.hoisted(() => ({ say: null as unknown }))
vi.mock("@/lib/i18n", () => ({ useT: () => shown.say, t: () => shown.say }))

const FOLDER = String.raw`C:\work\out`
const file = (name: string, older: boolean) => ({
  path: `${FOLDER}\\${name}`,
  older,
  named: false,
})
const DELETE: Approval = {
  id: "a1",
  run: "r1",
  tool: "run_command",
  consequence: `Delete 3 files in “${FOLDER}”`,
  screenshot: null,
  since: 0,
  decision: null,
  why: "The runtime's reason.",
  text: String.raw`Remove-Item .\export-*.csv`,
  entry: { kind: "command", names: ["Remove-Item"], folder: FOLDER },
  keeps: ["user"],
  files: {
    listed: true,
    count: 3,
    files: [
      file("export-12.csv", false),
      file("export-10.csv", true),
      file("export-11.csv", true),
    ],
  },
}
/** The words a person reads, in order, without the markup between them. */
const words = (html: string) =>
  html
    .replace(/<!-- -->/g, "")
    .replace(/<[^>]+>/g, "\n")
    .replace(/&quot;/g, '"')
    .replace(/&amp;/g, "&")
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "")
const detail = (approval: Approval, granting = false) =>
  words(renderToString(createElement(StepDetail, { approval, granting })))

describe.each([
  ["en", en],
  ["zh-Hant", zhHant],
] as const)("the approval card (%s)", (_, locale) => {
  const say = locale.composer.approval
  beforeEach(() => {
    shown.say = locale
  })

  it("puts the sentence in plain words first and what code read of the step under it", () => {
    const { sentence, fact } = cardLines(DELETE, say)
    const html = renderToString(
      createElement(QuestionRow, {
        question: sentence,
        asked: { question: sentence, detail: fact, shot: null },
        moving: false,
        onMoved: () => {},
        onView: () => {},
      })
    )
    expect(words(html)).toEqual([sentence, fact])
    expect(html.indexOf('data-card="sentence"')).toBeLessThan(
      html.indexOf('data-card="fact"')
    )
    expect(sentence).toBe(say.olderFiles(2, 3))
  })

  it("lists every file by name, the older ones first, then the ones the task made, and the command they were listed for", () => {
    expect(detail(DELETE)).toEqual([
      say.files.older(2),
      "export-10.csv",
      "export-11.csv",
      say.files.made(1),
      "export-12.csv",
      say.files.listedFor,
      String.raw`Remove-Item .\export-*.csv`,
    ])
  })

  it("folds the files the task made under a long list, and says how many files it was not sent by name", () => {
    const older = Array.from({ length: 9 }, (_, n) =>
      file(`old-${n}.pdf`, true)
    )
    const long = {
      ...DELETE,
      text: undefined,
      files: {
        listed: true,
        count: 30,
        files: [...older, file("new.csv", false)],
      },
    }
    const lines = detail(long)
    expect(lines).toEqual([
      // Counted among the files sent by name only: the rest may be of either kind, so neither head reads as a total.
      say.files.olderAtLeast(9),
      ...older.map((_, n) => `old-${n}.pdf`),
      say.files.madeAtLeast(1),
      say.files.more(20),
    ])
    expect(lines).not.toContain("new.csv")
  })

  it("shows the command as written when its files could not be listed", () => {
    const text = String.raw`Remove-Item "$env:USERPROFILE\Downloads\$name*" -Recurse`
    const unlisted = {
      ...DELETE,
      text,
      entry: null,
      files: { listed: false, count: null, files: [] },
    }
    expect(detail(unlisted)).toEqual([text])
    expect(detail(unlisted, true)).toEqual([text]) // and no entry, whatever is pressed
  })

  it("shows the entry an always answer would save, field by field, before it is saved", () => {
    expect(detail(DELETE, true)).toEqual([
      say.entry.title,
      say.entry.commands(1),
      "Remove-Item",
      say.entry.runIn,
      FOLDER,
      say.entry.commandNote(1),
    ])
  })
})
