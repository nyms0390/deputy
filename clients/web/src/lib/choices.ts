import type {
  Approvals,
  Choice,
  MemoryChoice,
  RunChoices,
  Status,
} from "@/lib/api"
import { EFFORTS } from "@/lib/efforts"
import { store } from "@/lib/store"

// Browser-owned model, effort, approval, memory and command choices, sent with each message.
// Reset restores status.defaults. Model and command changes apply next run; approval changes
// apply to the active run's next flagged step.

/** A subagent's model or effort that is the main agent's, whatever that is (the runtime's config.FOLLOW). */
const FOLLOW = "follow"
const MAIN = "main"
const LEVELS: readonly string[] = EFFORTS

type Chosen = RunChoices["agents"]

const AGENTS_KEY = "agents"
const APPROVALS_KEY = "approvals"
// Each kept only while it is off: on is how it starts.
const LEARN_KEY = "memory-learn"
const USE_KEY = "memory-use"
const COMMANDS_KEY = "windows-commands"
const WEB_SEARCH_KEY = "web-search"
const KEYS = [
  AGENTS_KEY,
  APPROVALS_KEY,
  LEARN_KEY,
  USE_KEY,
  COMMANDS_KEY,
  WEB_SEARCH_KEY,
]

function load(): RunChoices {
  let agents: Chosen = {}
  let approvals: Approvals = "ask"
  const memory = { learn: true, use: true }
  let commands = true
  let webSearch = true
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(AGENTS_KEY) ?? "{}")
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed))
      agents = parsed as Chosen
    // "auto", kept by an earlier page, is "ask" now: both were one way of being asked.
    if (localStorage.getItem(APPROVALS_KEY) === "report") approvals = "report"
    memory.learn = localStorage.getItem(LEARN_KEY) !== "off"
    memory.use = localStorage.getItem(USE_KEY) !== "off"
    commands = localStorage.getItem(COMMANDS_KEY) !== "off"
    webSearch = localStorage.getItem(WEB_SEARCH_KEY) !== "off"
  } catch {
    // Nothing stored, or nothing readable: everything as it starts.
  }
  return { agents, approvals, memory, commands, web_search: webSearch }
}

const state = store(load())

function save(next: RunChoices) {
  try {
    if (Object.keys(next.agents).length)
      localStorage.setItem(AGENTS_KEY, JSON.stringify(next.agents))
    else localStorage.removeItem(AGENTS_KEY)
    if (next.approvals === "report")
      localStorage.setItem(APPROVALS_KEY, "report")
    else localStorage.removeItem(APPROVALS_KEY)
    for (const [key, on] of [
      [LEARN_KEY, next.memory.learn],
      [USE_KEY, next.memory.use],
      [COMMANDS_KEY, next.commands],
      [WEB_SEARCH_KEY, next.web_search],
    ] as const)
      if (on) localStorage.removeItem(key)
      else localStorage.setItem(key, "off")
  } catch {
    // Not stored; the choice still holds until the page reloads.
  }
  state.set(next)
}

// A choice made in another tab applies here too.
addEventListener("storage", (event) => {
  if (event.key === null || KEYS.includes(event.key)) {
    state.set(load())
  }
})

/** What is chosen now, as a message sends it. */
export const currentChoices = state.get

export const useChoices = state.use

/** The highest of a model's efforts at or below this one; its lowest when none is (the runtime's models.clamp). */
function clamp(effort: string, levels: string[]): string {
  const rank = LEVELS.includes(effort) ? LEVELS.indexOf(effort) : LEVELS.length
  const below = levels.filter((level) => LEVELS.indexOf(level) <= rank)
  return below.at(-1) ?? levels[0] ?? effort
}

/** Resolve overrides and FOLLOW against runtime defaults, falling back to the main
 * model for models not offered or unavailable (no API key) and clamping effort. Keep aligned with agent/models.py. */
export function resolve(
  status: Pick<Status, "defaults" | "models">,
  agent: string,
  agents: Chosen
): Choice {
  const offered = (model: string) =>
    status.models.some((each) => each.id === model && !each.unavailable)
  const of = (name: string) => ({
    ...(status.defaults[name] ?? { model: FOLLOW, effort: FOLLOW }),
    ...agents[name],
  })
  const main = of(MAIN)
  let model = offered(main.model) ? main.model : status.defaults[MAIN].model
  let effort = main.effort
  if (agent !== MAIN) {
    const own = of(agent)
    if (own.model !== FOLLOW && offered(own.model)) model = own.model
    if (own.effort !== FOLLOW) effort = own.effort
  }
  const efforts = status.models.find((each) => each.id === model)?.efforts
  return { model, effort: clamp(effort, efforts ?? []) }
}

/** Update model or effort; choosing the main agent's value restores FOLLOW. */
export function chooseModel(
  status: Pick<Status, "defaults" | "models">,
  agent: string,
  change: Partial<Choice>
) {
  const main = resolve(status, MAIN, state.get().agents)
  const own = { ...state.get().agents[agent] }
  for (const key of ["model", "effort"] as const) {
    const value = change[key]
    if (value === undefined) continue
    own[key] = agent !== MAIN && value === main[key] ? FOLLOW : value
  }
  save({ ...state.get(), agents: { ...state.get().agents, [agent]: own } })
}

/** Every agent's model and effort as the runtime starts them. */
export function resetModels() {
  save({ ...state.get(), agents: {} })
}

export function setApprovals(approvals: Approvals) {
  save({ ...state.get(), approvals })
}

export function setCommands(commands: boolean) {
  save({ ...state.get(), commands })
}

export function setWebSearch(web_search: boolean) {
  save({ ...state.get(), web_search })
}

export function setMemory(change: Partial<MemoryChoice>) {
  save({ ...state.get(), memory: { ...state.get().memory, ...change } })
}
