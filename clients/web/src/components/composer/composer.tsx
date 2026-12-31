import {
  useEffect,
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type Ref,
} from "react"
import { cn } from "cn"

import { Button } from "@/components/ui/button"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import { AttachmentTiles, DropOverlay } from "@/components/attachments"
import { ComputerIcon } from "@/components/computer-icon"
import {
  AttachMenu,
  menuRowId,
  type MenuRow,
} from "@/components/composer/attach-menu"
import {
  ArrowUpIcon,
  PaperclipIcon,
  PlusIcon,
  SpinnerIcon,
  StopIcon,
} from "@/components/icons"
import { preloadMarkdown } from "@/components/markdown/markdown"
import { showError } from "@/components/notice"
import { ScreenshotViewer } from "@/components/screenshot-viewer"
import { useAttachments, useFileDrop } from "@/hooks/use-attachments"
import { editDraft, setDraft, useDraft } from "@/hooks/use-drafts"
import { NUDGE_MS } from "@/hooks/use-flash"
import { type Approval, type Decision, type Pending } from "@/lib/api"
import { type Attachment } from "@/lib/attachments"
import { useT } from "@/lib/i18n"
import { isComposing, shortcutLabel } from "@/lib/keys"
import {
  findNames,
  PICKED,
  PICKED_END,
  pieces,
  plainMentions,
} from "@/lib/mentions"
import { reducedMotion } from "@/lib/motion"
import { Kbd } from "@/components/ui/kbd"
import { QuestionRow } from "@/components/composer/question-row"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  cardLines,
  holderSent,
  holdersOf,
  offersAlways,
  type Holder,
} from "@/lib/approval-card"
import { Queue } from "@/components/composer/queue"
import {
  AnswerPair,
  type Ask,
  useAnswerKeys,
} from "@/components/composer/answers"

/**
 * The agent asking the user to take the desktop over, and why: answered by taking it (which opens the desktop) or by
 * skipping it (which hands it straight back, for the agent to carry on without).
 */
type Takeover = {
  text: string
  onTakeOver: () => void
  onSkip: () => void
}

// What comes into the composer's corner fades in, and what it takes the place of goes at once: the answers, as the
// question's row opens, and the stop and send buttons, which also grow a little into place. Those two are 32px,
// with 4px round them, so their middle stays where a 40px one's was, in line with the text and the corner. They are
// filled with the theme's accent, the icon in the surface's color as on the default black.
const ANSWERS =
  "transition-opacity duration-300 ease-(--ease-drawer) motion-reduce:transition-none starting:opacity-0"

const CORNER_BUTTON =
  "m-1 touch-target rounded-full bg-(--theme-accent) text-background duration-200 ease-(--ease-out) hover:bg-(--theme-accent)/80 motion-reduce:transition-none starting:scale-90 starting:opacity-0"

// The text box's box and type: 24 a line, 8 above and below, and room for a scrollbar, which takes room on some systems.
const TEXT =
  "block max-h-52 min-h-10 px-1 py-2 text-sm leading-6 whitespace-pre-wrap [scrollbar-gutter:stable]"

/** The @ typed before the caret and what follows it up to the caret: where it starts and ends, and what was typed
 * after it. An @ inside a word, as in an email address, starts none. */
function typedAt(text: string, caret: number) {
  const found = /(?<![A-Za-z0-9_])@([^\s@]*)$/.exec(text.slice(0, caret))
  return found
    ? { start: found.index, end: caret, query: found[1].toLowerCase() }
    : null
}

/** Whether a row's words could be what was typed after an @: a word of them starts with it, or holds it where words
 * have no spaces between them (Chinese). */
function fits(words: string, query: string) {
  return words
    .toLowerCase()
    .split(/\s+/)
    .some((word) =>
      /^\w*$/.test(word) ? word.startsWith(query) : word.includes(query)
    )
}

// The list's row for adding files; a computer's row is keyed by its id.
const FILES = "files"

// How long a message may be on its way before the send button turns: a wait shorter than this reads as instant.
const SLOW_SEND_MS = 150

// The text box's height with one line in it, and with a second line begun.
const ONE_LINE = 40
const SECOND_LINE = ONE_LINE + 12

