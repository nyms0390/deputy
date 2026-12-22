// What a browser step's elements are called. The agent's browser tools name an element by the id the page's snapshot
// gave it (`uid=2_4 button "Sign in"`), which says nothing to whoever reads the step; the name is on the snapshot's line.

type Args = Record<string, unknown>

// An element's line: its id, its role, then its name if it has one, then its attributes. The name's own quotes are not
// marked, so it ends at the first quote whose rest of the line reads as attributes: bare words, then key="value"s, the
// last of which goes on to the next line where it is a text of several.
const NAME =
  /^uid=\S+(?: [^\s"]+)? "(.*?)"(?: [a-z]\w*)*(?: [a-z]\w*=".*)?(?: \[selected in the DevTools Elements panel\])?$/s

/**
 * The page's snapshot in what a browser tool returned, or "" for none. The page itself writes what a script returns and
 * what its dialog says, and could write an element's line there: neither result is read.
 */
export function snapshotIn(tool: string, result: string): string {
  if (!tool.startsWith("browser_") || tool === "browser_evaluate_script")
    return ""
  const text = `\n${result}`
  if (text.includes("\n# Open dialog\n")) return ""
  return text.split("\n## Latest page snapshot\n")[1] ?? ""
}

/**
 * The names of the elements a browser call acts on, in its order, "" for one without a name or not seen. `pages`: the
 * snapshots the agent had before the call, oldest first. An id stays its element's, so its latest line has its name now.
 */
export function targetsOf(args: Args, pages: string[]): string[] {
  const elements = Array.isArray(args.elements)
    ? (args.elements as (Args | null)[])
    : [args]
  return elements.flatMap((element) =>
    typeof element?.uid === "string" ? [elementName(element.uid, pages)] : []
  )
}

// A name without the characters an icon font draws on its page (private use): here they would be empty boxes.
const drawn = (name: string) =>
  name
    .replace(/\p{Co}/gu, "")
    .replace(/\s+/g, " ")
    .trim()

// A text area's words can look like an element's line, in the snapshot as they are: an id with two lines has no sure name.
function elementName(uid: string, pages: string[]): string {
  const start = `uid=${uid} `
  for (const page of pages.toReversed()) {
    const lines = page
      .split("\n")
      .map((each) => each.trim())
      .filter((each) => each.startsWith(start))
    if (lines.length > 0)
      return lines.length === 1 ? drawn(NAME.exec(lines[0])?.[1] ?? "") : ""
  }
  return ""
}
