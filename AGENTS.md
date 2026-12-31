# Agent instructions

Read [README.md](README.md) for what the simulator does and how to run it. This file adds guidance for working on the repository.

## Setup and verification

- Use Python 3.14+ and `uv`. The user handles dependency setup (`uv sync`), installs, upgrades, and removals unless they explicitly ask you to run them. Keep those commands on **Ask**; do not save standing approvals for them.
- Run `uv run --offline --no-sync --no-python-downloads pytest` for the deterministic suite. Statistical checks are separate: append `validation/ -v` to the same command. See [validation/README.md](validation/README.md) before running them. If a dependency is missing, tell the user rather than installing it.

## Simulator changes

- This is a combat simulator, not a complete rules engine. Read [SIMULATION-RULES.md](SIMULATION-RULES.md) before changing behavior. Document new or changed mechanics in that file in the same change, with a pointer to the code.
- Keep each piece of content's effect and usage conditions together in its definition under `domain_cards/` or `features/`. Dispatch through [content/registry.py](content/registry.py) rather than adding name-specific branches to the engine. Use [content/names.py](content/names.py) for name matching; do not broaden normalization to ignore punctuation or spelling.
- Check the relevant [adversary](adversaries/PORTED.md) or [domain card](domain_cards/PORTED.md) porting notes and verify mechanics against the current SRD. `.reference/` is optional, local, and Git-ignored. If a necessary reference is missing, ask for it rather than guessing.
- Carry forward rules, usage policies, and coverage decisions the spec leaves unchanged. Use `SIMULATION-RULES.md`, the relevant porting notes, and the feature definition to recover existing behavior, including eligibility and resolution checks. Ask before making a new rule, usage policy, dismissal, or intentional gap that those sources and the spec do not settle. Distinguish modelled, dismissed, out-of-combat, and unimplemented content using the registry and [coverage report](simulation/coverage.py).
- When asking the user to decide about a card or feature, name it and explain the relevant effect in plain language in the question itself.

## Git and GitHub workflow

1. **Get the spec.** Read the issue body, comments, and linked decisions relevant to the change; if there is no issue, use the spec the user provides. A `ready-for-agent` issue or a spec the user explicitly approved already confirms its stated scope. Ask only when a consequential choice remains unresolved after checking the spec and applicable repo guidance; cite what you checked and the choice that remains.
2. **Build on a new branch.** Run `git fetch origin` before creating the feature branch from `origin/main` or setting up its worktree. For parallel work, give each agent its own branch and worktree. No checkout or pull of local `main` is needed. Verify the changes and leave them unstaged for review. Never commit directly to `main`.
3. **Stage and commit only on the user's explicit go-ahead.** Use a short, single-sentence Conventional Commit message. Run the [merge-conflict check](#merge-conflict-checks) after committing.
4. **Push only on the user's explicit go-ahead.** Follow the [pre-push steps](#before-pushing). Never open a PR unless the user asks for one. “Commit and create a PR” authorizes staging, committing, preparing and pushing the feature branch, and opening the PR. If the user only approves staging and committing, stop after reporting the merge-conflict check.
5. **Leave approval and merge to the user on GitHub.** The user should wait for GitHub to confirm the PR is mergeable and can choose **Squash and merge** when enabled to put one commit on `main`. Wait for the user to confirm the PR was merged.
6. **Clean up after merge confirmation.** Verify GitHub shows the PR as merged, then delete only its feature branch locally and on GitHub, skipping either copy if it is already gone. If deletion would require force, stop and ask. Finish on a clean local `main` that matches `origin/main`: run `git pull --ff-only origin main` from `main` and verify. If you cannot finish in that state, stop and report why.

### Merge-conflict checks

- On the feature branch, run `git fetch origin`, then `git merge-tree --write-tree origin/main HEAD`. Recheck remaining branches after another PR merges into `main`.
- Flag overlapping work early. Once both overlapping branches have commits to compare, replace `origin/main` with the other feature branch's ref to check the pair. These checks compare committed changes without modifying branches, the index, or worktree files. A clean result doesn't replace running tests together.
- If fetching fails or a check reports a conflict or error, report the failure (including conflicting paths when available) and stop before pushing or opening the PR.

### Before pushing

1. **Check and rebase.** Run the merge-conflict check against fresh `origin/main`, then rebase the feature branch onto `origin/main` unless the user directs otherwise. If the rebase stops on conflicts, report the paths and stop before pushing.
2. **Review the commit log.** After rebasing, run `git log --oneline origin/main..HEAD`. Squash `wip` and `fixup` commits into the logical feature commits they belong to. Keep or edit the resulting messages so each is a short, single-sentence Conventional Commit message. Ask if a squash target is unclear.
3. **Verify and push.** Recheck the final branch against `origin/main` before pushing. If rewriting already-pushed history would require a force push, stop and ask for explicit approval; ordinary push approval does not cover it.

## OpenCode workflow

- Start `opencode` from the repo root. Use `/connect` if your provider needs sign-in and `/models` to choose a model. Keep personal provider endpoints and model choices in `~/.config/opencode/opencode.json(c)` and credentials in provider sign-in or environment variables, not in this checkout.
- Use the built-in `plan` agent for investigation and planning and `build` for approved changes. The [`/commit` command](.opencode/commands/commit.md) follows the Git workflow above.
- Leave approval prompts on; prefer **Allow once** for one-off work. Routine reads and searches keep OpenCode's default behavior. Do not stage local dotenv files, reference material, or the local OpenCode audit.

## Agent skills

For implementation, load the OpenCode skill ID `implement` or `implement-spec` (in prompts, `@implement` or `@implement-spec`). The repo-owned definitions under `.opencode/skills/` take precedence over the imported copies. If a guide names `/implement`, `/implement-spec`, or links directly to an imported `SKILL.md` for either one, resolve it by skill ID instead of following that path. Keep local workflow changes in `.opencode/skills/` so upstream updates can refresh `.agents/skills/` independently.

For `tdd`, acceptance criteria that specify observable behavior and identify or clearly imply an interface count as agreement on that seam. State the seams before testing; ask for confirmation only for consequential seams the agreed scope does not settle. This is how the repo applies the imported skill's confirmation step.

### Issue tracker

Before creating or triaging GitHub issues or saving an approved spec, read the [issue tracker workflow](docs/agents/issue-tracker.md) and its label requirements.

### Triage labels

Use the default triage labels. See [triage-labels.md](docs/agents/triage-labels.md).

### Domain docs

This is a single-context repo. See [domain.md](docs/agents/domain.md) for when to read the glossary and ADRs.

### Commands 
Use pure shell commands / tools as needed, avoid examples as `gh ls` or `git ls`
