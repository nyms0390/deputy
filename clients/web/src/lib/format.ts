import type { ComponentType, SVGProps } from "react"

import type { Cost, DesktopStatus, ErrorCode, Status } from "@/lib/api"
import { locale, t } from "@/lib/i18n"
import {
  ArrowUpRightIcon,
  CheckCircleIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  ClickIcon,
  ClockIcon,
  CodeIcon,
  CopyIcon,
  CursorPositionIcon,
  DocumentIcon,
  DragIcon,
  HandIcon,
  KeyboardIcon,
  PencilIcon,
  PlanIcon,
  PointerIcon,
  QuestionIcon,
  RetryIcon,
  ScreenshotIcon,
  ScrollIcon,
  TerminalIcon,
  ToolIcon,
  ZoomInIcon,
} from "@/components/icons"

type Icon = ComponentType<SVGProps<SVGSVGElement>>
type Args = Record<string, unknown>

const held = (args: Args) =>
  typeof args.text === "string" && args.text ? `${args.text} + ` : ""
const clip = (text: string, length = 80) =>
  text.length > length ? `${text.slice(0, length)}…` : text
// Keys as a keyboard labels them: "ctrl+shift+s" as Ctrl+Shift+S, "esc" as Esc.
const KEY_NAMES: Record<string, string> = {
  ctrl: "Ctrl",
  alt: "Alt",
  shift: "Shift",
  win: "Win",
  cmd: "Cmd",
  esc: "Esc",
  pgup: "PgUp",
  pgdn: "PgDn",
}
const keys = (text: unknown) =>
  String(text ?? "")
    .split("+")
    .map(
      (key) =>
        KEY_NAMES[key.toLowerCase()] ??
        key.charAt(0).toUpperCase() + key.slice(1)
    )
    .join("+")

// A path as the working folder holds it: without the folder's own path, which an agent may write in front.
function inFolder(path: string): string {
  return path.replace(/^\/workspace\/[^/]+(\/|$)/, "")
}

// The files and folders a call names; one recorded before it took several has one path.
function pathsOf(args: Args): string[] {
  const paths = Array.isArray(args.paths) ? args.paths : [args.path ?? ""]
  return paths.map(String)
}

// A file or folder by its own name, without the folders it is in, written the Windows way or the Linux one; "" for the
// working folder itself, which has none to show.
const nameOf = (path: string) =>
  inFolder(path)
    .split(/[\\/]/)
    .findLast((part) => part && part !== ".") ?? ""

// A call as the agent made it, an argument a line, its pages as ranges; arguments left out are not shown.
function callLines(args: Args): string {
  return Object.entries(args)
    .filter(([, value]) => value !== null && value !== undefined)
    .map(
      ([name, value]) =>
        `${name}: ${
          typeof value === "string"
            ? value
            : name === "pages"
              ? pageRanges(value)
              : name === "paths" && Array.isArray(value)
                ? value.join(", ")
                : JSON.stringify(value)
        }`
    )
    .join("\n")
}

// Page numbers as ranges: [1, 2, 3, 7] as "1–3, 7".
function pageRanges(pages: unknown): string {
  if (!Array.isArray(pages)) return ""
  const numbers = pages.map(Number).filter(Number.isInteger)
  const ranges: string[] = []
  for (let at = 0; at < numbers.length;) {
    let end = at
    while (numbers[end + 1] === numbers[end] + 1) end++
    ranges.push(
      end > at ? `${numbers[at]}–${numbers[end]}` : String(numbers[at])
    )
    at = end + 1
  }
  return ranges.join(", ")
}

// A page by its site, without the path; an address without one (about:blank, a file) as it is.
function siteOf(url: unknown): string {
  const address = String(url ?? "")
  return (URL.canParse(address) && new URL(address).host) || clip(address)
}

// Text on one line, short enough to stand in a label.
const inline = (text: unknown, length?: number) =>
  clip(String(text ?? ""), length).replace(/\r?\n/g, " ↵ ")

