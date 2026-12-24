import { Fragment, useContext, useEffect, useRef, useState } from "react"
import { cn } from "cn"

import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import { useNow } from "@/hooks/use-now"
import { type AgentUsage, type Cost } from "@/lib/api"
import { type Shown } from "@/lib/attachments"
import {
  agentName,
  formatCost,
  formatDateTime,
  formatDollars,
  formatDuration,
  formatNumber,
  timeAgo,
} from "@/lib/format"
import { useT } from "@/lib/i18n"
import type { Remembered } from "@/lib/memory"
import { reducedMotion } from "@/lib/motion"
import { cut, FADE_MS, Pace, STEP_MS } from "@/lib/reveal"
import {
  EllipsisIcon,
  InfoIcon,
  MemoryIcon,
  ProviderIcon,
} from "@/components/icons"
import { MessageAttachments } from "@/components/attachments"
import { CopyButton } from "@/components/copy-button"
import { UsedMemoriesDialog } from "@/components/memory/lines"
import { Markdown } from "@/components/markdown/markdown"
import { ComputerIcon } from "@/components/computer-icon"
import { ComputerNames, findNames, pieces } from "@/lib/mentions"

// A message's actions show while the pointer is over it, the keyboard is in it or its menu is open, as a sidebar
// row's menu button does. Where nothing can hover (a touch screen) they stay. Their tooltips open below them, off the
// message, unless there is no room there.
const ON_HOVER =
  "transition-opacity duration-150 motion-reduce:transition-none [@media(hover:hover)]:opacity-0 group-hover/message:opacity-100 group-has-[:focus-visible]/message:opacity-100 group-has-[[data-popup-open]]/message:opacity-100"

/** A message's words, each computer it names marked by the computer's icon: those it was sent naming, by id, when
 * known (a name in the words may also start a longer one's); else each saved one written after an @. */
function Mentioned({ text, ids }: { text: string; ids?: string[] }) {
  const saved = useContext(ComputerNames)
  const computers = ids ? saved.filter((each) => ids.includes(each.id)) : saved
  const named = findNames(
    text,
    computers.map((each) => each.name)
  )
  return pieces(text, named).map((piece, index) => {
    const id = computers.find((each) => each.name === piece.name)?.id
    if (id === undefined) return piece.text
    return (
      // The computer's icon stands for the @, which stays for a copy of the words and for a screen reader.
      <span
        key={index}
        className="inline-flex items-baseline gap-1.5 font-medium"
      >
        <ComputerIcon id={id} className="self-center" />
        <span className="sr-only">@</span>
        {piece.name}
      </span>
    )
  })
}

export function UserMessage({
  text,
  time,
  sentHere = false,
  run,
  attachments = [],
  computers,
}: {
  text: string
  time?: number // when it was sent; not yet known for one still waiting to be read
  sentHere?: boolean
  run?: string // whose files `attachments` are
  attachments?: Shown[]
  computers?: string[] // the saved computers it was sent naming, by id; unknown until its log has it
}) {
  return (
    <div
      className={cn(
        "group/message flex flex-col items-end gap-1",
        !sentHere && "arrive"
      )}
    >
      {run && attachments.length > 0 && (
        <MessageAttachments run={run} attachments={attachments} />
      )}
      <div
        data-send-bubble={sentHere || undefined}
        className="max-w-[85%] rounded-3xl bg-bubble px-4 py-2.5 text-sm leading-6 whitespace-pre-wrap data-sending:pointer-events-none data-sending:relative data-sending:z-10"
      >
        <Mentioned text={text} ids={computers} />
      </div>
      {/* Mirrors a reply's row, as the message sits on the other side: the buttons keep to the edge. */}
      <MessageActions
        text={text}
        time={time}
        className="flex-row-reverse group-has-[[data-sending]]/message:invisible group-has-[[data-sending]]/message:opacity-0 group-has-[[data-sending]]/message:transition-none"
      />
    </div>
  )
}

/** What a run's last reply's details menu tells: what the whole run used, how long it took, and what its tasks used of
 * memory. */
type About = {
  cost: Cost | null
  agents: (AgentUsage & { name: string })[]
  took?: number // seconds, from the user's message to the end of the run
  searches?: number // web searches run, priced into the cost
  remembered: Remembered[] // the notes from memory its tasks opened with (usedMemories)
}

