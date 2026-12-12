# Contracts

This document lists every interface another system depends on, in both directions:
what Factory uses from other repositories and what it provides to them. Read it
before you change an API call, a file format, a shared table, an environment
variable or a command another tool calls. Each entry names the version, provider,
user repositories, the source that defines it, and how to change it safely. Detail
lives in the linked document; this file is the index and the version record.

A format without a version field in its own data has version 1 here; raise it on
any change of shape or meaning. A PR that changes a contract below declares it in
the PR request's `contract_changes` (see [`pr-request`](#pr-request)); after the
merge the runner raises a `contract-change` attention item for users other than
the merged repository itself, and each listed repository needs an adapting
slice in the same feature.

## Contracts Factory uses

### `project-skills`

- Version 1 · provider each project repository · user `TelesforoAleix/factory`.
- Files `.factory/skills/<name>.md` use the `skills/` one-line JSON frontmatter format. Names match their file stem, use lowercase letters, digits and hyphens, and are at most 64 characters. Files must not be symlinks. A project skill replaces a card skill of the same name.
- Source: `Runner.skill_pack` in `cplane/runner.py`; commit selection and limits are in [runner.md](runner.md).
- Change safely: update the runner and project files together.

### `run-api`

- Version 1 · provider `TelesforoAleix/homelab-v2` · users `TelesforoAleix/factory`.
- Run and message bodies carry no `contract` (answers still carry `"contract": 1`); cancel sends a POST with no body or JSON content type. Calls: `POST /v1/runs`, `GET /v1/runs/<id>`,
  `GET /v1/runs?request_id=<id>`, `POST /v1/runs/<id>/messages`, `POST /v1/runs/<id>/cancel`, `GET /v1/contracts/usage`.
- Source: `cplane/run_platform.py` (client) and `Runner.new_request` in `cplane/runner.py`
  and `cplane/install_check.py` (bodies); protocol in [runner.md](runner.md). Settings: `CPLANE_EVAL_TASK_URL`, `CPLANE_EVAL_TASK_KEY_FILE`.
- Change safely: the platform adds the new version first; Factory switches its body
  in one PR; saved job bodies in the private ledger are retried unchanged, so keep
  the old version accepted until no saved job uses it.
- Pin and sender check: `pins/run-api/` holds the provider's OpenAPI document at a
  named commit; `tests/test_run_api_contract.py` verifies it and checks the bodies Factory
  builds against it. The sender accepts a missing body when the pinned operation defines none.

### `decisions-api`

- Version 1 · provider `TelesforoAleix/homelab-v2` · users `TelesforoAleix/factory`.
- `POST /v1/decisions` on the run API's URL and key, with `text`, one question
  `support` and `repeats`. Source: `Decisions` in `cplane/run_platform.py`, `request`
  in `cplane/docs_verify.py`; behaviour in [docs-verify.md](docs-verify.md).
- Change safely: change the platform first, keeping the old body accepted; then
  change `cplane/docs_verify.py` and its tests.

### `deployer-socket`

- Version 1 · provider `TelesforoAleix/homelab-v2` · users `TelesforoAleix/factory`.
- One JSON line `{"op": "install", "application": "factory", "sha": <40 hex>}` on
  `CPLANE_DEPLOYER_SOCKET`; one JSON line back with `ok`, `result`, and on success
  `application` and `commit`. Source: `cplane/deployer.py`.
- Change safely: the deployer accepts both shapes before `cplane/deployer.py` changes.

### `launcher-socket`

