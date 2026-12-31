// The runtime's HTTP API (runtime/src/computer_use/server.py) and the events a run writes to its log.

import { answered } from "@/lib/session"

export type Owner = "agent" | "user"
// How a log ended: a turn's ("replied", "cancelled", "error"), or a task's ("ended", "stopped", "error").
type StopReason = "replied" | "cancelled" | "error" | "ended" | "stopped"
// Why a run failed, as the runtime codes it (agent/failures.py, which says what each covers). The page says each in
// words (run.errors) and puts the code only in the report the user copies.
export type ErrorCode =
  | "E-DESKTOP"
  | "E-MODEL-KEY"
  | "E-MODEL-LIMIT"
  | "E-MODEL-DOWN"
  | "E-CONTEXT-FULL"
  | "E-MODEL-REQUEST"
  | "E-CALL-LIMIT"
  | "E-UNKNOWN"

/** An agent's model ("provider:model") and reasoning effort. */
export type Choice = { model: string; effort: string }

/** Whether the main agent may keep notes on the user, and whether a run is told those there are. */
export type MemoryChoice = { learn: boolean; use: boolean }
export type RunChoices = {
  /** Model and effort overrides by agent. An omitted override takes the runtime default. */
  agents: Record<string, Partial<Choice>>
  approvals: Approvals
  memory: MemoryChoice
  /** Whether the desktop agent may run commands on the computers that take them. */
  commands: boolean
  /** Whether the main agent may search the web, where the runtime offers it (status.defaults.search). */
  web_search: boolean
}

type RunMessage = {
  goal: string
  choices: RunChoices
  thread?: string | null
  project?: string | null
  queue?: boolean
  attachments?: string[]
  computers?: string[]
}

export type ModelUnavailable = "no_api_key"

export type Status = {
  // Each agent's model and effort as the runtime starts it, by agent: "main", then those it hands work to; a value, or
  // "follow" (the main agent's). What the user chooses over them is kept in this browser (lib/choices.ts): the runtime
  // is shared by many users and keeps none of their choices.
  defaults: Record<string, Choice>
  title_model: Choice // runtime-managed, displayed read-only
  // What the settings page offers
  models: {
    id: string
    name: string
    efforts: string[]
    unavailable: ModelUnavailable | null
  }[]
  titles_revision: number // changes as a conversation is named, during a run or after it (agent/title.py)
  running: Running[] // every session in progress, one per conversation at most
  error: { run: string; message: string } | null
  // Where the main agent's code tools run; null when the runtime has none, and then it has no code tools either.
  code_runner: { connected: boolean; detail: string } | null
  /** The OCR service the agents' ocr tool reads through; null when none is set. */
  ocr: { connected: boolean; detail: string } | null
  /** Whether the deployment offers web search (CU_WEB_SEARCH), which the user can turn off in Permissions. */
  web_search: boolean
  ice_servers: RTCIceServer[] // for the live view; a TURN server when the runtime runs in Docker
  desktops: DesktopStatus[] // the connected computers
}

/** A connected computer as /api/status lists it. */
export type DesktopStatus = {
  id: string
  name: string
  os: "windows" | "linux" // the system the runtime judges it runs
  // final: not connected, and waiting will not soon change that (a refused sign-in, a computer that does not answer)
  computer: { connected: boolean; detail: string; final: boolean }
  control: { owner: Owner; since: number; reason: string }
  active: string | null // the log of the task using it
  approval: Approval | null // the step that task waits for the user to approve
  in_use?: boolean // shared, and another user has it now: none of its task is told
  /** Commands on the Windows machine itself; null when no host is set. */
  windows_tools: { connected: boolean; detail: string } | null
}

/** A computer the user saved (storage/desktops.py); its secrets never come back, only whether it has them. */
export type SavedComputer = {
  id: string
  name: string
  kind: "rdp" | "x11"
  address: string
  username: string
  domain: string
  has_password: boolean
  has_tools: boolean
  shared: boolean // every user may use it, one at a time
  theirs?: boolean // another user shared it: not the viewer's to change
  in_use?: boolean // another user has it now
  held_by?: string // who has it now, told only to the user who saved it
}

