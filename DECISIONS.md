# Decisions

This log records Factory's design decisions: what was decided, when and why. Read
it before you reverse or work around a decision. It is append-only: add a new dated
entry at the end, and never edit an old one; a later entry may supersede an earlier
one. Each date is the day the change merged, from git history. The current design
is in [ARCHITECTURE.md](ARCHITECTURE.md).

## 2026-10-15 — A slice is a bounded contract, and its questions stay on it

Each slice has one branch, one PR, one done-criterion and a validated state.
Questions and escalations are attention on the slice that raised them, so a missing
answer holds that slice only and other eligible work continues.

## 2026-11-06 — Postgres stores work state and notices together

Slice documents and their notices commit or roll back in one transaction, under one
lock per runner pass. On 2026-11-11 the file store was removed as a production
backend; file state remains only as a test double and an import/export format.

## 2026-11-07 — A feature needs an agreed design before work

Features move through fixed stages, with the actor allowed for each move. A
feature reaches Ready only after the orchestrator records the agreed design and
writes the slice briefs.

## 2026-11-08 — Merged results are records; defects become correction slices

A merged branch is never edited to repair a defect. A correction is a new slice
linked to the one it corrects, so every merged result stays a true record.

## 2026-11-09 — An idea is not a commitment

Inbox arrivals and ideas are kept apart from features. An idea can be classified,
explored, promoted or rejected; only promotion creates or links a feature.

## 2026-11-11 — GitHub access uses an App, scoped per repository

The runner and sessions use GitHub App installation tokens, each scoped to the
repository of its call, instead of a personal token. From 2026-11-13, sessions
receive read-only tokens.

## 2026-11-12 — Change classes come from the pinned base

Each repository's `.github/change-classes` assigns classes 1, 2 and 4 to paths,
read from the PR's pinned base so a PR cannot lower its own class. Class 4 guard
paths need the owner's GitHub approval. Class 3, proceed and notify, is a
decision rule, not a path class.

## 2026-11-12 — Public PR metadata passes a private-content deny-list

Factory scans the branch name, PR title and PR body for public repositories before
writing them, and refuses a write that matches. The platform separately scans outgoing commits.

## 2026-11-15 — Factory runs as four containers installed by the platform deployer

`ui`, `intake`, `sessions` and `runner` run from one image under the root
`compose.yaml`, installed by the deployer from a merged commit. The host checkout,
systemd units and host installer were removed on 2026-11-16.

## 2026-11-16 — CI runs on pull requests only

The runner merges only with green checks on an up-to-date PR head, so CI on pushes
to `main` would repeat work. Path filters and one combined image job reduce
billed Actions minutes.

## 2026-11-16 — Review findings are evidence, not the merge gate

A separate read-only review run checks each PR beside CI. Its verdict is
recorded and advisory; green CI on the current head and any required approval
control the merge. A failed or late review records `missing`.

## 2026-11-17 — Factory asks for work by role and level; the platform executes it

Slice, cut, ticket and review work goes to the platform run API with a role and a
level. The platform chooses the executor, handles usage waits and concurrency,
isolates the repository and delivers the branch, so sandbox rules and usage waits
live in one place. Factory keeps PRs, CI, approval, attention and node steps.
The switch was installed at a quiet slice boundary; rollback reinstalls the
previous image, with no dual execution path.

## 2026-11-18 — Evals reuse the runner pipeline against accepted work

Eval attempts run the same job code as slices, marked as evals, on their own
branches, and never open PRs or change slices. Cases come from accepted slices,
with hidden tests and the reference diff kept from the executor.

## 2026-11-19 — Slice eval attempts are graded by a fixed judge

A fixed judge, with a hashed prompt from `skills/judge.md`, compares the brief, the
attempt diff and the reference diff with hidden tests removed, rather than trusting
the executor's own account of success.

## 2026-11-19 — Contracts are declared in the PR request and checked after merge

The executor's PR request carries `contract_changes`. After a merge the runner raises
`contract-change` attention for each declared change and runs the documentation
graph check on the merged commit, raising `docs-graph` attention when it fails.
Neither blocks the merge or the install.

## 2026-11-20 — A claim passes only when all three answers say supported

`cplane docs-verify` records the classifier's confidence and agreement but decides
each verdict from the three answers alone.