- Version 1 · provider `TelesforoAleix/homelab-v2` · users `TelesforoAleix/factory`.
- One JSON request per connection on `/run/homelab-launcher.sock`
  (`CPLANE_LAUNCHER_SOCKET` overrides it). Source: `cplane/launcher.py`; profiles and
  path rules in [node.md](node.md#factory-launcher-socket).
- Change safely: the launcher accepts both shapes before `cplane/launcher.py` changes.

### `manage-api`

- Version 1 · provider `TelesforoAleix/homelab-v2` · users `TelesforoAleix/factory`.
- `GET /v1/manage/routes` and `GET /v1/manage/providers` on `HOMELAB_API_URL`, read
  only, shown in Workshop Settings. Source: `settings_home_lab` in `factory_ui/__init__.py`.
- Change safely: Workshop passes the JSON through; a shape change needs only a UI change.

### `github`

- REST API version `2022-11-28` · provider GitHub · users `TelesforoAleix/factory`.
- App installation tokens scoped to the repositories of each call. Source:
  `cplane/github_app.py`. Settings: `CPLANE_GITHUB_APP_ID`, `CPLANE_GITHUB_INSTALLATION_ID`,
  `CPLANE_GITHUB_APP_KEY`.
- Change safely: change the `X-GitHub-Api-Version` header in one PR with its tests.

### `orders-endpoint`

- Version 1 · provider the owner node's orders endpoint · users `TelesforoAleix/factory`.
- `GET <base>/orders` returns `{"orders": [...]}`; each result goes back with
  `POST <base>/orders/<id>/ack`. Each order is `{id, created, action, slice, argument,
  expect}`; actions `start`, `slot`, `pause`, `resume`, `answer`, `approve`,
  `orchestrator`. Source: `validate` and `Collector.collect` in `cplane/orders.py`.
  Setting: `CPLANE_ORDERS_URL`; behaviour in [operations.md](operations.md#owner-orders).
- Change safely: the collector refuses unknown fields, so the endpoint must not
  add fields before `cplane/orders.py` accepts them.

## Contracts Factory provides

### `pr-request`

- Version 1 · provider `TelesforoAleix/factory` · users `TelesforoAleix/factory`, `TelesforoAleix/homelab-v2`.
- The fenced JSON an executor returns: exactly `branch`, `title`, `body`,
  `node_steps` (text or null) and `contract_changes` (null, or a non-empty list of
  `{name, version, users}` with non-empty users). Source: `Runner.pr_request` and
  `Runner.contract_changes_valid` in `cplane/runner.py`; [runner.md](runner.md#pr-request-and-post-merge-checks).
- Change safely: the goal text in `Runner.launch_work` and the parser change in one
  PR; saved jobs without a field must keep reading (absent `contract_changes` is null).

### `brief`

- Version 1 · provider `TelesforoAleix/factory` · users `TelesforoAleix/factory`.
- The sections a planner writes: Facts, Fixed decisions, Steps, Allowed changes,
  Do not, Validation, Git, Escalation and Handover. Source: `skills/brief.md`; the
  ticket builder copies the `## Fixed decisions` and `## Do not` sections into each
  ticket (`cplane/cut.py`).
- Change safely: change `skills/brief.md` and `cplane/cut.py` together; briefs already
  stored keep their old sections.

### `slice-state`

- Version 1 · provider `TelesforoAleix/factory` · users `TelesforoAleix/factory`.
- The slice document: `schema/slices.schema.json`, checked on every write by
  `cplane/state.py`, which also requires unique slice ids. Field and transition rules
  are in [commands.md](commands.md); `set_state` in `cplane/planner.py` is the only
  code that changes a slice's state.
- Change safely: keep version 1 stable. A new optional field needs a schema change
  (class 2) and must leave existing documents valid.

### `plan`

- Version 1 · provider `TelesforoAleix/factory` · users `TelesforoAleix/factory`.
- The cutter's ticket plan: `schema/plan.schema.json`, read by `cplane/cut.py`.
- Change safely: change the schema, `skills/cut.md` and `cplane/cut.py` in one PR.

### `review-verdict`

- Version 1 · provider `TelesforoAleix/factory` · users `TelesforoAleix/factory`.
- The PR review's verdict JSON: `schema/review.schema.json`, parsed by `cplane/review.py`
  and requested by `skills/slice-review.md`.
- Change safely: change the schema, the skill and the parser in one PR.

### `claims`

- Version 1 · provider `TelesforoAleix/factory` · users `TelesforoAleix/factory`, `TelesforoAleix/homelab-v2`.
- `docs/claims.json` in each repository: `schema/claims.schema.json`, checked by
  `cplane docs-verify` ([docs-verify.md](docs-verify.md)).
- Change safely: a new version must be accepted beside version 1 until every user
  repository's `docs/claims.json` moves.

### `cplane-cli`

- Version 5 · provider `TelesforoAleix/factory` · users `TelesforoAleix/factory`, `TelesforoAleix/homelab-v2`.
- The commands chats, planners and node wrappers call: `add`, `edit`, `state`,
  `attention`, `review`, `show`, `pending`, `install`, `docs-verify`, `decision`,
  `inbox idea`, `inbox reject` and their exit
  codes. Source: `parser` in `cplane/cli.py`; rules in [commands.md](commands.md).
- `chat close` prints the close note, or a waiting line while a turn runs; chat
  list/open results include `open_session` (opening time and request flag) and
  `closed_sessions` (ID, opening/closing times, reason, note and message ID). Source:
  `PostgresStore.sessions` in `cplane/stores.py`; [chat recovery](workshop.md#chat-recovery).
- `chat automatic <id> off|on` prints the chat setting and `ended` message count;
  chat lists include `automatic`. `why` assigns node steps to the planner unless
  attention explicitly names the owner; failed installs remain owner attention.
  Version 4 adds this command and recipient rule; existing commands remain accepted.
- Change safely: add options; do not rename or remove a command or option while a
  skill, prompt or wrapper still calls it.

### `change-classes`

- Version 1 · provider `TelesforoAleix/factory` · users `TelesforoAleix/factory`, `TelesforoAleix/homelab-v2`.
- `.github/change-classes`: `<class> <pattern>` lines, gitignore-style, highest class
  wins, no match is class 1. The runner reads it before a merge and the deployer
  before an install. Source: `cplane/classes.py`.
- Change safely: the runner reads it from the pinned base, so a PR's own change
  to the file applies only to later PRs.

### `planning-export`

- Version 1 · provider `TelesforoAleix/factory` · users the private planning repository.
- Hourly commits of `features/<ID>.md`, `features/<ID>/<ID>-S<n>.md` and, when
  `CPLANE_BACKLOG_GENERATED=1`, `backlog.md` to `CPLANE_PLANNING_REMOTE`. Source:
  `cplane/feature_export.py`.
- Change safely: the exporter refuses any other path, so widen `allowed` first.

### `bot-export`

- Version 1 · provider `TelesforoAleix/factory` · users `TelesforoAleix/homelab-v2`.
- After each pass, `slices.json` and `slices.json.outbox.jsonl` in `CPLANE_BOT_EXPORT`,
  mode 0640 with the folder's group; accepted and dropped slices keep only
  `BOT_ACCEPTED_FIELDS`, and the outbox only `BOT_EVENTS`, which include `runner-failing` and `runner-recovered` (id `runner`) and `unstuck` (additions that keep version 1). Source: `export_bot` in `cplane/runner.py`.
- Change safely: the outbox is append-only; a change that rewrites its history stops the export.

### `intake-socket`

- Version 1 · provider `TelesforoAleix/factory` · users `TelesforoAleix/homelab-v2`.
- One JSON arrival `{text, fields, files}` per connection on
  `/run/factory-intake/intake.sock`; the reply is `{"id": N}` or an error. The phone bot user is granted group access, but no client currently connects to this socket. Source:
  `cplane/intake.py`; bounds in [inbox.md](inbox.md#local-socket-protocol).
- Change safely: add optional fields only; the server refuses unknown keys.

### `service-environment`

- Version 1 · provider `TelesforoAleix/factory` · users `TelesforoAleix/homelab-v2`.
- The services, mounts, secrets and environment variables in the root `compose.yaml`,
  which the deployer installs, and the owner's `ui.env`, `sessions.env` and `runner.env`.
  Source: `compose.yaml`; each variable's reader in [node.md](node.md#environment-read-audit).
- Change safely: `compose.yaml` is a class 4 guard path; the owner copies it to the
  deployer before the install that needs it.

### `contract-tool`

- Version 2 · provider `TelesforoAleix/factory` · users `TelesforoAleix/factory`, `TelesforoAleix/homelab-v2`.
- The `factory-contracts` command, its exit codes (0 pass, 1 check failed, 2 usage
  or input error), the pin folder format and the provider's `breaks.json` format,
  described in [the contract tool](#the-contract-tool) and
  [declared breaks](#declared-breaks-and-the-merge-gate). Version 2 added
  `compat --breaks` and `declare-break`. Source: `contracts/cli.py`, `contracts/pins.py`,
  `contracts/breaks.py`.
- Change safely: add options and commands; keep existing ones, the pin and break
  file keys while any repository's CI installs a Factory commit that uses them.

### `contracts-catalog`

- Version 1 · provider `TelesforoAleix/factory` · users `TelesforoAleix/factory`.
- `cplane contracts catalog` prints the JSON list described in
  [contract updates](#contract-updates); the runner saves the same form as
  `contracts-catalog.json` beside its state anchor. Source: `cplane/contract_updates.py`.
- Change safely: keep the catalog fields stable for commands and readers of the
  saved catalog; a new shape needs a new version here.

## The contract tool

`factory-contracts` (package `contracts/`, shipped in the Factory distribution)
checks machine-readable contracts between repositories. The provider generates
each contract's schema from its code and commits it; each user keeps a pinned
copy. Both run the tool in CI, installed from a pinned Factory commit, for example
`uv tool install git+https://github.com/TelesforoAleix/factory@<sha>`. It imports
only the standard library and `jsonschema`, so it needs no Postgres, Flask or
runner. Each check names its practice skill, `skills/expand-contract.md`;
`factory-contracts practices` lists them.

- Every file it writes or compares is in one canonical JSON form:
  `json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"`
  (`factory-contracts canonical`).
- `generated` runs the provider's generator command, which prints the schema, and
  fails with a short diff when the committed file is not its canonical output.
- `compat` requires full compatibility: it runs `oasdiff breaking --fail-on ERR`
  from base to revision and from revision to base, and fails when either reports a
  level 3 finding outside a fixed set, naming the direction and each rule id. The set
  is a new operation (`api-path-removed-without-deprecation` and
  `api-removed-without-deprecation`, revision against base only) and a new response
  enum value (`response-property-enum-value-added`, base against revision only);
  they are reported as `tolerated`. The set has no option; widening it is a code
  change. The base may be
  `git:REF:PATH`, read with `git show`. It needs `oasdiff` v1.37.0, found from
  `--oasdiff`, then `OASDIFF`, then `PATH`; it passes `--allow-external-refs=false`
  and runs in a temporary folder without `OASDIFF_CONFIG`, so neither remote
  references nor an `.oasdiff` configuration take part.
- `compat --breaks <file>` also accepts the level 3 findings that the provider's
  `breaks.json` declares for exactly the two compared schemas, and `declare-break`
  appends such a declaration; see
  [declared breaks](#declared-breaks-and-the-merge-gate). Without `--breaks`,
  `compat` is unchanged.
- A pin is a folder holding `schema.json` (the provider's file, canonical) and
  `pin.json` with exactly `contract`, `provider` (owner/name), `commit` (40 hex)
  and `sha256` (of `schema.json`'s bytes). There are no version numbers.
  `pin write` creates it; `pin verify` fails when a key, the form or the hash is wrong.
- `sender` checks a request body against a pinned OpenAPI document: any field the
  operation's JSON request schema does not define, followed through local `$ref`s,
  `allOf`, `anyOf` and `oneOf`, is refused, and the known fields' types are
  validated with `jsonschema`. Tests call `contracts.sender.check(pin_dir, method,
  path, body)`, which returns the errors, each naming the operation and JSON path.
  Readers stay tolerant: they accept and record unknown fields.

## Contract updates

`cplane/contract_updates.py` discovers uses from `pins/*/pin.json` at each active
project repository's default tip, using the records behind `cplane project list`.
Short repository names use owner `TelesforoAleix`; the `NEW` project has no
repository. For each named provider it reads `contracts/<contract>/openapi.json`
at the provider's default tip and hashes its canonical JSON form. The catalog is
a JSON list, grouped by contract and provider:

```json
[
  {
    "contract": "example-api",
    "provider": "TelesforoAleix/provider",
    "provider_commit": "<provider default tip>",
    "sha256": "<provider schema hash>",
    "users": [
      {
        "repository": "TelesforoAleix/user",
        "commit": "<provider commit recorded in the user's pin>",
        "sha256": "<pinned schema hash>",
        "current": false
      }
    ]
  }
]
```

`current` compares hashes, so an unchanged schema needs no update even when the
provider has newer commits. An unreadable provider schema leaves its entry with
null `provider_commit` and `sha256`, and raises no PR. Repositories that cannot be
read cannot contribute discovered uses. The command reads live data; the runner
saves the result of each full scan as `contracts-catalog.json` beside its state.

At the end of every pass the runner checks open `contracts/*` PRs. A full scan
runs at the first pass after 03:45 in `FACTORY_TIME_ZONE`, once per local date,
and after a runner-recorded merge changes `contracts/<contract>/openapi.json`.
`contracts-state.json` beside the state anchor keeps the last scan date, the last
daily scan date and observed merges across restarts. A schema scan before 03:45
does not consume that day's scheduled scan. Job errors log one content-free line
and leave the runner pass successful.

Without a GitHub App id and installation id, or without an active project with
a repository, the job returns silently before any GitHub call. Missing App
configuration is checked before opening the store.

For each outdated use, the job creates one commit on the user's default tip,
changing exactly `pins/<contract>/schema.json` and `pins/<contract>/pin.json` with
`contracts.pins.write`. The pin names the provider's full tip. Git Data API blobs,
trees, commits and refs create or force-update only `contracts/<contract>`; the
runner keeps no checkout. A branch already carrying that provider pin is left
alone. The commit message and PR title are
`Update the <contract> pin to <provider-name>@<short commit>`; the body names the
provider commit and both hashes. Opening or editing goes through `Runner.open_pr`
and its public-repository deny check.

Green CI merges as class 1 without a review. Before merging, including after the
CI read, the job requires the exact `contracts/<contract>` branch, Factory's App
bot login as author, exactly the two pin paths, and the PR head matching the branch commit.
The merge uses that expected head. A valid pin is also required; forks, renames,
other paths or changed evidence raise `contract-change` attention for the planner
and leave the PR alone. Pending CI waits.

Red CI records a planned slice `<repository>/pin-<contract>-<short provider commit>`
in the user's repository, linked to the PR, with title
`Adapt to the <contract> change from <provider>@<short>`. It has no brief: the
planner writes it. A `contract-change` attention addressed to the planner names
the PR and failed checks. The slice log deduplicates notices per PR head, even
across restarts; later heads can raise new attention without replacing planner
work. Slice and attention writes use the locked, validated store mutation path.
The claims-based `Runner.after_merge` contract notice remains for contracts
that have not moved to pins.

## Contract steps and the drain check

The contract step of an expand, migrate, contract change
([skills/expand-contract.md](../skills/expand-contract.md)) is a slice with an
optional `contract_step` object: `contract`, `shape` (the old shape it removes),
`expand` (the slice that merged the expand change) and `quiet_requests` (a whole
number from 1, default 50). Planners set it with `cplane add` or `cplane edit
--contract-step contract=<name>,shape=<shape>,expand=<slice id>[,quiet_requests=<n>]`;
`schema/slices.schema.json` refuses other keys. Slices without it are unaffected.

`cplane/contract_drain.py` holds the check. Eligibility blocks such a slice with
`{"status": "blocked", "reason": "drain", "detail": <reason>}` until all hold:

- the expand slice has a `merged:` log event; its latest one is the expand time;
- the run API's `GET /v1/contracts/usage` answers 200 for the same `contract`, and
  counts at least `quiet_requests` in other shapes on UTC days after the last
  day the old shape had a positive count, across every application; if the old
  shape was never counted, all other-shape requests since `since` count instead.
  Requests on the old shape’s last day do not count because their order is unknown;
- no slice other than the step and the expand slice, in a repository that
  `contracts-catalog.json` lists as a user or the provider of the contract, is in
  a state other than `accepted` or `dropped` and was created (first log entry)
  before the expand time;
- no run job, other than the step's and the expand slice's, started before the
  expand time and is still running (phase `running`, or a request queued,
  running, waiting or at a question).

It fails closed: an unconfigured platform, an unreachable endpoint, a non-200
answer (404 means the provider does not serve it yet), an unreadable answer, or
an unreadable catalog or one without the contract does not pass. The runner reads
the endpoint at most once per pass (Workshop and `cplane why`: once per snapshot), and only when a contract step reaches the
check. `cplane contracts drain <slice id>` prints `passed`, `expand_merged_at`,
`shape_last_seen` (the last day with a count, or null), `requests_since`
(the counted requests, or null if unavailable), `open_work` (ids) and `reason`; reasons are Factory's own words and never carry a Home Lab value.

After the pin update job, each pass also turns new `unknown_fields` rows into
findings. A row whose `(application, operation, field)` is not in
`contracts-usage-state.json` beside the state anchor raises one `contract-change`
attention for the planner on a planned slice in the provider's repository (from
the catalog), naming the contract, application, operation and field, never a
count or value. The first read of a contract only records its rows. Errors log one
content-free line and never fail the pass; without platform settings it does
nothing.

## Declared breaks and the merge gate

A deliberate breaking change, such as the expand or contract step of a field's
retirement, fails `compat`. The provider declares it in
`contracts/<name>/breaks.json`: a JSON array in canonical form, append-only, whose
entries have exactly these keys:

- `base` and `revision`: the sha256 of each schema's canonical form, as
  `pin.json` records it;
- `findings`: a non-empty list of `{"direction": "base -> revision" | "revision ->
  base", "id": <oasdiff rule id>}`, without repeats;
- `slice`: the Factory slice id of the step that makes the change;
- `reason`: one line of at most 200 characters.

No two entries share a `base` and `revision`. `contracts/breaks.py` validates the
file; errors name positions and keys, never values.

`factory-contracts compat --breaks <file>` fails with exit 2 when the file is
missing, invalid or not canonical. It takes the entries whose `base` and `revision`
equal the hashes of the compared schemas and ignores all others. A level 3 finding
that is neither tolerated nor listed by such an entry fails as before; a listed one
is reported as `declared [<id>] … (slice <id>)`. A listed finding that oasdiff
does not report at level 3 in that direction is reported as `stale` and fails, so
an old or over-broad entry cannot hide a different break.

`factory-contracts declare-break --base <spec> --revision <file> --breaks <file>
--slice <id> --reason <text>` runs the same comparison and appends one entry
listing every level 3 finding that is not tolerated, in both directions. It
creates the file when missing, writes it atomically in canonical form and prints
the entry. It refuses (exit 2) when nothing would be declared, when an entry for
the same two hashes exists, or when the file is invalid.

Before `Runner.merge` merges a PR (`Runner.breaks_refusal`), it checks every
changed path matching `contracts/<name>/breaks.json`, which `GitHub.changes`
records on the job as `break_files`. It reads the file through the GitHub API at
the merge base of the PR's base branch and head (`GitHub.merge_base`) and at the
expected head; a file absent at the merge base counts as `[]`. The head must
be valid and canonical and equal the base list with entries appended. Each new
entry's `slice` must be the slice's id, and either the PR request's
`contract_changes` names `<name>` (an expand step), or the slice's
`contract_step.contract` is `<name>` and the drain check passes at that moment.
Otherwise, and on any failed read, the runner raises one `escalation` attention
naming the reason, without file content, and does not merge. The gate does not
check that an entry matches the schemas; the provider's CI does that with
`compat --breaks`.

### `install-check-state`

- Version 2 · provider and user `TelesforoAleix/factory`.
- `install-check.json` beside the state anchor holds `checked` and `current`;
  the current value holds the commit, covered slice IDs, exact request, run ID and
  start time. Optional `waiting` holds the commit and `since` timestamp of its first
  start failure. The runner retries the saved request unchanged after a lost response;
  success clears `waiting` and a newer commit replaces it.
- Source: `cplane/install_check.py`; behavior in [runner.md](runner.md#check-after-install).
