--- {"name": "brief", "description": "Cut an agreed work item into slices and write each slice's self-contained brief for an executor, then add it in Workshop. Use when a feature, bug or maintenance item has an agreed design and its work must be handed out."}
Cut an agreed work item into slices, and write one brief per slice. A brief is a contract with an
executor who has never seen this code: it has only its repository and the text you give it.
Spend your context to save the executor's.

## 1. Check that the design is settled

The item's record holds an agreed design, its acceptance criteria and its checks. If any is
missing, or you would have to invent a decision while writing, stop: the design is not settled.
Shape it first, and raise what is the owner's with `raise_decision`.

## 2. Cut the slices

- **Vertical.** Each slice makes one narrow path work from end to end and leaves the product
  working. It can be checked on its own.
- **One fresh session.** Each slice fits one executor session. Make the change easy first (a
  preparing refactor is its own slice), then make the easy change.
- **Cut at every gate.** A step that needs the owner (a guard file, a secret's value, a hand at the
  machine) or evidence from the node before the next step goes into its own slice. The other
  slices do not wait for it.
- **A wide mechanical change** (a rename across many files, a contract between repositories) goes
  expand, then migrate, then contract, each its own slice; use the `expand-contract` skill.
- **Order and overlap.** Name each slice's dependencies. Two slices run in parallel in one
  repository only when their files are disjoint; the brief says which merges first.
- **Names.** A title of at most about 60 characters saying what the slice does for the user,
  without a project prefix or file names. One concern per slice: two outcomes joined by "and" are
  two slices.

## 3. Write each brief

Use these sections, in this order:

```markdown
# <title>

Read (repository governance, required):
- AGENTS.md

Read (task context):
- <files in this repository, with the functions or line ranges that matter>

## Facts you may rely on
## Fixed decisions (do not reopen)
## Done when
## Steps
## Allowed changes
## Do not
## Validation
## Git
## Escalation
## Handover
```

- **Facts** are facts you checked now, not what you remember. A fact about another service (a
  field, a path rule, a record's shape) is quoted from a live response or from that service's
  code. A test built from a remembered shape passes CI and fails on the node. A threshold or a
  size is set from measured data, and the brief carries the numbers.
- **Fixed decisions** write down what you decided, because the executor cannot guess it: the
  files, the names and signatures, the exact values, the behaviour at each edge. Copy values
  word for word from the design.
- **Stored records.** When a slice changes the shape of something stored (job files, notices,
  rows, state), Fixed decisions say how old records are read, and a test loads an old one. When
  it emits events, say what happens to the old records at the install.
- **Done when** states the done-criterion and **the test that proves it**: the test file and the
  behaviour it checks. Add one line for each way the change could break that no step tests yet
  (an empty input, a late reply, an old record), and say which test pins it. A decision missing
  here is a decision the executor silently skips.
- **Siblings.** When a slice fixes a gap, search for the same gap elsewhere (another folder,
  service or repository) and cover each one, or name it as out of scope.
- **Allowed changes** lists exact paths, no patterns. It covers everything the validation needs
  and the documents the repository's `AGENTS.md` says to keep current.
  Write exact paths separated by commas, in one paragraph; the runner sends this list to the platform.
  Before you set it, search
  for what pins or cites each file you change: line citations in a claims file, a test that pins
  a file's digest, the documents `AGENTS.md` maps to that area; each goes on the list. Search also
  for each old value the slice changes (a role, a name, a list, a flag) in code, SQL and tests, and
  list every file that holds a copy. Name the tests that are skipped in the fence, and say where
  they do run; if nowhere, run them before the review. End the
  section with: "A run is refused at delivery when a changed file is not on this list, and the
  refusal does not name the file."
- **Do not** always includes: "Reformat existing lines, or fix lint findings that predate this
  slice."
- **Validation** has two parts. *Before the merge:* the local checks and CI. *After the merge:*
  what needs the change installed. Anything installed on the node is a node step the executor
  declares in its PR request; a node step raised after the merge is refused.
- **Git:** the runner makes the branch and the PR; CI must be green; the review must pass. Say
  which slice merges first when two may overlap. Stop before merging only for: a change to a
  guard file (the repository's code owners list them; the owner approves on GitHub), risk class 2
  work that you must read before it lands, a security boundary, or a step on the node nothing
  undoes.
  A Dockerfile or compose change also names the owner's host copy (to
  `/opt/homelab-deployer/<project>/`) in the brief and in the owner's review request: the deployer
  builds and starts with the installed copies.
- **Escalation:** architecture, scope, contracts, security, stored data and topology come back;
  ordinary local choices are the executor's.
- **Handover:** files changed · what was implemented · local decisions · scope decisions met ·
  validation with commands and numbers · compatibility and security notes · unresolved issues ·
  repository state.

## 4. Keep the brief clean

- Name only files inside the target repository. Context from elsewhere goes into the text itself.
- No secrets, private notes or private names, ever, and none at all when the repository is
  public.
- Never ask the executor to edit a historical or append-only record in place; a correction is a
  new entry.
- Name no skill or tool in the brief: the brief itself is the contract.
- A brief must fit in 64 KiB.

## 5. Add the slice

Call `add_slice` with the feature, the title, the brief, its `level` and `stop_before_merge`
where section 3 says so. The level is the work's complexity; Factory picks the model from it:
`light` for a mechanical change with a precise brief, `standard` by default, `strong` for a
migration, a security boundary or a stop before merge. Dependencies may name only slices of the
same item; to wait for another item, name it in Facts and add the slice when that item has
landed. A stored brief does
not change: correct an issued brief with a new slice. When a slice changes a contract listed in
`docs/contracts.md`, the brief states `contract_changes`: each contract, its new version and its
user repositories.

## 6. Decisions on the way

Raise a decision with `raise_decision` and your recommendation. Answer a decision with
`answer_decision` only when the design or a recorded decision settles it; otherwise pass it on.
Never answer what is the owner's: a guard file, a secret's value, deleting irreplaceable data, a
money limit, a new public endpoint, or making a repository public.
