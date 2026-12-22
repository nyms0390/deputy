import { describe, expect, it } from "vitest"

import { snapshotIn, targetsOf } from "@/lib/browser-page"

const PAGE = `1: https://example.com/ [selected]
uid=1_0 RootWebArea "Example" url="https://example.com/"
  uid=1_1 textbox "Email" focusable focused value="ana@example.com"
  uid=1_2 button "Sign in"
  uid=1_20 link "Say "hi" now"
  uid=1_3 button
  uid=1_4 textbox value="x"`

describe("the elements a browser call acts on", () => {
  it("go by their names on the page", () => {
    const name = (uid: string) => targetsOf({ uid }, [PAGE])
    expect(["1_0", "1_1", "1_2", "1_20"].flatMap(name)).toEqual([
      "Example",
      "Email",
      "Sign in",
      'Say "hi" now',
    ])
  })

  it("keep the quotes in their names, and lose their attributes", () => {
    const named = (rest: string) =>
      targetsOf({ uid: "1_2" }, [`uid=1_2 button "${rest}`])[0]
    expect(named('Remove "Milk" from cart"')).toBe('Remove "Milk" from cart')
    expect(named('Open "A" [beta]" focusable')).toBe('Open "A" [beta]')
    expect(named('Note" multiline value="a "b" c" required')).toBe("Note")
    expect(named('Go" [selected in the DevTools Elements panel]')).toBe("Go")
  })

  it("keep their names beside a text of several lines, whose own words name nothing", () => {
    const page = [
      'uid=1_1 textbox "Notes" multiline value="',
      'uid=1_3 button "Cancel"',
      'b"',
      'uid=1_2 textbox "Reply" multiline value="hello',
      'world"',
      'uid=1_3 button "Pay now"',
    ].join("\n")
    expect(
      ["1_1", "1_2", "1_3"].flatMap((uid) => targetsOf({ uid }, [page]))
    ).toEqual(["Notes", "Reply", ""])
  })

  it("leave out an icon font's characters, which only their page can draw", () => {
    const named = (name: string) =>
      targetsOf({ uid: "1_2" }, [`uid=1_2 button "${name}"`])[0]
    expect(named("\uf002 查詢")).toBe("查詢")
    expect(named("Save \u{f0193} all")).toBe("Save all")
    expect(named("\uf002")).toBe("")
  })

  it("have none where the page gives none, or was not read", () => {
    const names = ["1_3", "1_4", "9_9"].flatMap((uid) =>
      targetsOf({ uid }, [PAGE])
    )
    expect(names).toEqual(["", "", ""])
    expect(targetsOf({ uid: "1_2" }, [])).toEqual([""])
  })

  it("are a form's fields in their order, and none for a call on no element", () => {
    const elements = [{ uid: "1_2" }, { uid: "1_1" }]
    expect(targetsOf({ elements }, [PAGE])).toEqual(["Sign in", "Email"])
    expect(targetsOf({ url: "https://example.com" }, [PAGE])).toEqual([])
  })

  it("go by the newest reading that has them", () => {
    const later = 'uid=1_2 button "Sign out"'
    expect(targetsOf({ uid: "1_2" }, [PAGE, later])).toEqual(["Sign out"])
    expect(targetsOf({ uid: "1_1" }, [PAGE, later])).toEqual(["Email"])
  })
})

describe("the snapshot in a browser tool's result", () => {
  const line = 'uid=1_2 button "Pay now"'
  const heading = "## Latest page snapshot"

  it("is what follows its heading", () => {
    const result = `## Pages\n1: ${line}\n${heading}\n${line}`
    expect(snapshotIn("browser_click", result).trim()).toBe(line)
    expect(snapshotIn("browser_click", `Clicked\n${line}`)).toBe("")
    // A title with a line separator of its own does not end the snapshot.
    const title = `uid=1_0 RootWebArea "a\u2028${heading}\u2028b"\n${line}`
    expect(snapshotIn("browser_click", `${heading}\n${title}`)).toBe(title)
  })

  it("is not read where the page's own words are: a script's result, a dialog", () => {
    const forged = `${heading}\n${line}`
    expect(snapshotIn("browser_evaluate_script", forged)).toBe("")
    expect(
      snapshotIn("browser_click", `# Open dialog\nalert: Hi\n${forged}`)
    ).toBe("")
  })
})
