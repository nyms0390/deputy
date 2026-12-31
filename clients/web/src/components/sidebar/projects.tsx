import {
  Children,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react"
import { useDroppable } from "@dnd-kit/core"
import { useSortable } from "@dnd-kit/sortable"
import { CSS } from "@dnd-kit/utilities"
import { cn } from "cn"

import {
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebarSheet,
} from "@/components/ui/sidebar"
import { Collapsible, CollapsibleContent } from "@/components/ui/collapsible"
import { NameField } from "@/components/sidebar/name-field"
import { PROJECT_PAGE, RETRY_MS, type Conversation } from "@/lib/api"
import { Spinner } from "@/components/ui/spinner"
import { useT } from "@/lib/i18n"
import { reducedMotion } from "@/lib/motion"
import { projectHref } from "@/lib/route"
import {
  ComposeIcon,
  EllipsisIcon,
  FolderIcon,
  FolderOpenIcon,
  FolderPlusIcon,
  MemoryIcon,
  ShieldCheckIcon,
  PencilIcon,
  TrashIcon,
} from "@/components/icons"
import { openProjectAllow } from "@/lib/allow-lists"
import { openProjectMemory } from "@/lib/memory"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { carriedBy, NEW_PROJECT, TAKES } from "@/components/sidebar/drag"
import { DROP, FOLD, fold } from "@/components/sidebar/motion"
import type { Lists } from "@/hooks/use-api"

/** The row that makes a project while there is none, under Projects: a folder with a
 * plus on the folders' column, as a project's row has its folder. A conversation dropped on it goes into the project it makes, the
 * row outlined meanwhile as a project is. Where the last project is folding shut, it opens as that closes up, so the list
 * below moves one way only. */
export function NewProjectRow({
  onCreate,
  opening,
}: {
  onCreate: () => void
  opening: boolean // takes the place of the last project, being deleted
}) {
  const t = useT()
  const { setNodeRef, isOver, active } = useDroppable({ id: NEW_PROJECT })
  const item = useRef<HTMLLIElement | null>(null)
  const [grows] = useState(opening && !reducedMotion())
  useLayoutEffect(() => {
    if (grows && item.current) return fold(item.current, "in", "fold")
  }, [grows])
  return (
    <SidebarMenuItem
      ref={(node) => {
        setNodeRef(node)
        item.current = node
      }}
    >
      <SidebarMenuButton
        className={cn("pl-row-icon", isOver && carriedBy(active) && TAKES)}
        onClick={onCreate}
      >
        <FolderPlusIcon className="shrink-0" />
        {t.sidebar.newProject}
      </SidebarMenuButton>
    </SidebarMenuItem>
  )
}

/** A project's row and its conversations set in under it: a folder (open while its conversations are shown) and its
 * name, a click showing or hiding them, while shut one mark as a conversation's row has (a run that waits for the user,
 * a spinner for a run under way, a dot for replies that came meanwhile), and on hover a menu that renames it, shows its
 * notes or deletes it with them, and a link to begin a conversation in it (its home). Dragged by its row, it takes
 * another place in the list, the others making room; a conversation dropped on it goes into it. */
export function ProjectGroup({
  project,
  name,
  items,
  open,
  held,
  selected,
  onOpen,
  running,
  needsYou,
  unread,
  failed,
  onRename,
  onDelete,
  leaving = false,
  reading,
  lists,
  children,
}: {
  project: string // its id
  name: string
  items: Conversation[]
  open: boolean // its conversations shown
  held: boolean // being dragged, until it is dropped
  selected: boolean // its home is the page open
  reading: number // which of its conversations is the page open, or -1
  onOpen: (open: boolean) => void
  running: boolean // one of its conversations has a run under way
  needsYou: boolean // that run waits for the user: an approval or a takeover
  unread: number // conversations whose latest run ended since the user saw them
  failed: boolean // one of those ended in an error
  onRename: (name: string) => Promise<void>
  onDelete: () => void // its menu's 刪除: asked about first, unless it is empty
  leaving?: boolean // deleted: its row and its conversations fold shut as one
  lists: Lists // its conversations beyond those listed, and loading them
  children: ReactNode
}) {
  const t = useT()
  const { read, load } = lists
  const loading = lists.loading(project)
  // Only a first read retries by itself; a page after it fails back to Show more.
  const failedRead = lists.failed(project) && !lists.loaded(project)
  const failures = useRef(0)
  useEffect(() => {
    if (!open || leaving) {
      failures.current = 0
      return
    }
    if (!failedRead) {
      failures.current = 0
      read(project)
      return
    }
    if (loading) return
    const timer = window.setTimeout(
      () => {
        failures.current++
        load(project)
      },
      RETRY_MS[Math.min(failures.current, RETRY_MS.length - 1)]
    )
    return () => window.clearTimeout(timer)
  }, [open, leaving, project, read, load, loading, failedRead])
  const { isMobile, setOpenMobile } = useSidebarSheet()
  // Enter or blur renames it to a changed, nonempty name; Escape cancels, as a conversation's rename does.
  const [draft, setDraft] = useState<string | null>(null)
  const commit = () => {
    if (draft === null) return
    const given = draft.split(/\s+/).join(" ").trim()
    setDraft(null)
    if (given && given !== name) void onRename(given)
  }
  // The others make room on the drawer's curve, as the lists fold (FOLD).
  const {
    setNodeRef,
    setActivatorNodeRef,
    listeners,
    transform,
    transition,
    isDragging,
    isOver,
    active,
  } = useSortable({
    id: project,
    disabled: draft !== null,
    transition: reducedMotion()
      ? null
      : { duration: 200, easing: "cubic-bezier(0.32, 0.72, 0, 1)" },
  })
  // Shut as it is picked up, so it moves as one row and the others make room for that alone, the others left as they
  // are; open again as it is dropped, if it was, unfolding under its row as that glides into place (DROP).
  const shown = open && !held
  // It unfolds once its first page is in: Base UI measures the panel as it opens, and a spinner measured there held
  // the fold to one line, the rows snapping in at its end. A first read that failed opens on the spinner, retrying.
  const unfolded = shown && (lists.loaded(project) || failedRead)
  // A conversation from elsewhere carried over it, or over its conversations: a line around it and its folder open, to take
  // it in. One of its own is home already.
  const carried = carriedBy(active)
  const target = isOver && carried !== undefined && carried.project !== project
  const Folder = shown || target ? FolderOpenIcon : FolderIcon
  const working = !shown && running
  const spinning = working && !needsYou
  const mark = spinning
    ? null
    : working
      ? { color: "bg-warning", label: t.sidebar.needsAttention }
      : !shown && unread > 0
        ? {
            color: failed ? "bg-destructive" : "bg-unread",
            label: t.sidebar.newReplies(unread),
          }
        : null
  // Deleted, it closes up where it was with its conversations, as a conversation's row does, the only project too: the
  // new project row that takes its place is shorter than a project open on its conversations.
  const item = useRef<HTMLLIElement | null>(null)
  useLayoutEffect(() => {
    const row = item.current
    if (!row || !leaving) return
    return fold(row, "out", "fold")
  }, [leaving])
  return (
    // A plain item, not SidebarMenuItem: its conversations are inside it, and hovering one must not show this row's
    // buttons. The row alone is the hover group, and what its buttons and dot are placed against. Dragged, it stays
    // unseen where it would land, holding its place, while its row is carried (DraggedProject).
    <li
      ref={(node) => {
        setNodeRef(node)
        item.current = node
      }}
      style={{ transform: CSS.Translate.toString(transform), transition }}
      className={cn(
        "relative",
        target && TAKES,
        isDragging && "opacity-0",
        leaving && "pointer-events-none"
      )}
    >
      <Collapsible open={unfolded}>
        <div className="group/menu-item relative">
          <SidebarMenuButton
            // Its folder as the commands' icons above it: 20px, in the text's color, on the same column.
            ref={setActivatorNodeRef}
            {...listeners}
            className="pl-row-icon"
            isActive={selected}
            aria-expanded={shown}
            onClick={() => onOpen(!open)}
          >
            <Folder className="shrink-0" />
            {/* The name fades out before the trailing slot: the mark, or on hover the two buttons. On a touch screen the
                buttons stay, with a run's mark before them. */}
            <span
              className={cn(
                "min-w-0 flex-1 overflow-hidden mask-[linear-gradient(to_right,#000_calc(100%-2rem),transparent)] text-clip! whitespace-nowrap",
                (spinning || mark) &&
                  "mask-[linear-gradient(to_right,#000_calc(100%-3.625rem),transparent_calc(100%-2.125rem))]",
                "group-hover/menu-item:mask-[linear-gradient(to_right,#000_calc(100%-5.625rem),transparent_calc(100%-4.125rem))] group-has-data-popup-open/menu-item:mask-[linear-gradient(to_right,#000_calc(100%-5.625rem),transparent_calc(100%-4.125rem))] group-has-[:focus-visible]/menu-item:mask-[linear-gradient(to_right,#000_calc(100%-5.625rem),transparent_calc(100%-4.125rem))]",
                working
                  ? "[@media(hover:none)]:mask-[linear-gradient(to_right,#000_calc(100%-7.625rem),transparent_calc(100%-6.125rem))]"
                  : "[@media(hover:none)]:mask-[linear-gradient(to_right,#000_calc(100%-5.625rem),transparent_calc(100%-4.125rem))]"
              )}
            >
              {name}
            </span>
            {(spinning || mark) && (
              <span
                className={cn(
                  "pointer-events-none absolute inset-y-0 right-row-end flex w-8 items-center justify-center group-hover/menu-item:opacity-0 group-has-data-popup-open/menu-item:opacity-0 group-has-[:focus-visible]/menu-item:opacity-0",
                  working
                    ? "[@media(hover:none)]:right-17"
                    : "[@media(hover:none)]:opacity-0"
                )}
              >
                {spinning ? (
                  <Spinner
                    aria-label={t.sidebar.running}
                    className="text-muted-foreground"
                  />
                ) : (
                  mark && (
                    <span
                      role="img"
                      aria-label={mark.label}
                      className={cn("size-2 rounded-full", mark.color)}
                    />
                  )
                )}
              </span>
            )}
          </SidebarMenuButton>
          {/* Over the row, its folder and the name kept in place: the row's gap between them (gap-2.5), or the name
              jumps as the field opens. */}
          {draft !== null && (
            <div className="absolute inset-0 z-10 flex items-center gap-2.5 rounded-md bg-sidebar-accent pr-2 pl-row-icon text-sidebar-accent-foreground">
              <Folder className="shrink-0" />
              <NameField
                value={draft}
                label={t.sidebar.projectName}
                onChange={setDraft}
                onSave={commit}
                onCancel={() => setDraft(null)}
                className="h-full min-w-0 flex-1 bg-transparent text-sm outline-none"
              />
            </div>
          )}
          {/* Shown on hover where a pointer can hover, and while the menu is open; on a touch screen they stay. */}
          <span className="absolute inset-y-0 right-row-end flex group-hover/menu-item:opacity-100 group-has-data-popup-open/menu-item:opacity-100 group-has-[:focus-visible]/menu-item:opacity-100 [@media(hover:hover)]:opacity-0">
            <DropdownMenu>
              <DropdownMenuTrigger
                aria-label={t.sidebar.more}
                className="flex w-8 items-center justify-center rounded-md text-muted-foreground outline-none hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:ring-2 focus-visible:ring-sidebar-ring data-popup-open:bg-sidebar-accent data-popup-open:text-sidebar-accent-foreground"
              >
                <EllipsisIcon className="size-[18px]" />
              </DropdownMenuTrigger>
              {/* As a conversation's menu: no focus back to the button, which would take it from the name's field. */}
              <DropdownMenuContent align="start" finalFocus={false}>
                <DropdownMenuItem onClick={() => setDraft(name)}>
                  <PencilIcon />
                  {t.sidebar.renameProject}
                </DropdownMenuItem>
                <DropdownMenuItem
                  onClick={() => {
                    openProjectMemory(project)
                    if (isMobile) setOpenMobile(false)
                  }}
                >
                  <MemoryIcon />
                  {t.sidebar.projectMemory}
                </DropdownMenuItem>
                <DropdownMenuItem
                  onClick={() => {
                    openProjectAllow(project)
                    if (isMobile) setOpenMobile(false)
                  }}
                >
                  <ShieldCheckIcon />
                  {t.settings.allow.projectItem}
                </DropdownMenuItem>
                <DropdownMenuItem variant="destructive" onClick={onDelete}>
                  <TrashIcon />
                  {t.sidebar.deleteProject}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            <a
              href={projectHref(project)}
              aria-label={t.sidebar.newInProject}
              title={t.sidebar.newInProject}
              onClick={() => {
                onOpen(true)
                if (isMobile) setOpenMobile(false)
              }}
              className="flex w-8 items-center justify-center rounded-md text-muted-foreground outline-none hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:ring-2 focus-visible:ring-sidebar-ring"
            >
              <ComposeIcon className="size-4" />
            </a>
          </span>
        </div>
        {/* Its conversations under it, their names set in to the project's name's column by their own padding, so
            a row's highlight spans the sidebar as the project's does; a little room after them. An empty project
            says so in their place, fading in as the last row moved out fades away. */}
        {/* Gone at once as the project is picked up (hidden), not folded away a commit later: dnd-kit measures the row
            as the drag starts, and a fold that follows leaves it holding its open height, the others making room
            for all of it while the row carried is one line, and the lower ones pushed out of the list's box. */}
        <CollapsibleContent
          className={cn(FOLD, held && "hidden transition-none")}
        >
          {/* The rows' gap above the first one too, as between any two rows. The room after the list is inside the
              panel, not on it: the panel's own padding would hold its height above zero until it unmounts, and the
              list below would jump by that much at the end. */}
          <ul className="flex min-w-0 flex-col gap-0.5 pt-0.5 pb-1.5 group-data-[collapsible=icon]:hidden">
            {!lists.loaded(project) ? (
              <li className="flex h-8 items-center justify-center">
                <Spinner />
              </li>
            ) : items.length > 0 ? (
              <ProjectRows project={project} reading={reading} lists={lists}>
                {children}
              </ProjectRows>
            ) : (
              <li className="flex h-8 animate-in items-center pr-2 pl-row-nested text-sm text-muted-foreground duration-200 ease-(--ease-out) fade-in motion-reduce:animate-none pointer-coarse:h-10">
                {t.sidebar.noChats}
              </li>
            )}
          </ul>
        </CollapsibleContent>
      </Collapsible>
    </li>
  )
}

/** A project's conversations: the first five, and five more for each Show more under them;
 * and the one whose page is open, after them, while it is further down, so the page open is always in the
 * list, with Show more only while some are still unlisted. In the project's panel, which unmounts as the project
 * shuts, so an opened project lists five again. */
function ProjectRows({
  project,
  reading,
  lists,
  children,
}: {
  project: string
  reading: number // the index of the conversation whose page is open, or -1
  lists: Lists
  children: ReactNode
}) {
  const t = useT()
  const [limit, setLimit] = useState(PROJECT_PAGE)
  const rows = Children.toArray(children)
  const more = lists.more(project) // the runtime has conversations beyond those given
  // The one whose page is open, listed after the first five while it is further down; no Show more for it alone.
  const appended = reading >= limit
  // Show more opens the room for its rows on a dropped row's curve, the lists below moving down with it.
  const grown = useRef<{ list: HTMLElement; from: number } | null>(null)
  useLayoutEffect(() => {
    const { list, from } = grown.current ?? {}
    grown.current = null
    if (!list || reducedMotion()) return
    list.style.overflow = "clip"
    const animation = list.animate(
      { height: [`${from}px`, `${list.offsetHeight}px`] },
      DROP
    )
    const done = () => {
      animation.cancel()
      list.style.overflow = ""
    }
    animation.onfinish = done
    return done
  }, [limit])
  return (
    <>
      {rows.slice(0, limit)}
      {appended && rows[reading]}
      {lists.loading(project) ? (
        <li className="flex h-8 items-center justify-center">
          <Spinner />
        </li>
      ) : (
        (rows.length > limit + (appended ? 1 : 0) || more) && (
          <SidebarMenuItem>
            <SidebarMenuButton
              className="pl-row-nested text-muted-foreground"
              onClick={(event) => {
                const list = event.currentTarget.closest("ul")
                if (list) grown.current = { list, from: list.offsetHeight }
                // The next page from the runtime, only when those loaded cannot fill the longer list: a list opened
                // again lists five of those it has, and shows the rest first.
                if (more && rows.length < limit + PROJECT_PAGE)
                  lists.load(project)
                setLimit((n) => n + PROJECT_PAGE)
              }}
            >
              {t.sidebar.showMore}
            </SidebarMenuButton>
          </SidebarMenuItem>
        )
      )}
    </>
  )
}