/** The row under a message: its buttons and when it was said. It appears on hover; the latest reply's buttons stay. */
function MessageActions({
  text,
  time,
  about,
  pinned = false,
  className,
}: {
  text?: string
  time?: number
  about?: About
  pinned?: boolean
  className?: string
}) {
  return (
    <div
      className={cn(
        "flex min-h-7 text-xs text-muted-foreground",
        !pinned && ON_HOVER
      )}
    >
      {text && (
        // Fading in together once the reply's words are all there, rather than popping up under them.
        <span
          className={cn(
            "flex flex-wrap items-center gap-x-1.5 gap-y-2 transition-opacity duration-250 motion-reduce:transition-none in-data-settled:starting:opacity-0",
            className
          )}
        >
          <CopyButton text={text} />
          {about && <ReplyMore about={about} />}
          {time !== undefined && (
            <span className={cn("flex", pinned && ON_HOVER)}>
              <TimeAgo time={time} />
            </span>
          )}
        </span>
      )}
    </div>
  )
}

/** Run duration and cost; each agent's tokens and cost, and the notes from memory it used, each in a dialog of its own. */
function ReplyMore({ about }: { about: About }) {
  const t = useT()
  const words = t.run.about
  // The dialog the menu opened: kept outside it, as the menu closes once one opens.
  const [opened, setOpened] = useState<"details" | "memory" | null>(null)
  const close = (open: boolean) => !open && setOpened(null)
  const lines: [string, string][] = []
  if (about.took !== undefined)
    lines.push([words.took, formatDuration(about.took)])
  lines.push([words.cost, about.cost ? formatCost(about.cost) : words.unknown])
  if (about.searches) lines.push([words.searches, formatNumber(about.searches)])
  return (
    <>
      <DropdownMenu>
        <Tooltip>
          <TooltipTrigger
            render={
              <DropdownMenuTrigger
                render={
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    aria-label={t.run.usage}
                    className="touch-target text-muted-foreground [--touch-w:2.125rem] data-popup-open:bg-muted"
                  />
                }
              />
            }
          >
            <EllipsisIcon className="size-4" />
          </TooltipTrigger>
          <TooltipContent side="bottom">{t.run.usage}</TooltipContent>
        </Tooltip>
        <DropdownMenuContent align="start" className="min-w-44 text-xs">
          <div className="px-2 py-0.5">
            {lines.map(([label, value]) => (
              <div
                key={label}
                className="flex items-center justify-between gap-4 py-0.5"
              >
                <span className="text-muted-foreground">{label}</span>
                <span className="tabular-nums">{value}</span>
              </div>
            ))}
          </div>
          {(about.agents.length > 0 || about.remembered.length > 0) && (
            <DropdownMenuSeparator />
          )}
          {about.agents.length > 0 && (
            <DropdownMenuItem
              onClick={() => setOpened("details")}
              className="py-1 pr-2 text-xs text-muted-foreground"
            >
              <InfoIcon className="size-3.5!" />
              {words.details}
            </DropdownMenuItem>
          )}
          {about.remembered.length > 0 && (
            <DropdownMenuItem
              onClick={() => setOpened("memory")}
              className="py-1 pr-2 text-xs text-muted-foreground"
            >
              <MemoryIcon className="size-3.5!" />
              {t.run.memory.used(about.remembered.length)}
            </DropdownMenuItem>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      <UsageDialog
        cost={about.cost}
        agents={about.agents}
        open={opened === "details"}
        onOpenChange={close}
      />
      <UsedMemoriesDialog
        memories={about.remembered}
        open={opened === "memory"}
        onOpenChange={close}
      />
    </>
  )
}

// A row of the usage dialog, or an agent's group of them: on the dialog's columns, its highlight 8px from the dialog's
// sides and rounded 12, as the close button is, so both are concentric with the dialog's corners; the words stay put.
const ROW = "col-span-full -mx-2 grid grid-cols-subgrid rounded-lg px-2"

/** Each agent by name and the model it used (the main agent's first, then those it handed work to), by kind of token as
 * each is priced: the input read from and written to the cache apart from the rest, kinds not used left out. With more
 * than one, the total comes first, as the menu shows it, and a line parts each from the next. Under the pointer, a
 * kind's row is highlighted, and the agent's whole group from its own row, as its cost is theirs together. */
function UsageDialog({
  cost,
  agents,
  open,
  onOpenChange,
}: {
  cost: Cost | null
  agents: About["agents"]
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const t = useT()
  const words = t.run.about
  const groups = agents.map((each) => {
    const { usage, cost: spent } = each
    const kinds: [string, number, number | undefined][] = [
      [
        words.input,
        usage.input - usage.cached - usage.cache_write,
        spent?.input,
      ],
      [words.cached, usage.cached, spent?.cached],
      [words.cacheWrite, usage.cache_write, spent?.cache_write],
      [words.output, usage.output, spent?.output],
      [words.searches, each.searches ?? 0, spent?.search],
    ]
    return {
      agent: each.agent,
      model: each.model,
      name: each.name,
      cost: spent ? formatCost(spent) : words.unknown,
      kinds: kinds.filter(([, tokens]) => tokens > 0),
    }
  })
  const several = groups.length > 1
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* The last row's highlight 8px from the bottom as from the sides, its words 14px from it as the title's are from
          the top. */}
      <DialogContent className="flex max-h-[min(36rem,calc(100dvh-2rem))] flex-col pt-2.5 pb-2 sm:max-w-md">
        <DialogTitle className="flex h-8 items-center pr-8">
          {words.details}
        </DialogTitle>
        <div className="-mx-4 min-h-0 scroll-fade overflow-y-auto px-4">
          <div className="grid grid-cols-[1fr_auto_auto] gap-x-4">
            {several && (
              <div className={ROW}>
                <span className="col-span-2 py-1.5 font-medium">
                  {words.total}
                </span>
                <span className="py-1.5 text-right font-medium tabular-nums">
                  {cost ? formatCost(cost) : words.unknown}
                </span>
              </div>
            )}
            {groups.map((group, index) => (
              <Fragment key={index}>
                {several && <div className="col-span-3 my-1.5 border-t" />}
                <div
                  className={cn(
                    ROW,
                    "[@media(hover:hover)]:has-[>[data-head]:hover]:bg-accent"
                  )}
                >
                  <div data-head className={ROW}>
                    <span className="col-span-2 flex min-w-0 items-center gap-2 py-1.5">
                      <ProviderIcon
                        model={group.model}
                        className="size-4 shrink-0"
                      />
                      <span className="shrink-0 font-medium">
                        {agentName(group.agent)}
                      </span>
                      <span className="truncate text-muted-foreground">
                        {group.name}
                      </span>
                    </span>
                    <span className="py-1.5 text-right font-medium tabular-nums">
                      {group.cost}
                    </span>
                  </div>
                  {group.kinds.map(([label, tokens, dollars]) => (
                    <div key={label} className={cn(ROW, "hover:bg-accent")}>
                      <span className="py-1.5 pl-6 text-muted-foreground">
                        {label}
                      </span>
                      <span className="py-1.5 text-right tabular-nums">
                        {formatNumber(tokens)}
                      </span>
                      <span className="py-1.5 text-right text-muted-foreground tabular-nums">
                        {dollars === undefined ? "" : formatDollars(dollars)}
                      </span>
                    </div>
                  ))}
                </div>
              </Fragment>
            ))}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}

/** Pace incoming characters with lib/reveal.ts. Keep streaming markup until the final
 * character finishes fading; show static, replaced or reduced-motion text in full. */
function useRevealed(text: string, writing: boolean): [string, boolean] {
  const [moving] = useState(() => !reducedMotion())
  const [shown, setShown] = useState(writing && moving ? "" : text)
  // The text whose last character has faded in.
  const [faded, setFaded] = useState(writing ? null : text)
  // The pace, and the text it paced so far.
  const pacing = useRef<{ pace: Pace; text: string } | null>(null)
  if (!text.startsWith(shown) || (!moving && shown !== text)) {
    setShown(text)
    setFaded(text)
  }
  useEffect(() => {
    if (!moving) return
    const was = pacing.current
    const pacer =
      was && text.startsWith(was.text.slice(0, was.pace.shown))
        ? was
        : { pace: new Pace(text.length), text }
    pacer.text = text
    pacing.current = pacer
    // A step now, as more has come, and one every STEP_MS while there is more to show; what it lets in is shown at
    // the next frame.
    let frame = 0
    let timer = 0
    const step = () => {
      const count = pacer.pace.step(text.length, performance.now(), !writing)
      if (!frame)
        frame = requestAnimationFrame(() => {
          frame = 0
          setShown(text.slice(0, cut(text, pacer.pace.shown)))
        })
      if (count < text.length) timer = window.setTimeout(step, STEP_MS)
    }
    step()
    return () => {
      clearTimeout(timer)
      cancelAnimationFrame(frame)
    }
  }, [text, moving, writing])
  const done = !writing && shown === text
  useEffect(() => {
    if (!done || faded === text) return
    const timer = setTimeout(() => setFaded(text), FADE_MS)
    return () => clearTimeout(timer)
  }, [done, faded, text])
  return [shown, !done || faded !== text]
}

/** Render replies in place. Reuse streamed replies without a second entrance animation. Words said on the way, seen
 * being written, are drawn here too, under the same key as while they were written, so the reveal goes on (as a reply's
 * does once logged) and the row keeps its height: no actions under them, as none under words still being written. */
export function Reply({
  text,
  time,
  about,
  pinned = false,
  writing = false,
  rise = true,
  actions = true,
}: {
  text: string
  time?: number
  about?: About
  pinned?: boolean // the conversation's last reply, whose buttons stay
  writing?: boolean
  rise?: boolean
  actions?: boolean // a reply's copy button, time and details; not under commentary
}) {
  const [shown, coming] = useRevealed(text, writing)
  const streaming = writing || shown !== text
  return (
    <div
      aria-busy={streaming || undefined}
      className={cn("group/message space-y-1", !writing && rise && "arrive")}
    >
      <Markdown text={shown} streaming={coming} className="text-sm leading-6" />
      {actions && !writing && (
        <MessageActions
          text={streaming ? undefined : text}
          time={time}
          about={about}
          pinned={pinned}
          // The button's background overhangs the text, so its icon sits closer to the text's edge.
          className="-ms-1.5"
        />
      )}
    </div>
  )
}

/** The main agent thinking: three lights and a word, in a row that folds open and shut (as a plan's steps do) and is
 * there the whole run, folded or not. Its gap from the row above is its own, inside the fold, so folded it takes no
 * room at all. It opens and shuts as what arrives does, easing out. Shutting, it fades where it is, the fold
 * closing from below, so its word never slides up. Words written in its place (`replaced`) take it at once: their first
 * line is where its word was, so it goes in that frame and they fade in there, rather than the two crossing. */
export function ThinkingRow({
  shown,
  replaced = false,
}: {
  shown: boolean
  replaced?: boolean
}) {
  const t = useT()
  const swapped = !shown && replaced
  // Folding: overlay scrollbars flash at every resize (index.css), so they hide while it moves.
  const [moving, setMoving] = useState(false)
  const [was, setWas] = useState(shown)
  if (shown !== was) {
    setWas(shown)
    setMoving(!swapped)
  }
  return (
    <div
      inert={!shown}
      data-gone={shown ? undefined : ""}
      data-swapped={swapped || undefined}
      data-moving={moving || undefined}
      onTransitionEnd={(event) => {
        if (event.target === event.currentTarget) setMoving(false)
      }}
      className="group/thinking -mt-6 grid grid-rows-[1fr] transition-[grid-template-rows,opacity,filter] duration-300 ease-(--ease-out) data-gone:grid-rows-[0fr] data-gone:opacity-0 data-gone:blur-[2px] data-swapped:transition-none motion-reduce:transition-none in-data-settled:starting:grid-rows-[0fr] in-data-settled:starting:opacity-0 in-data-settled:starting:blur-[2px]"
    >
      {/* Empty once shut, so its endless animations don't draw every frame of the reply below. */}
      <div className="min-h-0 overflow-hidden">
        {(shown || moving) && (
          <div className="flex items-center gap-2 pt-6 text-sm leading-6 text-muted-foreground">
            <span aria-hidden className="thinking-wave">
              <span />
              <span />
              <span />
            </span>
            <span className="shimmer">{t.run.thinking}</span>
          </div>
        )}
      </div>
    </div>
  )
}

/** What the main agent said on the way, where it said it: its words, without a reply's actions. */
export function Commentary({ text }: { text: string }) {
  return <Markdown text={text} className="arrive text-sm leading-6" />
}

/** When a message came, as time ago, kept current; the date and the time in full in its tooltip. */
function TimeAgo({ time }: { time: number }) {
  const now = useNow(true, 30_000)
  return (
    <Tooltip>
      <TooltipTrigger
        render={<time dateTime={new Date(time * 1000).toISOString()} />}
      >
        {timeAgo(time, now)}
      </TooltipTrigger>
      <TooltipContent side="bottom">{formatDateTime(time)}</TooltipContent>
    </Tooltip>
  )
}
