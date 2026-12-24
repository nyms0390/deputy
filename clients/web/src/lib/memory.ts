// What the agent remembers for the user (runtime/src/computer_use/memory): the notes the main agent kept from their
// conversations, and the page's routes to list, edit, forget and put them back (memory/routes.py). The page keeps
// one list of them, which the conversation's lines and the settings page both show and change.

import { request } from "@/lib/api"
import { store } from "@/lib/store"
import { openSettings } from "@/lib/settings"

export type Memory = {
  id: string
  project: string | null // the project whose conversations it is told to; null: the user's own, told everywhere
  text: string
  source: { thread: string; run: string }
  created: number
  updated: number
}

/** The characters these take of their budget (runtime memory.size), which counts code points, as a CJK character
 * outside the basic plane is one to it and two to a string's length. */
export const sizeOf = (memories: Memory[]) =>
  memories.reduce((sum, memory) => sum + [...memory.text].length, 0)

/** What a run's remember call saved, as its reply shows it: the note as given, and its id from the result. */
export type Remembered = { id: string; text: string }

const path = (id: string) => `/api/memory/${encodeURIComponent(id)}`

const memoryApi = {
  // The user's own and every project's, oldest first, and the characters the user's own may take together, as may each
  // project's. Views filter by project after loading this shared list.
  list: () => request<{ memories: Memory[]; budget: number }>("/api/memory"),
  edit: (id: string, text: string) =>
    request<Memory>(path(id), {
      method: "PATCH",
      body: JSON.stringify({ text }),
    }),
  forget: (id: string) =>
    request<{ deleted: string }>(path(id), { method: "DELETE" }),
  // One forgotten a moment ago, back as it was (復原).
  restore: (memory: Memory) =>
    request<Memory>(path(memory.id), {
      method: "PUT",
      body: JSON.stringify(memory),
    }),
}

type Store = {
  list: Memory[] | null // null until first loaded
  budget: number // as the runtime last said
  failed: boolean // the last load failed
  loading: boolean
  forgotten: ReadonlyMap<string, Memory> // forgotten on this page, by id, as they were: 復原 puts them back
}

const memories = store<Store>({
  list: null,
  budget: 0,
  failed: false,
  loading: false,
  forgotten: new Map(),
})
// Newest first, as the lists show them.
const newestFirst = (list: Memory[]) =>
  list.toSorted((a, b) => b.created - a.created)
let loading: Promise<void> | null = null

/** Loads the list again; one load at a time, which every caller meanwhile waits for. */
export function loadMemories(): Promise<void> {
  if (loading) return loading
  memories.set({ ...memories.get(), loading: true })
  loading = memoryApi
    .list()
    .then(
      ({ memories, budget }) => ({
        list: newestFirst(memories),
        budget,
        failed: false,
      }),
      () => ({ failed: true })
    )
    .then((loaded) => {
      loading = null
      memories.set({ ...memories.get(), ...loaded, loading: false })
    })
  return loading
}

export const useMemories = memories.use

export async function editMemory(id: string, text: string) {
  const changed = await memoryApi.edit(id, text)
  const now = memories.get()
  memories.set({
    ...now,
    list: (now.list ?? []).map((each) => (each.id === id ? changed : each)),
  })
}

/** Forgets one, kept on the page to put back. */
export async function forgetMemory(id: string) {
  const now = memories.get()
  const memory = now.list?.find((each) => each.id === id)
  await memoryApi.forget(id)
  const forgotten = new Map(now.forgotten)
  if (memory) forgotten.set(id, memory)
  memories.set({
    ...memories.get(),
    list: (memories.get().list ?? []).filter((each) => each.id !== id),
    forgotten,
  })
}

export async function restoreMemory(id: string) {
  const memory = memories.get().forgotten.get(id)
  if (!memory) return
  const restored = await memoryApi.restore(memory)
  const now = memories.get()
  const forgotten = new Map(now.forgotten)
  forgotten.delete(id)
  memories.set({
    ...now,
    list: newestFirst([
      ...(now.list ?? []).filter((each) => each.id !== id),
      restored,
    ]),
    forgotten,
  })
}

/** Forgets the user's own, past putting back; each project's are kept. Loaded again after, as some may have gone
 * before one failed. */
export async function forgetPersonalMemories() {
  const personal = (memories.get().list ?? []).filter(
    (memory) => memory.project === null
  )
  try {
    await Promise.all(personal.map((memory) => memoryApi.forget(memory.id)))
  } finally {
    memories.set({ ...memories.get(), forgotten: new Map() })
    await loadMemories()
  }
}

// A project's notes, opened from its menu or from a line in the conversation: which project (null: shut) and the note
// to show. The dialog lives beside the settings, outside the sidebar's sheet on a phone.
type OpenedProjectMemory = {
  project: string | null
  item: string | null
}
const projectMemory = store<OpenedProjectMemory>({
  project: null,
  item: null,
})

export function openProjectMemory(
  project: string | null,
  item: string | null = null
) {
  projectMemory.set({ project, item })
}

export const useOpenedProjectMemory = projectMemory.use

/** Opens a note where it is kept: a project's in that project's notes, the user's own in the settings. */
export function openMemory(id: string) {
  const project = memories.get().list?.find((each) => each.id === id)?.project
  if (project) openProjectMemory(project, id)
  else openSettings("memory", id)
}
