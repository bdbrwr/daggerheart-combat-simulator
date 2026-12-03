# Agent instructions

Read [README.md](README.md) for what the simulator does and how to run it. This file adds guidance for working on the repository.

## Setup and verification

- Use Python 3.14+ and `uv`. The user handles dependency setup (`uv sync`), installs, upgrades, and removals unless they explicitly ask you to run them. Keep those commands on **Ask**; do not save standing approvals for them.
- Run `uv run --offline --no-sync --no-python-downloads pytest` for the deterministic suite. Statistical checks are separate: append `validation/ -v` to the same command. See [validation/README.md](validation/README.md) before running them. If a dependency is missing, tell the user rather than installing it.

## Simulator changes

- This is a combat simulator, not a complete rules engine. Read [SIMULATION-RULES.md](SIMULATION-RULES.md) before changing behavior. Document new or changed mechanics in that file in the same change, with a pointer to the code.
- Keep each piece of content's effect and usage conditions together in its definition under `domain_cards/` or `features/`. Dispatch through [content/registry.py](content/registry.py) rather than adding name-specific branches to the engine. Use [content/names.py](content/names.py) for name matching; do not broaden normalization to ignore punctuation or spelling.
- Check the relevant [adversary](adversaries/PORTED.md) or [domain card](domain_cards/PORTED.md) porting notes and verify mechanics against the current SRD. `.reference/` is optional, local, and Git-ignored. If a necessary reference is missing, ask for it rather than guessing.
- Ask before deciding an ambiguous rule, content usage policy, dismissal, or intentional gap. Distinguish modelled, dismissed, out-of-combat, and unimplemented content using the registry and [coverage report](simulation/coverage.py).

## Git workflow

- Leave changes unstaged for the user to review. Never stage or commit changes unless the user asks.
- When the user asks you to commit and push, use the current feature branch or create a new feature branch if you are not on one. Do not push to `main`.
- Before pushing, rebase the feature branch onto `main` unless the user asks for a different base or workflow.
- After rebasing, inspect `git log`. If the feature branch has `wip` or `fixup` commits, squash them into the most relevant commit before pushing and keep the message that best describes the combined change.
- Use short, single-sentence Conventional Commit messages.
- Never create a pull request unless the user asks.

## OpenCode workflow

- Start `opencode` from the repo root. Use `/connect` if your provider needs sign-in and `/models` to choose a model. Keep personal provider endpoints and model choices in `~/.config/opencode/opencode.json(c)` and credentials in provider sign-in or environment variables, not in this checkout.
- Use the built-in `plan` agent for investigation and planning and `build` for approved changes. The repo defines no custom agents or slash commands.
- Leave approval prompts on; prefer **Allow once** for one-off work. Routine reads and searches keep OpenCode's default behavior. Do not stage local dotenv files, reference material, or the local OpenCode audit.

## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues for `bdbrwr/daggerheart-combat-simulator`. See [issue-tracker.md](docs/agents/issue-tracker.md).

### Triage labels

Use the default triage labels. See [triage-labels.md](docs/agents/triage-labels.md).

### Domain docs

This is a single-context repo. See [domain.md](docs/agents/domain.md) for when to read the glossary and ADRs.

### Commands 
Use pure shell commands / tools as needed, avoid examples as `gh ls` or `git ls`