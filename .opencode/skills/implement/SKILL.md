---
name: implement
description: Implement one agreed change and hand back an unstaged diff for review.
disable-model-invocation: true
---

1. Follow the **Git workflow** in `AGENTS.md`. Fetch and confirm the GitHub issue, state its title, and resolve any spec ambiguity before editing. Create and switch to a new branch and record its starting commit as the review base.
2. Implement the agreed scope. Load `tdd` for behavior changes at pre-agreed seams. Use the verification commands in `AGENTS.md`.
3. Before staging anything, load `code-review`. Supply the starting commit and confirmed issue as the review base and spec; review the task's diff, including its untracked files. Fix in-scope findings and rerun the relevant checks.
4. Report the changes, checks, and any remaining findings. Stop with the changes unstaged for the user's review. Follow `AGENTS.md` for any later staging, commit, push, or PR.
