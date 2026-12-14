# Runner operation


Run goals begin with the role Handbook pack and the full main skill instructions, followed by the brief and assignment; they never include the direction summary. Slice and eval goals include implement, cut goals include cut, and review goals include slice-review. Review goals tell the Reviewer to treat the brief and any slice answers as executor instructions to check and return a verdict. Slice, cut, review and eval attempt requests carry the card skills and project skills as skill assets. Project skills replace card skills of the same name. Slice and cut requests read project skills at their base commit; reviews read them at the default branch tip, while checking for name collisions at the PR head. A pack exceeding 32 skills or 200,000 JSON-encoded bytes, an invalid project skill, or an installed skill name already present in the checkout raises attention without sending a request. New job records include `pack`: the role, Handbook revision and skill names, hashes, sources and versions; older saved requests resume unchanged. `cplane runs pack <slice-id> --role slice|cut|review` prints asset metadata and the total size without sending a request.
This document covers the runner's protocol with the platform run API: requests,
reviews, messages, recovery, the PR request and the checks after a merge. Read it
before you change how slices are submitted, collected, reviewed or merged. The
API's version and change rules are in [contracts.md](contracts.md#run-api).

Factory schedules and coordinates slices. The platform run service executes them.
The runner uses the `CPLANE_EVAL_TASK_URL` connection and the bearer key
file named by `CPLANE_EVAL_TASK_KEY_FILE`. The key must permit runs read and write
and name the target repositories; no credential is included in a request body or
log. Eval attempts use the same run API; see [evals](evals.md) for marked execution
and sealed grading.

Every slice log entry requires `kind` and typed `data` alongside `at`, `actor`
and the existing `event` sentence. Decisions and de-duplication read the typed
fields; the sentence is for display. `cplane/events.py` owns the catalogue,
field types, sentence templates and sole append function; invalid fields are
refused before appending. The source checks in `tests/test_event_reads.py` and
`tests/test_event_writes.py` guard those boundaries.

Runner lines longer than 500 characters keep their kind: the template's final
string field holds the cut text, rendering exactly the existing bounded sentence.
For attention events, `first_line` holds the cut text after `<attention_kind>: `. Closing or replacing attention records its bounded body, answer, approval and reason in an `attention-closed` event.
A template without a final string field must fit the limit; overflow asserts
before appending. Notices retain their existing event and text.

