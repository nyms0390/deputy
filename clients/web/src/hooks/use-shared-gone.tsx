import { useEffect } from "react"

import { MonitorIcon } from "@/components/icons"
import { notify } from "@/components/notice"
import type { SavedComputer } from "@/lib/api"
import { useT } from "@/lib/i18n"

const KEY = "shared-computers"

/** The computers other users shared with this one, as this browser last listed them: their names by id. */
function load(): Record<string, string> {
  try {
    const stored = JSON.parse(localStorage.getItem(KEY) ?? "{}")
    if (stored && typeof stored === "object") return stored
  } catch {
    // Not what this keeps, or a browser that keeps nothing: it starts again.
  }
  return {}
}

/**
 * Says so when a computer another user shared is no longer in the list: its owner stopped sharing it or deleted it,
 * and nothing else tells the user, for whom it is just gone. Kept in this browser, so one that was listed before the
 * page was last closed is still said.
 */
export function useSharedGone(saved: SavedComputer[] | null) {
  const t = useT()
  const gone = t.settings.computer.sharedGone
  useEffect(() => {
    if (saved === null) return
    const before = load()
    const now = Object.fromEntries(
      saved.filter((each) => each.theirs).map((each) => [each.id, each.name])
    )
    for (const [id, name] of Object.entries(before))
      if (!(id in now))
        notify(
          {
            icon: <MonitorIcon aria-hidden className="size-5 shrink-0" />,
            text: gone(name),
          },
          { id: `shared-gone-${id}`, duration: Infinity }
        )
    try {
      localStorage.setItem(KEY, JSON.stringify(now))
    } catch {
      // A browser that keeps nothing says it only while the page stays open.
    }
  }, [saved, gone])
}
