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

## Git and GitHub workflow

1. **Get the spec.** Use the GitHub issue when there is one; otherwise, use the spec the user provides. Confirm the scope and resolve ambiguities before building.
2. **Build on a new branch.** Create and switch to it before editing. Verify the changes and leave them unstaged for review. Never commit directly to `main`.
3. **Stage and commit only on the user's explicit go-ahead.** Use a short, single-sentence Conventional Commit message.
4. **Push and open the PR only on the user's explicit go-ahead.** One message can authorize both steps 3 and 4: “Stage and commit, then open a PR” authorizes staging, committing, pushing the feature branch, and opening the PR in that order. Proceed without asking again. If the user only approves staging and committing, stop after the commit.
5. **Leave approval and merge to the user on GitHub.** Wait for the user to confirm the PR was merged.
6. **Clean up after merge confirmation.** Verify GitHub shows the PR as merged, then delete only its feature branch locally and on GitHub, skipping either copy if it is already gone. If deletion would require force, stop and ask.

## OpenCode workflow

- Start `opencode` from the repo root. Use `/connect` if your provider needs sign-in and `/models` to choose a model. Keep personal provider endpoints and model choices in `~/.config/opencode/opencode.json(c)` and credentials in provider sign-in or environment variables, not in this checkout.
- Use the built-in `plan` agent for investigation and planning and `build` for approved changes. The repo defines no custom agents or slash commands.
- Leave approval prompts on; prefer **Allow once** for one-off work. Routine reads and searches keep OpenCode's default behavior. Do not stage local dotenv files, reference material, or the local OpenCode audit.

## Agent skills

For implementation, load the OpenCode skill ID `implement` or `implement-spec` (in prompts, `@implement` or `@implement-spec`). The repo-owned definitions under `.opencode/skills/` take precedence over the imported copies. If a guide names `/implement`, `/implement-spec`, or links directly to an imported `SKILL.md` for either one, resolve it by skill ID instead of following that path. Keep local workflow changes in `.opencode/skills/` so upstream updates can refresh `.agents/skills/` independently.

### Issue tracker

For GitHub issues in `bdbrwr/daggerheart-combat-simulator`, see [issue-tracker.md](docs/agents/issue-tracker.md).

### Triage labels

Use the default triage labels. See [triage-labels.md](docs/agents/triage-labels.md).

### Domain docs

This is a single-context repo. See [domain.md](docs/agents/domain.md) for when to read the glossary and ADRs.

### Commands 
Use pure shell commands / tools as needed, avoid examples as `gh ls` or `git ls`