/** What saving a computer sends: a secret left out is kept, an empty one removed. */
export type ComputerFields = Omit<
  SavedComputer,
  "id" | "has_password" | "has_tools" | "theirs" | "in_use"
> & {
  password?: string
  tools_url?: string
}

/** The connected computer one of these logs is using; null when none of them has one. */
export const desktopFor = (
  status: { desktops: readonly DesktopStatus[] } | null,
  logs: readonly string[]
): DesktopStatus | null =>
  status?.desktops.find(
    (each) => each.active !== null && logs.includes(each.active)
  ) ?? null

/** The computer the page shows: the one chosen in the panel's tabs while it is connected, else the one the session
 * of conversation `thread` works on, else the first; null while none is connected. */
export function shownDesktop(
  status: Status,
  chosen: string | null,
  thread: string | null
): DesktopStatus | null {
  const picked = status.desktops.find((each) => each.id === chosen)
  if (picked) return picked
  return workingDesktop(status, thread) ?? status.desktops[0] ?? null
}

/** The connected computer the session of conversation `thread` works on now; null while it uses none. */
export function workingDesktop(
  status: Status,
  thread: string | null
): DesktopStatus | null {
  const session = thread === null ? null : runningOf(status, { thread })
  const logs = session
    ? [session.run, ...(session.turn ? [session.turn] : []), ...session.tasks]
    : []
  return desktopFor(status, logs)
}

const onDesktop = (desktop: string, path: string) =>
  `/api/desktops/${desktop}/${path}`

/**
 * A session in progress (agent/session.py): the user's message, the main agent's turns and the tasks they hand over,
 * until it is quiet.
 */
export type Running = {
  run: string // its first turn's log, which names the session
  thread: string
  goal: string // the message it began with, for a page that did not send it
  turn: string | null // the log of the main agent's turn under way, if one is
  tasks: string[] // the logs of its tasks at work
  pending: Pending[] // sent while it works, steering it, not read by its agents yet
  queued: Pending[] // sent to wait for it to end, which then starts the next session with them
  read: string[] // the ids of the messages its agents have read
}
export type Pending = { id: string; text: string }

/** A step the runtime asks the user to approve before it is sent (middleware/approvals.py). */
export type Approval = {
  id: string // this one asking's own: an answer approves only the step it was given for
  run: string
  tool: string
  consequence: string // the step in the runtime's words, from what it read off the computer: a verb phrase
  screenshot: string | null // the screen it decided from, its target marked
  since: number
  decision: Decision | null
  call?: string // the tool call it is a step of
  part?: number | null // its number among a batch's actions
  why?: string // why it waits: the runtime's reason, or the rule that kept it from the reviewer's pass
  said?: string // the reviewer's sentence on what the step does
  read?: string // what the runtime read off the computer about it
  text?: string // the text the step carries: a command, or what it types
  entry?: Record<string, unknown> | null // the allow entry an "always" answer keeps
  keeps?: string[] // where "always" can keep it: "user", "project"
  files?: StepFiles | null // the files it removes or replaces
  on?: string | null // the computer it is on, by name, while several are connected (approvalFor)
}
/** The files a step removes or replaces, as the runtime listed them; `listed` false when it could not. */
export type StepFiles = {
  listed: boolean
  count: number | null
  files: { path: string; older: boolean; named: boolean }[]
}
/** An entry of an allow list or of the "always ask" list, as the server keeps it. */
export type AllowEntry = {
  id: string
  list: "allow" | "ask"
  project: string | null // the project whose runs it holds for; null for all of the user's
  entry: Record<string, unknown>
  added: number
}
export type Decision = "approve" | "reject"
// How a run's steps are approved (middleware/approvals.py): the runtime settles each step itself, a reviewer reads
// those it leaves open, and with "ask" the user is asked about a step neither lets through; with "report", for a run
// nobody watches, such a step is not run and the run's end lists it. An older log may say "auto", which is "ask" now.
export type Approvals = "ask" | "report"
// How the user answered a step awaiting approval, as the run's log records it.
// "held": auto review held it back in a run nobody watches.
export type Outcome = "approved" | "declined" | "took_control" | "held"

