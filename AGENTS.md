# deputy

This repository is nyms0390's fork of Doge-is-Dope/deputy (the README calls it
Computer Use). The runtime (`runtime/`, Python in Docker) runs the agents and
serves the HTTP API. The web page (`clients/web/`) and the CLI (`clients/cli/`)
are its only clients. `code-runner/` is the isolated code container and
`eval/` holds the A/B evals.

## Rules and checks

- The `computer-use-dev` skill (`.agents/skills/computer-use-dev/SKILL.md`,
  linked from `.claude/skills/`) holds the repository's rules, the check for
  each area (`.agents/skills/computer-use-dev/scripts/check` from the
  repository root) and the playbooks. The `design-system` skill covers web
  text sizes, icons and layout.
- Text a deputy agent reads at runtime (prompts, tool and argument
  descriptions, runtime notes) follows
  `.agents/skills/computer-use-dev/playbooks/prompt-rules.md`.
  `runtime/tests/unit/test_prompt_rules.py` lints part of it.

## Git

- Pull requests go to `main` of nyms0390/deputy, not upstream.
- Branch names carry no tool prefix such as `claude/`.
- One topic is one branch with one commit. A follow-up fix amends that commit
  and force-pushes the branch.
- Commit subjects are conventional (`feat:`, `fix(web):`, `docs:`) with a body
  that explains why.
