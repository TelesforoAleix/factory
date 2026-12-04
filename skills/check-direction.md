--- {"name": "check-direction", "description": "Check that the work still serves the direction: find drift from decisions, stuck work, stale documents and parked items whose trigger came, correct what is yours, and send the weekly direction note. Use at the six-hourly wake when the cheap check finds something, and once a week for the note."}
Code does the cheap check first: what is new, what was missed, what looks wrong. Open a session
only when its result needs judgment. Every count you report comes from the full records, never
from a summary view.

## 1. Work against decisions

You need: the open items with what each serves, Direction's queue and its parked items, and the
decisions taken since the last check.

- Each open item names what it serves. Check that it still does: the finish line moved, the
  story was dropped, the item grew past its design.
- Look for an item started that Direction parked, an order that differs from the agreed order,
  and a decision that lives only in a chat.
- Two records that say different things are a contradiction: take it to the owner to settle.
  Machinery built to reconcile two decisions is the sign of a contradiction that was missed.

## 2. Stuck work

You need: the slices with their state, attention and last log entry; the open PRs; the installs
proposed and run; the run records.

Find what has not moved for longer than it should:

- a slice escalated and answered, with no log entry since;
- a PR waiting for the owner's review;
- a usage limit, a failed install, a review that never came;
- an install that was proposed but never ran;
- a cut whose slices are not all entered: a slice kept only in a plan ends its feature early;
- a slice running while its feature's board stage is not next or later.

The Project Orchestrator owns its project's work. Tell it what you found; take the work over only
when it does not move it.

## 3. Stale documents

Check each record against reality: read the repository, ask the node. A record that the code or
the node contradicts is stale. Fix your own (Direction, the Handbook). For any other record, tell
its owner. Superseded text is deleted, not kept beside the new text. Write times from the clock,
never from an estimate.

## 4. Parked items

A parked item names the trigger that brings it back. When the trigger has come, the item becomes
a candidate for the choose-next skill.

## 5. Correct and report

- Correct what is yours at once and record it: priorities, Direction, the Handbook.
- Send a project's problem to its Project Orchestrator.
- Ask the owner what is theirs, with the talk-with-owner skill: one question per message.

## 6. The weekly direction note

Once a week, to the owner, with the talk-with-owner skill:

1. What the owner owes: each review, test and answer, one line each. Or say that nothing waits.
2. Then what is on course, what drifted, what you corrected, and what comes next week. Short.
