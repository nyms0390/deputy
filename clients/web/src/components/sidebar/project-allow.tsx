import { useEffect, useRef, useState } from "react"

import { PlusIcon } from "@/components/icons"
import { AddEntryDialog, EntryRows } from "@/components/settings/allow-lists"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog"
import {
  listed,
  loadAllowed,
  openProjectAllow,
  useAllowLists,
  useOpenedProjectAllow,
} from "@/lib/allow-lists"
import { useT } from "@/lib/i18n"

/** A project's allow list, from the project's menu as its memory is: the entries only its tasks go by, listed as the
 * settings list the user's own, to remove or add to, under a line saying where they are used. */
export function ProjectAllowDialog({
  names,
}: {
  names: Record<string, string> // each project's, by id
}) {
  const all = useT()
  const t = all.settings.allow
  const opened = useOpenedProjectAllow()
  const { entries, failed } = useAllowLists()
  // The project kept while the dialog fades out, so its name and entries stay until it is gone.
  const [shown, setShown] = useState(opened)
  if (opened !== null && opened !== shown) setShown(opened)
  const [adding, setAdding] = useState(false)
  useEffect(() => {
    if (opened !== null) void loadAllowed()
  }, [opened])
  const name = shown ? (names[shown] ?? "") : ""
  const popup = useRef<HTMLDivElement>(null)
  return (
    <>
      <Dialog
        open={opened !== null}
        onOpenChange={(open) => !open && openProjectAllow(null)}
      >
        <DialogContent
          ref={popup}
          initialFocus={popup}
          className="flex max-h-[min(36rem,calc(100dvh-2rem))] flex-col gap-0 pt-2.5 pb-2 sm:max-w-lg"
        >
          <DialogTitle className="flex h-8 items-center pr-8">
            {t.projectTitle(name)}
          </DialogTitle>
          <p className="mb-1 text-muted-foreground">{t.projectNote}</p>
          {entries === null ? (
            <p className="py-2.5 text-muted-foreground">
              {failed ? t.loadFailed : all.common.loading}
            </p>
          ) : (
            <div className="-mx-4 min-h-0 overflow-y-auto px-4">
              <EntryRows
                rows={listed(entries, "allow", shown)}
                where="project"
              />
            </div>
          )}
          <Button
            variant="ghost"
            className="-ml-3 self-start border-l-0 font-normal"
            onClick={() => setAdding(true)}
          >
            <PlusIcon className="size-4" />
            {t.addEntry}
          </Button>
        </DialogContent>
      </Dialog>
      <AddEntryDialog
        list="allow"
        project={shown ? { id: shown, name } : null}
        open={adding}
        onOpenChange={setAdding}
      />
    </>
  )
}
