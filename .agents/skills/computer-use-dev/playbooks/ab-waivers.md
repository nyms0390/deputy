# Eval A/B waivers

Prompt rule 11 needs an eval A/B for every change to model-facing text, unless the user waives it for that change.
Each waiver is recorded here, so a review can find it in the repository and not only on a pull request. A change's
own commit message should still say so when it is written.

| Pull request | Model-facing text | Waived |
| --- | --- | --- |
| #21 | Removes the game skill and `press_while` | 2026-12-10 |
| #22 | bash's description: the file formats it reads, and that commands write only in the working folder | 2026-12-11 |
| #23 | ocr's `pages` and `save_to` argument descriptions | 2026-12-14 (recorded late; the commit fe3cafa names none) |
| #25 | view_image's description and its `paths` and `pages` arguments | 2026-12-11 (the commit f636e6b says no A/B was run) |
| #26 | copy_to_folder and copy_from_folder: descriptions and `paths` | 2026-12-11 |
| #27 | ocr's `html` mode | 2026-12-14 |
| #30 | The note a task hears when another user has a shared computer | 2026-12-15 |
| #34 | notes.hold_ran_out; desktop_held's time-limit clause; computer.desktop_not_reset (refusal when the clean-up after the last user could not run) | 2026-12-15, 2026-12-16 |
| #39 | computer.listed_computers' sentence on the pool of virtual machines (one id for all of them, which machine a task gets, when its disk is replaced); computer.no_vm_free; desktop_offline's and desktop_not_reset's detail for a machine that is not started | 2026-12-18 |
| #45 | copy_to_folder and copy_from_folder offered on Linux desktops ("home folder" for relative paths); bash's sentence on which computers can exchange files with the working folder | 2026-12-22 |
| #47 | run_command offered on Linux desktops: its description there and "bash" for its command | 2026-12-22 |
| #48 | browser_* tools offered on Linux desktops: the sentence on which browser they drive there, and the results for a call with no answer and for pages that cannot be reached | 2026-12-22 |
| #55 | view_task_actions, offered to the main agent: its description and arguments; one sentence each on it in the description and rules of computer tasks | 2026-12-23 |
| #67 | Runs started with a budget only: notes.run_budget, run_used, run_budget_reached, task_in_run, HAND_OVER_RUN, NOT_ANSWERED and the `run_budget` ending in notes.stopped; start_task's description without its hand-over limit | 2026-12-29 |

## A/Bs run, not waived

Eval results stay on the machine that ran them (`results/` is not in git). An A/B that its change's own commit does not
report is recorded here. Each compared the text that was merged with the version before it, three trials a test and
version, on a real Windows desktop with main gpt-6-sol and computer gpt-6-luna, both at medium effort.

| Pull request | Model-facing text | Run | Result, before -> after | Not covered |
| --- | --- | --- | --- | --- |
| #53 | propose_skill and its arguments; the skill-creator skill; the skills list at the end of each agent's system prompt | 2026-12-24 | `skill-claim` passed 0/3 -> 3/3; computer agent's calls 28 -> 27; $0.079 -> $0.088 | The other tests with a user skill listed. The skill-creator skill. `skill-claim` lists and reads a skill and never proposes one; propose_skill ran only in #60's A/B, as its baseline (`taught-format` 3/3) |
| #57 | read_ui: its description, `find` and `offset`, and the results `desktop/elements.py` writes | 2026-12-28 | `cut-fields` 3/3 -> 3/3, computer agent's calls 53 -> 23, median 101 -> 46 s, $0.137 -> $0.108. `long-entry` 0/3 -> 1/3, $0.395 -> $0.477. `explorer-restore`, `storage-sense` and `web-form` 3/3 -> 3/3, calls and cost about equal | read_ui was called in `cut-fields` alone, the test made for it, so the other four show only that offering it did no visible harm. Linux desktops. A second page (`offset`). gpt-6-sol as the computer agent. In one run `find` with the window's title gave only the title's line, and the agent read the fields with a script of its own |
