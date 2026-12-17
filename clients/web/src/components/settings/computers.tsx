import { useEffect, useState } from "react"
import { cn } from "cn"

import {
  ChevronRightIcon,
  DocumentIcon,
  EllipsisIcon,
  MonitorIcon,
  PencilIcon,
  PlugIcon,
  PlusIcon,
  TerminalIcon,
  TrashIcon,
  UndoIcon,
} from "@/components/icons"
import { notify, showError } from "@/components/notice"
import {
  Empty,
  Group,
  Note,
  PageTitle,
  Rows,
  Section,
} from "@/components/settings/layout"
import { FOLD } from "@/components/sidebar/motion"
import { Button } from "@/components/ui/button"
import { Switch } from "@/components/ui/switch"
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible"
import {
  ActionDialog,
  Dialog,
  DialogContent,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import { useCopy } from "@/hooks/use-copy"
import { useSavedComputers } from "@/hooks/use-saved-computers"
import {
  ApiError,
  api,
  type ComputerFields,
  type DesktopStatus,
  type SavedComputer,
  type Status,
} from "@/lib/api"
import { randomId } from "@/lib/id"
import { useT } from "@/lib/i18n"

type State = "connected" | "connecting" | "failed"

// How often the open page asks for the list again: who has a shared computer is not in the polled status.
const LIST_POLL_MS = 3000

/** The computers the user saved, each connected or not, to add, edit, connect, disconnect or delete; and the runtime's
 * other connection, the code runner. Secrets go in and never come back: a saved one shows as saved. */
export function Computers({
  status,
  offline,
}: {
  status: Status | null
  offline: boolean
}) {
  const t = useT()
  const words = t.settings.computer
  const { saved, failed, reload: load } = useSavedComputers()
  // The add or edit form: the computer it edits, none for a new one; kept while it closes, made anew each opening.
  const [form, setForm] = useState<{
    computer?: SavedComputer
    open: boolean
    opened: number
  }>({ open: false, opened: 0 })
  const edit = (computer?: SavedComputer) =>
    setForm(({ opened }) => ({ computer, open: true, opened: opened + 1 }))
  const closeForm = () => setForm((current) => ({ ...current, open: false }))
  const [waiting, setWaiting] = useState<string | null>(null) // connecting, until the status shows it
  const [leaving, setLeaving] = useState<string | null>(null) // disconnecting, until the status no longer does
  // Taken back from another user, whose session the status may list a moment longer: not the one being connected.
  const [theirs, setTheirs] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<SavedComputer | null>(null) // asked about first
  // A shared computer being taken back while another user's task runs on it: asked about first, as it stops that task.
  const [takingBack, setTakingBack] = useState<SavedComputer | null>(null)
  // A shared computer being unshared while another user's work is on it: asked about first, as connecting it, which
  // clears that work, comes before the save.
  const [clearing, setClearing] = useState<{
    id: string
    name: string
    fields: ComputerFields
  } | null>(null)
  // Why connecting a computer failed, by id, on its row until it is tried again: a refused sign-in shows there too.
  const [errors, setErrors] = useState<Record<string, string>>({})
  const forget = (...ids: string[]) =>
    setErrors((current) =>
      Object.fromEntries(
        Object.entries(current).filter(([key]) => !ids.includes(key))
      )
    )

  // Loaded again as the page opens, and once the runtime answers again after being out of reach; and while it is
  // open, every few seconds, as which shared ones another user has changes without this page.
  useEffect(load, [load, offline])
  useEffect(() => {
    const timer = window.setInterval(load, LIST_POLL_MS)
    return () => window.clearInterval(timer)
  }, [load])

  /** What went wrong, in a line of the page's own, then the runtime's words for it. */
  async function act(failed: string, work: () => Promise<unknown>) {
    try {
      await work()
      return true
    } catch (error) {
      showError(
        `${failed}（${error instanceof Error ? error.message : error}）`
      )
      return false
    }
  }
  async function connect(id: string, takenBack = false) {
    setWaiting(id)
    setTheirs(takenBack ? id : null)
    forget(id)
    try {
      await api.connectComputer(id)
      setTheirs(null)
      return true
    } catch (error) {
      const why =
        error instanceof ApiError && error.reason === "desktop"
          ? words.busy
          : error instanceof Error
            ? error.message
            : String(error)
      setErrors((current) => ({ ...current, [id]: why }))
      setWaiting(null)
      return false
    }
  }
  async function disconnect(id: string) {
    forget(id)
    setLeaving(id)
    if (!(await act(words.disconnectFailed, () => api.disconnectComputer(id))))
      setLeaving(null)
  }
  // Its session as the status lists it: connected, coming up, or one that could not sign in.
  const live = (id: string) => status?.desktops.find((each) => each.id === id)
  const session = (id: string) => live(id) !== undefined
  // One connected since, by the agent or elsewhere, says how it stands itself.
  const settled = Object.keys(errors).filter(
    (id) => id !== theirs && session(id)
  )
  if (settled.length) forget(...settled)
  // A computer connecting or leaving shows so until the status, polled, says it has or it is gone, rather than
  // flicking back to how it was in between.
  if (theirs && !session(theirs)) setTheirs(null)
  if (waiting && waiting !== theirs && session(waiting)) setWaiting(null)
  if (leaving && !session(leaving)) setLeaving(null)
  async function remove(id: string) {
    const gone = await act(words.deleteFailed, async () => {
      if (session(id)) await api.disconnectComputer(id) // a computer with a session cannot be deleted
      await api.deleteComputer(id)
    })
    if (gone) {
      forget(id)
      load()
    }
    setDeleting(null)
  }
  /** Take a shared computer back from the user who has it; asks first if that stops their task (`stop` once asked). */
  async function takeBack(computer: SavedComputer, stop = false) {
    try {
      await api.takeBackComputer(computer.id, stop)
    } catch (error) {
      if (!stop && error instanceof ApiError && error.reason === "desktop") {
        setTakingBack(computer)
        return
      }
      showError(
        `${words.takeBackFailed}（${error instanceof Error ? error.message : error}）`
      )
      setTakingBack(null)
      load()
      return
    }
    setTakingBack(null)
    load()
    // Taken back, it is disconnected: the user who takes one back wants it, so it connects for them at once, cleared
    // of the other user's work first.
    void connect(computer.id, true)
  }
  /** Save a computer. One whose sharing is turned off with another user's work still on it is asked about first
   * (`clear` once asked): it is connected, which clears that work, and then saved. */
  async function save(id: string, fields: ComputerFields, clear = false) {
    if (clear) {
      // Connecting clears the other user's work first, which takes a while: its row shows it, as for any connect,
      // and says why if it fails, the computer then still shared.
      setClearing(null)
      closeForm()
      if (!(await connect(id))) return
    }
    try {
      await api.saveComputer(id, fields)
    } catch (error) {
      if (!clear && error instanceof ApiError && error.reason === "occupied") {
        setClearing({ id, name: fields.name, fields })
        return
      }
      showError(
        `${words.saveFailed}（${error instanceof Error ? error.message : error}）`
      )
      setClearing(null)
      return
    }
    // Nothing else on the page says so once its form closes; the notice goes by itself.
    if (!fields.shared && saved?.find((each) => each.id === id)?.shared)
      notify(
        {
          icon: <MonitorIcon aria-hidden className="size-5 shrink-0" />,
          text: words.unshared(fields.name),
        },
        { id: `unshared-${id}` }
      )
    setClearing(null)
    forget(id)
    load()
    closeForm()
  }

  const runner = status?.code_runner ?? null
  const ocr = status?.ocr ?? null
  // The services beside the computers, each shown while the runtime has one.
  const others = [
    ...(runner
      ? [{ icon: TerminalIcon, name: t.settings.codeRunner, ...runner }]
      : []),
    ...(ocr
      ? [{ icon: DocumentIcon, name: t.settings.ocrService, ...ocr }]
      : []),
  ]
  const ready = !offline && saved !== null
  return (
    <>
      <PageTitle
        action={
          ready && (
            <Button variant="outline" size="sm" onClick={() => edit()}>
              <PlusIcon data-icon="inline-start" className="size-4" />
              {words.add}
            </Button>
          )
        }
      >
        {t.settings.computers}
      </PageTitle>
      <Section>
        {!ready ? (
          <Note>{offline || failed ? words.loadFailed : t.common.loading}</Note>
        ) : (
          <Rows>
            {saved.length === 0 && (
              <Empty
                icon={MonitorIcon}
                title={words.empty}
                hint={words.emptyHint}
              />
            )}
            {saved.map((computer) => (
              <ComputerRow
                key={computer.id}
                computer={computer}
                live={leaving === computer.id ? undefined : live(computer.id)}
                connecting={waiting === computer.id}
                error={errors[computer.id]}
                onConnect={() => void connect(computer.id)}
                onDisconnect={() => void disconnect(computer.id)}
                onEdit={() => edit(computer)}
                onDelete={() => setDeleting(computer)}
                onTakeBack={() => void takeBack(computer)}
              />
            ))}
          </Rows>
        )}
        {others.length > 0 && (
          <Group title={words.other}>
            <Rows>
              {others.map(({ icon: Icon, name, connected, detail }) => (
                <div key={name} className="py-2.5">
                  <div className="flex min-h-9 items-center justify-between gap-6">
                    <span className="flex items-center gap-2.5">
                      <Icon className="size-4 shrink-0 text-muted-foreground" />
                      {name}
                    </span>
                    <StateLabel state={connected ? "connected" : "failed"} />
                  </div>
                  {!connected && <Problem text={detail} />}
                </div>
              ))}
            </Rows>
          </Group>
        )}
      </Section>
      <Dialog open={form.open} onOpenChange={(open) => !open && closeForm()}>
        <DialogContent showCloseButton={false} className="sm:max-w-md">
          <ComputerForm
            key={form.opened}
            computer={form.computer}
            onCancel={closeForm}
            onSave={(fields) =>
              save(
                // A new one's id is random: the runtime keeps a connected computer by its id alone.
                form.computer?.id ?? randomId().slice(0, 12),
                fields
              )
            }
          />
        </DialogContent>
      </Dialog>
      <ActionDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={words.deleteAsk(deleting?.name ?? "")}
        action={t.settings.deleteMemory}
        onAction={() => deleting && void remove(deleting.id)}
        destructive
        className="sm:max-w-md"
      >
        <p className="text-sm text-muted-foreground">
          {deleting &&
            words.deleteDetail(
              session(deleting.id),
              deleting.has_password || deleting.has_tools
            )}
        </p>
      </ActionDialog>
      <ActionDialog
        open={takingBack !== null}
        onOpenChange={(open) => !open && setTakingBack(null)}
        title={words.takeBackAsk(takingBack?.name ?? "")}
        action={words.takeBack}
        onAction={() => takingBack && void takeBack(takingBack, true)}
        destructive
        className="sm:max-w-md"
      >
        <p className="text-sm text-muted-foreground">{words.takeBackDetail}</p>
      </ActionDialog>
      <ActionDialog
        open={clearing !== null}
        onOpenChange={(open) => !open && setClearing(null)}
        title={words.unshareAsk(clearing?.name ?? "")}
        action={words.unshare}
        onAction={() =>
          clearing && void save(clearing.id, clearing.fields, true)
        }
        destructive
        className="sm:max-w-md"
      >
        <p className="text-sm text-muted-foreground">{words.unshareDetail}</p>
      </ActionDialog>
    </>
  )
}

/** A saved computer: its name and how it is reached, how its connection stands, and why it does not work when it does
 * not (its session, its connect request, or its Windows Tools host). One not connected, or that could not connect, has
 * 連線 at hand; the rest is in its menu, with 收回 for the user who saved one another user has. */
function ComputerRow({
  computer,
  live,
  connecting,
  error,
  onConnect,
  onDisconnect,
  onEdit,
  onDelete,
  onTakeBack,
}: {
  computer: SavedComputer
  live: DesktopStatus | undefined // as the status lists it, while it is connected
  connecting: boolean // connecting from this page, until the status shows it
  error: string | undefined // why its last connect request failed
  onConnect: () => void
  onDisconnect: () => void
  onEdit: () => void
  onDelete: () => void
  onTakeBack: () => void
}) {
  const t = useT()
  const words = t.settings.computer
  // One another user has shows that alone: its session is theirs, connected or not.
  const state: State | null = computer.in_use
    ? null
    : connecting
      ? "connecting"
      : !live
        ? error
          ? "failed"
          : null
        : live.computer.connected
          ? "connected"
          : live.computer.final
            ? "failed"
            : "connecting"
  const connected =
    state === "connected" || (state === "connecting" && !connecting)
  // Its state is shown while it is connected or on the way; else 連線 is, the state fading out as it was.
  const on = state === "connected" || state === "connecting"
  const [shown, setShown] = useState<"connected" | "connecting">("connecting")
  if (on && state !== shown) setShown(state)
  const tools = live?.windows_tools
  const problem =
    state === "failed"
      ? (live?.computer.detail ?? error!)
      : tools && !tools.connected
        ? tools.detail
        : ""
  return (
    <div className="py-2.5">
      <div className="flex min-h-9 items-center gap-2.5">
        <MonitorIcon className="size-4 shrink-0 text-muted-foreground" />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="truncate">{computer.name}</span>
            {computer.shared && (
              <span className="shrink-0 rounded-full bg-muted px-2 text-xs/5 text-muted-foreground">
                {words.shared}
              </span>
            )}
          </div>
          <div className="mt-0.5 truncate text-xs text-muted-foreground">
            {words.kinds[computer.kind]} · {computer.address}
          </div>
        </div>
        {/* 連線 and the state it leads to cross-fade in one cell, as wide as the wider, so nothing beside them moves;
            the one going says what it said until it is gone. */}
        <div className="grid shrink-0 items-center justify-items-end *:[grid-area:1/1]">
          <span
            inert={!on}
            className={cn(
              SWAP,
              "flex",
              on ? "opacity-100" : "scale-95 opacity-0"
            )}
          >
            <StateLabel state={shown} />
          </span>
          {computer.in_use ? (
            <span className="inline-flex shrink-0 items-center gap-2 whitespace-nowrap text-muted-foreground">
              <span
                aria-hidden
                className="size-2 shrink-0 rounded-full bg-muted-foreground"
              />
              {computer.held_by ? words.inUseBy(computer.held_by) : words.inUse}
            </span>
          ) : (
            <Button
              variant="outline"
              size="xs"
              inert={on}
              onClick={onConnect}
              className={cn(SWAP, on && "scale-95 opacity-0")}
            >
              {words.connect}
            </Button>
          )}
        </div>
        {/* Its icon ends where the rows' words do. */}
        <DropdownMenu>
          <DropdownMenuTrigger
            disabled={computer.theirs && !connected}
            render={
              <Button
                variant="ghost"
                size="icon-xs"
                aria-label={words.more(computer.name)}
                className="-mr-1.5 text-muted-foreground"
              />
            }
          >
            <EllipsisIcon className="size-4" />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {connected && (
              <DropdownMenuItem onClick={onDisconnect}>
                <PlugIcon />
                {words.disconnect}
              </DropdownMenuItem>
            )}
            {!computer.theirs && (
              <>
                {computer.in_use && (
                  <DropdownMenuItem onClick={onTakeBack}>
                    <UndoIcon />
                    {words.takeBack}
                  </DropdownMenuItem>
                )}
                <DropdownMenuItem onClick={onEdit}>
                  <PencilIcon />
                  {t.settings.editMemory}
                </DropdownMenuItem>
                <DropdownMenuItem
                  variant="destructive"
                  disabled={connecting}
                  onClick={onDelete}
                >
                  <TrashIcon />
                  {t.settings.deleteMemory}
                </DropdownMenuItem>
              </>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      {problem && <Problem text={problem} />}
    </div>
  )
}

// The row's state and its 連線 trading places.
const SWAP =
  "transition-[opacity,scale] duration-200 ease-(--ease-out) motion-reduce:transition-none"

/** Connected, connecting or not reachable, as a dot and its word: the dot's color eases from one to the next. */
function StateLabel({ state }: { state: State }) {
  const t = useT()
  const label = {
    connected: t.settings.connected,
    connecting: t.settings.connecting,
    failed: t.settings.computer.failed,
  }[state]
  return (
    <span className="inline-flex shrink-0 items-center gap-2 whitespace-nowrap text-muted-foreground">
      <span
        aria-hidden
        className={cn(
          "size-2 shrink-0 rounded-full transition-colors duration-200 ease-(--ease-out) motion-reduce:transition-none",
          state === "connected"
            ? "bg-success"
            : state === "failed"
              ? "bg-destructive"
              : "bg-muted-foreground"
        )}
      />
      {label}
    </span>
  )
}

// The kinds of computer that can run a tool host, each with what its URL field is called (a word of
// settings.computer).
const TOOL_HOSTS: Partial<Record<SavedComputer["kind"], "toolsUrl">> = {
  rdp: "toolsUrl",
}

/** A computer's fields in a dialog, each under its name, the buttons after them at the right: a Windows domain, which
 * few need, folded under 進階, open when it has one. Its tool host is a section of its own after how it is reached,
 * for a kind of computer that can run one (TOOL_HOSTS). A secret already saved shows as saved: left empty, it is
 * kept. */
function ComputerForm({
  computer,
  onCancel,
  onSave,
}: {
  computer?: SavedComputer
  onCancel: () => void
  onSave: (fields: ComputerFields) => Promise<void>
}) {
  const t = useT()
  const words = t.settings.computer
  const [draft, setDraft] = useState({
    name: computer?.name ?? "",
    // A new one is reached over Remote Desktop: an X display is the runtime's own machine's, which only tests and the
    // CLI connect. One saved keeps how it is reached.
    kind: computer?.kind ?? ("rdp" as SavedComputer["kind"]),
    address: computer?.address ?? "",
    username: computer?.username ?? "",
    domain: computer?.domain ?? "",
    password: "",
    tools_url: "",
  })
  const [shared, setShared] = useState(computer?.shared ?? false)
  const [busy, setBusy] = useState(false)
  const windows = draft.kind === "rdp"
  const host = TOOL_HOSTS[draft.kind]
  // Its saved secrets stay only while it points where they were given for (storage/desktops.py drops them otherwise).
  const kept =
    !!computer &&
    draft.address.trim() === computer.address &&
    draft.username === computer.username &&
    draft.domain === computer.domain
  const set = (key: keyof typeof draft) => (value: string) =>
    setDraft({ ...draft, [key]: value })

  async function submit() {
    setBusy(true)
    const { password, tools_url, ...fields } = draft
    await onSave({
      ...fields,
      shared,
      ...(windows ? {} : { username: "", domain: "" }),
      ...(windows && password ? { password } : {}),
      ...(host && tools_url ? { tools_url } : {}),
    })
    setBusy(false)
  }

  const field = (
    key: keyof typeof draft,
    name: string,
    placeholder = "",
    type = "text",
    hint = "" // under the field, where it goes once saved
  ) => (
    <label className="flex flex-col gap-1">
      <span className="text-xs text-muted-foreground">{name}</span>
      <Input
        type={type}
        value={draft[key]}
        placeholder={placeholder}
        autoComplete={type === "password" ? "new-password" : "off"}
        autoFocus={key === "name"}
        onChange={(event) => set(key)(event.target.value)}
      />
      {hint && <span className="text-xs text-muted-foreground">{hint}</span>}
    </label>
  )

  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        void submit()
      }}
    >
      <DialogTitle>{computer ? words.edit : words.add}</DialogTitle>
      <div className="flex flex-col gap-3">
        {field("name", words.name)}
        {field("address", words.address, words.addressHint[draft.kind])}
        {windows && (
          <>
            {field("username", words.username)}
            {field(
              "password",
              words.password,
              kept && computer.has_password ? words.keepSaved : "",
              "password",
              words.passwordHint
            )}
            <Collapsible defaultOpen={!!computer?.domain}>
              <CollapsibleTrigger className="group -ml-2 flex h-8 items-center gap-1 rounded-md px-2 text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50">
                <ChevronRightIcon className="size-4 transition-[rotate] duration-200 ease-(--ease-out) group-data-panel-open:rotate-90 motion-reduce:transition-none" />
                {words.advanced}
              </CollapsibleTrigger>
              <CollapsibleContent className={FOLD}>
                <div className="flex flex-col gap-3 pt-2">
                  {field("domain", words.domain, words.optional)}
                </div>
              </CollapsibleContent>
            </Collapsible>
          </>
        )}
      </div>
      {host && (
        <section className="flex flex-col gap-3">
          <h3 className="font-medium">{words.tools}</h3>
          {field(
            "tools_url",
            words[host],
            kept && computer.has_tools ? words.keepSaved : words.optional
          )}
        </section>
      )}
      <label className="flex cursor-pointer items-center gap-6">
        <span className="min-w-0 flex-1">
          <span className="block">{words.share}</span>
          <span className="mt-0.5 block text-xs text-muted-foreground">
            {words.shareHint}
          </span>
        </span>
        <Switch checked={shared} onCheckedChange={setShared} />
      </label>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onCancel}>
          {t.common.cancel}
        </Button>
        <Button
          type="submit"
          disabled={
            busy ||
            !draft.name.trim() ||
            !draft.address.trim() ||
            // Windows signs in with one, and refuses an empty one
            (windows && !draft.password && !(kept && computer.has_password))
          }
        >
          {computer ? t.settings.saveMemory : words.addAction}
        </Button>
      </div>
    </form>
  )
}

/** A connection's failure, copied with a click while the tooltip stays open to say so. */
function Problem({ text }: { text: string }) {
  const t = useT()
  const { copied, copy } = useCopy()
  return (
    <div className="ml-6.5 pb-1">
      <Tooltip>
        <TooltipTrigger
          closeOnClick={false}
          render={
            <button
              type="button"
              className="mt-1 block max-w-full rounded-sm text-left font-mono text-xs leading-5 break-words text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50"
              onClick={() => copy(text)}
            />
          }
        >
          {text}
        </TooltipTrigger>
        <TooltipContent side="bottom">
          {copied ? t.common.copied : t.common.copy}
        </TooltipContent>
      </Tooltip>
    </div>
  )
}
