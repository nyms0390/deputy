import { createContext } from "react"

/** The saved computers' names and ids, for a message to mark where it names one (UserMessage). */
export const ComputerNames = createContext<{ name: string; id: string }[]>([])

/** How the composer writes a computer picked from its @ list, before the name: the @ and two en spaces, room for the
 * computer's icon (20 wide) and a gap before the name. A sent message has a plain @ in its place (plainMentions). */
export const PICKED = "@  "
/** Ends a picked computer's name, as wide as a space, where a plain space would let what is typed next run into it:
 * picked "Linux" then "2" stays Linux, not a computer named "Linux 2". */
export const PICKED_END = "\u00a0"

/** The text as it is sent: each computer picked into it named by a plain @. */
export const plainMentions = (text: string) =>
  text.replaceAll(PICKED, "@").replaceAll(PICKED_END, " ")

/** A computer named in a text: where its `lead` (an @, or PICKED) starts, where its name ends, and the name. */
export type Named = { start: number; end: number; name: string }

/** Where `text` names one of `names`: `lead` then the whole name, with no letter or digit just before or after (an email
 * address, or a longer name, names none). Of names that start alike, the longest that fits, so "@Linux 一號" is not
 * also "@Linux". With `end`, the name runs to it exactly, and the match takes it in. */
export function findNames(
  text: string,
  names: string[],
  lead = "@",
  end = ""
): Named[] {
  const longest = [...new Set(names.filter(Boolean))].sort(
    (a, b) => b.length - a.length
  )
  if (longest.length === 0) return []
  const quoted = (words: string) => words.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
  const pattern = new RegExp(
    `(?<![A-Za-z0-9_])${quoted(lead)}(${longest.map(quoted).join("|")})${end ? quoted(end) : "(?![A-Za-z0-9_])"}`,
    "g"
  )
  return [...text.matchAll(pattern)].map((found) => ({
    start: found.index,
    end: found.index + found[0].length,
    name: found[1],
  }))
}

/** `text` in pieces, in order: as written, and each named computer with its name. */
export function pieces(
  text: string,
  named: Named[]
): { text: string; name?: string }[] {
  const all: { text: string; name?: string }[] = []
  let at = 0
  for (const { start, end, name } of named) {
    if (start > at) all.push({ text: text.slice(at, start) })
    all.push({ text: text.slice(start, end), name })
    at = end
  }
  if (at < text.length) all.push({ text: text.slice(at) })
  return all
}

/** The ids of the saved computers a message names: each picked from the @ list, as picked, and each typed after an @.
 * `text` as the composer holds it, picked ones still marked. */
export function mentioned(
  text: string,
  computers: { id: string; name: string }[]
): string[] {
  const all = computers.map((each) => each.name)
  const names = new Set(
    [...findNames(text, all, PICKED, PICKED_END), ...findNames(text, all)].map(
      (each) => each.name
    )
  )
  return computers.filter((each) => names.has(each.name)).map((each) => each.id)
}
