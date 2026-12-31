import { useId } from "react"
import { Radio } from "@base-ui/react/radio"
import { RadioGroup } from "@base-ui/react/radio-group"

import { api, type Approvals, type Status } from "@/lib/api"
import { Switch } from "@/components/ui/switch"
import {
  setApprovals,
  setCommands,
  setWebSearch,
  useChoices,
} from "@/lib/choices"
import { useT } from "@/lib/i18n"
import { AllowLists } from "@/components/settings/allow-lists"
import { Group, Rows, Section } from "@/components/settings/layout"

const APPROVALS: Approvals[] = ["ask", "report"]

/** Choose to be asked about a step nothing lets through or, for tasks nobody watches, to have it not run and reported;
 * whether the agent may search the web and run commands; and the user's allow list and "always ask" list. A change of
 * approvals reaches runs in progress at their next step. Persist choices through lib/choices.ts. */
export function Permissions({
  status,
  offline,
}: {
  status: Status | null
  offline: boolean
}) {
  const t = useT()
  const id = useId()
  const { approvals, commands, web_search } = useChoices()
  function choose(next: Approvals) {
    setApprovals(next)
    // A run that ended meanwhile turns it away: the next message brings it.
    for (const { run } of status?.running ?? [])
      api.setApprovals(run, next).catch(() => {})
  }

  return (
    <Section>
      <Group title={t.settings.approvals}>
        <RadioGroup
          aria-label={t.settings.approvals}
          value={approvals}
          onValueChange={(next) => choose(next as Approvals)}
        >
          <Rows>
            {APPROVALS.map((option) => {
              // Each named, then what it does in a muted line under it: the two lines in py-2 make 56, a one-line row's height.
              const mode = t.settings.approvalModes[option]
              return (
                <label
                  key={option}
                  className="flex min-h-14 cursor-pointer items-center gap-6 py-2 has-disabled:cursor-default"
                >
                  <span className="flex-1">
                    <span id={`${id}-${option}`} className="block">
                      {mode.label}
                    </span>
                    <span
                      id={`${id}-${option}-description`}
                      className="mt-0.5 block text-xs text-muted-foreground"
                    >
                      {mode.description}
                    </span>
                  </span>
                  {/* Named by its row's words: the radio is not a native input, so the row's label does not name it.
                  Chosen, it fills as its dot grows in, and the one left empties as its dot shrinks away; with motion
                  reduced, the dot only fades. */}
                  <Radio.Root
                    value={option}
                    aria-labelledby={`${id}-${option}`}
                    aria-describedby={`${id}-${option}-description`}
                    className="flex size-5 shrink-0 items-center justify-center rounded-full border border-input transition-[background-color,border-color] duration-150 ease-(--ease-out) outline-none focus-visible:ring-3 focus-visible:ring-ring/50 data-checked:border-primary data-checked:bg-primary data-disabled:opacity-50"
                  >
                    <Radio.Indicator className="size-2 rounded-full bg-primary-foreground transition-[scale,opacity] duration-200 ease-(--ease-out) data-ending-style:scale-0 data-starting-style:scale-0 motion-reduce:data-ending-style:scale-100 motion-reduce:data-ending-style:opacity-0 motion-reduce:data-starting-style:scale-100 motion-reduce:data-starting-style:opacity-0" />
                  </Radio.Root>
                </label>
              )
            })}
          </Rows>
        </RadioGroup>
      </Group>
      {status?.web_search && !offline && (
        <Group title={t.settings.webSearch}>
          <Rows>
            {/* Named, then what it does in a muted line under it, as the approval modes are. */}
            <label className="flex min-h-14 cursor-pointer items-center gap-6 py-2">
              <span className="flex-1">
                <span id={`${id}-web-search`} className="block">
                  {t.settings.searchTheWeb.label}
                </span>
                <span
                  id={`${id}-web-search-description`}
                  className="mt-0.5 block text-xs text-muted-foreground"
                >
                  {t.settings.searchTheWeb.description}
                </span>
              </span>
              <Switch
                checked={web_search}
                onCheckedChange={setWebSearch}
                aria-labelledby={`${id}-web-search`}
                aria-describedby={`${id}-web-search-description`}
              />
            </label>
          </Rows>
        </Group>
      )}
      {/* A choice for every task to come, so it is here with no computer connected too. */}
      <Group title={t.settings.commands}>
        <Rows>
          {/* Named, then what it does in a muted line under it, as the approval modes are. */}
          <label className="flex min-h-14 cursor-pointer items-center gap-6 py-2">
            <span className="flex-1">
              <span id={`${id}-commands`} className="block">
                {t.settings.runCommands.label}
              </span>
              <span
                id={`${id}-commands-description`}
                className="mt-0.5 block text-xs text-muted-foreground"
              >
                {t.settings.runCommands.description}
              </span>
            </span>
            <Switch
              checked={commands}
              onCheckedChange={setCommands}
              aria-labelledby={`${id}-commands`}
              aria-describedby={`${id}-commands-description`}
            />
          </label>
        </Rows>
      </Group>
      <AllowLists />
    </Section>
  )
}
