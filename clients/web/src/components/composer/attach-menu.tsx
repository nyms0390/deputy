import { type ComponentType, type SVGProps } from "react"
import { cn } from "cn"

import { ComputerIcon } from "@/components/computer-icon"

/** A row of the list over the composer: a computer to name, or adding files. */
export type MenuRow = {
  key: string
  label: string
  icon?: ComponentType<SVGProps<SVGSVGElement>> // a row's that is not a computer
  computer?: string // a computer's id, for its own icon
  off?: boolean // a computer that could not connect: greyed, and not picked
  apart?: boolean // a line sets it apart from the rows before it
}

/** The list the plus button or a typed @ opens over the composer. Its keys are handled in the text (composer.tsx),
 * which names the `active` row, the one Enter picks, as its active descendant; the pointer makes the row it is on
 * active. */
export function AttachMenu({
  id,
  label,
  rows,
  active,
  onPoint,
  onChoose,
}: {
  id: string
  label: string
  rows: MenuRow[]
  active: string | undefined
  onPoint: (key: string) => void
  onChoose: (row: MenuRow) => void
}) {
  return (
    <div
      id={id}
      role="listbox"
      aria-label={label}
      // Picking with the pointer leaves the focus in the text, where the list's keys work.
      onMouseDown={(event) => event.preventDefault()}
      className="absolute bottom-full -left-px mb-2 w-max max-w-80 min-w-36 rounded-popup bg-popover p-popup text-sm text-popover-foreground shadow-md ring-1 ring-foreground/10 transition-[opacity,translate] duration-150 ease-(--ease-out) motion-reduce:transition-none starting:translate-y-1 starting:opacity-0"
    >
      {rows.map((row) => {
        const { key, label, icon: Icon, computer, off, apart } = row
        return (
          <div key={key}>
            {apart && <div aria-hidden className="mx-2 my-1 h-px bg-border" />}
            <div
              id={menuRowId(id, key)}
              role="option"
              aria-selected={key === active}
              aria-disabled={off || undefined}
              onMouseMove={() => !off && key !== active && onPoint(key)}
              onClick={off ? undefined : () => onChoose(row)}
              className={cn(
                "flex cursor-default items-center gap-2 rounded-row px-2 py-1.5",
                key === active && "bg-accent text-accent-foreground",
                off && "opacity-50"
              )}
            >
              {computer ? (
                <ComputerIcon id={computer} />
              ) : (
                Icon && (
                  <Icon className="size-4 shrink-0 text-muted-foreground" />
                )
              )}
              <span className="truncate">{label}</span>
            </div>
          </div>
        )
      })}
    </div>
  )
}

/** A row's element id, which the text names as its active descendant. */
export const menuRowId = (list: string, key: string) => `${list}-${key}`
