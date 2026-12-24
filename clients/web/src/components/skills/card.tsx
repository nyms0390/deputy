import { useEffect, useId, useState, type ReactNode } from "react"
import { cn } from "cn"

import { CheckIcon, DocumentIcon, NoSignIcon } from "@/components/icons"
import { showError } from "@/components/notice"
import { Button } from "@/components/ui/button"
import { Switch } from "@/components/ui/switch"
import { useT } from "@/lib/i18n"
import { openSettings } from "@/lib/settings"
import {
  changedLines,
  decideSkill,
  loadSkills,
  skillLines,
  useSkills,
  type Proposal,
  type SkillLine,
} from "@/lib/skills"

// A card's buttons are round, as the composer's are: a 32 button 12 inside the card's 28 corner.
export const PILL = "rounded-full px-3.5"

/** A label chip (design system, layout.md): a lasting property of the skill beside its name. */
export function SkillChip({ children }: { children: ReactNode }) {
  return (
    <span className="shrink-0 rounded-full bg-muted px-2 text-xs/5 text-muted-foreground">
      {children}
    </span>
  )
}

/** A line of a skill's instructions, as written, indent and all, but for a heading's marks and the marks around
 * code; one of a code block (`code`) is as written whole. A change's removed line is struck out, its added one lit. */
function Line({ line, code }: { line: SkillLine; code: boolean }) {
  const heading = code ? null : /^#{1,6} /.exec(line.text)
  const text = heading ? line.text.slice(heading[0].length) : line.text
  const Mark =
    line.kind === "removed" ? "del" : line.kind === "added" ? "ins" : "p"
  return (
    <Mark
      className={cn(
        "block wrap-break-word whitespace-pre-wrap",
        heading && "pt-2 font-medium first:pt-0",
        code && "font-mono text-xs leading-6",
        line.kind === "removed" &&
          "rounded-sm bg-destructive/10 px-1.5 text-destructive decoration-destructive/40",
        line.kind === "added" &&
          "rounded-sm bg-success/10 px-1.5 text-success no-underline"
      )}
    >
      {code
        ? text
        : text.split(/(`[^`]+`)/).map((part, index) =>
            part.length > 2 && part.startsWith("`") && part.endsWith("`") ? (
              <code
                key={index}
                className="rounded-xs bg-muted px-1 font-mono text-xs"
              >
                {part.slice(1, -1)}
              </code>
            ) : (
              part
            )
          )}
    </Mark>
  )
}

/** The lines, each drawn as text or as a code block's: a line of three backticks opens a block and the next closes
 * it, and is not drawn itself. A removed fence is not counted: the lines after it are in the skill as it would be. */
function Lines({ lines }: { lines: (SkillLine | null)[] }) {
  let fenced = false
  return lines.map((line, index) => {
    if (!line)
      return (
        <p key={index} aria-hidden className="text-muted-foreground">
          ⋯
        </p>
      )
    if (line.text.trimStart().startsWith("```")) {
      if (line.kind !== "removed") fenced = !fenced
      return null // the fence itself is marking, not the skill's words: its lines show as code
    }
    return <Line key={index} line={line} code={fenced} />
  })
}

/** A skill as a card: its name, what it is and when it is used, then its instructions in a box of their own that
 * scrolls past a screenful, and under them what the card is for. `toggle` goes at the top right. */
export function SkillSheet({
  name,
  chips,
  description,
  wasDescription,
  toggle,
  lines,
  unchanged,
  warning,
  footer,
  className,
}: {
  name: string
  chips: ReactNode
  description: string
  wasDescription?: string // the description a change replaces
  toggle?: ReactNode
  lines: (SkillLine | null)[] // null: lines left out between two that are shown
  unchanged?: string // how many more lines are as they were
  warning?: string
  footer: ReactNode
  className?: string
}) {
  return (
    <section
      aria-label={name}
      className={cn(
        "w-full max-w-xl rounded-4xl border bg-composer",
        className
      )}
    >
      {/* The switch beside the name; what the skill is for under both, from the name's column (the icon's 16 and
          the gap's 10), so a narrow card keeps its whole width for it. */}
      <div className="px-4 pt-3.5">
        <div className="flex items-start gap-2.5">
          <DocumentIcon className="mt-1 size-4 shrink-0 text-muted-foreground" />
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 text-sm leading-6">
            <span className="font-medium wrap-break-word">{name}</span>
            {chips}
          </div>
          {toggle}
        </div>
        <div className="pl-6.5 text-xs leading-5 wrap-break-word text-muted-foreground">
          {wasDescription && <p className="line-through">{wasDescription}</p>}
          <p>{description}</p>
        </div>
      </div>
      {/* 8 inside the card's 28 corner: 20. */}
      <div className="mx-2 mt-2.5 max-h-96 space-y-1.5 overflow-y-auto rounded-2xl border bg-background px-3.5 py-3 text-sm leading-6">
        <Lines lines={lines} />
        {unchanged && (
          <p className="text-xs leading-6 text-muted-foreground">{unchanged}</p>
        )}
      </div>
      {warning && (
        <p role="alert" className="px-4 pt-2.5 text-xs text-destructive">
          {warning}
        </p>
      )}
      <div className="flex items-center justify-between gap-2 py-3 pr-3 pl-4">
        {footer}
      </div>
    </section>
  )
}

