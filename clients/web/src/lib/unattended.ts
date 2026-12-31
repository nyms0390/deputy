// What a run nobody watched leaves to report (middleware/approvals.py): the steps it did not run and why, and how
// every step was settled, read from what its log carries.
import type { EndEvent, RunEvent, Settled, StepFiles } from "@/lib/api"
import { ALWAYS_ASK, entryFacts, fileRows } from "@/lib/approval-card"
import type { Messages } from "@/locales/zh-Hant"

type Say = Messages["run"]["unattended"]

/** A step that was not run because nothing let it through and nobody was there to ask. */
export type HeldStep = {
  key: string
  what: string // the step in the runtime's words
  why: string // why nothing let it through: the reviewer's reason or the runtime's own
  reviewed: boolean // the reviewer read it and did not pass it
  entry: Record<string, unknown> | null // the allow entry that would let it through
  files: StepFiles | null // the files it would have removed or replaced
}

/** The steps the log says were held back, in the order they came up. */
export function heldSteps(events: readonly RunEvent[]): HeldStep[] {
  const key = (event: { id: string; part?: number }) =>
    `${event.id}:${event.part ?? 0}`
  const asked = new Map<string, Extract<RunEvent, { type: "confirm" }>>()
  const refused = new Set<string>()
  const held: HeldStep[] = []
  for (const event of events) {
    if (event.type === "confirm") asked.set(key(event), event)
    else if (event.type === "review" && !event.allow) refused.add(key(event))
    else if (event.type === "decision" && event.outcome === "held") {
      const confirm = asked.get(key(event))
      held.push({
        key: key(event),
        what: confirm?.consequence ?? "",
        why: event.note,
        reviewed: refused.has(key(event)),
        entry: confirm?.entry ?? null,
        files: confirm?.files ?? null,
      })
    }
  }
  return held
}

/** Why a held step did not run, in a sentence: the page's own where the files say it (every one listed by name, as
 * on the approval card), else the reviewer's reason or the runtime's as written. */
export function heldWhy(step: HeldStep, say: Messages): string {
  const card = say.composer.approval
  const files = step.files
  if (files && !files.listed) return card.unlisted
  if (files && !step.reviewed) {
    const { older, count, more } = fileRows(files)
    const unnamed = older.filter((file) => !file.named).length
    if (unnamed > 0 && more === 0) return card.olderFiles(unnamed, count)
  }
  return step.reviewed && step.why
    ? say.run.unattended.reviewed(step.why)
    : step.why
}

/** The entry "Always allow…" would save for a held step, or null where there is no such answer: the step has no
 * entry, one of a kind this page cannot show before it is saved, or the "always ask" list held it, which no allow
 * list overrides. */
export function allowable(
  step: HeldStep,
  say: Messages["composer"]["approval"]
): Record<string, unknown> | null {
  if (!step.entry || (!step.reviewed && step.why === ALWAYS_ASK)) return null
  return entryFacts(step.entry, say) ? step.entry : null
}

/** A run's steps by how each was settled, as its end counts them. */
export type Tally = {
  safe: number // only looked, selected or read
  file: number // changed files the task made or the user named
  allow: { user: number; project: number; deployment: number }
  review: number // the reviewer passed it
  reused: number // the same step as one the reviewer passed earlier
  approved: number // a person approved it
  asked: number // a person was asked: approved, declined, or took the step over
  held: number // not run, with nobody to ask
  listed: number // on any allow list
  ran: number
  acted: number // ran, and did more than look
}

/** The steps counted from every log of a session: a task's steps are in its own log's end. */
export function gateOf(ends: readonly EndEvent[]): EndEvent["gate"] {
  const steps: Record<string, number> = {}
  let any = false
  for (const end of ends) {
    const counted = end.gate?.steps
    if (!counted || typeof counted !== "object") continue
    any = true
    for (const [how, count] of Object.entries(counted))
      if (typeof count === "number") steps[how] = (steps[how] ?? 0) + count
  }
  return any ? { steps } : undefined
}

/** The counts of a run's end; null for a log that kept none. */
export function tally(gate: EndEvent["gate"]): Tally | null {
  const steps = gate?.steps
  if (!steps || typeof steps !== "object") return null
  const of = (how: string) => {
    const count = (steps as Record<string, unknown>)[how]
    return typeof count === "number" ? count : 0
  }
  const allow = {
    user: of("allow_user"),
    project: of("allow_project"),
    deployment: of("allow_deployment"),
  }
  const listed = allow.user + allow.project + allow.deployment + of("allow")
  const safe = of("safe")
  const acted =
    of("file") + listed + of("review") + of("reused") + of("approved")
  return {
    safe,
    file: of("file"),
    allow,
    review: of("review"),
    reused: of("reused"),
    approved: of("approved"),
    asked: of("approved") + of("declined") + of("took_control"),
    held: of("held"),
    listed,
    ran: safe + acted,
    acted,
  }
}

/** Whose lists let the steps on an allow list through, for the note beside their count; none when nothing did. */
export function listedBy(counts: Tally, say: Say): string {
  return (["user", "project", "deployment"] as const)
    .filter((holder) => counts.allow[holder] > 0)
    .map((holder) => say.rows.allowBy[holder](counts.allow[holder]))
    .join(say.rows.join)
}

/** How a step passed, for its line once opened: nothing for one on the safe list, one a person answered, or one the
 * reviewer passed, which the line says already with the reviewer's reason. */
export function howPassed(
  settled: readonly Settled[] | undefined,
  reviewed: boolean,
  say: Messages["run"]["settled"]
): string[] {
  const lines = (settled ?? []).flatMap((each) => {
    switch (each.how) {
      case "allow":
        return each.holder === "user"
          ? [say.user(each.what)]
          : each.holder === "project"
            ? [say.project]
            : [say.deployment]
      case "file":
        return [say.file]
      case "reused":
        return [say.reused]
      case "held":
        return [reviewed ? say.heldReviewed : say.held]
      default:
        return []
    }
  })
  return [...new Set(lines)]
}