## 2026-11-20 — A tests-only change keeps the PR review

When a new PR tip differs from the reviewed tip only in test files, the recorded
review stays, so a repair to tests does not start a new review.

## 2026-11-20 — Factory documents itself with one core set

Every repository keeps the same core documents: AGENTS.md as the router with a
document map, ARCHITECTURE.md, docs/contracts.md, docs/operations.md, this log and
one document per recurring procedure, with `docs/claims.json` proving each factual
claim. A link test in `uv run pytest` keeps the map, links and citations valid.
Operator text that described past installations (the file store, the launchd
runner, the container cutover and the run API switch) was removed from the
reference documents; git history keeps it.

## 2026-11-20 — Contracts between repositories are machine-checked by one tool

Each contract is a schema generated from code in the repository that provides it
and committed there; each user keeps a pinned copy. Both sides run one tool in CI,
`factory-contracts` from the new `contracts` package, so the rules cannot drift
between repositories.

1. Full compatibility: a change must work with the previous version in both
   directions. `compat` runs `oasdiff breaking` (pinned v1.37.0) from base to
   revision and from revision to base, and fails when either reports a breaking
   change, naming the direction and each rule id.
2. One canonical JSON form for every file the tool writes or compares:
   `json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"`.
3. A pin is a folder with the provider's canonical `schema.json` and `pin.json`
   holding exactly `contract`, `provider`, `commit` and `sha256`; there are no
   version numbers.
4. Tolerant readers, strict senders: the sender check refuses any request field the
   pinned schema does not define for the operation, following `$ref`, and validates
   the known fields' types with `jsonschema`.
5. Each check names its practice skill in `skills/`; a test fails when a check has
   no skill file or names one that does not exist.
6. The `contracts` package ships in the existing distribution as the
   `factory-contracts` script, imports only the standard library and `jsonschema`,
   never `cplane` or `factory_ui`, and finds `oasdiff` from `--oasdiff`, `OASDIFF`,
   then `PATH`.

## 2026-11-20 — The run-api pin and the sender check

Factory pins the provider's run-api OpenAPI document in `pins/run-api/`
(`TelesforoAleix/homelab-v2` at `e675179213ccc9cd81f44d69035aa995e6d034f7`). The sender
check is a test, `tests/test_run_api_contract.py`, in the existing `uv run pytest` step:
it verifies the pin and checks bodies built by the runner's own code (slice, cut,
ticket and review requests, an answer, the completion message) with
`contracts.sender.check`, plus one misspelt-key negative case.

The check found a gap. Factory's cancel call sends `{}`, but the pinned cancel
operation defines no request body, and Home Lab's cancel never reads one. The true
contract is that cancel takes no body. The runner fix (send a POST with no JSON body)
is a follow-up slice, outside this slice's allowed files. Until then the cancel test is
`xfail(strict=True)`, so it fails the day the gap closes and must then be unmarked.
## 2026-11-20 — Run API cancel sends no request body

Factory sends the run API cancel operation as POST with no body or JSON content
type, matching the pinned schema and Home Lab handler. The sender accepts a missing
body only for operations whose pinned schema defines no JSON request body.

## 2026-11-20 — The compatibility check accepts a new operation and a new response enum value

`factory-contracts compat` no longer fails on two additions that readers tolerate: a
new operation (a user treats a 404 from a new endpoint as "not available yet") and a new
response enum value (a reader maps an unknown value to its fallback). oasdiff reports
them as level 3 findings, so `compare` accepts exactly `api-path-removed-without-deprecation`
and `api-removed-without-deprecation` in the direction revision against base, and
`response-property-enum-value-added` in the direction base against revision. The same
ids in the other direction stay breaking. A direction passes when it has no other
level 3 finding; oasdiff's exit code 1 alone no longer decides. Accepted findings are
listed as `tolerated`. There is no option to widen the set: a new id needs a reviewed
code change.

## 2026-11-21 — Pins discover the catalog and drive contract updates

The runner discovers contract users from active projects' default-branch pins,
then reads and hashes each provider's committed canonical schema. There is no
separate catalog registry. `cplane contracts catalog` reads this live catalog;
the job saves it beside the state anchor.

