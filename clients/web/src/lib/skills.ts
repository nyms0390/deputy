// The user's own skills (runtime/src/computer_use/userskills.py): instructions the agents read when their work matches
// a skill's description. The main agent proposes one, new or changed; nothing is written until the user saves the
// proposal. The page keeps one list of both, which the conversation's cards and the settings page show and change.

import { ApiError, request } from "@/lib/api"
import { store } from "@/lib/store"

/** The system a skill is for, when it is for one only. */
type SkillSystem = "windows" | "linux"

export type Skill = {
  name: string
  description: string // when to use it
  os: SkillSystem | null
  off: boolean // switched off: kept, and no agent is told of it
  instructions: string
}

/** What a proposal shows of the skill it would change, as it found it. */
type SkillParts = Pick<Skill, "description" | "os" | "instructions">

export type Proposal = {
  id: string
  name: string
  description: string
  os: SkillSystem | null
  instructions: string
  was: SkillParts | null // the skill it changes; null for a new skill, or one whose file cannot be read
  before: string | null // the file it replaces; null for a new skill
  thread: string // the conversation it was made in
  call: string // the propose_skill call, as its action event names it
  created: number
  decision: "saved" | "declined" | null
  changed: boolean // unanswered, and the skill is no longer as it found it: it cannot be saved
}

const skillPath = (name: string) => `/api/skills/${encodeURIComponent(name)}`

const skillsApi = {
  list: () =>
    request<{ skills: Skill[]; proposals: Proposal[] }>("/api/skills"),
  // The answered proposal, as it is kept: without what a page shows of it.
  decide: (id: string, decision: "saved" | "declined") =>
    request<Pick<Proposal, "id" | "decision">>(
      `/api/skills/proposals/${encodeURIComponent(id)}`,
      {
        method: "POST",
        body: JSON.stringify({ decision }),
      }
    ),
  switch: (name: string, off: boolean) =>
    request<{ name: string; off: boolean }>(skillPath(name), {
      method: "PATCH",
      body: JSON.stringify({ off }),
    }),
  delete: (name: string) =>
    request<{ deleted: string }>(skillPath(name), { method: "DELETE" }),
}

type Store = {
  skills: Skill[] | null // null until first loaded
  proposals: Proposal[] // newest first
  failed: boolean // the last load failed
}

const skills = store<Store>({ skills: null, proposals: [], failed: false })
let loading: Promise<void> | null = null

/** Loads the skills and proposals again; one load at a time, which every caller meanwhile waits for. */
export function loadSkills(): Promise<void> {
  if (loading) return loading
  loading = skillsApi
    .list()
    .then(
      (loaded) => ({ ...loaded, failed: false }),
      () => ({ failed: true })
    )
    .then((loaded) => {
      loading = null
      skills.set({ ...skills.get(), ...loaded })
    })
  return loading
}

/** Loads them as they are from now on: a load under way may have read them before a change just made. */
async function loadAfresh() {
  await loading
  await loadSkills()
}

export const useSkills = skills.use

/** Saves or declines a proposal. The answer shows at once, whether or not the list loads after it. One that cannot
 * be answered as asked (answered elsewhere, its skill changed since, or no longer kept) is no failure of the page's:
 * the list is loaded again, and shows which. */
export async function decideSkill(id: string, decision: "saved" | "declined") {
  try {
    const answered = await skillsApi.decide(id, decision)
    const now = skills.get()
    skills.set({
      ...now,
      proposals: now.proposals.map((each) =>
        each.id === id
          ? { ...each, decision: answered.decision, changed: false }
          : each
      ),
    })
  } catch (error) {
    const refused =
      error instanceof ApiError &&
      (error.status === 409 || error.status === 404)
    if (!refused) throw error
  }
  await loadAfresh()
}

export async function switchSkill(name: string, off: boolean) {
  await skillsApi.switch(name, off)
  const now = skills.get()
  skills.set({
    ...now,
    skills: (now.skills ?? []).map((each) =>
      each.name === name ? { ...each, off } : each
    ),
  })
}

/** Deletes a skill with its files, past putting back. Gone from the list at once; loaded again after, as a proposal
 * to change it can no longer be saved. */
export async function deleteSkill(name: string) {
  await skillsApi.delete(name)
  const now = skills.get()
  skills.set({
    ...now,
    skills: (now.skills ?? []).filter((each) => each.name !== name),
  })
  await loadAfresh()
}

/** A line of a skill's instructions, as a proposal leaves it: kept, added or removed. */
export type SkillLine = { text: string; kind: "same" | "added" | "removed" }

/** Instructions as lines to show: the empty lines between paragraphs are spacing, not text. */
export const linesOf = (text: string) =>
  text
    .split("\n")
    .map((line) => line.trimEnd())
    .filter(Boolean)

/** The lines of `after`, each kept or added, with the lines of `before` it dropped where they were: the fewest
 * changes that turn one into the other, a removed run before what replaced it. */
export function skillLines(before: string | null, after: string): SkillLine[] {
  const from = before === null ? [] : linesOf(before)
  const to = linesOf(after)
  // What both start and end with is kept as it is: only what lies between is compared, a line with each line.
  let head = 0
  while (head < from.length && head < to.length && from[head] === to[head])
    head++
  let tail = 0
  while (
    tail < from.length - head &&
    tail < to.length - head &&
    from[from.length - 1 - tail] === to[to.length - 1 - tail]
  )
    tail++
  const a = from.slice(head, from.length - tail)
  const b = to.slice(head, to.length - tail)
  const same = (text: string): SkillLine => ({ text, kind: "same" })
  // common[i][j]: the longest run of lines a from i and b from j share, in order.
  const common = Array.from({ length: a.length + 1 }, () =>
    new Array<number>(b.length + 1).fill(0)
  )
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--)
      common[i][j] =
        a[i] === b[j]
          ? common[i + 1][j + 1] + 1
          : Math.max(common[i + 1][j], common[i][j + 1])
  const lines = to.slice(0, head).map(same)
  let i = 0
  let j = 0
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) {
      lines.push(same(b[j]))
      i++
      j++
    } else if (
      i < a.length &&
      (j === b.length || common[i + 1][j] >= common[i][j + 1])
    )
      lines.push({ text: a[i++], kind: "removed" })
    else lines.push({ text: b[j++], kind: "added" })
  }
  return [...lines, ...to.slice(to.length - tail).map(same)]
}

/** Only what changed, with the line before and after each change to place it: a gap (null) where lines between two
 * changes are left out, and how many kept lines are left out in all. */
export function changedLines(lines: SkillLine[]): {
  shown: (SkillLine | null)[]
  hidden: number
} {
  const near = lines.map(
    (_, index) =>
      lines[index].kind !== "same" ||
      lines[index - 1]?.kind === "added" ||
      lines[index - 1]?.kind === "removed" ||
      lines[index + 1]?.kind === "added" ||
      lines[index + 1]?.kind === "removed"
  )
  const shown: (SkillLine | null)[] = []
  lines.forEach((line, index) => {
    if (!near[index]) return
    // Not the first shown, and lines before it were left out.
    if (shown.length > 0 && !near[index - 1]) shown.push(null)
    shown.push(line)
  })
  return { shown, hidden: near.filter((each) => !each).length }
}
