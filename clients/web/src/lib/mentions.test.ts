import { describe, expect, it } from "vitest"

import {
  findNames,
  mentioned,
  PICKED,
  PICKED_END,
  pieces,
  plainMentions,
} from "@/lib/mentions"

const computers = [
  { id: "linux", name: "Linux" },
  { id: "lab1", name: "Linux 一號" },
  { id: "office", name: "辦公室電腦" },
]
const names = computers.map((each) => each.name)

describe("findNames", () => {
  it("finds each @ and whole name, spaces too, the longest that fits", () => {
    const text = "在 @Linux 一號 和 @Linux 上"
    expect(
      findNames(text, names).map(({ start, end }) => text.slice(start, end))
    ).toEqual(["@Linux 一號", "@Linux"])
  })

  it("finds none in a word, an address or a longer name", () => {
    expect(findNames("team1@Linux, @Linux2 or Linux", names)).toEqual([])
    expect(
      findNames("@辦公室電腦打開", names).map((each) => each.name)
    ).toEqual(["辦公室電腦"])
  })

  it("finds a computer picked into the composer by how it is written there", () => {
    const text = `在 ${PICKED}Linux 一號 和 @Linux`
    expect(findNames(text, names, PICKED).map((each) => each.name)).toEqual([
      "Linux 一號",
    ])
  })
})

describe("pieces", () => {
  it("cuts the text at each named computer", () => {
    const text = "在 @Linux 上"
    expect(pieces(text, findNames(text, names))).toEqual([
      { text: "在 " },
      { text: "@Linux", name: "Linux" },
      { text: " 上" },
    ])
  })
})

describe("mentioned", () => {
  it("names each computer by @ and its whole name", () => {
    expect(mentioned("在 @Linux 一號 打開終端機", computers)).toEqual(["lab1"])
    expect(mentioned("@辦公室電腦 和 @Linux 都開瀏覽器", computers)).toEqual([
      "linux",
      "office",
    ])
    expect(
      mentioned("open Linux and email someone@辦公室電腦", computers)
    ).toEqual([])
  })
})

describe("a picked computer", () => {
  const computers = [
    { id: "a", name: "Linux" },
    { id: "b", name: "Linux 2" },
  ]

  it("stays the one picked when typing goes on after it", () => {
    const text = `在 ${PICKED}Linux${PICKED_END}2 上`
    expect(mentioned(text, computers)).toEqual(["a"])
    expect(plainMentions(text)).toBe("在 @Linux 2 上")
  })

  it("counts with one typed after an @", () => {
    expect(
      mentioned(`${PICKED}Linux${PICKED_END}和 @Linux 2`, computers)
    ).toEqual(["a", "b"])
  })
})
