---
name: implement
description: Implement one agreed change and hand back an unstaged diff for review.
disable-model-invocation: true
---

1. Follow **Get the spec** in `AGENTS.md` before asking clarifying questions. State the GitHub issue's title, if there is one. Follow the Git workflow to create and switch to a new branch and record its starting commit as the review base.
2. Implement the agreed scope. Load `tdd` for behavior changes and follow the seam-confirmation guidance in `AGENTS.md`. Use the verification commands there.
3. Before staging anything, load `code-review`. Supply the starting commit and agreed spec; review the task's diff, including its untracked files. Fix in-scope findings and rerun the relevant checks.
4. Report the changes, checks, and any remaining findings. Stop with the changes unstaged for the user's review. Follow `AGENTS.md` for any later staging, commit, push, or PR.
