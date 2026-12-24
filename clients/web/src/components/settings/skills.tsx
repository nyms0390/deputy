import { useEffect, useRef, useState } from "react"
import { cn } from "cn"

import { DocumentIcon, EllipsisIcon, TrashIcon } from "@/components/icons"
import { showError } from "@/components/notice"
import { Empty, Group, Note, Rows, Section } from "@/components/settings/layout"
import {
  PILL,
  ProposalCard,
  SkillChip,
  SkillSheet,
} from "@/components/skills/card"
import { Button } from "@/components/ui/button"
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
import { Switch } from "@/components/ui/switch"
import { useT } from "@/lib/i18n"
import { useOpenedSettings } from "@/lib/settings"
import {
  deleteSkill,
  loadSkills,
  linesOf,
  switchSkill,
  useSkills,
  type Proposal,
  type Skill,
} from "@/lib/skills"

// A card that is the dialog: the dialog's own box is not drawn around it.
const CARD_DIALOG = "border-0 bg-transparent p-0 shadow-none ring-0 sm:max-w-xl"

/** The user's own skills: proposals waiting for their answer, each reviewed on its card, and the skills saved, each
 * switched off or on, read, or deleted. A saved skill's line in the conversation opens this page at it. */
export function SkillsPage() {
  const t = useT()
  const { skills, proposals, failed } = useSkills()
  const opened = useOpenedSettings()
  const [reviewing, setReviewing] = useState<string | null>(null)
  useEffect(() => void loadSkills(), [])
  const waiting = proposals.filter((each) => each.decision === null)
  // Answered, it is no longer among those waiting, and its dialog closes.
  const reviewed = waiting.find((each) => each.id === reviewing)

  if (skills === null)
    return (
      <Section>
        <Note>{failed ? t.skills.loadFailed : t.common.loading}</Note>
      </Section>
    )
  return (
    <Section>
      {waiting.length > 0 && (
        <Group
          title={<Counted title={t.skills.waiting} count={waiting.length} />}
        >
          <Rows>
            {waiting.map((proposal) => (
              <WaitingRow
                key={proposal.id}
                proposal={proposal}
                onReview={() => setReviewing(proposal.id)}
              />
            ))}
          </Rows>
        </Group>
      )}
      {skills.length > 0 ? (
        <Group
          title={<Counted title={t.skills.yours} count={skills.length} />}
          note={t.skills.yoursNote}
        >
          <Rows>
            {skills.map((skill) => (
              <SkillRow
                key={skill.name}
                skill={skill}
                focused={opened.page === "skills" && opened.item === skill.name}
              />
            ))}
          </Rows>
        </Group>
      ) : (
        <Empty
          icon={DocumentIcon}
          title={t.skills.empty}
          hint={t.skills.emptyHint}
        />
      )}
      <Dialog
        open={reviewed !== undefined}
        onOpenChange={(open) => !open && setReviewing(null)}
      >
        <DialogContent showCloseButton={false} className={CARD_DIALOG}>
          {reviewed && (
            <>
              <DialogTitle className="sr-only">{reviewed.name}</DialogTitle>
              <ProposalCard proposal={reviewed} />
            </>
          )}
        </DialogContent>
      </Dialog>
    </Section>
  )
}

function Counted({ title, count }: { title: string; count: number }) {
  return (
    <>
      {title}
      <span className="font-normal text-muted-foreground"> · {count}</span>
    </>
  )
}

// A skill's row: its icon, then its name over its description on one line each, then its controls.
const ROW = "flex min-h-14 items-center gap-2.5 py-2.5"

function Words({
  name,
  chip,
  description,
  muted = false,
}: {
  name: string
  chip: React.ReactNode
  description: string
  muted?: boolean
}) {
  return (
    <div className={cn("min-w-0 flex-1", muted && "opacity-60")}>
      <div className="flex items-center gap-2">
        <span className="truncate">{name}</span>
        {chip}
      </div>
      <div className="mt-0.5 truncate text-xs text-muted-foreground">
        {description}
      </div>
    </div>
  )
}

