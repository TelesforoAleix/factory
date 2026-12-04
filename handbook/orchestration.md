# The operating system: orchestration

The Director, the Project Orchestrators, the Secretary and the Factory Manager read this after
the core (`operating-system.md`). It says how work is organised, where each thing lives, who
decides what, and how a session runs. Factory also sends these roles a short **direction
summary**: the current phase, its finish line, and the active and paused projects. That summary
comes from Direction and is not kept in this public Handbook.

## The units of work

| Unit | What it is | Holds | Done when |
|---|---|---|---|
| **Idea** | Something logged that might become work. | — | triaged |
| **Report** | One thing someone saw go wrong. Evidence, not work. | — | its bug is done |
| **User story** | A work item: what a user can do when it is done. | features | the owner's test passes |
| **Bug** | A work item: one cause to fix. Reports attach to it. | slices | its reports stop and a test would catch it again |
| **Maintenance item** | A work item: background work that keeps a project in shape. | slices | the Reviewer's acceptance check passes |
| **Feature** | One new capability in one repository, under a user story. | slices | its acceptance criteria pass |
| **Slice** | One step: one executor session, one branch, one pull request. After it, the product still works. | — | its done-criterion holds and it is signed off |

A slice holds one done-criterion. A feature, bug or maintenance item holds **acceptance criteria**.
A user story holds a **test guide** for the owner.

**Triage:** every idea is triaged once: discarded (with the reason), parked (with the trigger that
brings it back), attached to an existing item, or turned into a user story, a bug or a maintenance
item. A report is not triaged; it is diagnosed and attached to a bug, or it opens a new bug. A bug
whose fix needs a real design, or changes what users do, becomes a user story.

**Stages** of a work item or feature:

```
proposed → shaping → cut → next → building → checking → owner test → done
(owner test: user stories only)     parked: from any stage, with its trigger
```

**States** of a slice:

```
planned → researching → ready → issued → awaiting handover → in sign-off → accepted
escalated: from any state, until the question above it is answered
```

## Where each thing lives

Each piece of text lives in exactly one space. To place it, ask in order; the first yes decides:

1. Does it tell an agent how to work? → **Handbook** (this folder), or the product's repository
   when it is about one product.
2. Is it true of the code today and needed to change it? → **Product**: the project's repository.
3. Is it a piece of work, its state, or a decision about it? → **Work records**: Factory's
   database, seen in Workshop.
4. Otherwise → **Direction**: strategy, the portfolio, one one-pager per project, research.

| Space | Director | Project Orchestrator | Secretary | Factory Manager | Executor | Reviewer |
|---|---|---|---|---|---|---|
| Handbook | decides | reads | reads | reads, proposes | reads | reads |
| Direction | writes | its one-pager | reads | — | — | — |
| Work records | reads, writes | writes its project | ideas, reports | reads, reports, bugs | its brief | brief, criteria, verdicts |
| Product | reads | reads; changes through slices | — | reads | its branch | reads, read-only services |

Keep to your column. A design lives on its work item's record while the item is open; when
the item closes, what became true moves into the repository's documents and the design retires.

## How a session is packed

For each session Factory sends: the core; this part (for the four roles above); the agent's role
card; **every skill its role card lists**; and **every skill of the project** it works on, from the
project's repository. A project skill with the same name as a Handbook skill replaces it for that
project. Knowledge (the project's facts) is reached through tools when needed.

## Risk classes

| Class | What | Who decides |
|---|---|---|
| 1 | Ordinary changes: implement, check, review, merge, install, roll back. | automatic |
| 2 | A database migration (dump first, expand then contract), a new dependency, the run path, a harness version. | automatic, with stronger checks and a cross review |
| 3 | A promoted configuration, a rollback that happened, the Secretary's discard, park and attach. | proceed, then notify the owner |
| 4 | Guard files, secret values, deleting irreplaceable data, raising a money limit, a new public endpoint, making a repository public. | the owner |

Only class 4 waits for the owner, and nothing else stops for it: cut the step that needs the owner
into its own slice and continue with other work.

## Checks and gates

The Project Orchestrator writes the checks when it designs the work: acceptance criteria on the
item, a done-criterion and checks in each brief. The Reviewer may make a check deeper, never
lighter. The check menu:

- **the review** of the diff against the brief and our standards: every slice;
- **CI**: the tests on every pull request;
- **a UI walk-through** in a browser: a change to what the user does;
- **a service check** after the install: a platform or service change;
- **an architecture review**: a module many others use, many files, a dependency upgrade, two
  corrections in one item, or any rollback;
- **a cross review** by the other vendor's model: every class 2 change.

**The merge gate** is CI and the review. A "fix" verdict stops the merge; the executor repairs the
same branch and the review runs again. After a second "fix", the slice goes to its Project
Orchestrator. A missing review is retried once, then escalated; it never merges by default.

**The chain:** review (Reviewer: pass or fix) → merge → sign-off (Project Orchestrator: accepted or
returned) → acceptance check (Reviewer, on the whole item) → owner test (user stories only).

## Sessions and records

- A role has one lasting chat. A **session** is one continuous stretch of work inside it.
- Start a session from the records: your role card, the current state in Work records, and the
  last closing note.
- Write a decision into the records when you take it. Never keep it only in a chat.
- Close a session when its topic is finished, when the owner says so, or before the prompt cache
  would expire after a quiet period. Before you close, check: is everything recorded, is
  everything done that had to be done, what should be kept? Then write a short **closing note**:
  what you were doing, what is open, what you promised.
- A Project Orchestrator may open a **work chat** for one larger piece of work that needs several
  executors and reviewers. Small work needs none.

## Limits

- At most **four open work items** across all projects (stages next to checking). The Factory
  Manager's one maintenance slot is outside this limit. The Director chooses what fills it.
- Two slices may run in parallel in one repository only if they touch different files. The brief
  states the merge order; the second rebases on the first.
