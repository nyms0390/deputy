import { TrashIcon } from "@/components/icons"
import { notify, showError } from "@/components/notice"
import { ApiError } from "@/lib/api"
import { restoreMemory } from "@/lib/memory"
import type { Messages } from "@/locales/zh-Hant"

/** Says a change to memory did not go through, as any other failure is said; for want of room, that. */
export function memoryFailed(t: Messages, error?: unknown) {
  const full = error instanceof ApiError && error.status === 409
  showError(full ? t.settings.memoryFull : t.run.memory.failed)
}

/** Says a note was deleted, with 還原 to put it back, as deleting a conversation is said (App). */
export function memoryDeleted(t: Messages, id: string) {
  notify(
    {
      icon: <TrashIcon aria-hidden className="size-5 shrink-0" />,
      text: t.settings.memoryDeleted,
      action: t.sidebar.restore,
      onAction: () => restoreMemory(id).catch(() => memoryFailed(t)),
    },
    { id: `memory-deleted-${id}` }
  )
}
