import { memo, useLayoutEffect, useRef } from "react"
import { useDraggable } from "@dnd-kit/core"
import { cn } from "cn"

import {
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebarSheet,
} from "@/components/ui/sidebar"
import { Spinner } from "@/components/ui/spinner"
import type { Conversation, Project } from "@/lib/api"
import { useT } from "@/lib/i18n"
import { runHref } from "@/lib/route"
import {
  EllipsisIcon,
  FolderIcon,
  FolderPlusIcon,
  FolderRemoveIcon,
  PencilIcon,
  TrashIcon,
} from "@/components/icons"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { NameField } from "@/components/sidebar/name-field"
import { ConversationName } from "@/components/sidebar/conversation-name"
import { fold } from "@/components/sidebar/motion"
import { useRename } from "@/hooks/use-rename"

/** One trailing slot, by priority: needs user, running, unread, then the menu.
 * Memoized, its callbacks taking the conversation, so a sidebar re-render skips unchanged rows. */
export const ConversationItem = memo(function ConversationItem({
  conversation,
  active,
  needsYou,
  fresh,
  selected,
  inset = false,
  moving,
  arriving = false,
  projects,
  onDelete,
  onRename,
  onMove,
  onNewProject,
}: {
  conversation: Conversation
  inset?: boolean // in a project: name indented, highlight full width
  moving?: "in" | "out" // just moved: its row opens here, or closes up
  arriving?: boolean // it came with a list's next page: its row comes in where the placeholder was
  active: boolean
  needsYou: boolean // its run waits for the user: an approval or a takeover
  fresh: boolean // its latest run ended since the user last saw it
  selected: boolean
  projects: Pick<Project, "id" | "name">[] // move targets
  onDelete: (conversation: Conversation) => void
  onRename: (id: string, title: string) => Promise<{ title: string } | null>
  onMove: (conversation: Conversation, project: string | null) => void
  onNewProject: (conversation: Conversation) => void // move it into a new project
}) {
  const t = useT()
  const { isMobile, setOpenMobile } = useSidebarSheet()
  const {
    draft,
    setDraft,
    title: name,
    renames,
    start: rename,
    cancel,
    commit,
  } = useRename(conversation, onRename)
  const mark = active
    ? needsYou
      ? { color: "bg-warning", label: t.sidebar.needsAttention }
      : null
    : fresh && !selected
      ? conversation.latest.failed
        ? { color: "bg-destructive", label: t.sidebar.failed }
        : { color: "bg-unread", label: t.sidebar.unread }
      : null
  const actionable = !active
  // Draggable onto a project or back to the recents (AppSidebar).
  const { setNodeRef, listeners, isDragging } = useDraggable({
    id: `conversation:${conversation.id}`,
    data: { conversation },
    disabled: draft !== null || moving === "out",
  })
  // Moved or deleted, the row opens or closes up; the only row in a list fades.
  const item = useRef<HTMLLIElement>(null)
  useLayoutEffect(() => {
    const row = item.current
    if (!row || !moving) return
    return fold(row, moving, "fade")
  }, [moving])

  return (
    <SidebarMenuItem
      ref={item}
      className={cn(
        arriving && "arrive-row",
        moving === "out" && "pointer-events-none"
      )}
    >
      <SidebarMenuButton
        ref={setNodeRef}
        {...listeners}
        className={cn(
          inset ? "pl-row-nested" : "pl-row-text",
          // Faint while its chip is carried, coming back as the chip does (HOME).
          "transition-[width,height,padding,opacity]",
          isDragging && "opacity-50"
        )}
        isActive={selected}
        render={<a href={runHref(conversation.id)} />}
        onClick={() => isMobile && setOpenMobile(false)}
      >
        {/* A long title fades out instead of an ellipsis, ending short of the trailing slot when it is filled. */}
        <span
          className={cn(
            "min-w-0 flex-1 overflow-hidden mask-[linear-gradient(to_right,#000_calc(100%-2rem),transparent)] text-clip! whitespace-nowrap",
            (mark || active) &&
              "mask-[linear-gradient(to_right,#000_calc(100%-3.625rem),transparent_calc(100%-2.125rem))]",
            actionable &&
              "group-hover/menu-item:mask-[linear-gradient(to_right,#000_calc(100%-3.625rem),transparent_calc(100%-2.125rem))] group-has-data-popup-open/menu-item:mask-[linear-gradient(to_right,#000_calc(100%-3.625rem),transparent_calc(100%-2.125rem))] group-has-[:focus-visible]/menu-item:mask-[linear-gradient(to_right,#000_calc(100%-3.625rem),transparent_calc(100%-2.125rem))] [@media(hover:none)]:mask-[linear-gradient(to_right,#000_calc(100%-3.625rem),transparent_calc(100%-2.125rem))]"
          )}
        >
          <ConversationName
            key={renames}
            name={name}
            placeholder={conversation.goal || conversation.id}
            naming={active && name === null}
          />
        </span>
        {/* Inside the link so its label is announced; on an idle row it gives way to the menu button. */}
        {(mark || active) && (
          <span
            className={cn(
              "pointer-events-none absolute inset-y-0 right-row-end flex w-8 items-center justify-center",
              actionable &&
                "group-hover/menu-item:opacity-0 group-has-data-popup-open/menu-item:opacity-0 group-has-[:focus-visible]/menu-item:opacity-0 [@media(hover:none)]:opacity-0"
            )}
          >
            {mark ? (
              <span
                role="img"
                aria-label={mark.label}
                className={cn("size-2 rounded-full", mark.color)}
              />
            ) : (
              <Spinner
                aria-label={t.sidebar.running}
                className="text-muted-foreground"
              />
            )}
          </span>
        )}
      </SidebarMenuButton>
      {/* Opaque, so the name under it does not show through as characters are deleted. */}
      {draft !== null && (
        <NameField
          value={draft}
          label={t.sidebar.renameConversation}
          onChange={setDraft}
          onSave={commit}
          onCancel={cancel}
          className={cn(
            "absolute inset-0 z-10 h-full w-full rounded-md bg-(--sidebar-accent-solid) pr-2 text-sm text-sidebar-accent-foreground outline-none",
            inset ? "pl-row-nested" : "pl-row-text"
          )}
        />
      )}
      {actionable && draft === null && (
        <ConversationMenu
          conversation={conversation}
          projects={projects}
          onRename={rename}
          onDelete={onDelete}
          onMove={onMove}
          onNewProject={onNewProject}
        />
      )}
    </SidebarMenuItem>
  )
})

