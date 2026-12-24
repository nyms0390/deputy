import { useEffect } from "react"

import { MonitorIcon } from "@/components/icons"
import { notify } from "@/components/notice"
import type { SavedComputer } from "@/lib/api"
import { useT } from "@/lib/i18n"

/** Where this browser keeps a user's list: with one list for all, a change of user would read as computers gone. */
const keyOf = (user: string) => `shared-computers:${user}`

/** The computers other users shared with `user`, as this browser last listed them: their names by id. */
function load(user: string): Record<string, string> {
  try {
    const stored = JSON.parse(localStorage.getItem(keyOf(user)) ?? "{}")
    if (stored && typeof stored === "object") return stored
  } catch {
    // Not what this keeps, or a browser that keeps nothing: it starts again.
  }
  return {}
}

/**
 * Says so when a computer another user shared is no longer in `user`'s list, `saved`: its owner stopped sharing it or
 * deleted it, and nothing else tells the user, for whom it is just gone. Kept in this browser, so one that was listed
 * before the page was last closed is still said.
 */
export function useSharedGone(
  saved: SavedComputer[] | null,
  user: string | null
) {
  const t = useT()
  const gone = t.settings.computer.sharedGone
  useEffect(() => {
    if (!saved || !user) return
    const before = load(user)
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
      localStorage.setItem(keyOf(user), JSON.stringify(now))
    } catch {
      // A browser that keeps nothing says it only while the page stays open.
    }
  }, [saved, user, gone])
}
