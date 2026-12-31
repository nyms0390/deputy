import { notify, showError } from "@/components/notice"
import { ShieldCheckIcon } from "@/components/icons"
import { removeAllowed } from "@/lib/allow-lists"
import { api, type AllowEntry } from "@/lib/api"
import { addedBy, type Holder } from "@/lib/approval-card"
import { t } from "@/lib/i18n"

/** The ids of the entries the server keeps now, to tell afterwards which one an answer added; null when they cannot
 * be read. */
export async function keptIds(): Promise<ReadonlySet<string> | null> {
  try {
    return new Set((await api.allowed()).entries.map((each) => each.id))
  } catch {
    return null
  }
}

/** Says that an "always" answer kept the step's entry. With `saved`, the entry this answer added, it offers to take
 * exactly that one back, by its id (`onUndone` once it has). Without one there is no Undo: `already` says the entry
 * was on the list before the answer. */
export function showAllowed(
  holder: Holder,
  saved: AllowEntry | null,
  already = false,
  onUndone?: () => void
) {
  const say = t().composer.approval
  const icon = <ShieldCheckIcon aria-hidden className="size-5 shrink-0" />
  if (!saved) {
    notify(
      { icon, text: already ? say.already[holder] : say.saved[holder] },
      { id: "allowed", duration: 6000 }
    )
    return
  }
  notify(
    {
      icon,
      text: say.saved[holder],
      action: say.undo,
      onAction: async () => {
        try {
          await removeAllowed(saved)
          onUndone?.()
        } catch {
          showError(t().composer.approval.undoFailed)
        }
      },
    },
    { id: "allowed", duration: 10000 }
  )
}

/** After an "always" answer was sent: finds the entry it added, which the runtime saves as it takes the answer, and
 * says so. `before`: the ids kept before the answer; unknown (null), the notice offers no Undo. */
export async function noticeAllowed(
  holder: Holder,
  entry: Record<string, unknown>,
  before: ReadonlySet<string> | null,
  tries = 5,
  wait = 400
) {
  if (before === null) return showAllowed(holder, null)
  for (let attempt = 0; attempt < tries; attempt++) {
    try {
      const saved = addedBy(
        before,
        (await api.allowed()).entries,
        holder,
        entry
      )
      if (saved) return showAllowed(holder, saved)
    } catch {
      break
    }
    if (attempt < tries - 1)
      await new Promise((resolve) => setTimeout(resolve, wait))
  }
  showAllowed(holder, null, true)
}