// A step on a web page (the runtime's tools/browser.py), by the names its elements have on the page, where known; null
// for a tool that is not one of them.
function describeBrowserAction(
  tool: string,
  args: Args,
  say: ReturnType<typeof t>["actions"],
  targets: string[]
): { icon: Icon; label: string } | null {
  const names = targets.map((name) => inline(name, 40))
  const page = say.browser
  switch (tool) {
    case "browser_new_page":
      return { icon: ArrowUpRightIcon, label: page.open(siteOf(args.url)) }
    case "browser_navigate_page":
      switch (args.type) {
        case "back":
          return { icon: ChevronLeftIcon, label: page.back }
        case "forward":
          return { icon: ChevronRightIcon, label: page.forward }
        case "reload":
          return { icon: RetryIcon, label: page.reload }
        default:
          return { icon: ArrowUpRightIcon, label: page.goTo(siteOf(args.url)) }
      }
    case "browser_list_pages":
      return { icon: DocumentIcon, label: page.listTabs }
    case "browser_select_page":
      return { icon: ClickIcon, label: page.switchTab }
    case "browser_take_snapshot":
      return { icon: DocumentIcon, label: page.read }
    case "browser_wait_for":
      return {
        icon: ClockIcon,
        label: page.waitFor(
          (Array.isArray(args.text) ? args.text : [args.text]).map((text) =>
            inline(text, 40)
          )
        ),
      }
    case "browser_click":
      return {
        icon: ClickIcon,
        label: page.click(names[0] ?? "", args.dblClick === true),
      }
    case "browser_fill":
      return {
        icon: PencilIcon,
        label: names[0]
          ? page.typeIn(inline(args.value), names[0])
          : say.type(inline(args.value)),
      }
    // Up to three fields are named; of more, two and how many are left. With one of them unknown, how many there are.
    case "browser_fill_form": {
      const count = Array.isArray(args.elements) ? args.elements.length : 0
      const known = names.length === count && names.every(Boolean)
      return {
        icon: PencilIcon,
        label:
          known && count > 0
            ? page.fillIn(count > 3 ? names.slice(0, 2) : names, count)
            : page.fillFields(count),
      }
    }
    case "browser_type_text":
      return { icon: PencilIcon, label: say.type(inline(args.text)) }
    case "browser_press_key":
      return { icon: KeyboardIcon, label: say.key(keys(args.key), "") }
    case "browser_evaluate_script":
      return { icon: CodeIcon, label: page.script }
    case "browser_handle_dialog":
      return {
        icon: ClickIcon,
        label: args.action === "accept" ? page.accept : page.dismiss,
      }
    default:
      return null
  }
}

/** What a tool call did, in a few words, and an icon for it. Where on the screen is the step's screenshot's to show,
 * its target marked: coordinates mean nothing to whoever reads them. `targets`: the names of the page's elements a
 * browser step acts on (lib/browser-page.ts). */
