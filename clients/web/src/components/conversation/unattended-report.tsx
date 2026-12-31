import { Fragment, useState, type ReactNode } from "react"
import { cn } from "cn"

import { keptIds, showAllowed } from "@/components/composer/allow-notice"
import { FileList } from "@/components/composer/approval-card"
import { ChevronRightIcon, NoSignIcon } from "@/components/icons"
import { showError } from "@/components/notice"
import { Button } from "@/components/ui/button"
import { ActionDialog } from "@/components/ui/dialog"
import { addAllowed } from "@/lib/allow-lists"
import { entryFacts } from "@/lib/approval-card"
import { useT } from "@/lib/i18n"
import {
  allowable,
  heldWhy,
  listedBy,
  type HeldStep,
  type Tally,
} from "@/lib/unattended"

/**
 * What a run nobody watched leaves to read, above its reply: each step that was not run, in the runtime's words, with
 * why nothing let it through, and under them one line of how many steps ran with no person looking, which opens to
 * how each was settled. With no step held back it is that line alone.
 */
export function UnattendedReport({
  held,
  counts,
}: {
  held: readonly HeldStep[]
  counts: Tally | null
}) {
  const say = useT().run.unattended
  if (held.length === 0 && !counts?.ran) return null
  return (
    <section
      data-report="unattended"
      className="arrive-line rounded-2xl border text-sm leading-6"
    >
      {held.length > 0 && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3">
          <span className="flex items-center gap-2 font-medium">
            <NoSignIcon aria-hidden className="size-4 shrink-0" />
            {say.title(held.length)}
          </span>
          <span className="ml-auto text-muted-foreground">{say.nobody}</span>
        </div>
      )}
      {held.map((step) => (
        <HeldItem key={step.key} step={step} />
      ))}
      {counts && (
        <div className={cn("px-4 py-2", held.length > 0 && "border-t")}>
          <Counts counts={counts} />
        </div>
      )}
    </section>
  )
}

/** A line that opens what stands under it. */
function Fold({
  label,
  name,
  children,
}: {
  label: string
  name: string
  children: ReactNode
}) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button
        type="button"
        data-fold={name}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex min-h-7 w-full items-center gap-2 rounded-md text-left text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        <ChevronRightIcon
          aria-hidden
          className={cn(
            "size-3.5 shrink-0 transition-transform duration-200 ease-(--ease-out) motion-reduce:transition-none",
            open && "rotate-90"
          )}
        />
        <span className="min-w-0">{label}</span>
      </button>
      {open && children}
    </>
  )
}

function HeldItem({ step }: { step: HeldStep }) {
  const t = useT()
  const say = t.run.unattended
  const card = t.composer.approval
  const [added, setAdded] = useState(false)
  const [open, setOpen] = useState(false)
  // Offered only for an entry this page can show before it is saved, and not for a step the "always ask" list held.
  const entry = allowable(step, card)
  const grant = entry ? entryFacts(entry, card) : null
  const files = step.files?.listed ? step.files : null
  const allow = async () => {
    if (!entry) return
    try {
      // What the lists held before, so that Undo takes back this entry only if this added it.
      const before = await keptIds()
      const saved = await addAllowed(entry, "allow")
      setOpen(false)
      setAdded(true)
      const isNew = before !== null && !before.has(saved.id)
      showAllowed("user", isNew ? saved : null, before !== null, () =>
        setAdded(false)
      )
    } catch {
      showError(t.settings.allow.saveFailed)
    }
  }
  return (
    <div data-held={step.key} className="border-t px-4 py-3">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="wrap-anywhere">{step.what}</p>
          <p className="text-muted-foreground">{heldWhy(step, t)}</p>
        </div>
        {grant && !added && (
          <Button
            variant="outline"
            size="xs"
            className="shrink-0"
            onClick={() => setOpen(true)}
          >
            {say.always}
          </Button>
        )}
      </div>
      {files && files.files.length > 0 && (
        <div className="mt-1">
          <Fold
            label={say.files(files.count ?? files.files.length)}
            name="files"
          >
            <FileList files={files} className="mx-0 mt-1" />
          </Fold>
        </div>
      )}
      {/* The entry is seen before it is saved, field by field, as on the approval card. */}
      {grant && (
        <ActionDialog
          open={open}
          onOpenChange={setOpen}
          title={card.entry.title}
          action={card.alwaysConfirm}
          onAction={() => void allow()}
          className="sm:max-w-md"
        >
          <div data-card="entry" className="text-sm leading-5">
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1">
              {grant.facts.map(([name, value]) => (
                <Fragment key={name}>
                  <dt className="text-muted-foreground">{name}</dt>
                  <dd className="min-w-0 break-words">{value}</dd>
                </Fragment>
              ))}
              <dt className="text-muted-foreground">{card.saveTo}</dt>
              <dd>{say.addTo}</dd>
            </dl>
            <p className="mt-3 text-xs text-muted-foreground">{grant.note}</p>
          </div>
        </ActionDialog>
      )}
    </div>
  )
}

function Counts({ counts }: { counts: Tally }) {
  const say = useT().run.unattended
  const by = listedBy(counts, say)
  const rows: [string, string | null, number][] = [
    [say.rows.safe, say.rows.safeNote, counts.safe],
    [say.rows.file, null, counts.file],
    [say.rows.allow, by || null, counts.listed],
    [say.rows.review, null, counts.review],
    [say.rows.reused, null, counts.reused],
  ]
  return (
    <Fold
      label={say.ran(counts.ran, counts.safe, counts.acted, counts.approved)}
      name="counts"
    >
      <dl data-counts className="pt-1 pb-1.5 pl-5.5">
        {rows.map(([name, note, count]) => (
          <Row key={name} name={name} note={note} count={count} />
        ))}
        <div className="my-1.5 h-px bg-border" />
        <Row name={say.rows.asked} count={counts.asked} />
        <Row name={say.rows.held} count={counts.held} />
      </dl>
    </Fold>
  )
}

function Row({
  name,
  note = null,
  count,
}: {
  name: string
  note?: string | null
  count: number
}) {
  return (
    <div className="flex min-h-8 items-center gap-4">
      <dt className="min-w-0">
        {name}
        {note && <span className="text-muted-foreground"> · {note}</span>}
      </dt>
      <dd className="ml-auto tabular-nums">{count}</dd>
    </div>
  )
}
