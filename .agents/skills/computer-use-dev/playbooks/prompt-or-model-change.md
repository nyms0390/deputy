# Prompt or model change

Prompts live in `runtime/src/computer_use/prompts/`. The eval versions them apart from the code and shows their diff
when only prompts differ between two versions. Every change meets the [prompt rules](prompt-rules.md).

1. Write down the general computer-use behaviour you want to change. A rule that only fixes one eval task does not
   ship; record the finding instead.
2. Read how OpenAI's and Anthropic's computer-use guides and reference prompts handle it, and cite them.
3. Remove or reword an existing rule before adding one: a prompt that grows with each finding overfits. Make the
   smallest wording change, and keep provider-specific behaviour out of shared prompts.
4. Give the A/B its test: every A/B adds one to the eval for the behaviour it compares, with an angle no other test has
   and checks a script grades ([Adding a test](../../../../eval/README.md#adding-a-test)). Where a test already has that
   angle, name it, and make it harder if every version passes it. Both versions run the working tree's tests, so
   `--version` works for a base that predates them.
5. Plan the A/B: which tasks exercise the behaviour, 3+ trials each, and the baseline (existing results for the base
   version under `eval/results/`, or `--version HEAD`). Confirm that the session authorizes the planned batch before
   running: runs change the Windows machine and spend API money. Ask only if that scope has not already been
   authorized.
6. Before each batch, `uv run --project clients/cli computer-use status --idle`. Run with `--note` so the report names
   the version; alternate base and change task by task. Model swaps use `--main` or `--computer` instead of a code
   change.
7. `eval/ev report` grades the runs by script. Look at every fail, strayed run and ungraded run in
   `eval/results/<version>/grade.md` before trusting the totals; a grade that is wrong is a defect of the check, so fix
   the check. Then compare pass rates, strayed runs, endings, cost and median times.

**Reply:** the change, the tasks and trials, pass rates and timings for both versions, and whether the difference is
larger than run-to-run noise.