Each outdated user gets a two-file pin commit and one `contracts/<contract>` PR,
written through the Git Data API without a checkout. Equal hashes and branches
already carrying the provider pin need no write. Factory retains the public PR
deny check. Green CI merges as class 1 without review only after the App author,
branch, exact pin paths and head are checked; invalid PRs raise planner attention.
Red CI creates a planned adaptation slice with no brief and one planner attention
per PR head, through the store's locked mutation path.

Open update PRs are checked each pass. Full scans run daily after 03:45 local time
and after recorded provider-schema merges, with dates and observed merges saved
across restarts. A scan before the daily boundary does not consume that day's
scheduled scan. Errors never fail the runner pass. The existing claims-based
contract-change notice stays until other contracts move to pins.

## 2026-11-21 — Identify update PR authors by the App bot login

The update PR guard checks for a Bot whose login is the authenticated Factory
App's slug followed by `[bot]`. GitHub's issue attribution can be null for an
App-created PR, so it is not evidence for this guard. The runner reads the App
slug with an App JWT, verifies the returned App id, and caches the slug per
process. A failed slug read is transient and does not create planner attention.
The other update PR checks remain unchanged.

## 2026-11-21 — The drain check gates a contract step

A contract step is marked on its slice with an optional `contract_step` object
(contract, old shape, expand slice, quiet days, default 7), added to the slice
schema rather than patched in at import. Eligibility blocks the slice with reason
`drain` until the expand slice has merged, Home Lab's usage counter shows no use
of the old shape for the quiet days, and no slice or run job created before the
expand merge is still open in the contract's catalog repositories. The check fails
closed and reads the usage endpoint at most once per pass. New unknown fields in
the same answer raise one planner notice each, on the provider's repository; the
first read only records them. The slice state format keeps version 1: the field is
optional and Factory's own.

## 2026-12-02 — Declared contract breaks and their merge gate

A deliberate breaking change, such as retiring run-api's `contract: 1`, cannot
pass `compat`. The provider now declares it in `contracts/<name>/breaks.json`, an
append-only canonical array whose entries name both schemas by canonical sha256,
the exact level 3 findings by direction and id, the slice and a one-line reason.
`compat --breaks` accepts only listed findings for exactly those two hashes and
fails when a listed finding does not occur, so an entry cannot outlive its change
or hide another break; `declare-break` writes the entry from the comparison itself.
Without `--breaks`, `compat` is unchanged, and `TOLERATED` stays fixed.

The runner gates the merge of any change to a break file: only appended entries,
each for the merging slice, and each backed by an expand step naming the contract
in `contract_changes` or by that contract's step with the drain check passing at
merge time. It reads both versions through the GitHub API, comparing the head with
the merge base of the PR's base branch and head, so entries merged on main since
the branch started are not taken as this PR's. Anything else, including a failed
read, raises one escalation and does not merge. The `contract-tool` contract moves
to version 2 for the new command, option and file format.

## 2026-12-02 — The runner reports its own failed passes

From 2026-11-24 to 2026-12-02 every runner pass failed, with one content-free log
line a minute, nothing to the owner and a `healthy` container: the pids limit was
exhausted and the healthcheck saw only PID 1 and Postgres. A failed pass never
reaches `export_bot`. The loop now names the exception class in its log line, and on
the 5th consecutive failure appends a `runner-failing` notice and exports the bot
outbox itself; the first success after that appends `runner-recovered`. The phone
bot is unchanged, and `bot-export` keeps version 1 with two added events. The loop
also writes `/tmp/cplane-last-pass`, and the runner's healthcheck, now
`python -c` calling `cplane.health.main` (the form every service uses), fails when it is more than 15 minutes old. Restarting by
itself and watching other services are left to a later watchdog.

## 2026-12-03 — Factory stops sending `contract: 1`

The run API made `contract` optional on `POST /v1/runs` and
`POST /v1/runs/{run_id}/messages`, and the pin moved to that revision. The run
request, both message bodies and the eval judge's request no longer carry it, so the
provider counts them as `unversioned` and can remove the field once `base` has been
zero for 7 days. Stored job files keep their old bodies and a retry re-sends them
unchanged; nothing reads `contract` from a stored request or an answer.

## 2026-12-03 — The review verdict gates the merge

