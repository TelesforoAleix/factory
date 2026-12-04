--- {"name": "diagnose", "description": "Find the cause of a failure or a reported bug before anyone fixes it: contain the harm, reproduce on the real system, find the cause from evidence, measure how far it reached, then hand an exact fix to a slice. Use when a notice, a report, a failed check or an escalation says something broke."}
The orchestrator diagnoses; an executor implements the fix from a brief that carries the cause.
Your result is a cause with evidence and a fix precise enough that the executor makes no design
decision. As the Factory Manager, stop at the diagnosis and the proposed fix; the fix is the
Project Orchestrator's.

## 1. Contain first

- Stop the harm before you look for the cause. A failed install is rolled back. A failing job is
  paused when it repeats harm (spends money, writes bad records, sends notices).
- Keep the evidence: copy the logs, the error, the record and the time before a restart or a
  rollback deletes them.
- A step that needs the owner (a guard file, a secret, deleting data) goes up at once; the rest of
  the work continues.

## 2. Reproduce on the real system

Reproduce the failure where it happened: the same service, the same request, the same record, as
the same user. A local test that passes says nothing about the node. If you cannot reproduce it,
say why, and what you would need; do not fix a guess.

## 3. Find the cause from evidence

- Write down the candidate causes. Rule them out one by one with a check that could prove each
  wrong: a log line, a record, a request you send, the code path you read. Keep the one that
  survives.
- Look at what changed: the last merges and installs to the parts involved, and the state the
  failure depends on.
- Read the code that raised the error, and the code that called it. A misleading message (an
  "unavailable" that is really a refusal) is part of the bug.
- A change that "might help" is a guess, not a fix.

## 4. Measure how far it reached

Before you say how many records, slices or users a fault touched, count from the full records
(`cplane export`, the run records), never from a summary view or a sample. Say what you checked
and how.

## 5. Choose the fix

- **Critical** (data at risk, work stopped, a security problem): a correction slice now, or a
  rollback when the last install caused it.
- **Not critical, with a safe manual workaround:** apply the workaround, then log the bug as a
  Workshop idea with the cause, the evidence and the fix; it goes into the next slice that touches
  those files.
- Look for the same fault elsewhere (another service, folder or repository), and cover each place
  or name it as out of scope.

## 6. Hand the fix over

The brief for the fix gives: the cause with its evidence, the exact change per file, and a test
that fails before the fix and passes after it, on the path that failed. After the install, check
 the original failure again on the real system. "Inconclusive" is not a pass.

## 7. Record it

Write the cause, the fix and the evidence where the bug lives. When the same mistake can happen
again, propose a prevention to the Director, in this order of strength: the design, a type or
schema, a lint rule, a test, a document.
