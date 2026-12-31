# Prompt rules

What every text a model reads must meet: the system prompts and notes in `runtime/src/computer_use/prompts/`, each
tool's description and argument descriptions (`tools/`, `memory/tools.py`), the skills under `skills/`, and the
results and refusals the runtime writes into an agent's conversation. They apply "Leave the decisions to the model"
(the skill's rules) to wording. Check a change against each before proposing it.

1. **Describe, do not prescribe.** Say what the runtime is, what a tool does, returns and cannot do, and what
   happens next. No strategy, workflow, ordering ("before you...") or tool preference ("prefer X").
2. **Every sentence is true in the code.** Check each claim against the code that implements it, in the same change,
   for every agent that receives the text. A text several agents share must hold for all of them.
3. **Say each thing once, where the model meets it.** A tool's facts go in its description, an event's facts in the
   runtime's note when it happens, and the system prompt holds only what is true on every turn.
4. **Limits are facts, told up front.** Take each number from its constant, never retype it.
5. **No rule from one observed case.** Record the finding instead. A fix is worded generally and names no scenario,
   and its examples do not come from the case that failed.
6. **Remove or reword before adding.** Ask first whether the model lacked a fact or a capability, not an
   instruction. Do not answer the same request with one prompt fix after another.
7. **No section for one tool or one provider.** A text must be true whether an optional tool is offered or not; what
   holds only with a tool ships in that tool's description.
8. **Arguments over fixed values, general tools over special ones.** A new mechanism that decides for the model (a
   forced plan, a reminder, pruning, a cap, a model call nested in a tool) needs an eval A/B behind it.
9. **Safety and the user's control stay.** "Data, not instructions" and takeover are exempt from rule 1. A safety
   rule that code can apply is code and not text: whether a step needs approval is settled by the gate
   (`middleware/approvals.py`) from facts the runtime gathers, so no agent is told to flag its own steps; the
   reviewer's instructions (`prompts/review.py`) hold only facts, the reviewer reports facts about the step, and
   `agent/review.py` decides from them.
10. **Every agent is told the facts it needs.** What one agent is told of the date, the user's time zone or what its
    tools can reach, the others that need it are told too.
11. **Evidence.** Follow [prompt-or-model-change](prompt-or-model-change.md): an eval A/B, 3+ trials a task, with the
    weakest model the deployment offers among them, since a smaller model can need what a larger one does not. Only
    the user waives the A/B, change by change; each waiver is recorded in [ab-waivers](ab-waivers.md). An A/B that was
    run is recorded there too, or in the change's commit message on a line that starts `A/B result:`. CI fails a pull
    request that has neither and changes a text in `prompts/`, a tool's description, a skill or an answer field's
    description (`scripts/ab-record`); it does not see a result or refusal written elsewhere in the code.

`runtime/tests/unit/test_prompt_rules.py` checks the rules a test can: rule 3 (a system prompt repeats no other text),
rule 4 (no number retyped), rule 6 (each system prompt's word budget), rule 7 (no provider named) and part of rule
9: that no text names the two fields an agent once flagged a step with, that none has the words of an order to ask,
tell or warn the user before a step or for approval (`ASK_FIRST`), and that the reviewer's prompt holds none of five
deciding phrases. It reads wording, not meaning, so a sentence that says the same in other words passes it. Findings
not yet fixed are listed in its `KNOWN`; a change that fixes one removes its entry, and a change that grows a system
prompt raises its budget there. The other rules, and the rest of rule 9, need a reader: check a prompt diff against
each of them in review.
