--- {"name": "design", "description": "Take an assigned work item from its assignment to an agreed design with acceptance criteria and checks, ready to cut into slices. Use when a feature, bug or maintenance item is assigned and its design is not settled."}
Turn an assignment into an agreed design. The design is what the brief writer will copy into
Fixed decisions, so every decision it needs must be here.

## The board moves with the work

Move the item's stage in the same step as the work (`move_feature`): to `grilling` when the first
question is asked; the design mark and then `ready` when the slices are entered, with the item's
kind and its acceptance criteria; `next` before its first slice starts. At the start of a session, compare the
board with the open slices and correct any drift.

## 1. Read before you ask

Read the assignment (what it serves, its limits), the item's record, the code and documents the
item touches, and the decisions already taken nearby. Record what exists now, with sources.

## 2. Look at the system impact

Before choosing a design, list what the change touches beyond its own files: other modules,
other repositories and their contracts, stored records and their shape, the run path, the node,
the owner's phone and pages. For each, say what could break. When a module many others use, a
contract, a dependency or a stored record changes, name it: it raises the risk class or triggers
an architecture review.

## 3. Grill

Use the `grilling` skill for every decision that is the owner's. Settle the rest yourself from
facts, and record why. A runtime move (a service to a new user, network or container) ends with
an inventory: per service, every file, socket, identity and endpoint it uses, and what grants each
in the new setup.

## 4. Write down "done"

- The item's **acceptance criteria**: what is true when it is done, each one checkable.
- Its **checks** from the check menu: the review always; a UI walk-through when what the user does
  changes; a service check after an install on the node; an architecture review when triggered; a
  cross review for risk class 2.
- For a user story, what the owner's test will cover (the Reviewer writes the test guide).
- The **risk class**, and any step that only the owner can take.

## 5. Write the feature page

One page on the item's record:

- **Title:** the capability in the owner's words, and its repository.
- **Serves:** the user story, bug or maintenance item it belongs to, and why now.
- **What exists now:** the facts from step 1, with their sources.
- **Design:** each decision with its reason, and who took it (the owner or you).
- **System impact:** what step 2 found, and the risk class.
- **Acceptance criteria and checks:** from step 4.
- **Owner steps:** each step only the owner can take, and when it comes.
- **Slices:** in order, each with what it does, its done-criterion, its gate (risk class, stop
  before merge) and what it waits for.

A bug's page adds its cause and the evidence before the design.

## 6. Close the design

Save the page on the item's record and set the design mark (`set_mark`, mark `design`). Then cut
it with the `brief` skill, and move the stage as above.

A bug follows the same path, with one step first: reproduce it and find its cause before you
design the fix.