/** Compose goals and steering messages, or answer approval and takeover requests.
 * Typed text during approval becomes the rejection reason. Takeover replaces the input.
 * While a run works, send nonempty text and stop when empty.
 * Questions provide their own decline or skip action. */
export function Composer({
  draftKey,
  onSubmit,
  onStop,
  running,
  blocked,
  approval = null,
  onAnswer,
  takeover = null,
  choice = null,
  queued = [],
  onWithdraw,
  computers = [],
  onComputers,
  placeholder,
  suggestion = "",
  autoFocus,
  ref,
  className,
}: {
  draftKey: string // whose draft it shows (use-drafts)
  // `clear` empties the draft, called once the message shows, so the two happen in one paint.
  // `attachments` are what was uploaded with it.
  onSubmit: (
    goal: string,
    queue: boolean,
    clear: () => void,
    attachments: Attachment[]
  ) => Promise<unknown>
  onStop?: () => void
  running: boolean
  blocked: string | null // why a new task cannot start now, if it cannot
  approval?: Approval | null // the step the open run waits for the user to approve
  // True once answered. `always` approves the step and keeps its allow entry in that holder's list.
  onAnswer?: (
    decision: Decision,
    note: string,
    always?: Holder
  ) => Promise<boolean>
  takeover?: Takeover | null
  choice?: { accept: () => Promise<boolean>; browse: () => void } | null // the open question's options, with nothing written
  queued?: Pending[] // sent to the run in progress, not read by its agents yet
  onWithdraw?: (message: Pending) => void
  // The saved computers an @ names, as `@name` in the text; `off`, one that could not connect. `onComputers` loads
  // them again as the list opens, so one saved since shows.
  computers?: { id: string; name: string; off: boolean }[]
  onComputers?: () => void
  placeholder: string
  suggestion?: string // the answer the open question expects typed, shown as the placeholder: Tab or → writes it in
  autoFocus?: boolean
  ref?: Ref<HTMLTextAreaElement>
  className?: string
}) {
  const t = useT()
  const goal = useDraft(draftKey)
  // Bound to the conversation open as it renders, so a message that finishes sending after another one was opened
  // clears its own conversation's draft. Something written loads what shows the reply meanwhile.
  const onGoalChange = (text: string) => {
    if (text.trim()) void preloadMarkdown()
    setDraft(draftKey, text)
  }
  const [sending, setSending] = useState(false)
  // The send button turns once a message has been on its way a moment, as to a runtime on another machine; sooner, it
  // would flash on every send.
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    if (!sending) return
    const timer = window.setTimeout(() => setSlow(true), SLOW_SEND_MS)
    return () => {
      window.clearTimeout(timer)
      setSlow(false)
    }
  }, [sending])
  const attachments = useAttachments(draftKey)
  const canSend =
    goal.trim() !== "" && !blocked && !sending && attachments.ready
  const declining = approval !== null && goal.trim() !== ""
  // A step is answered once: its buttons and keys rest until the run moves on.
  const [answered, setAnswered] = useState<string | null>(null)
  const waiting = approval !== null && answered !== approval.id
  async function answer(decision: Decision, note = "", always?: Holder) {
    if (!approval || !onAnswer) return false
    setAnswered(approval.id)
    const done = await onAnswer(decision, note, always)
    if (!done) setAnswered(null)
    return done
  }
  // "Always allow…" opens the entry it would save before anything is saved: the step it was opened for, and the list
  // chosen to save it to. A step with no entry, or with one this page cannot show, has no such answer.
  const holders = approval ? holdersOf(approval, t.composer.approval) : []
  const [grantFor, setGrantFor] = useState<string | null>(null)
  const granting = approval !== null && grantFor === approval.id
  const [saveTo, setSaveTo] = useState<Holder>("user")
  const holder = holderSent(holders, saveTo)
  const textarea = useRef<HTMLTextAreaElement>(null)
  // A step waits while the agent has the desktop and a takeover while the user has it, so the two never meet.
  const asking = !approval ? takeover : null
  // What the composer asks, as one pair of answers that its buttons and its keys both give.
  const ask: Ask | null = granting
    ? {
        key: "always",
        decline: {
          label: t.composer.approval.back,
          onClick: () => setGrantFor(null),
          disabled: !waiting,
        },
        accept: {
          label: t.composer.approval.alwaysConfirm,
          onClick: () => answer("approve", "", holder),
          disabled: !waiting,
        },
      }
    : approval
      ? {
          // Something written goes as the reason to decline the step, which the primary answer then sends, and Enter
          // too, as it sends anything written; declining without it keeps it. One pair throughout, so writing changes
          // only that answer's words.
          key: "approval",
          decline: {
            label: t.composer.approval.decline,
            onClick: () => answer("reject"),
            disabled: !waiting,
          },
          accept: {
            label: (
              <span className="swap">
                <span
                  data-hidden={declining ? "before" : undefined}
                  aria-hidden={declining}
                >
                  {t.composer.approval.approve}
                </span>
                <span
                  data-hidden={declining ? undefined : ""}
                  aria-hidden={!declining}
                >
                  {t.composer.send}
                </span>
              </span>
            ),
            onClick: () => (declining ? submit() : answer("approve")),
            disabled: !waiting || (declining && sending),
            byEnter: !declining,
          },
        }
      : asking
        ? {
            key: "takeover",
            decline: {
              label: t.composer.takeover.skip,
              onClick: asking.onSkip,
            },
            accept: {
              label: t.liveView.takeOver,
              onClick: asking.onTakeOver,
            },
          }
        : null
  useAnswerKeys(
    ask && {
      ...(!ask.decline.disabled && { Escape: ask.decline.onClick }),
      ...(!ask.accept.disabled &&
        ask.accept.byEnter !== false && { Enter: ask.accept.onClick }),
    },
    textarea
  )
  // Files go with a message that starts a run, an answer to the main agent's question too (its turn has ended), not
  // with one steering a run at work or answering a step or a takeover.
  const attachable = !running && !approval && !asking
  // The plus button's list, open until a row is picked, the text changes or loses the focus, Esc, or plus again; and
  // while an @ is typed that could start a row's words ("@", "@檔", "@Lin"), until Esc closes it for that @: the
  // computers it may name, a message to a run at work too, then adding files. With as many files as a message takes
  // it opens all the same: picking more says so (use-attachments).
  const menuId = useId()
  const [menu, setMenu] = useState(false)
  const [caret, setCaret] = useState<number | null>(null) // while the text has the focus and nothing is selected
  const [dismissed, setDismissed] = useState<number | null>(null)
  const typed =
    caret !== null && !approval && !asking ? typedAt(goal, caret) : null
  if (dismissed !== null && dismissed !== typed?.start) setDismissed(null)
  // What was typed for it goes first, an edit of the text box's own that undo brings back.
  function pickFiles() {
    const text = textarea.current
    if (!menu && typed && text) {
      text.setSelectionRange(typed.start, typed.end)
      document.execCommand("delete")
    }
    setMenu(false)
    picker.current?.click()
  }
  // The computer's name takes the place of what was typed after the @, as typing it would.
  function mention(name: string) {
    const text = textarea.current
    if (!typed || !text) return
    text.setSelectionRange(typed.start, typed.end)
    document.execCommand("insertText", false, `${PICKED}${name}${PICKED_END}`)
  }
  // A row picked: its computer named in the text, or files to add.
  function choose(row: MenuRow) {
    if (row.key === FILES) pickFiles()
    else mention(row.label)
  }
  const named: MenuRow[] =
    typed && !menu
      ? computers
          .filter((each) => fits(each.name, typed.query))
          .map(({ id, name, off }) => ({
            key: `computer-${id}`,
            label: name,
            computer: id,
            off,
          }))
      : []
  const files =
    attachable &&
    (menu || (typed !== null && fits(t.composer.attachments.add, typed.query)))
  const rows: MenuRow[] = [
    ...named,
    ...(files
      ? [
          {
            key: FILES,
            label: t.composer.attachments.add,
            icon: PaperclipIcon,
            apart: named.length > 0,
          },
        ]
      : []),
  ]
  const listed =
    rows.length > 0 && (menu || (typed !== null && dismissed !== typed.start))
  // The row Enter picks: the one the arrows or the pointer last chose for this @ (or the plus button's list), else
  // the first that can be.
  const listFor = menu ? -1 : (typed?.start ?? null)
  const [chosen, setChosen] = useState<{ at: number | null; key: string }>()
  const picks = rows.filter((row) => !row.off)
  const active =
    picks.find((row) => chosen?.at === listFor && row.key === chosen.key) ??
    picks[0]
  const pointAt = (key: string) => setChosen({ at: listFor, key })
  function step(by: number) {
    if (picks.length === 0) return
    const at = active ? picks.indexOf(active) : -1
    pointAt(picks[(at + by + picks.length) % picks.length].key)
  }
  // The computers picked into the text, each one piece: shown with its icon (the text box's copy, below), deleted
  // whole, stepped over by the arrows and never split by a click.
  const spans = findNames(
    goal,
    computers.map((each) => each.name),
    PICKED,
    PICKED_END
  )
  const marking = spans.length > 0
  const mirror = useRef<HTMLDivElement>(null)
  // The copy scrolls with the text box, from the moment it shows: a text past the box's height is scrolled already.
  useLayoutEffect(() => {
    if (mirror.current && textarea.current)
      mirror.current.scrollTop = textarea.current.scrollTop
  }, [goal, marking])
  function keepWhole(text: HTMLTextAreaElement) {
    const at = text.selectionStart
    if (at !== text.selectionEnd) return
    const inside = spans.find((each) => at > each.start && at < each.end)
    if (inside) {
      const nearer =
        at - inside.start < inside.end - at ? inside.start : inside.end
      text.setSelectionRange(nearer, nearer)
    }
  }
  // The computers are loaded again as an @ opens the list, so one saved meanwhile shows.
  const opening = typed?.start ?? null
  useEffect(() => {
    if (opening !== null) onComputers?.()
  }, [opening, onComputers])
  // Files dropped, picked or pasted: whatever fails before they upload is said in a notice, as a failed upload is.
  function attach(files: File[]) {
    try {
      attachments.add(files)
    } catch (error) {
      console.error(error)
      showError(
        t.composer.attachments.failed(files.map((file) => file.name).join(", "))
      )
    }
  }
  const dragging = useFileDrop(attachable, attach)
  const picker = useRef<HTMLInputElement>(null)
  // What the composer asks, in the row over its text: a step to approve, or the takeover the agent asks.
  // A step's card says first, in plain words, why it waits, and under that what code read of the step.
  const lines = approval ? cardLines(approval, t.composer.approval) : null
  const question = lines ? lines.sentence : asking ? asking.text : null
  const detail = lines?.fact ?? null
  // The screen the step was decided from, its target marked (middleware/approvals.py), to see what it will act on.
  const shot = approval?.screenshot
    ? { run: approval.run, name: approval.screenshot }
    : null
  // Kept while its row folds away, so it does not go blank as it closes.
  const [asked, setAsked] = useState({
    question,
    detail,
    shot,
    approval,
    granting,
  })
  if (
    question !== null &&
    (question !== asked.question ||
      detail !== asked.detail ||
      approval !== asked.approval ||
      granting !== asked.granting)
  )
    setAsked({ question, detail, shot, approval, granting })
  const [viewing, setViewing] = useState(false)
  // The row is opening or closing, which the conversation follows a frame at a time (index.css).
  const [opened, setOpened] = useState(question !== null)
  const [moving, setMoving] = useState(false)
  if (opened !== (question !== null)) {
    setOpened(question !== null)
    setMoving(true)
  }
  // Past one line, or under a question, the text takes the composer's width and its buttons a row of their own below
  // it; one line on its own sits between them. Files leave it as it is: their row opens and closes over it, so adding
  // or taking off the last one moves nothing else. Once past a line it stays so until emptied, so it does not flip back
  // as the wider text box fits that line again.
  const [grown, setGrown] = useState(false)
  if (grown && !goal) setGrown(false)
  useLayoutEffect(() => {
    if (!grown && (textarea.current?.scrollHeight ?? 0) > SECOND_LINE)
      setGrown(true)
  }, [goal, grown])
  const stacked = grown || question !== null
  // As the text, plus and send switch between one row and two, they move from where they were rather than jump, and
  // the grid's height eases along: each part slides from its old place in the grid to its new one while the grid grows
  // or shrinks, cut to that height (FLIP). Places are taken from the grid's top, which the height moves with. With
  // motion reduced it switches at once.
  const grid = useRef<HTMLDivElement>(null)
  const placed = useRef<{
    stacked: boolean
    height: number
    parts: Map<Element, { x: number; y: number }>
  } | null>(null)
  useLayoutEffect(() => {
    const box = grid.current
    if (!box) return
    // Where everything ends up, taken before anything moves, by offsets, which a part's slide and the grid's eased
    // height leave out: a switch in the middle of another starts from these. The grid is as tall as its lowest part
    // and its padding.
    const parts = [...box.children].filter(
      (each): each is HTMLElement =>
        each instanceof HTMLElement && each.getClientRects().length > 0
    )
    const now = {
      stacked,
      height:
        Math.max(...parts.map((each) => each.offsetTop + each.offsetHeight)) -
        box.offsetTop +
        parseFloat(getComputedStyle(box).paddingBottom),
      parts: new Map(
        parts.map((each) => [
          each as Element,
          {
            x: each.offsetLeft - box.offsetLeft,
            y: each.offsetTop - box.offsetTop,
          },
        ])
      ),
    }
    const was = placed.current
    placed.current = now
    if (!was || was.stacked === stacked || reducedMotion()) return
    const timing = { duration: 300, easing: "cubic-bezier(0.32, 0.72, 0, 1)" }
    box.animate(
      [
        { height: `${was.height}px`, overflow: "clip" },
        { height: `${now.height}px`, overflow: "clip" },
      ],
      timing
    )
    for (const [part, to] of now.parts) {
      const from = was.parts.get(part)
      if (!from || (from.x === to.x && from.y === to.y)) continue
      part.animate(
        [
          { translate: `${from.x - to.x}px ${from.y - to.y}px` },
          { translate: "0 0" },
        ],
        timing
      )
    }
  })
  const [hint, setHint] = useState(false)
  const [stopTip, setStopTip] = useState(false)
  const hintTimer = useRef<number>(undefined)
  useEffect(() => () => window.clearTimeout(hintTimer.current), [])
  useImperativeHandle(ref, () => textarea.current!, [])

  function follow(text: HTMLTextAreaElement) {
    setCaret(
      text.selectionStart === text.selectionEnd ? text.selectionStart : null
    )
  }

  function showHint() {
    setHint(true)
    window.clearTimeout(hintTimer.current)
    hintTimer.current = window.setTimeout(() => setHint(false), NUDGE_MS)
  }

  // `queue`: while the run works, the message waits for it to end rather than steering it.
  async function submit(event?: FormEvent, queue = false) {
    event?.preventDefault()
    if (!canSend) return
    setSending(true)
    const sent = attachments.list
    // What was sent leaves the draft; what was written after it while it went stays. A draft changed before that point
    // is left as it is.
    const clear = () => {
      editDraft(draftKey, (now) =>
        now.startsWith(goal) ? now.slice(goal.length).trimStart() : now
      )
      attachments.clear(sent)
    }
    if (approval && onAnswer) {
      // A note goes as the user sees it: a picked computer's marker is the composer's own.
      if (await answer("reject", plainMentions(goal).trim())) clear()
    } else {
      await onSubmit(goal.trim(), queue, clear, sent)
    }
    setSending(false)
  }

  async function takeRecommended() {
    setSending(true)
    await choice?.accept()
    setSending(false)
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (isComposing(event.nativeEvent)) return
    // A picked computer goes whole on Backspace or Delete, and the arrows step over it.
    const text = event.currentTarget
    const at = text.selectionStart
    if (
      text.selectionEnd === at &&
      !event.altKey &&
      !event.ctrlKey &&
      !event.metaKey &&
      !(listed && !event.shiftKey)
    ) {
      const back = event.key === "Backspace" || event.key === "ArrowLeft"
      const piece = spans.find((each) =>
        back
          ? at > each.start && at <= each.end
          : at >= each.start && at < each.end
      )
      if (piece && (event.key === "Backspace" || event.key === "Delete")) {
        event.preventDefault()
        text.setSelectionRange(piece.start, piece.end)
        document.execCommand("delete")
        return
      }
      if (
        piece &&
        !event.shiftKey &&
        (event.key === "ArrowLeft" || event.key === "ArrowRight")
      ) {
        event.preventDefault()
        const to = back ? piece.start : piece.end
        text.setSelectionRange(to, to)
        return
      }
    }
    // While the list is open, the arrows move between its rows, Enter or Tab picks the active one and Esc closes it.
    // With no row it can pick (every computer greyed), Enter and Tab do as they would without it.
    if (listed && !event.shiftKey) {
      const picking = active && (event.key === "Enter" || event.key === "Tab")
      if (picking || ["Escape", "ArrowUp", "ArrowDown"].includes(event.key))
        event.preventDefault()
      if (picking) return choose(active)
      if (event.key === "Escape")
        return menu ? setMenu(false) : setDismissed(typed?.start ?? null)
      if (event.key === "ArrowUp") return step(-1)
      if (event.key === "ArrowDown") return step(1)
    }
    // Enter sends, Shift+Enter adds a line, ⌘/Ctrl+Enter queues the message for when the run in progress ends. With
    // nothing written, a step waiting for approval takes it, to approve.
    const key = event.shiftKey ? "" : event.key
    if (
      suggestion &&
      !goal &&
      (key === "Tab" || key === "ArrowRight") &&
      !event.altKey &&
      !event.ctrlKey &&
      !event.metaKey
    ) {
      event.preventDefault()
      onGoalChange(suggestion)
      return
    }
    if (choice && !goal.trim() && key === "ArrowUp") {
      event.preventDefault()
      choice.browse()
      return
    }
    if (key !== "Enter" || (approval && !declining)) return
    event.preventDefault()
    // A held Enter sends nothing: its repeats may come from a press meant for something else, as a picture's markup.
    if (event.repeat) return
    // With nothing written, Enter takes the recommended answer, unless files wait to go with an answer of one's own.
    if (choice && !goal.trim() && attachments.list.length === 0) {
      if (blocked) showHint()
      else if (!sending) void takeRecommended()
      return
    }
    if (goal.trim() && blocked) showHint()
    else submit(undefined, event.metaKey || event.ctrlKey)
  }

  const stop = (
    <Tooltip
      key="stop"
      open={stopTip || hint}
      onOpenChange={(open) => {
        setStopTip(open)
        if (!open) setHint(false)
      }}
    >
      <TooltipTrigger
        render={
          <Button
            type="button"
            size="icon-sm"
            className={CORNER_BUTTON}
            aria-label={t.composer.stop}
            onClick={onStop}
          />
        }
      >
        <StopIcon className="size-5" />
      </TooltipTrigger>
      <TooltipContent>{hint ? blocked : t.composer.stop}</TooltipContent>
    </Tooltip>
  )

  return (
    <div className={cn("relative", className)}>
      {asked.shot && (
        <ScreenshotViewer
          run={asked.shot.run}
          shots={[{ name: asked.shot.name, label: asked.question ?? "" }]}
          index={viewing ? 0 : null}
          onIndexChange={(index) => setViewing(index !== null)}
        />
      )}
      {dragging && <DropOverlay />}
      <Queue
        messages={queued}
        hidden={question !== null || !!asking}
        onWithdraw={onWithdraw}
      />
      {/* Opaque, in dark mode too: the muted tint is mixed in, not see-through. */}
      <form
        onSubmit={submit}
        className="relative rounded-4xl border bg-composer shadow-[0_2px_8px_rgb(0_0_0/0.04)]"
      >
        <QuestionRow
          question={question}
          asked={asked}
          moving={moving}
          onMoved={() => setMoving(false)}
          onView={() => setViewing(true)}
        />
        {/* The focus stays put, so a screen reader hears the question as it appears. */}
        <span className="sr-only" aria-live="polite">
          {[question, detail].filter(Boolean).join(" ")}
        </span>
        <label htmlFor="goal" className="sr-only">
          {t.composer.goal}
        </label>
        {listed && (
          <AttachMenu
            id={menuId}
            label={
              named.length > 0 ? t.composer.mention : t.composer.attachments.add
            }
            rows={rows}
            active={active?.key}
            onPoint={pointAt}
            onChoose={choose}
          />
        )}
        <AttachmentTiles
          draft={draftKey}
          list={attachments.list}
          onRemove={attachments.remove}
          onRetry={attachments.retry}
        />
        {/* One grid, so the text box stays the same element (and keeps the focus) as the buttons move under it. Its
          rows keep to their content while its height eases past it, rather than stretching to fill it. */}
        <div
          ref={grid}
          className={cn(
            "grid grid-cols-[auto_minmax(0,1fr)_auto] content-start items-end gap-x-2 p-2",
            granting && "pt-2.5"
          )}
          style={{
            gridTemplateAreas: stacked
              ? '"text text text" "plus . corner"'
              : '"plus text corner"',
          }}
        >
          {/* In the corner opposite send, the same size and as far from the edges: it opens its list, as a typed @ does,
            and turns to a cross while it is open, keeping the focus in the text, where the list's keys work. There only
            while files can go. */}
          {attachable && (
            <Tooltip>
              <TooltipTrigger
                render={
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    className="touch-target m-1 rounded-full [grid-area:plus]"
                    aria-label={t.composer.attachments.add}
                    aria-haspopup="listbox"
                    aria-expanded={listed}
                    aria-controls={listed ? menuId : undefined}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => {
                      textarea.current?.focus()
                      setMenu(!listed)
                      if (listed) setDismissed(typed?.start ?? null)
                    }}
                  />
                }
              >
                <PlusIcon
                  className={cn(
                    "transition-transform duration-200 ease-(--ease-out) motion-reduce:transition-none",
                    listed && "rotate-45"
                  )}
                />
              </TooltipTrigger>
              <TooltipContent>
                {t.composer.attachments.add}
                <Kbd>@</Kbd>
              </TooltipContent>
            </Tooltip>
          )}
          {/* Where the plus button is otherwise, apart from the two answers: the lasting answer, which first opens the
            entry it would save, and then the list to save it to. Not while a reason to decline is being written. */}
          {approval && offersAlways(holders, granting, declining) && (
            <Button
              type="button"
              variant="ghost"
              size="lg"
              className={cn(
                ANSWERS,
                "rounded-full px-2.5 font-normal text-muted-foreground [grid-area:plus]"
              )}
              disabled={!waiting}
              onClick={() => setGrantFor(approval.id)}
            >
              {t.composer.approval.always}
            </Button>
          )}
          {granting && holder && (
            <div
              className={cn(
                ANSWERS,
                "flex items-center gap-2 pl-2.5 text-sm [grid-area:plus]"
              )}
            >
              <span className="text-muted-foreground">
                {t.composer.approval.saveTo}
              </span>
              <Select
                value={holder}
                onValueChange={(value) => setSaveTo(value as Holder)}
              >
                <SelectTrigger aria-label={t.composer.approval.saveTo}>
                  <SelectValue>
                    {(value: Holder) => t.composer.approval.holder[value]}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent>
                  {holders.map((each) => (
                    <SelectItem key={each} value={each}>
                      {t.composer.approval.holder[each]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}
          <input
            ref={picker}
            type="file"
            multiple
            hidden
            onChange={(event) => {
              attach([...(event.target.files ?? [])])
              event.target.value = ""
            }}
          />
          {/* Hidden rather than gone while the takeover is asked, so what was written stays. On a row of its own, its
            words start where the icons under and over it do. */}
          <div
            className={cn(
              "relative min-w-0 [grid-area:text]",
              stacked && "pl-1.5",
              (asking || granting) && "hidden"
            )}
          >
            <div className="relative">
              {/* A computer picked into the text shows its icon in place of the @ and the room after it (as a sent
                  message does), on a copy of the text laid out as the text box lays it out: the text box's own words go
                  clear over it, its caret and selection stay. The icon takes only that room, so the two never part. */}
              {marking && (
                <div
                  ref={mirror}
                  aria-hidden
                  className={cn(
                    TEXT,
                    "pointer-events-none absolute inset-0 overflow-hidden break-words"
                  )}
                >
                  {pieces(goal, spans).map((piece, index) =>
                    piece.name !== undefined ? (
                      <span key={index}>
                        <span className="relative">
                          <span className="invisible">{PICKED}</span>
                          <ComputerIcon
                            id={
                              computers.find((each) => each.name === piece.name)
                                ?.id ?? ""
                            }
                            className="absolute top-1/2 left-0 -translate-y-1/2"
                          />
                        </span>
                        {/* Heavier by a hairline round each letter, not a bolder face, whose letters would be wider than
                            the text box's. */}
                        <span className="[-webkit-text-stroke:0.4px_currentColor]">
                          {piece.text.slice(PICKED.length)}
                        </span>
                      </span>
                    ) : (
                      piece.text
                    )
                  )}
                </div>
              )}
              <textarea
                ref={textarea}
                id="goal"
                value={goal}
                onScroll={(event) => {
                  if (mirror.current)
                    mirror.current.scrollTop = event.currentTarget.scrollTop
                }}
                onChange={(event) => {
                  setMenu(false)
                  onGoalChange(event.target.value)
                  follow(event.currentTarget)
                }}
                onSelect={(event) => {
                  keepWhole(event.currentTarget)
                  follow(event.currentTarget)
                }}
                onFocus={(event) => follow(event.currentTarget)}
                onBlur={() => {
                  setMenu(false)
                  setCaret(null)
                }}
                aria-activedescendant={
                  listed && active ? menuRowId(menuId, active.key) : undefined
                }
                onKeyDown={onKeyDown}
                // A pasted screenshot or file is attached; pasted text goes in as text.
                onPaste={(event) => {
                  const pasted = [...event.clipboardData.files]
                  if (!attachable || pasted.length === 0) return
                  event.preventDefault()
                  attach(pasted)
                }}
                placeholder={placeholder}
                autoFocus={autoFocus}
                rows={1}
                className={cn(
                  TEXT,
                  "relative field-sizing-content w-full resize-none bg-transparent outline-none placeholder:text-muted-foreground placeholder:opacity-(--send-placeholder-opacity)",
                  marking &&
                    "text-transparent caret-foreground selection:bg-foreground/15 selection:text-transparent"
                )}
              />
            </div>
          </div>
          <div className="flex shrink-0 [grid-area:corner]">
            {/* Keyed apart: the stop and send buttons each have their own tooltip, held open by the hint in turn, which
            one passed from either to the other would confuse. */}
            {ask ? (
              <AnswerPair
                key={ask.key}
                decline={ask.decline}
                accept={ask.accept}
                className={ANSWERS}
              />
            ) : running && !goal.trim() ? (
              stop
            ) : (
              // A disabled button gets no pointer events, so the tooltip hangs on a wrapper around it.
              // It says it sends; while the run works, what Enter and ⌘/Ctrl+Enter do; when the message cannot go, why
              // not.
              <Tooltip
                key="send"
                {...(blocked && { open: hint, onOpenChange: setHint })}
              >
                <TooltipTrigger render={<span className="flex rounded-full" />}>
                  <Button
                    type="submit"
                    size="icon-sm"
                    className={CORNER_BUTTON}
                    aria-label={
                      slow
                        ? t.composer.sending
                        : running
                          ? t.composer.send
                          : t.composer.start
                    }
                    disabled={!canSend}
                  >
                    {slow ? (
                      <SpinnerIcon className="size-5" />
                    ) : (
                      <ArrowUpIcon className="size-6" />
                    )}
                  </Button>
                </TooltipTrigger>
                <TooltipContent>
                  {blocked || (
                    <>
                      {t.composer.send}
                      <Kbd>⏎</Kbd>
                      {running && (
                        <>
                          <span className="ml-1.5">{t.composer.queue}</span>
                          <Kbd>{shortcutLabel({ key: "⏎" })}</Kbd>
                        </>
                      )}
                    </>
                  )}
                </TooltipContent>
              </Tooltip>
            )}
          </div>
        </div>
      </form>
    </div>
  )
}