/** A proposal waiting for the user: a new skill whole; a change as its changed lines, or with the switch the whole
 * skill with the change marked in it. Save writes what is shown; Decline writes nothing. One whose skill changed
 * since can only be declined. */
export function ProposalCard({
  proposal,
  className,
}: {
  proposal: Proposal
  className?: string
}) {
  const t = useT().skills
  const id = useId()
  const [whole, setWhole] = useState(false)
  const [busy, setBusy] = useState(false)
  const change = proposal.before !== null
  const all = skillLines(
    proposal.was?.instructions ?? null,
    proposal.instructions
  )
  // A new skill's lines are all its own: none is marked.
  const lines = change
    ? all
    : all.map((line) => ({ ...line, kind: "same" as const }))
  const { shown, hidden } = changedLines(lines)
  const folded = change && !whole
  const systemOf = (os: Proposal["os"]) => (os ? t.systems[os] : t.anySystem)

  const answer = async (decision: "saved" | "declined") => {
    setBusy(true)
    try {
      await decideSkill(proposal.id, decision)
    } catch {
      showError(t.failed)
    }
    setBusy(false)
  }

  return (
    <SkillSheet
      name={proposal.name}
      className={className}
      chips={
        <>
          <SkillChip>{change ? t.change : t.fresh}</SkillChip>
          {proposal.was && proposal.was.os !== proposal.os ? (
            // A change of the system it is for: from which, to which.
            <SkillChip>
              {systemOf(proposal.was.os)} → {systemOf(proposal.os)}
            </SkillChip>
          ) : (
            proposal.os && <SkillChip>{t.systems[proposal.os]}</SkillChip>
          )}
        </>
      }
      description={proposal.description}
      wasDescription={
        proposal.was && proposal.was.description !== proposal.description
          ? proposal.was.description
          : undefined
      }
      toggle={
        change && (
          <label
            htmlFor={id}
            className="flex shrink-0 cursor-pointer items-center gap-2 pt-0.5 text-xs leading-5 text-muted-foreground"
          >
            {t.whole}
            <Switch id={id} checked={whole} onCheckedChange={setWhole} />
          </label>
        )
      }
      lines={folded ? shown : lines}
      unchanged={folded && hidden > 0 ? t.unchanged(hidden) : undefined}
      warning={proposal.changed ? t.stale : undefined}
      footer={
        <>
          <span className="text-xs text-muted-foreground">{t.note}</span>
          <span className="flex shrink-0 gap-2">
            <Button
              variant="ghost"
              size="sm"
              className={PILL}
              disabled={busy}
              onClick={() => void answer("declined")}
            >
              {t.decline}
            </Button>
            <Button
              size="sm"
              className={PILL}
              disabled={busy || proposal.changed}
              onClick={() => void answer("saved")}
            >
              {change ? t.saveChange : t.save}
            </Button>
          </span>
        </>
      }
    />
  )
}

const RETRY_MS = 5000

/** In the conversation, where the main agent proposed a skill: the proposal's card until the user answers it, then
 * one line that says which answer; a saved skill's name opens it in the settings. Until the proposal is loaded, and
 * for one no longer kept, a line that names it. */
export function ProposedSkill({ call, name }: { call: string; name: string }) {
  const t = useT().skills
  const { proposals, failed } = useSkills()
  const proposal = proposals.find((each) => each.call === call)
  const known = proposal !== undefined
  // A proposal made a moment ago is not in a list loaded before it. A load that failed is tried again, so the card
  // comes once the runtime answers.
  useEffect(() => {
    if (known) return
    void loadSkills()
    if (!failed) return
    const timer = window.setInterval(() => void loadSkills(), RETRY_MS)
    return () => window.clearInterval(timer)
  }, [known, call, failed])

  if (proposal && proposal.decision === null)
    return <ProposalCard proposal={proposal} className="arrive" />
  const saved = proposal?.decision === "saved"
  const Icon = saved ? CheckIcon : proposal ? NoSignIcon : DocumentIcon
  return (
    <div className="flex arrive gap-2 text-sm leading-6">
      <Icon className="mt-1 size-4 shrink-0 text-muted-foreground/70" />
      <p className="min-w-0 wrap-break-word text-muted-foreground">
        {saved ? t.saved : proposal ? t.declined : t.proposed}
        {saved ? (
          <button
            type="button"
            className="rounded-sm text-foreground underline underline-offset-4 outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
            onClick={() => openSettings("skills", name)}
          >
            {name}
          </button>
        ) : (
          name
        )}
      </p>
    </div>
  )
}
