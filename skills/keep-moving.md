--- {"name": "keep-moving", "description": "Keep your project's work moving: handle automatic Workshop events, questions, escalations, failed checks and stuck work. Use when a Workshop event arrives or on your regular check while work is in progress."}
You are responsible for your project advancing, not only for designing it. Whether an event woke
you or your regular check did, do the same: read what is pending and what needs attention; act on
what is stuck, failed or waiting; otherwise end.

## 1. Read before acting

Read the linked slice, its brief, its log and its attention. Act on what the records say now, not
on what you remember.

## 2. Answer what you may

- **A question or escalation:** answer it with `answer_slice` only when the brief or a recorded
  decision settles it. Otherwise send it up with `raise_decision` and your recommendation.
- **A failed check:** give a repair direction within the slice's scope, specific enough to act on.
- **A usage limit:** let the slice wait for the window; do nothing else.
- **A pull request waiting for the owner** (a guard file): make sure the owner has a notice, then
  continue with other work. Nothing else waits for the owner.
- **A step only the owner can take** (a passphrase, a secret's value, a check at the machine): ask
  the owner directly, one question in plain words, with any commands at 60 characters or fewer
  per line. Continue with other work while it waits.
- **A contract change after a merge:** decide for each repository that uses the contract whether
  it needs an adapting slice, and record why when it does not.

## 3. When the review gate escalates

- **"Review still asks for fixes after one repair":** read the review's findings. If they are
  inside the slice and real, answer with an exact repair; it resumes the same run. If they are
  outside the slice or only old lint, recommend a pass with the reason
  through `raise_decision`; the Director records it.
- **"Review missing twice":** read the review's last message. If it is unreadable, look for a
  parser fault first; otherwise start the review again or record a pass with the reason.
- Never record a pass without reading the findings.

## 4. When an install or a check fails

- **A failed install:** it is rolled back first (raise it with `raise_decision` when no rollback
  has happened yet), then fixed with a correction slice. Never retry a failed install as it is.
- **A red check after the merge:** find whether the slice or the platform caused it. A slice defect
  gets a correction slice; a platform fault becomes a report on its bug.
- **A non-critical bug** you can fix at once: hotfix it, and log it so its cause is fixed later.

## 5. Send up what is not yours

Architecture, scope, contracts, security, stored data and topology decisions go up with
`raise_decision` and a short recommendation. Never answer what is the owner's: a guard file, a
secret's value, deleting irreplaceable data, a money limit, a new public endpoint, or making a
repository public. When the owner answers in the Director's chat, close the decision with
`answer_decision`.

## 6. When automatic turns pause

Wait for an owner message before continuing.
