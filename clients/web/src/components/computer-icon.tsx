import { cn } from "cn"

import { MonitorIcon } from "@/components/icons"

/** A computer, as a message names it: a screen on a tile in a soft gradient of two hues its id gives, as an avatar's
 * colors come from its name, so each computer keeps its own and two rarely share them. 20 square. */
export function ComputerIcon({
  id,
  className,
}: {
  id: string
  className?: string
}) {
  const [from, to] = hues(id)
  return (
    <span
      aria-hidden
      className={cn(
        "inline-flex size-5 shrink-0 items-center justify-center rounded-xs text-white",
        className
      )}
      style={{
        backgroundImage: `linear-gradient(135deg, oklch(0.78 0.12 ${from}), oklch(0.74 0.13 ${to}))`,
      }}
    >
      <MonitorIcon className="size-3.5" />
    </span>
  )
}

/** Two neighbouring hues from `id` (FNV-1a), as blue and pink are: one family of colors for each computer. */
function hues(id: string): [number, number] {
  let hash = 2166136261
  for (const char of id) hash = Math.imul(hash ^ char.charCodeAt(0), 16777619)
  const first = (hash >>> 0) % 360
  return [first, (first + 60 + ((hash >>> 9) % 40)) % 360]
}