This replaces "Review findings are evidence, not the merge gate" (2026-11-16).
In the whole-slice flow the runner merges only after the review's `pass` on the
current tip. The first `fix` goes back to the slice's own run as one repair
message, and its new tip is reviewed again. A missing review is retried once on
the same tip. A second `fix`, a second `missing` or a slice run that cannot take
the repair raises escalation attention. On those escalations `cplane review <id> pass`
records the orchestrator's pass, which the next tip move other than tests only
drops. CI, the contract break gate and the class 4 and stop-before-merge approvals
still apply after the verdict. The legacy tickets flow keeps its own review and
repair. The reason: an advisory review let a `fix` verdict or a failed review
merge on green CI alone. The repair and retry counters live in the job file, so a
restart does not send a second repair.


## 2026-12-04 — Contract drains count requests

A contract step now waits for 50 requests in other shapes on UTC days after
the old shape was last used, configurable with `quiet_requests`. If the old
shape was never seen, requests since the counter began count. Same-day requests
after old-shape use cannot be ordered and do not count. A quiet number of days
was not evidence that callers had moved: a week may contain no work.


## 2026-12-10 — Restart conflicting slices on a new branch

A slice does not rebase: the platform checks the complete base-to-tip diff against
its allowed files and does not force-push rewritten branches. A branch behind main
cannot safely take a new base, so an answered conflict starts a fresh attempt on a
new branch and closes the old PR. The new PR then covers only the new attempt.

## 2026-12-10 — Check each installed commit in a browser

One best-effort check covers the slices included in each installed commit. It
never gates an install, merge or acceptance. A read-only Workshop copy lets the
check observe installed pages without giving it mutation access.

## 2026-12-10 — Record and close a chat's sessions

A chat is a long-lived thread with separately recorded CLI working memories.
One store close operation records a bounded note from messages and chat-authored
feature and slice events, clears all resume IDs and returns the chat to idle.
Failures, interrupted turns, missing folders and changed harness/model settings
use it; owners can close a session explicitly. Queued messages survive a failure,
and every unarchived kind accepts automatic delivery, subject to existing pauses.
Changing effort keeps the session. A harness switch never restores an old saved
session. This prevents a failed chat requiring an owner message to recover and
keeps the previous image compatible with the additive schema on rollback.


## 2026-12-10 — Rebuild context for each fresh chat session

A fresh CLI session receives the previous session's note, a bounded view of
current records, and recent messages marked as background before the current
message. Building it after workspace preparation also covers a folder lost after
claim. The feature record replaces the repeated opening message; resumed CLI
sessions keep their own memory. This gives short replies their immediate context
without treating an old request as the new task.

## 2026-12-10 — Home attention follows the record

Owner-held decisions remain visible until closed, even after the chat is read.
A feature reaching Done closes its own chat's outstanding decisions; the
orchestrator can also answer or close decisions and route inbox entries.
Acceptance checks belong with the orchestrator.


## 2026-12-10 — Switch off automatic chat work without replay

A per-chat automatic setting lets the orchestrator retire obsolete automatic work
while keeping its thread intact. Off completes queued and future automatic
messages, preserves running turns and owner messages, and sets the existing pause
flag for rollback. On resets the count and pause without replaying old work. A
nullable reply-origin field separates owner replies from automatic replies when
projecting waiting marks; old replies remain unknown. Node steps belong to the
orchestrator even for installable repositories, unless addressed to the owner;
failed installs stay with the owner.


## 2026-12-10 — Refresh the repositories a chat reads before each turn

Long-lived chats must read current code without losing their working memory.
One workspace path refreshes each repository from the remote default `HEAD` in
one fetch and refreshes the read-only planning copy from the local briefs clone.
Directory exchange keeps published copies intact, with a service-owned commit
file and a swap journal for interrupted replacements. Resumed sessions receive
bounded changed-file notices; all sessions receive a stale-copy notice after a
refresh failure. A 30-second budget includes authentication and Git; an occupied
clone lock falls back immediately. Other repositories continue refreshing. A
missing required copy prevents the turn. No refresh touches the writable
Home Lab planning clone or the installed instruction snapshot.

## 2026-12-11 — Owner-requested chat session closure

