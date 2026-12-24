import { formatNumber } from "@/lib/format"
import { useT } from "@/lib/i18n"
import { sizeOf, type Memory } from "@/lib/memory"

/** How much of their budget these notes take, the user's own or a project's: past it nothing new is kept until some
 * are shortened or deleted, which it then says. */
export function MemoryRoom({
  memories,
  budget,
}: {
  memories: Memory[]
  budget: number
}) {
  const t = useT()
  const taken = sizeOf(memories)
  return (
    <div className="flex flex-col gap-1.5 text-xs text-muted-foreground">
      <div aria-hidden className="h-1 overflow-hidden rounded-full bg-muted">
        <div
          className="h-full rounded-full bg-foreground/40"
          style={{ width: `${Math.min(100, (100 * taken) / budget)}%` }}
        />
      </div>
      <p className="tabular-nums">
        {t.settings.memoryRoom(formatNumber(taken), formatNumber(budget))}
      </p>
      {taken >= budget && <p>{t.settings.memoryNoRoom}</p>}
    </div>
  )
}
