import {
  useEffect,
  useId,
  useState,
  type ComponentType,
  type SVGProps,
} from "react"
import { cn } from "cn"

import {
  ArrowUpRightIcon,
  ChevronRightIcon,
  ClickIcon,
  EllipsisIcon,
  FolderIcon,
  PlusIcon,
  ShieldCheckIcon,
  TerminalIcon,
  TrashIcon,
} from "@/components/icons"
import { notify, showError } from "@/components/notice"
import { Group, Note, Rows } from "@/components/settings/layout"
import { Button } from "@/components/ui/button"
import { ActionDialog } from "@/components/ui/dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import type { AllowEntry } from "@/lib/api"
import {
  addAllowed,
  entryLine,
  entryOf,
  entryProblem,
  entryUnder,
  FIELDS,
  kindOf,
  KINDS,
  listed,
  loadAllowed,
  removeAllowed,
  useAllowLists,
  type Kind,
  type ListName,
} from "@/lib/allow-lists"
import { timeAgo } from "@/lib/format"
import { t as say, useT } from "@/lib/i18n"

const ICONS: Record<Kind, ComponentType<SVGProps<SVGSVGElement>>> = {
  click: ClickIcon,
  command: TerminalIcon,
  site: ArrowUpRightIcon,
  copy: FolderIcon,
}

/** The user's allow list and "always ask" list on the Permissions page, each with its entries, a way to add one and to
 * remove one, and under them the entries set for everyone on this deployment, which are shown and not changed here. */
export function AllowLists() {
  const all = useT()
  const t = all.settings.allow
  const { entries, deployment, failed } = useAllowLists()
  const [adding, setAdding] = useState<ListName | null>(null)
  const [open, setOpen] = useState(false)
  useEffect(() => {
    void loadAllowed()
  }, [])
  const group = (list: ListName, title: string, note: string) => {
    const rows = entries ? listed(entries, list) : []
    return (
      <Group
        title={
          <>
            {title}
            {entries && (
              <span className="font-normal text-muted-foreground">
                {" "}
                · {rows.length}
              </span>
            )}
          </>
        }
        note={note}
        action={
          <Button variant="outline" size="sm" onClick={() => setAdding(list)}>
            <PlusIcon className="size-4" />
            {t.add}
          </Button>
        }
      >
        {entries === null ? (
          <Note>{failed ? t.loadFailed : all.common.loading}</Note>
        ) : (
          <EntryRows rows={rows} where={list} />
        )}
      </Group>
    )
  }
  return (
    <>
      {group("allow", t.title, t.note)}
      {group("ask", t.askTitle, t.askNote)}
      {deployment.length > 0 && (
        <div className="-mt-3">
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
            className="flex items-center gap-2 rounded-xs text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            <ChevronRightIcon
              aria-hidden
              className={cn(
                "size-3.5 transition-transform duration-200 ease-(--ease-out) motion-reduce:transition-none",
                open && "rotate-90"
              )}
            />
            {t.deployment(deployment.length)}
          </button>
          {open && (
            <div className="mt-1 divide-y">
              {deployment.map((entry, index) => (
                <EntryRow key={index} entry={entry} added={null} />
              ))}
            </div>
          )}
        </div>
      )}
      <AddEntryDialog
        list={adding ?? "allow"}
        open={adding !== null}
        onOpenChange={(next) => !next && setAdding(null)}
      />
    </>
  )
}

/** A list's entries, a row each; a line saying so when it has none. */
export function EntryRows({
  rows,
  where,
}: {
  rows: AllowEntry[]
  where: ListName | "project" // which list they are in, for the notice after one is removed
}) {
  const t = useT().settings.allow
  if (rows.length === 0)
    return <p className="py-2.5 text-muted-foreground">{t.empty}</p>
  return (
    <Rows>
      {rows.map((saved) => (
        <EntryRow
          key={saved.id}
          entry={saved.entry}
          added={timeAgo(saved.added)}
          onRemove={() => void remove(saved, where)}
        />
      ))}
    </Rows>
  )
}

/** Removes an entry and says so in a notice whose Undo puts it back in the list it was in. */
async function remove(saved: AllowEntry, where: ListName | "project") {
  const t = say().settings.allow
  try {
    await removeAllowed(saved)
  } catch {
    showError(t.removeFailed)
    return
  }
  notify(
    {
      icon: <ShieldCheckIcon aria-hidden className="size-5 shrink-0" />,
      text: t.removed[where],
      action: t.undo,
      onAction: () =>
        void addAllowed(saved.entry, saved.list, saved.project).catch(() =>
          showError(say().settings.allow.saveFailed)
        ),
    },
    { id: "allow-removed", duration: 10000 }
  )
}