The owner can close a chat session from Workshop, the command, or by asking the
chat. A running turn finishes before the requested owner close; a failed turn
keeps its failure reason. Queued work starts a fresh session. The closing thread
message carries its code-written note as plain text, while the page list omits
closed-session history. The clean-copy lock shares the refresh's 30-second budget.

## 2026-12-11 — A chat's installed files are the record of its instructions

A chat got its Handbook and skills once, when its folder was created, and never
again. Before each turn the service now builds what a new folder would get and
compares it with the installed files, so no hash is stored and no migration is
needed. The commit in the first line does not count: it changes at every install.
Changed instructions close an open session with the reason `handbook`, because a
working memory that read the old ones would mix both; the folder stays. The skill
names recorded for a chat are those of its last fresh session, no longer those of
its first. An instruction entry that is not the service's own makes the folder a
lost one, since it would otherwise fail every turn. A failed renewal does not stop
a turn. This replaces the installed instruction snapshot named in the entry of
2026-12-10 on repository copies.

## 2026-12-11 — The writable planning copy follows main

A Home Lab chat's planning clone was made once, so an old chat planned on a state
that was weeks old, and every rebased delivery left its copy on another history than
`main`. Before each turn the service now replaces a copy whose commits are all
delivered with a new clone. It does not merge or rebase in the copy: the service
never runs Git in a folder that the agent can write, and a new clone takes about a
second. A copy with undelivered commits stays, because only the chat can solve its
delivery. Uncommitted changes do not stop a renewal; the old copy stays beside the new
one as `planning.previous` until the next renewal, and the chat is told. The new base is
recorded in `refs/factory/next` before the two renames, so the next turn can tell which
copy is in place after a crash. A copy with commits on top of `next` also ends the
renewal: the turn after the crash may run without a check, and dropping `next` then
would refuse every later delivery. A failed renewal does not stop a turn. This replaces
what the entry of 2026-12-10 on repository copies says about the planning clone.

## 2026-12-11 — Every git and GitHub call has a time limit

A runner pass holds the one lock for all records and makes its git and `gh` calls
inside it, and none of them had a time limit: one hung call stopped Factory, the
commands and Workshop's writes. Each call now has one. A `gh` attempt has 60 seconds;
a read that runs out counts as a failed attempt, and a write that runs out is not
sent again but raises a GitHub read failure, so the slice is tried in the next pass.
That is safe because opening a PR first looks for an open one and a merge first reads
the PR's state. The briefs pull has 60 seconds and fails the pass. Fenced and planning
Git without a caller's limit, and bundle exports, have 300 seconds; local reads 30 to
60 seconds; a chat turn's launch 1500 seconds, above the launcher's own 20 minutes,
and each cleanup 120 seconds. The limits are constants, not settings, and no thread or
new retry was added. Messages name the step, never the command's arguments or output.

## 2026-12-11 — A silent chat and a review that cannot run say why

When Codex reached its usage limit every chat turn ended in seconds as `The model tool
exited with an error.`, and a review whose login had ended escalated without saying how it
ended. A failed turn now names a usage limit or an ended login from the tool's output, as
one of four fixed sentences; the tool's own text is only matched, never shown. A message
nobody answers (an owner message queued or running over 45 minutes) raises one `owner-check` notice with
`reason: chat-silent`. `Review missing twice` now says how the second attempt ended and
suggests checking the reviewer's login when both ended within 60 seconds. No new event,
migration or retry was added.

## 2026-12-11 — A review's "fix" is never lost to a format error

Between 2026-12-03 and 2026-12-11 six of nineteen `fix` verdicts did not match the review
schema, were logged as `review: missing` and were replaced by another review, which could
pass. The main cause was the schema itself: it refused an empty `test_files`, while a
repair that touches only documents has none. An empty list is now valid, and a readable
`fix` with any other format error becomes one ticket carrying the whole answer. A pass
keeps its strict title and body; extra fields on it are dropped.

## 2026-12-12 — The test suite starts the agent image's own database

In an agent's container the 642 database tests were skipped, so a mistake showed only in CI.
`tests/conftest.py` now runs the image's `test-database` command when no database URL is in
the environment and the command exists; a URL in the environment always wins, and CI still
fails when it names none. The chat-workspace "stranger" cases use the running user's id plus
one, since 21000 is the test user in the agent's container.

