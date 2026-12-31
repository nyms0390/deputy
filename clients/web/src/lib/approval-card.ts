import type { AllowEntry, Approval, StepFiles } from "@/lib/api"
import type { Messages } from "@/locales/zh-Hant"

/** Where an "always" answer can keep a step's entry (allow.py): the user's own list, or the open project's. */
export type Holder = "user" | "project"

type Say = Messages["composer"]["approval"]

// More rows than this and the files the task made itself fold away, so the older ones are what the card shows.
export const UNFOLDED = 8

/** A path's last part, as a person names a file. */
export function baseName(path: string) {
  const parts = path.replace(/[\\/]+$/, "").split(/[\\/]/)
  return parts[parts.length - 1] || path
}

/** The files of a step as the card lists them: those older than the task first, then the ones the task made, which
 * fold away once the list is long; `more` counts the files the runtime listed but did not send by name. */
export function fileRows(files: StepFiles) {
  const older = files.files.filter((file) => file.older)
  const made = files.files.filter((file) => !file.older)
  const count = files.count ?? files.files.length
  return {
    older,
    made,
    count,
    more: Math.max(0, count - files.files.length),
    foldMade: made.length > 0 && files.files.length > UNFOLDED,
  }
}

/** The card's two lines: `sentence`, in plain words, why the step waits; `fact`, what code read of the step, which
 * goes under it in the muted colour. The sentence is the page's own where the files say it (all of them listed by
 * name), else the reviewer's sentence and the runtime's reason as they were written. */
export function cardLines(approval: Approval, say: Say) {
  const fact = say.fact(approval.consequence, approval.on)
  const files = approval.files
  if (files && !files.listed) return { sentence: say.unlisted, fact }
  if (files && !approval.said) {
    // Counted only when every file came by name: of a longer list the page knows the first ones alone.
    const { older, count, more } = fileRows(files)
    const unnamed = older.filter((file) => !file.named).length
    if (unnamed > 0 && more === 0)
      return { sentence: say.olderFiles(unnamed, count), fact }
  }
  const sentence = approval.said
    ? [say.reviewed(approval.said), approval.why].filter(Boolean).join(" ")
    : approval.why || say.plain
  return { sentence, fact }
}

const text = (value: unknown) =>
  Array.isArray(value) ? value.join(", ") : String(value ?? "")

/** What "always" would save, field by field, and in a sentence how much that lets through; null for an entry of a
 * kind this page does not know, which it then does not offer to save. */
export function entryFacts(
  entry: Record<string, unknown> | null | undefined,
  say: Say
): { facts: [string, string][]; note: string } | null {
  const fields = say.entry
  switch (entry?.kind) {
    case "click":
      return {
        facts: [
          [fields.clickOn, fields.element(text(entry.role), text(entry.name))],
          [fields.window, text(entry.window)],
          [fields.program, text(entry.program)],
        ],
        note: fields.clickNote,
      }
    case "command": {
      const names = Array.isArray(entry.names) ? entry.names : [entry.names]
      return {
        facts: [
          [fields.commands(names.length), text(names)],
          [fields.runIn, text(entry.folder)],
        ],
        note: fields.commandNote(names.length),
      }
    }
    case "site":
      return { facts: [[fields.site, text(entry.site)]], note: fields.siteNote }
    case "copy":
      return {
        facts: [[fields.copyInto, text(entry.folder)]],
        note: fields.copyNote,
      }
    default:
      return null
  }
}

// The runtime's reason for a step the user's "always ask" list holds (prompts/review.py ALWAYS_ASK). It is the only
// thing the page is told about which rule kept a step, and no allow entry lets such a step through.
export const ALWAYS_ASK = "It is on the user's always-ask list."

/** The entry an "always" answer added, by its id: the one in that holder's allow list that was not there before the
 * answer (`before`, the ids the server kept then). Null when nothing is new there: the entry was on the list already,
 * and so is not this answer's to take back. */
export function addedBy(
  before: ReadonlySet<string>,
  after: readonly AllowEntry[],
  holder: Holder,
  entry: Record<string, unknown>
): AllowEntry | null {
  return (
    after
      .filter(
        (each) =>
          !before.has(each.id) &&
          each.list === "allow" &&
          (each.project !== null) === (holder === "project") &&
          each.entry.kind === entry.kind
      )
      .sort((one, other) => other.added - one.added)[0] ?? null
  )
}

/** The holders an "always" answer can go to, the user's own first; none, and so no such answer, when the step has no
 * entry to keep, one of a kind this page cannot show before it is saved, or is on the "always ask" list. */
export function holdersOf(approval: Approval, say: Say): Holder[] {
  // A step the "always ask" list holds is asked every time, whatever an allow list says: no lasting answer.
  if (approval.why === ALWAYS_ASK) return []
  if (!entryFacts(approval.entry, say)) return []
  return (["user", "project"] as const).filter((holder) =>
    approval.keeps?.includes(holder)
  )
}

/** Whether the card offers "Always allow…": only with a list to save to, and not while the entry is already open or
 * a reason to decline is being written. */
export function offersAlways(
  holders: readonly Holder[],
  granting: boolean,
  declining: boolean
) {
  return holders.length > 0 && !granting && !declining
}

/** The list the confirm saves to: the one chosen while it is among the step's, else the step's first. */
export function holderSent(
  holders: readonly Holder[],
  chosen: Holder
): Holder | undefined {
  return holders.includes(chosen) ? chosen : holders[0]
}

/** What an answer sends for the step asked about: its own id, and `always` only with an approval of a step that has
 * an entry to keep. */
export function answerOf(
  approval: { id: string; entry?: Record<string, unknown> | null },
  decision: "approve" | "reject",
  note: string,
  always?: Holder
) {
  return {
    id: approval.id,
    decision,
    note,
    always: decision === "approve" && approval.entry ? always : undefined,
  }
}
