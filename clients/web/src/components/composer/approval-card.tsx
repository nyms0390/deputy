import { useState, type ReactNode } from "react"
import { cn } from "cn"

import { ChevronRightIcon } from "@/components/icons"
import type { Approval, StepFiles } from "@/lib/api"
import { baseName, entryFacts, fileRows, UNFOLDED } from "@/lib/approval-card"
import { useT } from "@/lib/i18n"

// A box inside the composer, under the question: 8 in from its edge, so its corner is the composer's less 8.
const INSET =
  "mx-2 mt-2.5 overflow-hidden rounded-2xl border bg-background text-sm leading-5"
const HEAD =
  "flex items-center gap-2 px-3.5 pt-2.5 pb-1 text-xs text-muted-foreground"

/** What stands under the card's two lines: the files a step removes or replaces as the computer listed them, or the
 * text it carries (a command as written); with `granting`, the entry an "always" answer would save, field by field.
 * Nothing for a step with none of these. */
export function StepDetail({
  approval,
  granting,
}: {
  approval: Approval
  granting: boolean
}) {
  const say = useT().composer.approval
  const { files, text } = approval
  const grant = granting ? entryFacts(approval.entry, say) : null
  const listed = files?.listed && files.files.length > 0 ? files : null
  if (grant)
    return (
      <>
        {text && !listed && <CommandBox text={text} />}
        <div data-card="entry" className={cn(INSET, "px-3.5 py-3")}>
          <p className="mb-2 font-medium">{say.entry.title}</p>
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1">
            {grant.facts.map(([name, value]) => (
              <Fact key={name} name={name}>
                {value}
              </Fact>
            ))}
          </dl>
          <p className="mt-2.5 text-xs text-muted-foreground">{grant.note}</p>
        </div>
      </>
    )
  if (listed) return <FileList files={listed} command={text} />
  return text ? <CommandBox text={text} /> : null
}

function Fact({ name, children }: { name: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{name}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  )
}

/** The text a step carries, as it was written. */
function CommandBox({ text }: { text: string }) {
  return (
    <div data-card="command" className={cn(INSET, "px-3.5 py-3")}>
      <div className="font-mono text-xs leading-5 wrap-anywhere whitespace-pre-wrap">
        {text}
      </div>
    </div>
  )
}

/** Every file the computer listed for the step: the ones older than the task first, then the ones the task made,
 * muted, and folded away once the list is long. Eight rows high at most, and scrolling past that. */
export function FileList({
  files,
  command,
  className,
}: {
  files: StepFiles
  command?: string
  className?: string // where it stands outside the composer: its own margins
}) {
  const say = useT().composer.approval.files
  const { older, made, more, foldMade } = fileRows(files)
  const [open, setOpen] = useState(false)
  const shown = !foldMade || open
  // Of a list longer than the names sent, the counts are of the named files alone: the rest may be of either kind.
  const madeHead =
    more > 0 ? say.madeAtLeast(made.length) : say.made(made.length)
  // A list taller than its eight rows fades out at the bottom, where it goes on; its end has room to clear the fade.
  const long = files.files.length > UNFOLDED
  return (
    <div data-card="files" className={cn(INSET, className)}>
      <div
        tabIndex={0}
        className={cn(
          "max-h-66 [scrollbar-width:thin] overflow-y-auto",
          long &&
            "[mask-image:linear-gradient(to_bottom,black_calc(100%-2rem),transparent)]"
        )}
      >
        {older.length > 0 && (
          <>
            <div className={HEAD}>
              {more > 0
                ? say.olderAtLeast(older.length)
                : say.older(older.length)}
            </div>
            {older.map((file) => (
              <FileRow key={file.path} path={file.path} />
            ))}
          </>
        )}
        {made.length > 0 && (
          <>
            {foldMade && older.length > 0 && (
              <div className="mt-1.5 h-px bg-border" />
            )}
            {foldMade ? (
              <button
                type="button"
                aria-expanded={open}
                onClick={() => setOpen(!open)}
                className={cn(
                  HEAD,
                  "w-full rounded-xs text-left outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50",
                  !open && "pb-2.5"
                )}
              >
                <ChevronRightIcon
                  aria-hidden
                  className={cn(
                    "size-3.5 transition-transform duration-200 ease-(--ease-out) motion-reduce:transition-none",
                    open && "rotate-90"
                  )}
                />
                {madeHead}
              </button>
            ) : (
              <div className={HEAD}>{madeHead}</div>
            )}
            {shown &&
              made.map((file) => (
                <FileRow key={file.path} path={file.path} made />
              ))}
          </>
        )}
        {more > 0 && (
          <div className="px-3.5 pt-1 text-xs text-muted-foreground">
            {say.more(more)}
          </div>
        )}
        {long ? (
          <div className="h-8" />
        ) : (
          (shown || more > 0 || made.length === 0) && <div className="h-2" />
        )}
      </div>
      {command && (
        <div className="border-t px-3.5 pt-2 pb-2.5 text-xs text-muted-foreground">
          {say.listedFor}{" "}
          <span className="font-mono wrap-anywhere">{command}</span>
        </div>
      )}
    </div>
  )
}

function FileRow({ path, made = false }: { path: string; made?: boolean }) {
  return (
    <div className="flex min-h-7 items-center px-3.5">
      <span
        title={path}
        className={cn("truncate", made && "text-muted-foreground")}
      >
        {baseName(path)}
      </span>
    </div>
  )
}
