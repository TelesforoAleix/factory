--- {"name": "sign-off", "description": "Decide on a slice in sign-off: compare its handover and review with its brief, then accept it or return it with a correction. Use when a slice of your project reaches sign-off."}
Sign-off is your decision on one slice after it merged: accepted, or returned with a correction.

## 1. Read the evidence

Read the slice's brief, the executor's handover, the review's verdict and findings, and CI. A
handover can be partial: check every requirement of the brief against what the handover and the
diff show, not against the handover's own summary.

## 2. Check the install

If the brief or the PR request declared a node step, check that it ran. For an installable node
step, request it once with `install_slice`. Never retry a failed install: it becomes a report and
the slice waits.

**A guard file.** A pull request that changes a guard file is approved only by the owner's
review on GitHub. Never approve it in Factory: record the review only. An approval in Factory
skips the wait for the owner's review, and the merge then escalates.

## 3. Decide

- **Accept** with `accept_slice` when every requirement and every check before the merge is met
  and the install, if any, finished.
- **Return** with `return_slice` when something is missing or wrong inside the brief's scope. The
  note says exactly what to change, with the decision made, so the next executor turn can act on
  it alone.
- A defect outside the brief, or one found after the merge, becomes a correction slice through
  the `brief` skill, never an edit of the merged branch.

## 4. After the last slice

When every slice of the item is accepted, the item goes to its acceptance check by the Reviewer;
a user story then goes to the owner's test.