function WaitingRow({
  proposal,
  onReview,
}: {
  proposal: Proposal
  onReview: () => void
}) {
  const t = useT().skills
  return (
    <div className={ROW}>
      <DocumentIcon className="size-4 shrink-0 text-muted-foreground" />
      <Words
        name={proposal.name}
        chip={
          <SkillChip>{proposal.before === null ? t.fresh : t.change}</SkillChip>
        }
        description={proposal.description}
      />
      <Button variant="outline" onClick={onReview}>
        {t.review}
      </Button>
    </div>
  )
}

/** A saved skill: its switch tells the agents of it or not; its menu reads it whole or deletes it, asked about first
 * as it cannot be undone. Opened at from the conversation, it scrolls into view and lights up a moment. */
function SkillRow({ skill, focused }: { skill: Skill; focused: boolean }) {
  const t = useT()
  const row = useRef<HTMLDivElement>(null)
  const [busy, setBusy] = useState(false)
  const [viewing, setViewing] = useState(false)
  const [asking, setAsking] = useState(false)
  const [lit, setLit] = useState(focused)
  useEffect(() => {
    if (!focused) return
    row.current?.scrollIntoView({ block: "center" })
    const timer = window.setTimeout(() => setLit(false), 1500)
    return () => window.clearTimeout(timer)
  }, [focused])

  const act = async (change: () => Promise<void>) => {
    setBusy(true)
    try {
      await change()
    } catch {
      showError(t.skills.failed)
    }
    setBusy(false)
  }
  const os = skill.os && <SkillChip>{t.skills.systems[skill.os]}</SkillChip>

  // The divider between skills is on the outer box, square; the light, rounded, on the inner one.
  return (
    <div ref={row}>
      <div
        className={cn(
          ROW,
          "-mx-2 rounded-lg px-2 transition-colors duration-500 ease-(--ease-out) motion-reduce:transition-none",
          lit && "bg-muted"
        )}
      >
        <DocumentIcon className="size-4 shrink-0 text-muted-foreground" />
        <Words
          name={skill.name}
          chip={os}
          description={skill.description}
          muted={skill.off}
        />
        <Switch
          checked={!skill.off}
          disabled={busy}
          onCheckedChange={(on) => void act(() => switchSkill(skill.name, !on))}
          aria-label={t.skills.on(skill.name)}
        />
        {/* Its icon ends where the rows' words do. */}
        <DropdownMenu>
          <DropdownMenuTrigger
            render={
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={t.sidebar.more}
                className="-mr-2 text-muted-foreground"
              />
            }
          >
            <EllipsisIcon className="size-4" />
          </DropdownMenuTrigger>
          <DropdownMenuContent>
            <DropdownMenuItem onClick={() => setViewing(true)}>
              <DocumentIcon />
              {t.skills.view}
            </DropdownMenuItem>
            <DropdownMenuItem
              variant="destructive"
              onClick={() => setAsking(true)}
            >
              <TrashIcon />
              {t.skills.delete}
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      <Dialog open={viewing} onOpenChange={setViewing}>
        <DialogContent showCloseButton={false} className={CARD_DIALOG}>
          <DialogTitle className="sr-only">{skill.name}</DialogTitle>
          <SkillView skill={skill} os={os} onClose={() => setViewing(false)} />
        </DialogContent>
      </Dialog>
      <ActionDialog
        open={asking}
        onOpenChange={setAsking}
        title={t.skills.deleteAsk(skill.name)}
        action={t.skills.delete}
        onAction={() => void act(() => deleteSkill(skill.name))}
        destructive
        className="sm:max-w-md"
      >
        <p className="text-sm text-muted-foreground">{t.skills.deleteDetail}</p>
      </ActionDialog>
    </div>
  )
}

/** A saved skill whole, to read. */
function SkillView({
  skill,
  os,
  onClose,
}: {
  skill: Skill
  os: React.ReactNode
  onClose: () => void
}) {
  const t = useT()
  return (
    <SkillSheet
      name={skill.name}
      chips={os}
      description={skill.description}
      lines={linesOf(skill.instructions).map((text) => ({
        text,
        kind: "same",
      }))}
      footer={
        <Button
          variant="ghost"
          size="sm"
          className={cn(PILL, "ml-auto")}
          onClick={onClose}
        >
          {t.common.close}
        </Button>
      }
    />
  )
}
