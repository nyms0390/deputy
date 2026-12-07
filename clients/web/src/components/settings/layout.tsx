import { type ComponentType, type ReactNode, type SVGProps } from "react"

/** A page's title; an action for the whole page goes at its right. */
export function PageTitle({
  children,
  action,
}: {
  children: ReactNode
  action?: ReactNode
}) {
  return (
    <div className="flex items-center justify-between gap-4">
      <h2 className="text-xl tracking-tight md:text-2xl">{children}</h2>
      {action}
    </div>
  )
}

/** A page's settings under its title: rows on the page itself, no card around them. Each group of them (Rows, or a
 * Group with its heading) is 32 from the next: with no box around them, space keeps them apart. */
export function Section({ children }: { children: ReactNode }) {
  return <div className="mt-6 flex flex-col gap-8">{children}</div>
}

/** Settings under a heading of their own, where the page's title does not say what they are. The heading, its note and
 * the rows' words all start on the page's column, as the title does; an action for the whole group goes at its right.
 * What goes with the rows and comes after them (a button that acts on them all) is a child too, 8 under the last. */
export function Group({
  title,
  action,
  note,
  children,
}: {
  title: ReactNode
  action?: ReactNode
  note?: string
  children: ReactNode
}) {
  // Tall enough for an action's button (36), with one or without, so every heading sits the same distance from its rows.
  return (
    <section className="flex flex-col gap-2">
      <div className="flex min-h-9 items-center justify-between gap-4">
        <h3 className="font-medium">{title}</h3>
        {action}
      </div>
      {note && <p className="-mt-1 text-xs text-muted-foreground">{note}</p>}
      {children}
    </section>
  )
}

/** In place of what the runtime has not given, one row's worth: loading, or why not. The page keeps its shape. */
export function Note({ children }: { children: ReactNode }) {
  return (
    <p className="flex min-h-14 items-center text-muted-foreground">
      {children}
    </p>
  )
}

/** Settings that go together, a row each, with a line between them and none around. */
export function Rows({ children }: { children: ReactNode }) {
  return <div className="divide-y">{children}</div>
}

/** A setting's name on the left, its value or control on the right; on a narrow screen a wide one goes under it. 56
 * tall, a 36 control's too (py-2.5), so rows are one height whatever they hold. */
export function Row({
  label,
  children,
}: {
  label: string
  children: ReactNode
}) {
  return (
    <div className="flex min-h-14 flex-wrap items-center justify-between gap-x-6 gap-y-3 py-2.5">
      <div>{label}</div>
      <div className="ml-auto min-w-0 text-right break-words text-muted-foreground">
        {children}
      </div>
    </div>
  )
}

/** Nothing here yet, where it would be: what the rows would hold, and how it comes. */
export function Empty({
  icon: Icon,
  title,
  hint,
}: {
  icon: ComponentType<SVGProps<SVGSVGElement>>
  title: string
  hint: string
}) {
  return (
    <div className="flex flex-col items-center gap-1.5 py-7 text-center">
      <Icon className="mb-0.5 size-6 text-muted-foreground" />
      {title}
      <p className="max-w-80 text-xs text-muted-foreground">{hint}</p>
    </div>
  )
}
