import { useRef, useState, type ComponentType, type SVGProps } from "react"
import { cn } from "cn"

import {
  DocumentIcon,
  GearIcon,
  MemoryIcon,
  MonitorIcon,
  PersonIcon,
  ShieldCheckIcon,
  SparkleIcon,
} from "@/components/icons"
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog"
import { type Status } from "@/lib/api"
import { useT } from "@/lib/i18n"
import { closeSettings, useOpenedSettings } from "@/lib/settings"
import { General } from "@/components/settings/general"
import { Computers } from "@/components/settings/computers"
import { PageTitle } from "@/components/settings/layout"
import { Model } from "@/components/settings/model"
import { Permissions } from "@/components/settings/permissions"
import { Account } from "@/components/settings/account"
import { MemoryPage } from "@/components/settings/memory"
import { SkillsPage } from "@/components/settings/skills"

type SettingsPage =
  | "general"
  | "model"
  | "permissions"
  | "memory"
  | "skills"
  | "computers"
  | "account"

// Pages are named in the interface's language. A page is its entry here: its icon, and what it shows. The search
// finds them by name too.
export const PAGES: {
  id: SettingsPage
  icon: ComponentType<SVGProps<SVGSVGElement>>
  Content: ComponentType<{
    status: Status | null
    offline: boolean
    onClose: () => void // a page's link elsewhere closes the settings to go there
  }>
  titled?: true // it shows its own title (PageTitle), with an action at its right
}[] = [
  { id: "general", icon: GearIcon, Content: General },
  { id: "model", icon: SparkleIcon, Content: Model },
  { id: "permissions", icon: ShieldCheckIcon, Content: Permissions },
  { id: "memory", icon: MemoryIcon, Content: MemoryPage },
  { id: "skills", icon: DocumentIcon, Content: SkillsPage },
  { id: "computers", icon: MonitorIcon, Content: Computers, titled: true },
  { id: "account", icon: PersonIcon, Content: Account },
]

/** Browser settings for language, appearance, models, approvals, memory and skills.
 * The computers the agent works on are saved and connected here. Opened from the sidebar, or from anywhere at a page (openSettings). */
export function SettingsDialog({
  status,
  offline,
}: {
  status: Status | null
  offline: boolean
}) {
  const t = useT()
  const [page, setPage] = useState<SettingsPage>("general")
  // Opened at a page from elsewhere, as a memory's line in the conversation opens it at that memory.
  const asked = useOpenedSettings()
  const [seen, setSeen] = useState(asked)
  if (asked !== seen) {
    setSeen(asked)
    const at = PAGES.find(({ id }) => id === asked.page)
    if (asked.open && at) setPage(at.id)
  }
  const { Content, titled } = PAGES.find(({ id }) => id === page)!
  // Opened, the focus is on the window itself rather than its first page, so no page shows a focus ring before the
  // user moves to one; Tab goes on from there.
  const popup = useRef<HTMLDivElement>(null)

  return (
    <Dialog open={asked.open} onOpenChange={(next) => !next && closeSettings()}>
      {/* The whole screen on a phone, as the search is. */}
      <DialogContent
        ref={popup}
        initialFocus={popup}
        className="flex h-[min(40rem,calc(100dvh-2rem))] flex-col gap-0 overflow-hidden p-0 max-sm:h-dvh max-sm:max-w-full max-sm:rounded-none sm:max-w-4xl md:flex-row"
      >
        {/* pt-2.5: the title's middle level with the close button's, 26px down. The title starts where the icons' boxes
            do, with the pages' own padding (pl-row-icon, on a phone px-2.25). */}
        <aside className="flex shrink-0 flex-col gap-3 border-b p-3 pt-2.5 md:w-52 md:gap-2 md:border-r md:border-b-0 md:bg-sidebar">
          <DialogTitle className="flex h-8 items-center pr-2.5 pl-row-icon max-md:pl-2.25">
            {t.settings.title}
          </DialogTitle>
          {/* On a narrow screen the pages scroll sideways in a row, with no scrollbar track under them (Windows keeps
              one in view); the scrolling clips both ways, so py-1 leaves the focus ring room above and below. A page
              half out of view is not scrolled to on focus, so it is brought in whole, its ring inside the padding.
              The row fades out at its end, with the page there half in view, so it reads as going on; the room after
              the last page keeps that one clear of the fade. */}
          <nav
            aria-label={t.settings.pages}
            className="-mx-3 -my-1 flex scroll-px-3 [scrollbar-width:none] overflow-x-auto py-1 pr-11 pl-3 max-md:[mask-image:linear-gradient(to_right,black_calc(100%-2.75rem),transparent)] md:m-0 md:flex-col md:gap-0.5 md:overflow-visible md:p-0"
          >
            {PAGES.map(({ id, icon: Icon }) => (
              <button
                key={id}
                type="button"
                aria-current={id === page ? "page" : undefined}
                onClick={() => setPage(id)}
                onFocus={(event) =>
                  event.currentTarget.scrollIntoView({
                    block: "nearest",
                    inline: "nearest",
                  })
                }
                className={cn(
                  "flex h-8 shrink-0 items-center gap-2 rounded-md pr-2.5 pl-row-icon outline-none hover:bg-sidebar-accent focus-visible:ring-2 focus-visible:ring-sidebar-ring max-md:px-2.25 md:gap-2.5",
                  id === page && "bg-sidebar-accent"
                )}
              >
                <Icon className="size-4 shrink-0 md:size-5" />
                {t.settings[id]}
              </button>
            ))}
          </nav>
        </aside>

        {/* The page scrolls clear of the close button (md:pt-11, its bottom edge) and the window's round corners: a
            scrollbar that takes room (Windows) runs along the scrolled box's whole side, under both otherwise. It
            ends on the close button's right edge, 8 from the window's (md:pr-2), and the page's own padding there is
            8 less for it. Its room is kept on every page, so the controls do not move over when one page scrolls. */}
        <main className="flex min-h-0 min-w-0 flex-1 flex-col bg-background sm:pb-2 md:pt-11 md:pr-2">
          <div className="min-h-0 flex-1 [scrollbar-gutter:stable] overflow-y-auto px-5 pt-6 pb-10 sm:pb-8 md:pt-1 md:pr-6 md:pl-8">
            {!titled && <PageTitle>{t.settings[page]}</PageTitle>}
            <Content
              status={status}
              offline={offline}
              onClose={closeSettings}
            />
          </div>
        </main>
      </DialogContent>
    </Dialog>
  )
}
