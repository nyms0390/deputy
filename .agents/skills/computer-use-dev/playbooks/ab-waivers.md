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
