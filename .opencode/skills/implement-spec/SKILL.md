---
name: implement-spec
description: Implement a spec and its tickets on one branch and hand back an unstaged diff for review.
disable-model-invocation: true
---

1. Follow **Get the spec** in `AGENTS.md` for the GitHub spec and its tickets before asking clarifying questions. Read the blocking edges. Follow the Git workflow to create and switch to a new integration branch and record its starting commit as the review base.
2. Work ready tickets in dependency order on that branch. Keep a session checklist: a ticket verified in the working tree can unblock another ticket in this spec without being closed on GitHub. An unresolved blocker outside the agreed scope stays blocking; report it rather than widening scope. Load `tdd` for behavior changes, follow the seam-confirmation guidance in `AGENTS.md`, and check each ticket before marking it complete in the checklist.
3. Verify the combined changes using `AGENTS.md`. Before staging anything, load `code-review` with the starting commit and the confirmed spec and tickets. Review the combined task diff, including its untracked files, fix in-scope findings, and rerun the relevant checks.
4. Report completed and blocked tickets, checks, and remaining findings. Stop with the combined changes unstaged and leave GitHub issues and PRs unchanged. Follow `AGENTS.md` for any later staging, commit, push, or PR.
