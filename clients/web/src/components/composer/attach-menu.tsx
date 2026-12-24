import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentType,
  type SVGProps,
} from "react"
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
  // The list opens upward from the composer and is no taller than the room over it, 8 short of what cuts it off
  // there (the page's header): with more rows than fit, it scrolls.
  const [room, setRoom] = useState<number>()
  const popup = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const element = popup.current
    if (!element) return
    // Measured from the box the list stands on, which the list's own entry does not move; again when that box
    // grows, as the text wraps.
    const base = element.offsetParent
    if (!base) return
    const measure = () => {
      let top = 0
      for (let up = base.parentElement; up; up = up.parentElement) {
        if (getComputedStyle(up).overflowY !== "visible") {
          top = up.getBoundingClientRect().top
          break
        }
      }
      setRoom(base.getBoundingClientRect().top - 8 - top - 8)
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(base)
    window.addEventListener("resize", measure)
    return () => {
      observer.disconnect()
      window.removeEventListener("resize", measure)
    }
  }, [])
  // The row the arrow keys reach is brought into view.
  useEffect(() => {
    if (active === undefined) return
    document
      .getElementById(menuRowId(id, active))
      ?.scrollIntoView({ block: "nearest" })
  }, [id, active])
  return (
    <div
      ref={popup}
      // Picking with the pointer leaves the focus in the text, where the list's keys work.
      onMouseDown={(event) => event.preventDefault()}
      style={{ maxHeight: room }}
      className="absolute bottom-full -left-px mb-2 flex w-max max-w-80 min-w-36 flex-col rounded-popup bg-popover p-popup text-sm text-popover-foreground shadow-md ring-1 ring-foreground/10 transition-[opacity,translate] duration-150 ease-(--ease-out) motion-reduce:transition-none starting:translate-y-1 starting:opacity-0"
    >
      {/* The scrolled box is inside the popup's padding, so a scrollbar that takes room is clear of its corners. */}
      <div
        id={id}
        role="listbox"
        aria-label={label}
        className="min-h-0 overflow-y-auto"
      >
        {rows.map((row) => {
          const { key, label, icon: Icon, computer, off, apart } = row
          return (
            <div key={key}>
              {apart && (
                <div aria-hidden className="mx-2 my-1 h-px bg-border" />
              )}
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
    </div>
  )
}

/** A row's element id, which the text names as its active descendant. */
export const menuRowId = (list: string, key: string) => `${list}-${key}`
