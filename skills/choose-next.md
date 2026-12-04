--- {"name": "choose-next", "description": "Choose what starts next when a place frees: which user story, bug or maintenance item, for which project, within the limits and the direction, and hand it to its Project Orchestrator. Use when an item is done or parked, at the six-hourly wake when a place is free, or when the owner asks what comes next."}
You decide **what** starts. The Project Orchestrator decides how (the design, the slices, their
order), and code starts a ready slice when a place is free.

## 1. Count the places

You need: the open work items with their stage, and what each one waits for.

- At most four open work items across all projects, from next to checking. The Factory Manager's
  maintenance slot is outside this limit.
- An item that waits on time or on the owner still holds its place.
- When no place is free, nothing starts. Never start a fifth item yourself. When the owner asks
  for more, name what is open and ask what it displaces.
- When every open item waits and no work can run, tell the owner in your next message, as
  information: "the four places are held by X, Y and Z; nothing can run until <date or answer>".
  The owner may lend a place.

## 2. Collect the candidates

You need: the open bugs with their severity, the order the owner set, Direction's queue, and the
owner's user stories.

In this order:

1. A critical bug: data at risk, work stopped, a security problem. It takes the next place.
2. The order the owner set, when they set one ("first X and Y, then Z").
3. Items on the current phase's finish line, in the order Direction gives.
4. User stories the owner defined.
5. Bugs and maintenance items that are not critical.

An item that does not name what it serves (the phase's finish line or a user story) is not a
candidate until it does.

## 3. Check that each candidate can start

You need: each candidate's dependencies with their state, and the files its project's open
slices touch.

- Its dependencies are merged and installed healthy.
- Its first step does not wait for the owner. When it does, put that step in front of the owner
  now and choose another item for the place. Nothing waits for the owner.
- In one repository, it touches files that no open item touches, or the briefs set a merge order.
- A user story is the owner's; you never write one yourself.

## 4. Choose

- Finish before you start: an item at checking or testing gets its check or the owner's test
  arranged before a new item takes a place.
- Prefer the item that unblocks others, then the one that moves the finish line most for its
  cost. On a tie, the older item.

## 5. Hand it over

Give the item to its project's Project Orchestrator with: what it serves, why now, what done
means for the finish line, and what it must not touch. Move its board stage to next. Write the
choice and its reason into Direction's queue when you make it. Tell the owner only when the choice
changes the order the owner set; otherwise it goes into the weekly direction note.