Retired writers' `collect-running`, `collected-turn-run`, `usage-cut`,
`tickets-submitted-list` and `truncated` kinds remain in the
catalogue for stored records; new entries refuse them. The sentence parser and
conversion command are retired after the existing history's conversion. Migration
037 restores cut attention events' kind and data without changing their sentences;
see [data repairs](migrations.md#data-repairs).

A whole-slice request uses `role: slice`, `mode: write`, and the slice's level.
At launch the job snapshots the slice's level and optional vendor. A slice request
with a vendor sends it as `harness: codex|claude`; without a vendor it omits
`harness`. The platform restricts a pinned run to that vendor with no fallback,
waiting at its usage limit. Unpinned runs try Codex first and use Claude only at
a Codex usage limit. Review, cut, ticket, install-check and other requests omit
`harness`; eval marks cannot be combined with it. Saved requests remain unchanged.
Factory reads the repository's default branch tip with its own App at the start,
pins that commit, and assigns `slice/<slice id with slashes replaced by hyphens>`.
The goal contains the brief and assignment. It includes the PR request format and
handover protocol, without local fence, bundle or implementation-push instructions.
The slice's explicit `--allowed-files` takes precedence; otherwise, the runner sends
the first non-empty paragraph under the brief's `## Allowed changes` as
`work.allowed_files`: comma-separated exact paths, with backticks and the final
period removed. Every non-null slice scope also includes `tests`, `docs/claims.json`
and `DECISIONS.md` without duplicates. A missing section leaves the scope null. A brief
entry containing whitespace, `*`, `?` or `[` escalates before starting; the platform
checks the list at delivery. Cut, ticket and review scopes are unchanged.
Pre-merge PR results use a handover containing the PR JSON so the platform can
release dependent review work. A legacy waiting result receives an idempotent
acknowledgment message on the same run asking it to finish done before successors.
If blocked before committing, the executor commits nothing and explains why in
the PR body. A done slice with no commits raises that final body as a question
without reading a branch that the platform did not create.

Ticket flow submits a write-mode `cut` run to commit the failing tests, then one
write-mode `ticket` request per plan ticket. Each request includes its goal,
allowed files, pinned tests and check command. `after` chains request ids in plan
order, starting with the cut. A ticket goal ends with an assignment to review its
own diff against the ticket and check, correcting mismatches before finishing.
The platform runs the check, commits and pushes; the ticket executor does not.
The cut ends with a handover so its platform status is done and successors can
run. After the last ticket is done, Factory opens the PR with the slice title and
a body listing every ticket's title and check. The cut plan supplies the node step
from the brief, or null when none is declared. After merge, Factory records the PR
request and review verdict and findings as the final handover, then moves to the
node step or in review without messaging the cut run. New ticket flows have no blocking
slice review or repair tickets. Saved jobs already in `review-ready` or a repair
round can finish through their existing path.

Both flows receive the same PR review beside CI, in a separate read run with full
history. When the slice run record names its builder harness, Factory requests the
other vendor for the PR review; an unknown builder leaves the harness unspecified.
Repairs on that run use the same rule for each new review. Review goals request a
handover carrying verdict JSON; the parser also
accepts a waiting final and prose after its leading JSON block. The review records
pass, fix or missing. Factory waits for its end
or time limit (`CPLANE_REVIEW_TIMEOUT_SECONDS`, default 1800). A finished verdict
counts even when read after the deadline; a run still in progress at the deadline
or one that ends without a verdict records missing.
A usage-limit wait resets the review clock on each pass. A wait first observed after
the deadline is kept only if the run was updated within the time limit. Once the
wait ends, the review has the full time limit; other waits do not reset it.
Questions create attention and answers route to
the review run; an unanswered question also expires at the deadline. A waiting
review can be cancelled after its verdict is recorded. Before an answered slice
question or escalation resumes the slice run, an unfinished PR review is cancelled
and retired; cancellation pending defers the resume until a later pass.

In the whole-slice flow the verdict gates the merge: when a merge is due, Factory
goes on only with `pass` for the current tip, then applies the contract break gate,
class 4 or stop-before-merge approval and CI as before. The tickets flow keeps its
own blocking review and repair and is not gated here.

- **First `fix`:** Factory sends one message to the slice's own run: the review
  asked for fixes on this branch, then each ticket's title, change and check, and
  the test files. It logs `review: fix, repair 1 sent`. The run's new tip retires
  the review and a new review runs on it. When the slice run is not resumable,
  Factory raises escalation attention starting
  `Review asks for fixes; the slice run is not resumable` instead.
- **Any later `fix`:** no message. Escalation attention starts
  `Review still asks for fixes after one repair` and carries the findings. An
  answer goes to the slice's run as one more repair; its new tip gets a new review,
  and a further `fix` escalates again.
- **First `missing` on a tip:** Factory clears the verdict, launches a new review
  on the same tip and logs `review: missing, retried`. A second `missing` on that
  tip raises escalation attention starting `Review missing twice on <tip>: it ended
  after <n> seconds without a verdict.` or `… it ran out of time after <n> minutes.`,
  then the `cplane review` command; when both attempts ended within 60 seconds it adds
  `Check the reviewer's login on the node.` Each pass the runner also appends one
  `owner-check` notice (`reason: chat-silent`, id `chat:<id>`) for an owner message
  queued or running for more than 45 minutes, once per message; automatic messages
  and legacy chats are left out.
- **A format error never turns a `fix` into `missing`:** extra fields on a pass are
  dropped; a fix whose tickets do not match the schema becomes one ticket carrying
  the reviewer's whole answer. `missing` means no verdict could be read.
- **Override:** `cplane review <id> pass` on any of these three escalations records
  the orchestrator's pass. The runner clears the attention, logs
  `review: pass recorded by <actor>`, saves the pass for the current tip in the job
  file as `review_override`, and merges after CI and any owner approval. A tip move
  other than tests only drops the override.

The job file counts repairs sent (`review_repairs`, per slice) and missing retries
(`review_retries`, per tip) and keeps the fix's test files (`review_test_files`).
The repair count is saved before the message is sent. A job file written without
these counts them as zero. Escalations use the existing attention notices.

The review's `review_tip` and request base record the commit reviewed. New slice
commits supersede the prior review and start a new review on the new tip, with a
new deadline. Supersession is recorded in the slice log with the old purpose and
tips; its original request remains in the ledger. It is never recorded as missing.
When the verdict is `pass` and the new tip differs from the reviewed tip only in
test files (a path under a top-level `tests/`, or a file named `test_*.py`,
`*_test.py`, `*.test.js`, `*.test.jsx`, `*.test.ts` or `*.test.tsx`), per the
GitHub compare call, the review is kept: the recorded verdict stays, `review_tip`
moves to the new tip, and the log says `review: kept <purpose> on <tip> (tests only)`. A failed
compare, the 300-file limit, a rename, any non-test change, or a verdict other than
`pass` (including no verdict yet) retires the review as above.
A BEHIND update from the default branch keeps the existing review and its reviewed
tip. Factory retains PR creation, red/pending/green CI handling, branch updates, guard-path
classification, owner GitHub approval, merge, notices and node steps. When GitHub
reports a conflict, Factory escalates. In whole-slice flow the answer restarts the
slice from current main; ticket flow requires a new slice from main.
Policy comes from the pinned base; PR paths include deletions and rename sources. Uninstalled
Factory guard drift is checked with App reads. GitHub truncation fails closed.
Public PR metadata still passes Factory's deny-list scan before a write.

The platform owns model/tool/effort selection by role and level, provider fallback,
usage waits, harness concurrency and repository exclusion, copies, allowed/pinned
path checks, outgoing public-commit scans and non-force branch delivery. Factory
neither launches a slice process nor reads Codex/Claude usage. Eval attempts use the same runner job code with an eval mark on each request.
Their private adapter stops at the PR boundary, runs sealed grading and deletes
the attempt branch; it never opens a PR or changes scheduler slices. Chats retain
the sessions service and launcher. The deny-list mount still protects PR metadata.

## Faults

`cplane/faults.py` classifies faults. A GitHub write failure, timeout or transient
App error waits with `GitHub unavailable`; the job records the first failure and
success clears it. After one hour of continued failure the runner escalates once.
Reads retain their existing wait. A platform run failed with `sandbox_error`,
`push_refused` or `interrupted` gets one fresh attempt from current main; a second
fault escalates. A handover with a stored PR already merged records the merge on
the normal path; a PR closed without merging escalates. Other failures remain
decisions for a person, including an App not installed on the repository. A red
check reruns failed workflow jobs once per PR tip. If still red, Factory sends one
repair message to the slice run with the failed checks, commit and up to 80 log
lines per job, bounded in total. A failed log read leaves the check name in the
message. Red after that repair, or a run that cannot resume, escalates. The job
file retains rerun tips and the slice repair count across restarts. Both ordinary
and approval checks follow this rule. Automatic responses write typed events without phone notices;
escalations retain their notices.

## GitHub calls and Git time limits

A pass holds the one lock for all records while it calls git and `gh`, so every
such call has a time limit and a hung call cannot stop Factory, the commands or
Workshop's writes.

- **`gh` calls:** each attempt has 60 seconds. Reads retry three times with a
  5-second pause, then wait as GitHub read failures. Writes are sent once per
  call; failed or timed-out writes follow the fault handling below. Opening a PR
  first looks for an open PR of the branch, and merging first reads its state.
- **Briefs pull:** 60 seconds, then `briefs pull timed out`, which fails the pass
  ([operations](operations.md#runner-loop-and-exports)).
- **Fenced Git** (clean clones): a command without a caller's limit has 300 seconds
  from its own start, then `fenced Git timed out`; the App login stays in the
  process. A caller that passes a limit, such as a chat's repository refresh, keeps
  its own deadline. The bundle export of a delivery has 300 seconds and is refused
  like a failed bundle.
- **Planning Git:** a command without a caller's limit has 300 seconds and fails
  with the message of its step; the planning bundle has 300 seconds and is refused
  like a failed bundle.
- **Local reads:** chat repository reads and exports 60 seconds, the briefs `HEAD`
  read of the document export 60 seconds, a run record's starting commit 30 seconds
  (none on failure).
- **Chats:** a turn's launch has 1500 seconds, above the launcher's own 20 minutes;
  when it runs out the turn ends with `Turn timed out after 20 minutes.` after the
  session cleanup. Each session cleanup and each model probe cleanup has 120
  seconds; running out is a failed cleanup.

No message, log line or record carries a timed-out command's arguments, output or
environment.

## Failing passes and the heartbeat

`run_loop` prints `cplane: run failed: <ExceptionClass>` for a failed pass, never a
traceback, and no message, because a message can carry private data. The one exception is
`StateError`, whose messages are Factory's own: the line is `cplane: run failed: StateError: <first line, at most 200 characters>`,
and the notice's `Error:` carries the same text. A failed briefs pull says `briefs fast-forward pull failed (exit <code>): <first stderr line>`,
cut to 200 characters, with `scheme://user:secret@` masked as `scheme://***@`. It counts
consecutive failures. On the 5th it appends one `runner-failing` notice (id
`runner`, the first failure's time and the last error class in its text) and calls
`export_bot` itself, because a failed pass never reaches its own export. No more
notices follow while the failures continue. The first successful pass after an alert
appends `runner-recovered`, which reports when the first failure occurred and which that pass's next export carries. Notice times use the owner's local time, including the date when it differs from the notice date. When the alert
cannot be written, the loop prints `cplane: runner alert failed: <ExceptionClass>` and
goes on; the healthcheck covers that case. Both events are in `BOT_EVENTS`.

## Stuck slices

An issued slice, or an escalated slice with an answered question or escalation, is
stuck after two hours without a log entry, measured from the
later of the last entry and the newest usage-limit record’s resume time, or after checks
have remained pending for 30 minutes. A usage-limit wait or open question,
escalation, node step, or unapproved merge suppresses the notice. A logged
usage-limit wait also suppresses Home's stuck card until its resume time. A ready,
unpaused slice is stuck one hour after its slot if it has not started, except
while waiting for a usage window or a usage-limit run. Its notice describes the cause, naming blocking or overlapping slices by title (or ID when missing); its `reason` retains the eligibility status and any reason and IDs. Home shows issued slices only.

The runner sends one `stuck` notice per interval, marked `rule: 2`, even if the reason changes.
The notice names the slice and describes its inactivity, pending tests, or delayed start.
When that interval ends it sends one `unstuck` notice naming the slice and saying it is no longer stuck. Older
notices without the rule marker do not produce recovery notices.

The loop writes the time to `/tmp/cplane-last-pass` at start and after each
successful pass, through a temporary file and a replace. `cplane.health`
fails when it is missing or older than 15 minutes; see
[operations.md](operations.md#health). The runner does not restart itself.

## Durable requests and messages

Private jobs live under
`CPLANE_RUNS/<state hash>/<slice hash>-attempt-<number>/job.json`. Each job saves its
slice attempt number. Request ids hash the slice identity and attempt, then append
a purpose (`slice`, `cut`, `ticket-N`,
`review-N`, or a repair ticket). The exact body is persisted before POST. A lost
response retries that same id/body; a confirmed request is recovered by polling.
Do not delete the ledger or change its state path during active work.

Moving an escalated slice to ready and starting it creates the next attempt,
even when its old run is resumable. The mutation log records the restart request
against the old run. Starting clears its attention, cancels the old attempt's
runs, and uses a new job folder, new request ids and the default branch's current
tip. The slice keeps its id, brief, level, vendor and flow. If its branch exists but does not contain the new base, Factory closes any open PR with a supersession comment and uses `slice/<id>-attempt-<number>`; otherwise it keeps the branch name. A failed close defers the restart. Branches are never deleted. Resetting other
terminal, non-resumable runs to ready also uses this existing attempt mechanism.
Old attempt records remain available. Before retrying a failed ticket chain,
Factory cancels its old queued successors and resumable predecessors, waiting for any running turn's
cancellation to be accepted. A question, waiting or done run that is resumable
keeps its attempt and continues through messages. Existing jobs without an attempt
number keep their saved identities and count as attempt one when retried.

## Restarts and answers

Before answering a whole-slice question or escalation, the runner rereads the same
stored brief or brief file used at start (stripping file front matter). It compares
the effective allowed-files list, including any explicit override, with the saved
request. A changed list restarts the attempt; the log says `restart: allowed files changed`.
Before merge, an answer to a conflict escalation also restarts and logs
`restart: PR conflicts with main`. An answer to a non-resumable slice run with no
message pending restarts and logs `restart: the old run cannot resume`. A restart
with an answer includes the previous attention body and the answer at the end of
the goal; if the existing branch contains the base, it instructs the executor to
keep its commits. An unreadable brief raises a question instead of resuming.
Review answers, ticket flow, post-merge runs and node steps retain their behavior.

Other answers and whole-slice merge notices are messages to the existing resumable run. Message ids
include the attempt in their hashed identity, and their exact text is persisted
before POST. Collected-result markers are also scoped to the attempt. No restart
searches for or stops slice containers. API failures defer work without exposing
response bodies, keys, App ids or node ids.

A pre-merge slice handover with an open PR continues review and merge using the
stored PR request and the current branch tip. Without a stored request, a handover
with commits raises a question; a handover without commits finishes normally.

Polling maps done to handover/PR processing; question and escalated to attention
with the final body; client-step waiting to PR or node-step handling; failed and
cancelled to the fault handling below. Usage-limit waiting logs and shows
`resume_at` without attention. The platform resumes usage waits automatically.

Pause sends no new request or message and cancels nothing. Factory keeps polling
and saves results, then acts on them after unpause. Permanent abandonment (dropped
or accepted/closed state) cancels queued and resumable runs immediately. Cancellation
of running runs retries each pass after `409 not_resumable`, until the turn ends.
Unpause therefore never needs a cancelled run.

Slice levels and nullable vendors live in `cplane_slice_levels`; overrides and old
role rows are no longer read for execution. Version 1
state retains its legacy executor/session fields for compatibility. `show`, the
slice detail API and Workshop display the slice's run records newest first, with
role, tool, model, effort and start time. Records created before roles were stored
have an empty role; slices without records have no runs to display. Reading records
does not migrate them, and finished slices are left unchanged by runner passes.
Synthetic file-store planner tests retain level selection in mutation log entries
because that document contract has no level field. There is no model fallback in Factory.

## Wire contract

The wire contract is maintained in the public platform repository:
[request models](https://github.com/TelesforoAleix/homelab-v2/blob/main/src/homelab/contracts/run_api.py),
[routes and records](https://github.com/TelesforoAleix/homelab-v2/blob/main/src/homelab/api/runs.py),
[run storage and cancellation](https://github.com/TelesforoAleix/homelab-v2/blob/main/src/homelab/tasks/runs.py).
Explicit per-run limits are omitted: the live API rejects a supplied `limits` field.

## Review records

`cplane show <id>` prints `review_verdict` and a short `review_findings` summary;
`cplane show <id> --json` includes full findings. These are separate from the
planner's accepted/corrected verdict: `cplane_slice_outcomes.review_verdict` holds
`pass`, `fix` or `missing`, and `review_findings` holds the pass title/body or fix
tickets. A started review also has its own run record and skill context; the run
record’s `tool` names the reviewer harness reported by the platform. Review
job files have `record_only: true`; the executor job keeps the review
request/end times (`review_requested_at`/`review_ended_at`), verdict and findings,
and links its review through `pr_review`. A deadline without a finished verdict is recorded as `missing`.

When a pass or fix is recorded, the runner files the lines under the answer's `Reports` heading
(after the JSON; at most 10, each cut to 500 characters) in the inbox with source `review`,
fields `{"kind": "idea", "related": [slice id]}` and the text `Review of <slice id> at <tip, 7
characters>: <report>`. The job's `reports_filed` lists the review purposes already filed, so a
restart files nothing twice. A store without an inbox files nothing. A failure to file is logged
as a `review reports: <error class>` event and never changes the verdict, the merge or the slice.

## PR request and post-merge checks

The executor's PR request is `{branch, title, body, node_steps, contract_changes}`.
`contract_changes` is required: `null`, or a non-empty list of
`{"name", "version", "users": ["owner/name", ...]}` with non-empty users. A request
without it, or with a malformed one, is invalid. A saved job request without the field
(written earlier) is read as `null`.

After a merge the runner may raise two further attention items, one after another and
after any `node-step` is answered. Neither blocks the merge or the install.
- `contract-change`: lists each contract, its new version and its user repositories other
  than the merged repository itself; each listed user repository needs an adapting slice in
  the same Feature. No notice is raised when no other users remain.
- `docs-graph`: when the merged commit has `docs/claims.json`, the runner reads that
  commit through the GitHub API and runs the `--graph-only` check, logs `docs-graph:
  pass|fail`, and raises this item with the failing rule lines on exit 1 or 2. Without
  `docs/claims.json` nothing is logged.

## Check after install

The verdict is pass when everything visible is right, fail when a page shows something wrong, and inconclusive only when a page did not load or a tool failed; behaviours no page can show are listed as not checked without changing the verdict.

After a pass, the runner best-effort checks the installed Factory commit with a
read-only `inspect` run. It records the first observed commit without a run, then
compares later commits and groups the covered merged slices into one check. For each covered merge SHA it records an `installed-sha` event once, including when no browser check is needed. A
rollback, no covered slices, or a change without running code needs no run. A
newer install cancels an outstanding check and compares again from the last
checked commit. A superseded request without a run ID is looked up, not resubmitted;
a cancellation failure does not prevent the new check. The request is saved before
submission for idempotent recovery; the check times out after two hours. A question
result is recorded as inconclusive and the run is cancelled. A comparison listing
300 or more files is treated as running code and notes that the list is incomplete. Its verdict and bounded report are stored
beside slice review outcomes, with a log entry on each slice and a notice without
report text on the first slice for a failure or inconclusive result. It does not
change slice state, attention or acceptance, and is disabled without Postgres.
`install-check.json` beside the state anchor contains the checked commit and any
current request, slices, run ID and start time. Start failures retry for two hours
from the first failure for that commit, then become inconclusive for known slices
or produce a single install-check notice when slices are unknown. Success clears
the wait; a newer commit replaces it. Errors are best effort and do not gate passes,
merges or installs.
