import { useEffect, useRef, useState } from "react"
import { cn } from "cn"

import { EllipsisIcon, PencilIcon, TrashIcon } from "@/components/icons"
import { memoryDeleted, memoryFailed } from "@/components/memory/notices"
import { FOLD } from "@/components/sidebar/motion"
import { Button } from "@/components/ui/button"
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { api, MAX_PAGE } from "@/lib/api"
import { nameOf } from "@/lib/conversations"
import { timeAgo } from "@/lib/format"
import { useT } from "@/lib/i18n"
import { editMemory, forgetMemory, type Memory } from "@/lib/memory"
import { runHref } from "@/lib/route"

/** The notes, one row each: its text and, muted under it, when it was last changed; `item` opened at,
 * from the conversation. Rows only: where they are shown draws the lines between them (the settings' memory page, the
 * project's dialog). Their source conversations named as the sidebar names them, generically
 * until known. */
export function MemoryList({
  memories,
  item,
  onClose,
}: {
  memories: Memory[]
  item: string | null
  onClose?: () => void
}) {
  const [titles, setTitles] = useState(new Map<string, string>())
  useEffect(() => {
    // The latest, a full page: a note's source older than those goes unnamed.
    api.conversations({ limit: MAX_PAGE }).then(
      (page) =>
        setTitles(new Map(page.items.map((each) => [each.id, nameOf(each)]))),
      () => {}
    )
  }, [])
  return memories.map((memory) => (
    <MemoryRow
      key={memory.id}
      memory={memory}
      source={titles.get(memory.source.thread)}
      focused={item === memory.id}
      onClose={onClose}
    />
  ))
}

/** One note, with when it was last changed under it; opened, its whole text and the conversation it was learned in. Its menu edits it in place, or deletes it to a notice that puts it back. Opened at from the
 * conversation, it is open, scrolls into view and lights up a moment. */
function MemoryRow({
  memory,
  source,
  focused,
  onClose,
}: {
  memory: Memory
  source?: string // its conversation's name
  focused: boolean
  onClose?: () => void
}) {
  const t = useT()
  const row = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(focused)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(memory.text)
  const [busy, setBusy] = useState(false)
  const [lit, setLit] = useState(focused)
  useEffect(() => {
    if (!focused) return
    row.current?.scrollIntoView({ block: "center" })
    const timer = window.setTimeout(() => setLit(false), 1500)
    return () => window.clearTimeout(timer)
  }, [focused])

  const act = async (change: () => Promise<void>) => {
    setBusy(true)
    let done = true
    try {
      await change()
    } catch (error) {
      memoryFailed(t, error)
      done = false
    }
    setBusy(false)
    return done
  }
  const save = async () => {
    const text = draft.trim()
    if (text !== memory.text && !(await act(() => editMemory(memory.id, text))))
      return
    setEditing(false)
  }

  const remove = async () => {
    if (await act(() => forgetMemory(memory.id))) memoryDeleted(t, memory.id)
  }

  // The divider between notes is on the outer box, square; the light, rounded, on the inner one, so the line runs straight.
  return (
    <div ref={row} data-memory={memory.id} className="py-1">
      <div
        className={cn(
          "-mx-2 rounded-lg px-2 py-2 transition-colors duration-500 ease-(--ease-out) motion-reduce:transition-none",
          lit && "bg-muted"
        )}
      >
        {editing ? (
          // The whole note, as tall as its lines, the buttons after it at the right.
          <form
            className="flex flex-col gap-3 py-1"
            onSubmit={(event) => {
              event.preventDefault()
              void save()
            }}
          >
            <textarea
              value={draft}
              autoFocus
              rows={2}
              aria-label={t.settings.memoryNote}
              className="field-sizing-content w-full resize-none rounded-lg border border-input bg-transparent px-2.5 py-1.5 text-base transition-colors outline-none focus-visible:border-ring md:text-sm dark:bg-input/30"
              onChange={(event) => setDraft(event.target.value)}
            />
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => {
                  setDraft(memory.text)
                  setEditing(false)
                }}
              >
                {t.common.cancel}
              </Button>
              <Button type="submit" size="sm" disabled={busy || !draft.trim()}>
                {t.settings.saveMemory}
              </Button>
            </div>
          </form>
        ) : (
          <div className="flex items-start gap-3">
            <Collapsible
              open={open}
              onOpenChange={setOpen}
              className="min-w-0 flex-1"
            >
              {/* Two lines at most until opened. */}
              <CollapsibleTrigger className="block w-full rounded-sm text-left outline-none focus-visible:ring-3 focus-visible:ring-ring/50">
                <span
                  className={cn("block break-words", !open && "line-clamp-2")}
                >
                  {memory.text}
                </span>
                <span className="mt-0.5 block text-xs text-muted-foreground">
                  {timeAgo(memory.updated)}
                </span>
              </CollapsibleTrigger>
              <CollapsibleContent className={FOLD}>
                <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 pt-2 text-xs">
                  <dt className="text-muted-foreground">
                    {t.settings.memoryFrom}
                  </dt>
                  <dd>
                    <a
                      href={runHref(memory.source.thread)}
                      onClick={onClose}
                      className="break-words underline decoration-dotted underline-offset-2 hover:text-muted-foreground"
                    >
                      {source ?? t.settings.memorySource}
                    </a>
                  </dd>
                </dl>
              </CollapsibleContent>
            </Collapsible>
            {/* Its icon ends where the rows' words do. */}
            <DropdownMenu>
              <DropdownMenuTrigger
                render={
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    aria-label={t.sidebar.more}
                    className="-mt-1 -mr-1.5 text-muted-foreground"
                  />
                }
              >
                <EllipsisIcon className="size-4" />
              </DropdownMenuTrigger>
              <DropdownMenuContent>
                <DropdownMenuItem
                  onClick={() => {
                    setDraft(memory.text)
                    setEditing(true)
                  }}
                >
                  <PencilIcon />
                  {t.settings.editMemory}
                </DropdownMenuItem>
                <DropdownMenuItem
                  variant="destructive"
                  disabled={busy}
                  onClick={() => void remove()}
                >
                  <TrashIcon />
                  {t.settings.deleteMemory}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        )}
      </div>
    </div>
  )
}