export type RunSummary = {
  id: string
  thread: string // the conversation the run belongs to: its first run's id
  kind: "turn" | "task" // a turn of the main agent, or a task it handed over: each logs on its own
  session: string // the session it is part of: its first turn's id
  parent: string | null // a task's: the turn that handed it over
  goal: string // a turn's user message ("" for one a task's end woke), a task's brief
  title: string | null // the conversation's name, made from its first message (agent/title.py); null until it is
  started: number
  actions: number // on the desktop
  ended: number | null // when it ended; null while it runs, or if it never ended (the runtime stopped under it)
  failed: boolean // it ended in an error, not a reply or the user's stop
  project: string | null // the id of the project its conversation is in (Project); null for none
}

/** A project of the viewer's, which conversations are listed under; its id stays when it is renamed. */
export type Project = {
  id: string
  name: string
  created: number
}

/** One conversation as the runtime lists it: its runs folded into one (storage.Conversation). */
export type Conversation = {
  id: string // the thread: its first run's id
  project: string | null // the id of the project it is in (Project); null for none
  title: string | null // its name, made by the runtime from its first message (agent/title.py); null until then
  goal: string // its first message, listed until it has a title
  last: number // when its latest run started: the lists' order
  latest: RunSummary
}

/** A page of a list, and where the next one continues from: null on the last page. */
export type Page<T> = { items: T[]; next: string | null }
/** The most the runtime gives in one page. */
export const MAX_PAGE = 100
/** How many of a project's conversations the sidebar lists at a time. */
export const PROJECT_PAGE = 5
/** Delays between failed API reads; the last delay repeats. */
export const RETRY_MS = [500, 1000, 2000, 4000, 8000]

/** Stable runtime note codes; the display text is never used to infer behavior. */
type NoteCode =
  | "userControl"
  | "controlReturned"
  | "disconnected"
  | "reconnected"
  | "interrupted"
  | "stuck"
  | "declined"
  | "held"
  | "gone"
  | "unusable"
  | "runnerUnusable"
  | "takeoverRequested"
  | "goal"
  | "memoryUsed"

/** How the runtime settled one step before it ran, and what it looked up for that (events.py Settled). */
export type Settled = {
  how: string
  what: string
  lookups: number // the lookups of the computer made for it
  unanswered: number // those that told nothing: the computer gave no answer, or had none to give
  ms: number // how long the lookups took in all
  slowest: number // how long the longest of them took
  part?: number
  holder?: string
}

/** Why an action was held back; an error without a reason is an execution failure. */
export type ActionReason =
  | "userControl"
  | "userActed"
  | "screenChanged"
  | "disconnected"
  | "declined"
  | "heldBack"
  | "tookControl"
  | "earlierFailed"
  | "desktopBusy"
  | "taskLimit"
  | "computerInUse"
  | "tooManyTasks"
  | "noTask"
  | "desktopNotReset"