export function describeAction(
  tool: string,
  args: Args,
  say = t().actions,
  targets: string[] = []
): { icon: Icon; label: string } {
  const browser = describeBrowserAction(tool, args, say, targets)
  if (browser) return browser
  if (tool in say.clicks) {
    return {
      icon: ClickIcon,
      label: `${held(args)}${say.clicks[tool]}`,
    }
  }
  switch (tool) {
    case "screenshot":
      return { icon: ScreenshotIcon, label: say.screenshot }
    case "zoom":
      return { icon: ZoomInIcon, label: say.zoom }
    case "left_click_drag":
      return {
        icon: DragIcon,
        label: say.drag,
      }
    case "mouse_move":
      return { icon: PointerIcon, label: say.move }
    case "left_mouse_down":
      return { icon: ClickIcon, label: say.mouseDown }
    case "left_mouse_up":
      return { icon: ClickIcon, label: say.mouseUp }
    case "cursor_position":
      return { icon: CursorPositionIcon, label: say.cursorPosition }
    case "scroll":
      return {
        icon: ScrollIcon,
        label: `${held(args)}${say.scroll(String(args.scroll_direction), args.scroll_amount ?? 3)}`,
      }
    case "type":
      return {
        icon: PencilIcon,
        label: say.type(inline(args.text)),
      }
    case "key": {
      const repeat = Number(args.repeat ?? 1) > 1 ? ` ×${args.repeat}` : ""
      return { icon: KeyboardIcon, label: say.key(keys(args.text), repeat) }
    }
    case "hold_key":
      return {
        icon: KeyboardIcon,
        label: say.holdKey(keys(args.text), args.duration),
      }
    case "wait":
      return { icon: ClockIcon, label: say.wait(args.duration ?? 2) }
    case "computer_batch": {
      // Several actions from one screenshot: each in its own words, in order.
      const steps = Array.isArray(args.actions) ? (args.actions as Args[]) : []
      return {
        icon: steps.length
          ? describeAction(String(steps[0].action), steps[0], say).icon
          : ToolIcon,
        label:
          steps
            .map((step) => describeAction(String(step.action), step, say).label)
            .join(" → ") || tool,
      }
    }
    case "request_takeover":
      return {
        icon: HandIcon,
        label: say.requestTakeover(String(args.reason ?? "")),
      }
    // A command on the computer itself (tools/commands.py), by its first line.
    case "run_command": {
      const first = String(args.command ?? "")
        .trim()
        .split("\n")[0]
      return { icon: TerminalIcon, label: clip(first) || tool }
    }
    // The code tools' (tools/coding.py): a command, by its first line, and a file it writes.
    case "bash": {
      const first = String(args.script ?? "")
        .trim()
        .split("\n")[0]
      return { icon: TerminalIcon, label: first || say.code.run }
    }
    case "write_file":
      return {
        icon: PencilIcon,
        label: say.code.write(String(args.path ?? "")),
      }
    // Several files, or the pages of a PDF; a call recorded before it took several has one path.
    case "view_image": {
      const paths = pathsOf(args).map(inFolder)
      return {
        icon: ScreenshotIcon,
        label: say.code.view(paths.join(", "), pageRanges(args.pages)),
      }
    }
    // Files copied between the computer and the conversation's folder: their names, and which way they went. Up to three
    // are named; of more, two and how many are left.
    case "copy_from_folder":
    case "copy_to_folder": {
      const names = pathsOf(args).map((path) => nameOf(path) || say.copy.all)
      const files = say.copy.files(
        names.length > 3 ? names.slice(0, 2) : names,
        names.length
      )
      return {
        icon: CopyIcon,
        label:
          tool === "copy_from_folder"
            ? say.copy.toComputer(files)
            : say.copy.fromComputer(files),
      }
    }
    // OCR (tools/ocr.py): of a file in the working folder, by its pages and where the text went, or of the screen.
    case "ocr":
      return typeof args.path === "string"
        ? {
            icon: DocumentIcon,
            label: say.code.ocr(
              inFolder(args.path),
              pageRanges(args.pages),
              typeof args.save_to === "string" ? args.save_to : ""
            ),
          }
        : { icon: ScreenshotIcon, label: say.ocrScreen }
    // What a window tells screen readers (tools/elements.py): all of it, or what has a text in it.
    case "read_ui":
      return {
        icon: DocumentIcon,
        label: say.window(
          typeof args.find === "string" ? inline(args.find, 40) : ""
        ),
      }
    // A skill (middleware/skills.py): its instructions, or a file they point to.
    case "read_skill":
      return {
        icon: DocumentIcon,
        label: say.skill(String(args.name ?? ""), String(args.file ?? "")),
      }
    case "read_blackboard":
      return { icon: PlanIcon, label: say.plan.read }
    case "finish_step":
      return { icon: CheckCircleIcon, label: say.plan.finished }
    case "ask":
      return { icon: QuestionIcon, label: String(args.question ?? "") }
    default:
      return { icon: ToolIcon, label: tool }
  }
}

// What kind of thing each tool does, for what a group of steps did.
const KINDS: Record<string, keyof ReturnType<typeof t>["actions"]["kinds"]> = {
  left_click: "click",
  right_click: "click",
  middle_click: "click",
  double_click: "click",
  triple_click: "click",
  left_click_drag: "drag",
  left_mouse_down: "drag",
  left_mouse_up: "drag",
  mouse_move: "move",
  screenshot: "look",
  zoom: "look",
  cursor_position: "look",
  type: "type",
  key: "key",
  hold_key: "key",
  scroll: "scroll",
  wait: "wait",
  request_takeover: "takeover",
  bash: "run",
  run_command: "run",
  copy_from_folder: "copy",
  copy_to_folder: "copy",
  write_file: "write",
  view_image: "view",
  ocr: "read",
  read_ui: "window",
  read_skill: "skill",
  read_blackboard: "plan",
  browser_new_page: "openPage",
  browser_navigate_page: "openPage",
  browser_list_pages: "readPage",
  browser_take_snapshot: "readPage",
  browser_select_page: "tab",
  browser_wait_for: "wait",
  browser_click: "click",
  browser_fill: "type",
  browser_type_text: "type",
  browser_fill_form: "form",
  browser_press_key: "key",
  browser_evaluate_script: "script",
  browser_handle_dialog: "dialog",
}

