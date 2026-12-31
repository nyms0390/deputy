import { cn } from "cn"

import { StepDetail } from "@/components/composer/approval-card"
import { HandIcon } from "@/components/icons"
import { ScreenshotPeek } from "@/components/screenshot-viewer"
import { screenshotUrl, type Approval } from "@/lib/api"
import { useT } from "@/lib/i18n"

/** What was asked last, kept while its row folds away so it does not go blank as it closes. */
export type Asked = {
  question: string | null
  detail?: string | null // what code read of a step, under the question in the muted colour
  shot: { run: string; name: string } | null // the screen the step was decided from
  approval?: Approval | null // the step asked about, for what stands under its lines
  granting?: boolean // the entry an "always" answer would save is open
}

/** The row over the composer's text that says what it asks, with a small copy of the screen a step was decided from,
 * which opens full size. */
export function QuestionRow({
  question,
  asked,
  moving,
  onMoved,
  onView,
}: {
  question: string | null // what is asked now; null while nothing is, and the row is shut
  asked: Asked
  moving: boolean // the row is opening or closing
  onMoved: () => void
  onView: () => void // enlarge the screen
}) {
  const t = useT()
  // It opens from nothing (grid rows 0fr to 1fr) and folds back, what it says fading in and out with it. The composer
  // grows upward, and the conversation, following its end, moves up with it. Not a tray floating over the
  // conversation: one composer, the question part of it.
  return (
    <div
      inert={!question}
      data-moving={moving || undefined}
      onTransitionEnd={(event) => {
        if (event.target === event.currentTarget) onMoved()
      }}
      className={cn(
        "grid transition-[grid-template-rows] duration-300 ease-(--ease-drawer) motion-reduce:transition-none",
        question ? "grid-rows-[1fr]" : "grid-rows-[0fr]"
      )}
    >
      {/* Held at the bottom, by the text, so the rising top edge uncovers it rather than cutting through it. */}
      <div className="flex min-h-0 flex-col justify-end overflow-hidden">
        <div
          className={cn(
            "flex shrink-0 gap-2.5 pt-3.5 pr-4 pl-4.5 transition-[opacity,translate] duration-300 ease-(--ease-drawer) motion-reduce:transition-none",
            // One line sits level with the hand; two start at its top, the hand by the first.
            asked.detail ? "items-start" : "items-center",
            // Closing, its words fade in half the fold, so the shrinking row never cuts through them.
            !question &&
              "translate-y-2 opacity-0 [transition-duration:150ms,300ms]"
          )}
        >
          {/* A hand held up, as the conversation shows a step waiting or a takeover asked. In the column of the plus
            button's icon. */}
          <HandIcon
            className={cn(
              "size-5 shrink-0 text-warning",
              asked.detail && "mt-0.5"
            )}
          />
          <div className="min-w-0 flex-1 py-0.5 text-sm text-pretty">
            <p data-card="sentence">{asked.question}</p>
            {asked.detail && (
              <p data-card="fact" className="mt-0.5 text-muted-foreground">
                {asked.detail}
              </p>
            )}
          </div>
          {asked.shot && (
            <ScreenshotPeek run={asked.shot.run} name={asked.shot.name}>
              <button
                type="button"
                onClick={() => onView()}
                aria-label={t.run.enlarge(asked.question ?? "")}
                className="ml-auto shrink-0 cursor-zoom-in rounded-lg outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
              >
                <img
                  src={screenshotUrl(asked.shot.run, asked.shot.name, 192)}
                  alt=""
                  width={48}
                  height={30}
                  className="aspect-[16/10] w-12 rounded-xs border bg-muted object-cover transition-opacity hover:opacity-85"
                />
              </button>
            </ScreenshotPeek>
          )}
        </div>
        {asked.approval && (
          <div
            className={cn(
              "shrink-0 transition-opacity duration-300 ease-(--ease-drawer) motion-reduce:transition-none",
              !question && "opacity-0 duration-150"
            )}
          >
            <StepDetail
              approval={asked.approval}
              granting={asked.granting ?? false}
            />
          </div>
        )}
      </div>
    </div>
  )
}
