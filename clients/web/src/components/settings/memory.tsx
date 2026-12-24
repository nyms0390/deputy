import { useEffect, useId, useState } from "react"

import { MemoryIcon } from "@/components/icons"
import { MemoryList } from "@/components/memory/list"
import { MemoryRoom } from "@/components/memory/room"
import { memoryFailed } from "@/components/memory/notices"
import { Empty, Group, Note, Rows, Section } from "@/components/settings/layout"
import { Button } from "@/components/ui/button"
import { ActionDialog } from "@/components/ui/dialog"
import { Switch } from "@/components/ui/switch"
import type { MemoryChoice } from "@/lib/api"
import { setMemory, useChoices } from "@/lib/choices"
import { useT } from "@/lib/i18n"
import { forgetPersonalMemories, loadMemories, useMemories } from "@/lib/memory"
import { useOpenedSettings } from "@/lib/settings"

const MODES: (keyof MemoryChoice)[] = ["learn", "use"]

/** What the agent keeps on the user: whether it keeps notes and uses them (kept in this browser and sent
 * with each message, lib/choices.ts), and the user's own notes, told everywhere, to edit or delete, or all deleted. A
 * project's own are in its menu (ProjectMemoryDialog). A line in the conversation opens this page at its note
 * (openMemory). */
export function MemoryPage({ onClose }: { onClose?: () => void }) {
  const t = useT()
  const id = useId()
  const { memory: choice } = useChoices()
  const { list, budget, failed } = useMemories()
  const opened = useOpenedSettings()
  useEffect(() => void loadMemories(), [])
  // A deleted one goes at once; its notice puts it back (memoryDeleted).
  const rows = (list ?? []).filter((memory) => memory.project === null)

  return (
    <>
      <Section>
        <Rows>
          {MODES.map((mode) => {
            // Named, then what it does in a muted line under it, as the approval modes are.
            const words = t.settings.memoryModes[mode]
            return (
              <label
                key={mode}
                className="flex min-h-14 cursor-pointer items-center gap-6 py-2"
              >
                <span className="flex-1">
                  <span id={`${id}-${mode}`} className="block">
                    {words.label}
                  </span>
                  <span
                    id={`${id}-${mode}-description`}
                    className="mt-0.5 block text-xs text-muted-foreground"
                  >
                    {words.description}
                  </span>
                </span>
                <Switch
                  checked={choice[mode]}
                  onCheckedChange={(on) => setMemory({ [mode]: on })}
                  aria-labelledby={`${id}-${mode}`}
                  aria-describedby={`${id}-${mode}-description`}
                />
              </label>
            )
          })}
        </Rows>

        {list === null ? (
          <Note>{failed ? t.settings.memoryLoadFailed : t.common.loading}</Note>
        ) : rows.length === 0 ? (
          <Group title={t.settings.memoryNotes}>
            <Empty
              icon={MemoryIcon}
              title={t.settings.memoryEmpty}
              hint={t.settings.memoryEmptyHint}
            />
          </Group>
        ) : (
          <Group
            title={
              <>
                {t.settings.memoryNotes}
                <span className="font-normal text-muted-foreground">
                  {" "}
                  · {rows.length}
                </span>
              </>
            }
          >
            <MemoryRoom memories={rows} budget={budget} />
            <Rows>
              <MemoryList
                memories={rows}
                item={opened.item}
                onClose={onClose}
              />
            </Rows>
            <ResetMemory />
          </Group>
        )}
      </Section>
    </>
  )
}

/** 刪除全部記憶, under the notes while there are any, its words on their column (pulled left by its
 * own padding, with no border on that side to add a pixel):
 * asked about first, as it cannot be undone.
 * The user's own only: a project's are kept, in its menu. */
function ResetMemory() {
  const t = useT()
  const [asking, setAsking] = useState(false)
  async function reset() {
    try {
      await forgetPersonalMemories()
      setAsking(false)
    } catch {
      memoryFailed(t)
    }
  }
  return (
    <>
      <Button
        variant="ghost"
        className="-ml-3 self-start border-l-0 text-destructive hover:bg-destructive/10 hover:text-destructive"
        onClick={() => setAsking(true)}
      >
        {t.settings.resetMemory}
      </Button>
      <ActionDialog
        open={asking}
        onOpenChange={setAsking}
        title={t.settings.resetMemoryAsk}
        action={t.settings.resetMemory}
        onAction={reset}
        destructive
        className="sm:max-w-md"
      >
        <p className="text-sm text-muted-foreground">
          {t.settings.resetMemoryDetail}
        </p>
      </ActionDialog>
    </>
  )
}