## 2026-12-12 — One function changes a slice's state, and a second answer is refused

`TRANSITIONS` bound only `cplane state`; the runner, Workshop and the eval runner wrote
states directly. `planner.set_state` is now the only code that does, it allows the table
and the current state, and a source test refuses any other write. The runner needed one
missing transition, ready to escalated (a start that fails), which the table gains. A
refused transition in the runner fails that slice only. On 2026-12-10 `cplane answer`
replaced an earlier answer without a word and the run received only the second text, so
a second answer to a question, escalation or node step is now refused and the first
stays; a new attention comes first. No record was migrated.

## 2026-12-12 — Pages read a snapshot without the pass lock

Every Workshop page read took the global advisory lock, which a runner pass holds for
its whole length. Measured on the node between 01:41 and 01:47 UTC, reading `page_state`
every 2 seconds: median 0.21 s, but every 76 seconds one read waited 11.8 to 12.9 s.
`save` replaces every slice row in one transaction, so a repeatable-read snapshot sees
all of a pass's writes or none. Page projections now use `reading()`, a read-only
snapshot without the lock; writers and the runner keep `locked()` and `mutation()`, and
inside either, `reading()` uses that connection.

## 2026-12-12 — Accept typed event fields before writing them

Slice log items accept optional `kind` and `data` ahead of typed events, so a
rollback from the writer still reads its records.

## 2026-12-12 — Write every new slice event with its kind and data

`cplane/events.py` owns every slice event's sentence template and typed fields.
All append paths use its validated entry and record functions. Distinct review,
install, state and pipeline forms have distinct kinds; bare command names share
`command`. Specific templates parse before broader ones, with placeholder-only
forms last. Integer fields refuse booleans. A usage wait's missing resume time is
null and still renders as `None`. The runner's existing truncation has its own
form with a retained prefix and integer omission count, preserving the bounded
sentence even when truncation removes another template's delimiters. Notices and
sentence readers are unchanged. Existing events are not converted in this change;
conversion and moving readers to typed fields follow separately. An AST source
check keeps slice log appends inside the events module.


## 2026-12-12 — Convert old slice events without guessing their meaning

Five retired sentence forms have read-only event kinds, preserving their exact
sentences and typed fields without allowing new writers to emit them. Broad
attention and command templates accept only the planner's attention kinds and
known bare command names; a source check covers every bare command writer.
`cplane events convert` reports every untyped event by kind and every unreadable
sentence by slice and log position. Applying holds the store lock, refuses all
changes when any sentence is unreadable, and otherwise adds only kind and data
with one save. Typed entries and original timestamps, actors and sentences stay
untouched; repeating the conversion performs no save. Readers and the version 1
schema remain unchanged. Installation requires a database dump, a clean preview,
conversion and checks of preserved history and two runner passes before the next
slice moves readers to typed data.

## 2026-12-12 — Decide from event kinds and data

All slice history is typed, so readers and de-duplication now use `kind` and
`data`; the sentence remains for people. The version 1 log schema requires both
fields. The one-time conversion command and sentence parser are removed; retired
kinds remain readable in the catalogue and refuse new writes. A source check
allows sentence reads only for display, compaction and notice handling.

The old runner replaced long events with `truncated`, losing attention semantics.
The writer now cuts the template's last string field while keeping the kind and
rendering exactly the old bounded sentence; templates without a final string
field assert on overflow. Migration 037 restores cut attention events using the
stored prefix, preserving timestamps, actors, sentences and order. The digest's
unreachable `merged as ` branch and Home's bare `issued` branch are removed.

## 2026-12-12 — Sort runner faults by response

GitHub write failures and transient App errors wait for recovery, escalating after
an hour; the wait clock is durable in the job. A failed platform run caused by
sandbox error, refused push or interruption gets one fresh slice attempt. A
stored PR found merged is recorded through the usual merge path. A closed,
unmerged PR and other decisions still escalate. Typed events record automatic
responses without notices; existing escalation notices remain.


## 2026-12-12 — Rerun and repair failing checks once

A red PR check first reruns failed workflow jobs once per tip to clear transient
failures. If it stays red, one message asks the slice run to reproduce and repair
it, with bounded job logs when available. Further red checks or a run that cannot
resume escalate to a person. Approval checks use the same path; job records keep
the rerun tips and repair count across restarts.