/** An entry: its kind's icon, the sentence its approval card showed, and under it how much it covers and when it was
 * added. Its menu removes it; one set for the deployment has no menu. */
function EntryRow({
  entry,
  added,
  onRemove,
}: {
  entry: Record<string, unknown>
  added: string | null
  onRemove?: () => void
}) {
  const t = useT()
  const kind = kindOf(entry)
  const Icon = kind ? ICONS[kind] : ShieldCheckIcon
  const line = entryLine(entry, t.settings.allow)
  return (
    <div data-entry className="py-2.5">
      <div className="flex min-h-9 items-center gap-2.5">
        <Icon aria-hidden className="size-4 shrink-0 text-muted-foreground" />
        <div className="min-w-0 flex-1">
          <div className="truncate" title={line}>
            {line}
          </div>
          <div className="mt-0.5 truncate text-xs text-muted-foreground">
            {entryUnder(entry, added, t.settings.allow)}
          </div>
        </div>
        {onRemove && (
          <DropdownMenu>
            <DropdownMenuTrigger
              render={
                <Button
                  variant="ghost"
                  size="icon-xs"
                  aria-label={`${t.sidebar.more}: ${line}`}
                  className="-mr-1.5 text-muted-foreground"
                />
              }
            >
              <EllipsisIcon className="size-4" />
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuItem variant="destructive" onClick={onRemove}>
                <TrashIcon />
                {t.settings.allow.remove}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>
    </div>
  )
}

/** Adds an entry by hand: its kind, then the fields that kind has, each of which has to be filled in. For the user's
 * allow list or "always ask" list, or with `project` for that project's allow list. */
export function AddEntryDialog({
  list,
  project = null,
  open,
  onOpenChange,
}: {
  list: ListName
  project?: { id: string; name: string } | null
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const t = useT().settings.allow
  const id = useId()
  const [kind, setKind] = useState<Kind>("command")
  const [fields, setFields] = useState<Record<string, string>>({})
  const entry = entryOf(kind, fields)
  // What keeps the form from being saved, said once Add was pressed with it.
  const problem = entryProblem(kind, fields)
  const [tried, setTried] = useState(false)
  const close = (next: boolean) => {
    if (!next) {
      setFields({})
      setTried(false)
    }
    onOpenChange(next)
  }
  async function add() {
    if (!entry) return setTried(true)
    try {
      await addAllowed(entry, list, project?.id ?? null)
      close(false)
    } catch {
      showError(t.saveFailed)
    }
  }
  const label = (field: string) =>
    field === "folder" && kind === "copy"
      ? t.fields.copyFolder
      : t.fields[field as "names"]
  const hint = (field: string) =>
    kind === "command" && field === "names"
      ? t.fields.namesHint
      : kind === "command" && field === "folder"
        ? t.fields.folderHint
        : field === "site"
          ? t.fields.siteHint
          : null
  return (
    <ActionDialog
      open={open}
      onOpenChange={close}
      title={project ? t.addTo.project(project.name) : t.addTo[list]}
      action={t.add}
      onAction={() => void add()}
      className="sm:max-w-md"
    >
      <div className="flex flex-col gap-3 text-sm">
        <div className="flex flex-col gap-1">
          <span id={`${id}-kind`} className="text-xs text-muted-foreground">
            {t.kind}
          </span>
          <Select
            value={kind}
            onValueChange={(next) => {
              setKind(next as Kind)
              setFields({})
            }}
          >
            <SelectTrigger
              aria-labelledby={`${id}-kind`}
              className="w-full justify-between"
            >
              <SelectValue>{(value: Kind) => t.kinds[value]}</SelectValue>
            </SelectTrigger>
            <SelectContent>
              {KINDS.map((each) => (
                <SelectItem key={each} value={each}>
                  {t.kinds[each]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        {FIELDS[kind].map((field) => (
          <label key={field} className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground">
              {label(field)}
            </span>
            <Input
              value={fields[field] ?? ""}
              onChange={(event) =>
                setFields({ ...fields, [field]: event.target.value })
              }
              className="h-9"
            />
            {hint(field) && (
              <span className="text-xs text-muted-foreground">
                {hint(field)}
              </span>
            )}
          </label>
        ))}
        <p className="text-xs text-muted-foreground">{t.notes[list][kind]}</p>
        {tried && problem && (
          <p role="alert" data-problem className="text-xs text-destructive">
            {problem.problem === "site"
              ? t.problems.site
              : t.problems.missing(label(problem.field))}
          </p>
        )}
      </div>
    </ActionDialog>
  )
}