// Each turn and each task logs on its own (agent/trajectory.py); a session's logs merge into one list of events
// (lib/logs.ts), where the events of a task's work carry its id (`task`).
export type RunEvent = { time: number; task?: string } & (
  | {
      type: "start"
      v: 8 // only the current log format is served
      sent?: number // when a message that waited for this run came
      kind?: "turn" | "task"
      run?: string
      thread?: string
      session?: string // the session's first turn
      parent?: string // a task's: the turn that handed it over
      id?: string // a task's id there
      agent?: string // a task's agent
      title?: string // a task's title
      goal: string // a turn's user message, a task's brief
      computers?: string[] // the saved computers the message names, by id
      approvals?: Approvals | "auto" // how the user chose, when they sent it, to have its steps approved; each confirm says
      // how it was as that step came up
    }
  | {
      type: "note"
      text: string
      code?: NoteCode | null
      data?: {
        seconds?: number
        count?: number
        tool?: string
        rules?: { id: string; text: string }[] // memoryUsed: the notes from memory a task opened with
      }
    }
  // A message the runtime gave an agent; what it said stays in the runtime, which restores the conversation from it.
  | {
      type: "input"
      agent?: "main"
      // What the user attached to the message: files of the run, each with the name it was sent under
      attachments?: { file: string; name: string }[]
    }
  // A message the user sent while the run worked, logged once an agent read it (agent/inbox.py)
  | {
      type: "message"
      id: string
      text: string
      sent: number
      computers?: string[] // the saved computers it names, by id
    }
  // The conversation's name, made from its first message in the background (agent/title.py)
  | { type: "title"; text: string; seconds?: number }
  // The conversation's plan as it stands, whole each time; the highest version is the newest (agent/plan.py)
  | { type: "plan"; version: number; steps: PlannedStep[] }
  // Work the main agent handed over in the background starting or ending (agent/background.py)
  | {
      type: "task"
      state: "started" | "ended" | "stopped" | "failed"
      id: string // the task's id, which the events of its work carry (`task`)
      agent: string // the agent it was handed to: computer (coding in older conversations)
      brief: string
      title: string // what the user sees for it: a few words, beside the brief the agent reads
      record?: string // the task's own log, where its work is
      by?: string // who stopped it, as its log's end says
    }
  | {
      type: "model"
      agent?: "main" // the main agent's; the computer-use agent's carry no tag
      text: string
      tool_calls: { name: string; args: Record<string, unknown> }[]
      compacted?: true // its call summarized the conversation before it first
    }
  | {
      type: "action"
      agent?: "main"
      n: number
      id: string
      tool: string
      args: Record<string, unknown>
      status: "success" | "error"
      result: string
      reason?: ActionReason | null
      gate?: Settled[] // how the runtime settled each of its steps before it ran (middleware/approvals.py)
      answer?: string // of a question to the main agent: its words alone (tools/plan.py)
      screenshot: string | null // its first image: the screen it left
      screenshots?: string[] // every image of a result that has several, such as view_image's files and pages
    }
  | {
      type: "confirm" // a step the runtime's own rules left open: kept for the reviewer or the user
      id: string
      tool: string
      args: Record<string, unknown>
      consequence: string // the step in the runtime's words
      screenshot: string | null
      auto_review: boolean // the reviewer looks at it first
      waits?: boolean // the user is asked from this event on
      part?: number // the action of a batch it is, from 1
      why?: string // the runtime's own reason, where it kept the step for the user without the reviewer
      read?: string // what the runtime read off the computer about it
      entry?: Record<string, unknown> | null // the allow entry an "always" answer would keep
      files?: StepFiles | null // the files it removes or replaces
    }
  | {
      type: "review" // what the reviewer made of it, before the user was asked
      id: string
      allow: boolean
      reason?: string
      rule?: string | null // the rule that kept it from passing (agent/review.py Rule); none when it passed
      error?: string // the review failed or took too long, so the user was asked
      waits?: boolean // the user is asked from this event on
      part?: number
    }
  | {
      type: "decision" // how it was answered
      id: string
      outcome: Outcome
      note: string // what the user said with a rejection, the reviewer's reason, or why the runtime held it
      by: string // "web" or "cli", or "auto": the reviewer or the runtime; empty when the user took the desktop
      part?: number
      always?: string // the allow list the user had the step kept in: "user" or "project"
    }
  | {
      type: "end"
      stop_reason: StopReason
      summary: string // the main agent's reply
      usage: Tokens // the whole run's, every agent's
      cost: Cost | null // null when a model's price is unknown, or a call a stop cut off left its usage unknown
      agents: AgentUsage[] // the same by agent and model, in the order first used
      searches?: number // web searches the providers ran, billed per search on top of tokens (cost.search)
      gate?: Record<string, unknown> // a log's steps by how the runtime settled them, its reviews and its lookups
      error?: string // why a run that ended in "error" failed: the exception, for the report
      error_code?: ErrorCode // the same, as a code
      by?: string // who stopped a task: "user", "owner" when the user who saved its computer took it back, or "limit" when its user's time with it ran out
    }
)

/** Tokens a run used. Cache reads and writes are part of input, reasoning part of output. */
export type Tokens = {
  input: number
  cached: number
  cache_write: number
  output: number
  reasoning: number
}

/** The tokens one agent used with one model, and what they cost (null when its price is unknown). */
export type AgentUsage = {
  agent: string // "main", or a subagent's name in the settings: "computer"
  model: string
  usage: Tokens
  cost: Cost | null
  searches?: number // web searches its provider ran
}