## 2026-12-12 — Keep install and closed attention evidence

The install check records each covered merge SHA once as installed when it sees a
healthy running revision, including when no browser check is needed. Closing or
replacing slice attention records its bounded body, answer, approval and reason
before clearing it; existing records are left unchanged.


## 2026-12-12 — Allow tests and required records in every slice

Slice scopes include tests, the claims index and decisions so executors can keep
behavioural tests and required records current without a scope escalation. Tests
must follow the brief, and reviewers flag unjustified weakening, skipping or deletion.
Malformed brief entries containing whitespace escalate before a run starts.

## 2026-12-13 — Pin a slice to one vendor

Planners can select `--vendor codex|claude` on add or edit and clear it with
`edit --vendor any`. Issued and awaiting-handover slices refuse vendor edits.
Store the nullable vendor beside the level in `cplane_slice_levels`, preserving
version 1 documents and leaving existing rows unpinned. Level edits and renaming
preserve the vendor; `show` includes it when set.

Snapshot the vendor in the job at launch and send `harness` only for slice-role
requests with a vendor. Other roles and unpinned slices keep their existing
request bodies. The platform owns selection and usage waits; a pinned vendor has
no fallback. This allows real slice passes to be counted per vendor without
changing review selection or eval configuration.

## 2026-12-13 — Keep finished reviews after the deadline

Read a finished review verdict even when the next runner pass falls after the
deadline. The deadline remains a limit on unfinished reviews and reviews without
a verdict; its default is 30 minutes. Missing reviews retain the existing retry
and escalation rules.

## 2026-12-13 — Refuse new catch-alls and calls without a time limit

Factory has no linter, so `tests/test_code_rules.py` walks `cplane/` and
`factory_ui/` with `ast` and fails on two cases: an `except` handler that catches
everything (no type, `Exception` or `BaseException`, alone or in a tuple) and does
not re-raise; and a `subprocess.run`, `check_output`, `check_call`, `call`,
`urlopen`, or `communicate`/`wait` on a `Popen` without `timeout=`. A catch-all
hides faults on one quiet path and a call without a time limit can hold the
runner's lock forever; both caused outages.

Today's cases are counted per rule, file and enclosing function in
`tests/code_rules_baseline.json`, never by line. The test fails when a count grows
and also when it falls, so a fix is recorded and cannot grow back. No inline
marker exempts a case: a deliberate new one goes into the baseline in the same PR,
where the review sees it.


## 2026-12-13 — Review slices with the other vendor

Pin each PR review to the vendor opposite the builder recorded on the slice run.
If the builder is unknown, leave selection to the platform. Repairs on the same
run keep this rule. The review run record retains the actual reviewer harness,
so cross-vendor reviews can be counted.

## 2026-12-14 — Keep only passing reviews on tests-only moves

A tests-only tip move retains a PR review only after a `pass`. A `fix`,
`missing`, or unfinished review is superseded so a tests-only repair receives
a new review on its new tip. The review gate otherwise stays unchanged.

## 2026-12-14 — Include the main skill in run goals

Put the full repository-owned implement, cut or slice-review instructions immediately
after the role pack in each corresponding run goal, including eval attempts. The
existing skill assets remain available for other skills. This makes the main
instructions visible to every run without relying on the agent to open a file.

## 2026-12-14 — File a reviewer's reports in the inbox

The slice-review skill asks the reviewer to list problems outside the slice under
*Reports*, but nothing read them. When the runner records a pass or fix, it files
each report (at most 10, 500 characters each) as an inbox item with the new source
`review` (migration 039). A review is filed once, and a failure to file is logged
and never blocks the gate. The event is logged as `review reports: <error class>`
under the existing `command` kind, since the event catalogue is outside this slice.

## 2026-12-14 — A failed runner pass says why

Three passes failed with only `cplane: run failed: StateError` in the log, and the cause
of the briefs pull failure could not be proven. The loop now logs a `StateError`'s first
message line (200 characters), and the `runner-failing` notice carries the same text;
other classes keep logging only their name. A failed briefs pull reports its exit code and
first stderr line (200 characters, URL credentials masked).