/**
 * What a group of steps did, by kind, each once in the order it first came: "點擊、輸入文字、按鍵". A batch's actions count each.
 */
export function describeActions(calls: { tool: string; args: Args }[]) {
  const say = t().actions
  const kinds = new Set(
    calls.flatMap(({ tool, args }) =>
      (tool === "computer_batch" && Array.isArray(args.actions)
        ? (args.actions as Args[]).map((action) => String(action.action))
        : [tool]
      ).map((name) => (name in KINDS ? say.kinds[KINDS[name]] : name))
    )
  )
  return say.kindList([...kinds])
}

// A browser call: a script as it is, of another the arguments, without the tab's number and what it asked approval with.
function browserCall(tool: string, args: Args): string {
  if (tool === "browser_evaluate_script") return String(args.function ?? "")
  const own = Object.entries(args).filter(
    ([name]) => !["pageId", "needs_confirmation", "consequence"].includes(name)
  )
  return callLines(Object.fromEntries(own))
}

function afterFirstLine(text: string) {
  const end = text.indexOf("\n")
  return end < 0 ? "" : text.slice(end + 1)
}

/** Command output, written file, text read or the call made for the code, OCR, image, file copy and browser steps. Omit exit code 0;
 * keep nonzero codes at the start. A failed command's first line is its error, shown apart, so only what it printed
 * after follows. Other steps have no code details. */
export function stepCode(
  tool: string,
  args: Args,
  output?: string,
  failed = false
): { code: string; output: string } | null {
  switch (tool) {
    case "bash":
      return {
        code: String(args.script ?? ""),
        output: (failed
          ? afterFirstLine(output ?? "")
          : (output ?? "").replace(/^Exit code 0\.\n/, "")
        ).trimEnd(),
      }
    case "write_file":
      return { code: String(args.content ?? ""), output: "" }
    // The call as the agent made it, its pages as ranges, then the text read, or what was written when it saved the text to a file.
    case "ocr":
      return {
        code: callLines(args),
        output: (failed
          ? afterFirstLine(output ?? "")
          : (output ?? "")
        ).trimEnd(),
      }
    // What the window told; its label says the call.
    case "read_ui":
      return {
        code: "",
        output: (failed
          ? afterFirstLine(output ?? "")
          : (output ?? "")
        ).trimEnd(),
      }
    // The full paths, then where each copy is, or after a failure those copied before it.
    case "copy_from_folder":
    case "copy_to_folder":
      return {
        code: callLines({ paths: pathsOf(args), to: args.to }),
        output: (failed
          ? afterFirstLine(output ?? "")
          : (output ?? "")
        ).trimEnd(),
      }
    // The call as the agent made it: the images themselves are the step's pictures.
    case "view_image":
      return { code: callLines(args), output: "" }
    default:
      return tool in KINDS && tool.startsWith("browser_")
        ? {
            code: browserCall(tool, args),
            output: (failed
              ? afterFirstLine(output ?? "")
              : (output ?? "")
            ).trimEnd(),
          }
        : null
  }
}

// The units a time ago is said in, largest first, each with its length in seconds: a year of 365 days, a twelfth of
// it a month, so 364 days is 11 months ago and not 12.
const AGO: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 365 * 86400],
  ["month", (365 / 12) * 86400],
  ["week", 7 * 86400],
  ["day", 86400],
  ["hour", 3600],
  ["minute", 60],
]

// Intl's formatters are slow to make, and the page formats times and amounts on every redraw: each kind is made once
// for each language.
const made = new Map<string, unknown>()
function formatter<T>(kind: string, make: (language: string) => T): T {
  const key = `${kind} ${locale()}`
  if (!made.has(key)) made.set(key, make(locale()))
  return made.get(key) as T
}

/** How long ago something happened, in its largest whole unit: just now, 5 minutes ago, yesterday, 2 weeks ago. */
export function timeAgo(seconds: number, now = Date.now() / 1000): string {
  const elapsed = now - seconds
  const unit = AGO.find(([, length]) => elapsed >= length)
  if (!unit) return t().dates.justNow
  return formatter(
    "ago",
    (language) => new Intl.RelativeTimeFormat(language, { numeric: "auto" })
  ).format(-Math.floor(elapsed / unit[1]), unit[0])
}