/** US dollars at list prices, by kind of token: `input` is the input neither read from nor written to the cache. */
export type Cost = {
  input: number
  cached: number
  cache_write: number
  output: number
  search?: number // web searches, billed per search
}

type PlannedStep = {
  id: string
  title: string
  done_when: string
  needs: string[]
  status: "pending" | "in_progress" | "completed"
  tasks: string[] // the ids of the tasks at work on it
}
export type NoteEvent = Extract<RunEvent, { type: "note" }>
export type ModelEvent = Extract<RunEvent, { type: "model" }>
export type ActionEvent = Extract<RunEvent, { type: "action" }>
export type EndEvent = Extract<RunEvent, { type: "end" }>

// Why a request was turned away (409): the conversation has a run in progress, a run is using the computer, or a
// shared computer is not unshared while another user's work is still on it.
type BusyReason = "desktop" | "conversation" | "occupied"

export class ApiError extends Error {
  status: number
  reason?: BusyReason

  constructor(status: number, message: string, reason?: BusyReason) {
    super(message)
    this.status = status
    this.reason = reason
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers:
      init?.headers ??
      (init?.body ? { "Content-Type": "application/json" } : undefined),
  })
  answered(response)
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new ApiError(
      response.status,
      data.error ?? response.statusText,
      data.reason
    )
  }
  return data as T
}

const post = <T>(path: string, body: object = {}) =>
  request<T>(path, { method: "POST", body: JSON.stringify(body) })