type ConversationMenuProps = {
  conversation: Conversation
  projects: Pick<Project, "id" | "name">[]
  onRename: () => void // its name's field opens
  onDelete: (conversation: Conversation) => void
  onMove: (conversation: Conversation, project: string | null) => void
  onNewProject: (conversation: Conversation) => void
}

/** A row's menu: rename, move to a project or out of its own, delete. Shown on hover, keyboard focus or while open;
 * always on touch screens. Apart from the row and memoized: a drag renders every row again as it starts and ends,
 * and the menus are most of a row. */
const ConversationMenu = memo(function ConversationMenu(
  props: ConversationMenuProps
) {
  const t = useT()
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        aria-label={t.sidebar.more}
        className="absolute inset-y-0 right-row-end flex w-8 items-center justify-center rounded-md text-muted-foreground outline-none group-hover/menu-item:opacity-100 group-has-[:focus-visible]/menu-item:opacity-100 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:ring-2 focus-visible:ring-sidebar-ring data-popup-open:bg-sidebar-accent data-popup-open:text-sidebar-accent-foreground data-popup-open:opacity-100 [@media(hover:hover)]:opacity-0"
      >
        <EllipsisIcon className="size-[18px]" />
      </DropdownMenuTrigger>
      {/* Opens out over the page, not held to the narrow sidebar. No focus back to the button (finalFocus): the rename
          input takes it. */}
      <DropdownMenuContent align="start" finalFocus={false}>
        <ConversationMenuItems {...props} />
      </DropdownMenuContent>
    </DropdownMenu>
  )
})

/** What a conversation's menu holds, in its row and in the page's header alike. */
export function ConversationMenuItems({
  conversation,
  projects,
  onRename,
  onDelete,
  onMove,
  onNewProject,
}: ConversationMenuProps) {
  const t = useT()
  const others = projects.filter(
    (project) => project.id !== conversation.project
  )
  const own = projects.find((project) => project.id === conversation.project)
  return (
    <>
      <DropdownMenuItem onClick={onRename}>
        <PencilIcon />
        {t.sidebar.renameConversation}
      </DropdownMenuItem>
      {/* New project first, removal from its own last. */}
      <DropdownMenuSub>
        <DropdownMenuSubTrigger>
          <FolderIcon />
          {t.sidebar.project}
        </DropdownMenuSubTrigger>
        <DropdownMenuContent
          side="inline-end"
          align="start"
          sideOffset={0}
          alignOffset={-4}
          className="max-w-60"
        >
          <DropdownMenuItem onClick={() => onNewProject(conversation)}>
            <FolderPlusIcon />
            {t.sidebar.newProject}
          </DropdownMenuItem>
          {others.length > 0 && <DropdownMenuSeparator />}
          {others.map((project) => (
            <DropdownMenuItem
              key={project.id}
              onClick={() => onMove(conversation, project.id)}
            >
              <FolderIcon />
              <span className="truncate">{project.name}</span>
            </DropdownMenuItem>
          ))}
          {own !== undefined && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={() => onMove(conversation, null)}>
                <FolderRemoveIcon />
                <span className="truncate">
                  {t.sidebar.removeFromProject(own.name)}
                </span>
              </DropdownMenuItem>
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenuSub>
      <DropdownMenuItem
        variant="destructive"
        onClick={() => onDelete(conversation)}
      >
        <TrashIcon />
        {t.sidebar.deleteConversation}
      </DropdownMenuItem>
    </>
  )
}
