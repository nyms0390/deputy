import { useEffect, useState } from "react"

import { MemoryIcon } from "@/components/icons"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog"
import { PlainLine } from "@/components/conversation/steps"
import { useT } from "@/lib/i18n"
import {
  loadMemories,
  openMemory,
  useMemories,
  type Remembered,
} from "@/lib/memory"

/** Where the main agent remembered, before what it said next, a chip: saved without
 * asking, so it is in view, but small, as the reply says the same in its words. Hovered, it shows the notes as they
 * are now; it opens the first where it is kept (openMemory), to change or delete. */
export function RememberedChip({
  memories,
  updated,
}: {
  memories: Remembered[]
  updated: boolean
}) {
  const t = useT()
  const { list } = useMemories()
  const words = t.run.memory
  // As they are now, edited or not; as the run saved them until the list is loaded; noted once deleted.
  const notes = memories.map((each) => {
    const now = list?.find((memory) => memory.id === each.id)
    return list && !now ? words.deleted(each.text) : (now?.text ?? each.text)
  })
  const label =
    memories.length > 1
      ? words.rememberedMany(memories.length)
      : updated
        ? words.updated
        : words.remembered
  return (
    <div className="arrive">
      <Tooltip>
        <TooltipTrigger
          render={
            <button
              type="button"
              className="inline-flex h-6 items-center gap-1 rounded-full border border-border pr-2.5 pl-2 text-xs text-muted-foreground outline-none hover:border-foreground/20 hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50"
              onClick={() => openMemory(memories[0].id)}
            />
          }
        >
          <MemoryIcon className="size-3.5 shrink-0" />
          {label}
        </TooltipTrigger>
        <TooltipContent
          side="bottom"
          align="start"
          className="flex-col items-start"
        >
          {notes.map((note, index) => (
            <span key={memories[index].id}>{note}</span>
          ))}
        </TooltipContent>
      </Tooltip>
    </div>
  )
}

/** In a task, that it opened with notes from memory: how many, which opens them in a dialog. */
export function UsedLine({ memories }: { memories: Remembered[] }) {
  const t = useT()
  const [open, setOpen] = useState(false)
  return (
    <PlainLine icon={<MemoryIcon />}>
      <button
        type="button"
        className="rounded-sm text-left outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50"
        onClick={() => setOpen(true)}
      >
        {t.run.memory.used(memories.length)}
      </button>
      <UsedMemoriesDialog
        memories={memories}
        open={open}
        onOpenChange={setOpen}
      />
    </PlainLine>
  )
}

// A list as tall as its first five notes, however many lines each wraps to: up to the sixth's top.
function fitFive(list: HTMLUListElement | null) {
  const sixth = list?.children[5]
  if (list)
    list.style.maxHeight =
      sixth instanceof HTMLElement
        ? `${sixth.offsetTop - list.offsetTop}px`
        : ""
}

/** The notes a task opened with, from its line, or a run's tasks did, from its last reply's details menu: spaced and
 * divided as a project's notes are (MemoryList), each as it is now, which opens it where it is kept (openMemory); one deleted since
 * stays, muted, and opens nothing. Five in view, the rest scrolled to. */
export function UsedMemoriesDialog({
  memories,
  open,
  onOpenChange,
}: {
  memories: Remembered[]
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const t = useT()
  const { list } = useMemories()
  useEffect(() => {
    if (open) void loadMemories()
  }, [open])
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* The last note's words 14px from the bottom (pb-3.5, its own padding off), as the title's are from the top. */}
      <DialogContent className="flex max-h-[min(36rem,calc(100dvh-2rem))] flex-col pt-2.5 pb-3.5 sm:max-w-lg">
        <DialogTitle className="flex h-8 items-center pr-8">
          {t.run.memory.usedTitle}
        </DialogTitle>
        {/* Scrolled within, a note's focus ring in the dialog's padding, its words under the title's. */}
        <ul
          ref={(list) => fitFive(list)} // measured again as the notes change
          className="-mx-4 min-h-0 divide-y overflow-y-auto px-4"
        >
          {memories.map((each) => {
            const now = list?.find((memory) => memory.id === each.id)
            return (
              <li key={each.id} className="py-4 last:pb-0">
                {list && !now ? (
                  <span className="text-muted-foreground">
                    {t.run.memory.deleted(each.text)}
                  </span>
                ) : (
                  <button
                    type="button"
                    className="w-full rounded-sm text-left underline-offset-2 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
                    onClick={() => {
                      onOpenChange(false)
                      openMemory(each.id)
                    }}
                  >
                    {now?.text ?? each.text}
                  </button>
                )}
              </li>
            )
          })}
        </ul>
      </DialogContent>
    </Dialog>
  )
}