export const api = {
  status: () => request<Status>("/api/status"),
  // A page of the viewer's conversations, most recently active first: a project's (its id), those in none (null), or
  // every one (left out); `before` is the page before's `next`; up to MAX_PAGE a page.
  conversations: ({
    project,
    before,
    limit,
  }: {
    project?: string | null
    before?: string | null
    limit?: number
  } = {}) => {
    const query = new URLSearchParams()
    if (project !== undefined) query.set("project", project ?? "")
    if (before) query.set("before", before)
    if (limit) query.set("limit", String(limit))
    const search = query.toString()
    return request<Page<Conversation>>(
      `/api/conversations${search ? `?${search}` : ""}`
    )
  },
  // A conversation's runs, oldest first, by its id or any of its runs' (an older link).
  runsOf: (thread: string) =>
    request<RunSummary[]>(`/api/conversations/${thread}/runs`),
  projects: () => request<Project[]>("/api/projects"),
  // A project by this name: the viewer's own if they have one by it already.
  createProject: (name: string) => post<Project>("/api/projects", { name }),
  renameProject: (project: string, name: string) =>
    request<Project>(`/api/projects/${project}`, {
      method: "PATCH",
      body: JSON.stringify({ name }),
    }),
  // The project and its conversations: the runtime deletes them, and keeps both if one is in use (409).
  deleteProject: (project: string) =>
    request<{ deleted: string }>(`/api/projects/${project}`, {
      method: "DELETE",
    }),
  // A page of the conversations whose name or words hold the query (storage.said), most recently active first, one
  // hit each; `before` is the page before's `next`.
  search: (query: string, before?: string | null, signal?: AbortSignal) => {
    const params = new URLSearchParams({ q: query })
    if (before) params.set("before", before)
    return request<Page<SearchHit>>(`/api/search?${params}`, { signal })
  },
  // Starts or continues a conversation: a message sent while its run works steers that run, or with `queue` waits for
  // it to end. A new conversation begins in `project` when given; a message into a conversation stays in its own.
  // `computers` are the saved computers it names with an @, by id, whose work goes to them.
  start: ({
    goal,
    choices,
    thread,
    project,
    queue,
    attachments,
    computers,
  }: RunMessage) =>
    post<Started>("/api/runs", {
      goal,
      ...(thread && { thread }),
      ...(attachments?.length && { attachments }),
      ...(computers?.length && { computers }),
      ...(queue && { queue: true }),
      ...(project && !thread && { project }),
      ...choices,
      // Today's date, for the agents, as the user's clock says it.
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    }),
  // Keeps a file the user is about to attach (runtime attachments.py): its id, which `start` then names.
  upload: (file: Blob, name: string) =>
    request<{ id: string }>(`/api/uploads?name=${encodeURIComponent(name)}`, {
      method: "POST",
      body: file,
      headers: { "Content-Type": file.type },
    }),
  // Stops the conversation's session in progress: the main agent's turn and every task.
  stop: (thread: string) => post(`/api/conversations/${thread}/stop`),
  // Takes back a message sent to a run in progress, while none of its agents has read it (409 once one has).
  withdraw: (run: string, message: string) =>
    request<{ withdrawn: boolean }>(`/api/runs/${run}/messages/${message}`, {
      method: "DELETE",
    }),
  // Erases every run of the conversation, its records and screenshots; nothing brings it back.
  deleteConversation: (thread: string) =>
    request<{ deleted: string[] }>(`/api/conversations/${thread}`, {
      method: "DELETE",
    }),
  // Names the conversation as the user wants it listed, over the name the runtime made.
  renameConversation: (thread: string, title: string) =>
    request<{ thread: string; title: string }>(`/api/conversations/${thread}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    }),
  // Moves the conversation into a project (its id), or out of the one it is in (null).
  moveConversation: (thread: string, project: string | null) =>
    request<{ thread: string; project: string | null }>(
      `/api/conversations/${thread}`,
      { method: "PATCH", body: JSON.stringify({ project }) }
    ),
  control: (desktop: string, owner: Owner) =>
    post<DesktopStatus["control"]>(onDesktop(desktop, "control"), { owner }),
  // Answers a computer's step awaiting approval; doing it oneself is a takeover (control(desktop, "user")).
  // `always` also keeps the step's allow entry, in the user's own list or the run's project's.
  approval: (
    desktop: string,
    id: string,
    decision: Decision,
    message = "",
    always?: "user" | "project"
  ) =>
    post<{ id: string; decision: Decision }>(onDesktop(desktop, "approval"), {
      id,
      decision,
      message,
      ...(always && { always }),
    }),
  // The user's allow entries and "always ask" entries, their projects' among them (allow.py).
  allowed: () =>
    request<{ entries: AllowEntry[]; deployment?: Record<string, unknown>[] }>(
      "/api/allow"
    ),
  // Keeps an entry in the user's allow list, in a project's with `project`, or in their "always ask" list.
  addAllowed: (
    entry: Record<string, unknown>,
    list: "allow" | "ask" = "allow",
    project: string | null = null
  ) =>
    post<AllowEntry>("/api/allow", {
      entry,
      list,
      ...(project && { project }),
    }),
  removeAllowed: (id: string) =>
    request<{ deleted: string }>(`/api/allow/${id}`, { method: "DELETE" }),
  // How a run in progress answers its next step that needs approval, as the user just chose (lib/choices.ts).
  setApprovals: (run: string, approvals: Approvals) =>
    post<{ run: string; approvals: Approvals }>(`/api/runs/${run}/approvals`, {
      approvals,
    }),
  live: (desktop: string, sdp: string) =>
    post<RTCSessionDescriptionInit>(onDesktop(desktop, "live"), {
      type: "offer",
      sdp,
    }),
  // The user's saved computers; which are connected, the status says.
  computers: () =>
    request<{
      user: string
      items: SavedComputer[]
      theirs?: string[]
      in_use?: string[]
      held_by?: Record<string, string>
    }>("/api/desktops"),
  saveComputer: (id: string, fields: ComputerFields) =>
    request<SavedComputer>(`/api/desktops/${id}`, {
      method: "PUT",
      body: JSON.stringify(fields),
    }),
  deleteComputer: (id: string) =>
    request<{ deleted: string }>(`/api/desktops/${id}`, { method: "DELETE" }),
  // Answers once it has signed in, or why not; the status then shows which.
  connectComputer: (id: string) =>
    post<{ connected: string }>(`/api/desktops/${id}/connect`),
  disconnectComputer: (id: string) =>
    post<{ disconnected: string }>(`/api/desktops/${id}/disconnect`),
  // The user who saved a shared computer takes it from whoever has it. A task running on it is stopped only with
  // `stop`; without, the answer is a 409 with reason "desktop".
  takeBackComputer: (id: string, stop = false) =>
    post<{ taken: string; stopped: boolean }>(`/api/desktops/${id}/take-back`, {
      stop,
    }),
}

/** A conversation a search found: by its name, or by its words, with the snippet around the match (null for a name
 * alone). */
export type SearchHit = { conversation: Conversation; snippet: string | null }

// The run: a new one, or for a message sent while the conversation's run works, that run and the message's id.
export type Started = { id: string; thread: string; message?: string }

// How the reason starts when someone took the desktop themselves, then the client they did it from
// (desktop/routes.py). Any other reason is the agent's own, given when it asked them to take over (request_takeover).
const TAKEN_OVER = "taken over from "

/** A step waiting for the user's approval, or a takeover the agent asked for: on which computer, for whom. id
 * distinguishes consecutive waits. */
export type Waiting =
  | {
      id: string
      run: string
      desktop: string
      on: string | null
      for: "approval"
      consequence: string
    }
  | {
      id: string
      run: string
      desktop: string
      on: string | null
      for: "takeover"
      reason: string
    }

/** Every computer's wait for the user, in computer order: several tasks may wait at once, each on its own. */
export function waitingsOf(status: Status | null): Waiting[] {
  const waits: Waiting[] = []
  for (const desktop of status?.desktops ?? []) {
    const { id: at, approval, control, active } = desktop
    const on = named(status!, at)
    if (approval)
      waits.push({
        id: approval.id,
        run: approval.run,
        desktop: at,
        on,
        for: "approval",
        consequence: approval.consequence,
      })
    const { owner, reason, since } = control
    if (owner === "user" && active && reason && !reason.startsWith(TAKEN_OVER))
      waits.push({
        id: `${active}-${since}`,
        run: active,
        desktop: at,
        on,
        for: "takeover",
        reason,
      })
  }
  return waits
}

/** The first wait for the user, on any computer; null when none is pending. */
export const waitingOf = (status: Status | null): Waiting | null =>
  waitingsOf(status)[0] ?? null

/** Computer `id`'s name, to say which one a question is about while several are connected; null while one is. */
const named = (status: Status, id: string) =>
  status.desktops.length > 1
    ? (status.desktops.find((each) => each.id === id)?.name ?? null)
    : null

/** The run in progress with this id, or in this conversation; null when there is none. */
export function runningOf(
  status: Pick<Status, "running"> | null,
  which: { run: string } | { thread: string }
): Running | null {
  const matches = (each: Running) =>
    "run" in which ? each.run === which.run : each.thread === which.thread
  return status?.running.find(matches) ?? null
}

/** The session in progress a log belongs to: a task asks, not the turn that gave it. */
export function sessionOf(
  status: Status | null,
  run: string | undefined
): Running | null {
  if (!run) return null
  return (
    status?.running.find((each) =>
      [each.run, each.turn, ...each.tasks].includes(run)
    ) ?? null
  )
}

/** The session in progress that waits for the user first. */
export const waitingSession = (status: Status | null): Running | null =>
  sessionOf(status, waitingOf(status)?.run)

/** Since when the user has had this computer; null while the agent has it, or for none. */
export const userSince = (desktop: DesktopStatus | null) =>
  desktop?.control.owner === "user" ? desktop.control.since : null

/** The step one of these logs (a session's) waits for the user to approve, and on which computer; null when they wait
 * for none. */
export function approvalFor(
  status: Status | null,
  logs: readonly string[]
): (Approval & { desktop: string }) | null {
  const on = status?.desktops.find(
    (each) => each.approval && logs.includes(each.approval.run)
  )
  return on
    ? { ...on.approval!, desktop: on.id, on: named(status!, on.id) }
    : null
}

export const eventsUrl = (run: string) => `/api/runs/${run}/events`
/** An upload as it was kept, before its message goes (runtime attachments.py). */
export const uploadUrl = (id: string) => `/api/uploads/${id}`

// A screenshot, or with a width, a small copy of it for a thumbnail (server.py): a few kilobytes, not a few hundred.
// A name another log of the session wrote says which (lib/logs.ts): "<log>/<file>".
export function screenshotUrl(run: string, name: string, width?: number) {
  const [log, file] = name.includes("/") ? name.split("/", 2) : [run, name]
  return `/api/runs/${log}/files/${file}${width ? `?w=${width}` : ""}`
}
