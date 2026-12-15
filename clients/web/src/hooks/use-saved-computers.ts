import { useEffect, useSyncExternalStore } from "react"

import { api, type SavedComputer } from "@/lib/api"
import { store } from "@/lib/store"

type Saved = {
  saved: SavedComputer[] | null // null until the first answer
  failed: boolean // the last load did not reach the runtime
}

// One list for the page: the composer's @ and the settings page see the same computers, and an edit shows in both.
const state = store<Saved>({ saved: null, failed: false })

/** Load the user's saved computers again; the list keeps what it had if the runtime cannot be reached. */
function reload() {
  api.computers().then(
    // Which are another user's, and which another user has now, are lists beside the items: each row carries its own.
    ({ items, theirs = [], in_use = [] }) =>
      state.set({
        saved: items.map((each) => ({
          ...each,
          theirs: theirs.includes(each.id),
          in_use: in_use.includes(each.id),
        })),
        failed: false,
      }),
    () => state.set({ ...state.get(), failed: true })
  )
}

/** The user's saved computers (null until loaded) and whether the last load failed; loaded as the first user mounts. */
export function useSavedComputers(): Saved & { reload: () => void } {
  const { saved, failed } = useSyncExternalStore(state.subscribe, state.get)
  useEffect(() => {
    if (state.get().saved === null) reload()
  }, [])
  return { saved, failed, reload }
}
