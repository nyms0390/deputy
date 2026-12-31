import { api, type AllowEntry } from "@/lib/api"
import { store } from "@/lib/store"
import type { Messages } from "@/locales/zh-Hant"

/** The user's allow list and "always ask" list, and a project's allow list, as the server keeps them (allow.py). */
export type ListName = "allow" | "ask"
export type Kind = "command" | "click" | "site" | "copy"
/** The kinds an entry can be, in the order the form offers them. */
export const KINDS: Kind[] = ["command", "click", "site", "copy"]
/** The fields of each kind, in the order the form asks them. */
export const FIELDS: Record<Kind, string[]> = {
  command: ["names", "folder"],
  click: ["program", "window", "role", "name"],
  site: ["site"],
  copy: ["folder"],
}

type Say = Messages["settings"]["allow"]
type Entry = Record<string, unknown>

const text = (value: unknown) =>
  Array.isArray(value) ? value.join(", ") : String(value ?? "")

export const kindOf = (entry: Entry): Kind | null =>
  KINDS.includes(entry.kind as Kind) ? (entry.kind as Kind) : null

/** An entry in a sentence, as the approval card says the step it names. */
export function entryLine(entry: Entry, say: Say): string {
  switch (kindOf(entry)) {
    case "click":
      return say.line.click(
        text(entry.role),
        text(entry.name),
        text(entry.window)
      )
    case "command":
      return say.line.command(text(entry.names), text(entry.folder))
    case "site":
      // As a person names a site: without the scheme where it is the usual one.
      return say.line.site(text(entry.site).replace(/^https:\/\//, ""))
    case "copy":
      return say.line.copy(text(entry.folder))
    default:
      return JSON.stringify(entry)
  }
}

/** Under an entry's sentence: how much it covers (a click's program), and when it was added if that is known. */
export function entryUnder(entry: Entry, added: string | null, say: Say) {
  const kind = kindOf(entry)
  // A site kept in another spelling than the runtime compares matches no step: its row says so.
  const dead = kind === "site" && siteOf(text(entry.site)) !== text(entry.site)
  const covers = dead
    ? say.under.siteDead
    : kind === "click"
      ? text(entry.program)
      : kind
        ? say.under[kind]
        : ""
  return [covers, added && say.added(added)].filter(Boolean).join(" · ")
}

/** A site as the runtime compares it (desktop/safe.py site_of): scheme, host and port, of an http or https address
 * however it was typed, with https where none was; null for what is no such address. */
export function siteOf(written: string): string | null {
  const typed = written.trim()
  if (!typed || /\s/.test(typed)) return null
  let url: URL
  try {
    url = new URL(
      /^[a-z][a-z0-9+.-]*:\/\//i.test(typed) ? typed : `https://${typed}`
    )
  } catch {
    return null
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return null
  if (!url.hostname || url.username || url.password) return null
  return `${url.protocol}//${url.host}`
}

/** Why a form cannot be saved yet: its first field left empty, or a site that is no address; null when it can. */
export function entryProblem(
  kind: Kind,
  fields: Record<string, string>
): { field: string; problem: "missing" | "site" } | null {
  for (const field of FIELDS[kind]) {
    const written = (fields[field] ?? "").trim()
    const empty =
      field === "names"
        ? written.split(",").every((name) => !name.trim())
        : !written
    if (empty) return { field, problem: "missing" }
    if (field === "site" && siteOf(written) === null)
      return { field, problem: "site" }
  }
  return null
}

/** The entry a filled form makes, or null while it cannot be saved (entryProblem): a command's names are split at
 * commas, and a site is kept as the runtime compares it. */
export function entryOf(
  kind: Kind,
  fields: Record<string, string>
): Entry | null {
  if (entryProblem(kind, fields)) return null
  const entry: Entry = { kind }
  for (const field of FIELDS[kind]) {
    const written = (fields[field] ?? "").trim()
    if (field === "names")
      entry.names = written
        .split(",")
        .map((name) => name.trim())
        .filter(Boolean)
    else entry[field] = field === "site" ? siteOf(written)! : written
  }
  return entry
}

/** One list's entries, the latest first: the user's own allow list or "always ask" list (`project` null), or a
 * project's allow list. */
export function listed(
  entries: AllowEntry[],
  list: ListName,
  project: string | null = null
) {
  return entries
    .filter((each) => each.list === list && each.project === project)
    .sort((one, other) => other.added - one.added)
}

type Lists = {
  entries: AllowEntry[] | null // null until the server has answered
  deployment: Entry[] // set for everyone, by whoever runs the server: shown, not changed here
  failed: boolean
}
const lists = store<Lists>({ entries: null, deployment: [], failed: false })
export const useAllowLists = lists.use

export async function loadAllowed() {
  try {
    const { entries, deployment = [] } = await api.allowed()
    lists.set({ entries, deployment, failed: false })
  } catch {
    lists.set({ ...lists.get(), failed: true })
  }
}

/** Keeps an entry and shows it at once; throws when the server turns it away. */
export async function addAllowed(
  entry: Entry,
  list: ListName,
  project: string | null = null
) {
  const saved = await api.addAllowed(entry, list, project)
  const now = lists.get()
  lists.set({
    ...now,
    entries: [
      ...(now.entries ?? []).filter((each) => each.id !== saved.id),
      saved,
    ],
  })
  return saved
}

/** Takes an entry off its list; throws when the server turns it away. */
export async function removeAllowed(saved: AllowEntry) {
  await api.removeAllowed(saved.id)
  const now = lists.get()
  lists.set({
    ...now,
    entries: (now.entries ?? []).filter((each) => each.id !== saved.id),
  })
}

// A project's allow list, opened from the project's menu; null while none is.
const opened = store<string | null>(null)
export const openProjectAllow = opened.set
export const useOpenedProjectAllow = opened.use
