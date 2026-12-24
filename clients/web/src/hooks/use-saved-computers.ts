import { useEffect, useSyncExternalStore } from "react"

import { api, type SavedComputer } from "@/lib/api"
import { store } from "@/lib/store"

type Saved = {
  saved: SavedComputer[] | null // null until the first answer
  user: string | null // the id of the user whose list it is; null until then
  failed: boolean // the last load did not reach the runtime
}

// One list for the page: the composer's @ and the settings page see the same computers, and an edit shows in both.
const state = store<Saved>({ saved: null, user: null, failed: false })

/** Load the user's saved computers again; the list keeps what it had if the runtime cannot be reached. */
function reload() {
  api.computers().then(
    // Which are another user's, and which another user has now, are lists beside the items: each row carries its own.
    ({ user, items, theirs = [], in_use = [], held_by = {} }) => {
      const saved = items.map((each) => ({
        ...each,
        theirs: theirs.includes(each.id),
        in_use: in_use.includes(each.id),
        held_by: held_by[each.id],
      }))
      // The same list as before keeps the same state, so a load with nothing new draws nothing again.
      const current = state.get()
      if (
        !current.failed &&
        current.user === user &&
        JSON.stringify(current.saved) === JSON.stringify(saved)
      )
        return
      state.set({ saved, user, failed: false })
    },
    () => state.set({ ...state.get(), failed: true })
  )
}

/** The user's saved computers (null until loaded), whose they are and whether the last load failed; loaded as the first
 * component that uses them mounts. */
export function useSavedComputers(): Saved & { reload: () => void } {
  const { saved, user, failed } = useSyncExternalStore(
    state.subscribe,
    state.get
  )
  useEffect(() => {
    if (state.get().saved === null) reload()
  }, [])
  return { saved, user, failed, reload }
}