/** The home page's heading for the time of day: night until 5, then morning, afternoon from 12, evening from 18. */
export function greeting(now = new Date()): string {
  const hour = now.getHours()
  const greetings = t().home.greeting
  if (hour < 5) return greetings.night
  if (hour < 12) return greetings.morning
  if (hour < 18) return greetings.afternoon
  return greetings.evening
}

/** When something happened, in full: the date and the time. */
export const formatDateTime = (seconds: number) =>
  formatter(
    "date and time",
    (language) =>
      new Intl.DateTimeFormat(language, {
        dateStyle: "medium",
        timeStyle: "short",
      })
  ).format(seconds * 1000)

/** A count, grouped as the language groups digits. */
export const formatNumber = (count: number) =>
  formatter("number", (language) => new Intl.NumberFormat(language)).format(
    count
  )

export function formatDuration(seconds: number, messages = t()): string {
  const total = Math.max(0, Math.round(seconds))
  const minutes = Math.floor(total / 60)
  if (minutes >= 60)
    return messages.durationHours(Math.floor(minutes / 60), minutes % 60)
  return messages.duration(minutes, total % 60)
}

/** A model's name from the runtime's status; one it does not offer goes by its id, without the provider. */
export const modelName = (spec: string, models: Status["models"] = []) =>
  models.find(({ id }) => id === spec)?.name ?? spec.split(":").pop() ?? spec

/** An agent's name as the settings show it; one the runtime adds goes by its own. */
export function agentName(agent: string): string {
  const say = t().settings
  const names: Record<string, string> = {
    main: say.mainAgent,
    computer: say.computerAgent,
    coding: say.codingAgent,
  }
  return names[agent] ?? agent
}

/** A reasoning effort's name; one the interface does not name goes by its id. */
export const effortName = (effort: string) =>
  (t().settings.efforts as Record<string, string | undefined>)[effort] ?? effort

/** US dollars: to the cent, or to a hundredth of one under a dollar; an amount that would round to nothing is under
 * that hundredth, not zero. */
export function formatDollars(dollars: number): string {
  if (dollars > 0 && dollars < 0.00005) return `<${formatDollars(0.0001)}`
  const digits = dollars < 1 ? 4 : 2
  return formatter(
    `dollars ${digits}`,
    (language) =>
      new Intl.NumberFormat(language, {
        style: "currency",
        currency: "USD",
        currencyDisplay: "narrowSymbol",
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      })
  ).format(dollars)
}

/** What a run cost, every kind of token together. */
export const formatCost = (cost: Cost) =>
  formatDollars(
    cost.input +
      cost.cached +
      cost.cache_write +
      cost.output +
      (cost.search ?? 0)
  )

/** Whether a computer is reached, and that in a few words; `inUse` while another user has it, shared. */
export type Connection = { connected: boolean; label: string; inUse?: boolean }

export function connectionOf({
  computer,
  in_use,
}: Pick<DesktopStatus, "computer" | "in_use">): Connection {
  const say = t().connection
  if (in_use) return { connected: false, label: say.inUse, inUse: true }
  return {
    connected: computer.connected,
    label: computer.connected ? say.connected : say.disconnected,
  }
}

/** A problem to copy: E-SERVICE when the API can't be reached, E-DESKTOP when the desktop can't, or a run's ErrorCode
 * and id. */
export type Problem = {
  code: "E-SERVICE" | ErrorCode
  detail: string
  run?: string
}

export function problemOf(
  desktop: Pick<DesktopStatus, "computer"> | null,
  offline: boolean
): Problem | null {
  if (offline) return { code: "E-SERVICE", detail: "" }
  if (!desktop || desktop.computer.connected) return null
  return { code: "E-DESKTOP", detail: desktop.computer.detail }
}

/** What the user copies to report a problem: in English whatever the interface's language, for whoever fixes it. */
export function problemReport(problem: Problem, since: Date): string {
  return [
    `Error: ${problem.code}`,
    problem.detail && `Detail: ${problem.detail}`,
    problem.run && `Run: ${problem.run}`,
    `Since: ${since.toISOString()}`,
    `Copied: ${new Date().toISOString()}`,
    `Page: ${location.href}`,
    `Browser: ${navigator.userAgent}`,
  ]
    .filter(Boolean)
    .join("\n")
}
