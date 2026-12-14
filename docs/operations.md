# Operations

This document covers how to set up a development environment, how Factory is
installed and checked on the node, and how to roll back and recover. Read it
before you install, roll back, restore, or change the runner loop, the exports, the
owner orders or the Mac primer. The node's services, mounts, secrets and every
environment variable are in [node.md](node.md); the run protocol is in
[runner.md](runner.md).

## Development

```sh
uv sync --locked
uv run cplane --help
uv run pytest
```

Use Python 3.13 and uv. The store needs the system libpq library. Postgres tests
run only when `CPLANE_TEST_DATABASE_URL` names a disposable PostgreSQL 17 database;
each test creates and drops its own schema. Where the variable is unset and the
agent image's `test-database` command exists, the tests start it by themselves.
Otherwise they skip locally and fail under CI.

CI runs on pull requests only, never on pushes to `main`. The `test` job runs
`uv sync --locked` and `uv run pytest` against a PostgreSQL 17 service. The
`image-gitleaks` job scans the full history with gitleaks, builds the image and
smoke-tests it read-only. The `UI` workflow runs on changes under `ui/`, and the
`CLI image` workflow on changes to the fenced CLI image under `node/`. A new push
to a PR cancels that workflow's older run.

## Storage

Postgres is the only store. A service reads its database URL from the file named
by `CPLANE_DATABASE_URL_FILE`; `CPLANE_DATABASE_URL` holds it directly for local
use, and setting both is an error. Error messages never include the URL. Every
slice write goes through one validator for the version 1 document, and each runner
pass holds one transaction-scoped advisory lock.

`cplane migrate` applies the files in `cplane/migrations/` in name order and
records each in `cplane_migrations`; it is safe to repeat. To add a migration,
follow [migrations.md](migrations.md).
`cplane import FILE` loads a state file and its `FILE.outbox.jsonl` into an empty
database; `cplane export [PATH]` writes them back out. Exports hold private data:
keep them outside this repository.

`CPLANE_STATE` (or `--state`) names the anchor path for relative briefs and the run
ledger's state hash, even though state lives in Postgres. Keep it and `CPLANE_RUNS`
the same across restarts.

## Install after a merge

1. A merged PR with `node_steps` raises `node-step` attention on its slice. The
   orchestrator owns it unless attention explicitly names the owner; see
   [attention recipients](commands.md#planner-commands).
2. For a repository listed in `CPLANE_INSTALL_REPOS`, the owner runs
   `sudo factory-cplane --actor owner install SLICE` (or Home's Install for an
   owner-addressed step). A
   chat may only propose an install.
3. The runner starts a detached child that sends the merged commit to the platform
   deployer on `CPLANE_DEPLOYER_SOCKET`. The child records the result in the run
   folder's `installs/` directory. A held `.started` lock tracks the child across runner
   restarts; a child that ends without a result escalates and is never replayed.
4. The deployer dumps the database, runs `cplane migrate` in a new `ui` container,
   replaces the services and runs the `ui` health command. When the commit changes a
   guard path it replies `waits for the owner`; the attention then names the exact
   `sudo homelab-deployer install factory <sha>` command to run.
5. A successful install answers the node step; the slice then moves to its handover.

For a repository outside `CPLANE_INSTALL_REPOS`, install the merged commit by hand
and record it with `cplane installed SLICE SHA --note TEXT`.

## Health

Each service has a Python healthcheck: `ui` fetches its root page, `intake`
connects to its socket, `sessions` checks PID 1 and runs `SELECT 1`, and `runner`
runs `python -c 'from cplane.health import main; raise SystemExit(main())'`
(also `python -m cplane.health`), which checks the same two and that
`/tmp/cplane-last-pass` is at most 15 minutes old. The loop writes that file at
start and after each successful pass, so a runner whose passes keep failing turns
`unhealthy`. The other services show process and database availability only.
To check an install:

```sh
sudo factory-cplane pending
sudo docker exec deployer-factory-runner-1 printenv CPLANE_REVISION
```

Compose sets the runner's `CPLANE_REVISION` from `HOMELAB_DEPLOY_TAG`; it must equal
the merged commit.

## Rollback

Ask the deployer to reinstall the previous known-good commit; record that commit
before each install. Migrations are additive, so the previous image runs against
the migrated database. Keep the run ledger and state path unchanged so that open
platform runs are not started twice.

The automatic-turn migration leaves every chat on and every old reply's origin
unknown. Rehearse it and `chat automatic` on a database copy before installing.
Switch obsolete paused chats off with the command after install; compare message
counts and text, verify no automatic turn runs, and check their paused Home cards
are gone. Off also sets `auto_paused` so the previous image's pause query holds the
chat after rollback; the migration is never reversed. See
[automatic turns](workshop.md#automatic-turns) before changing the setting.

## Recovery

- **Run ledger.** Request bodies, run ids and pending message ids are saved under
  `CPLANE_RUNS` before each POST. A lost response retries the same id and body; a
  confirmed request is only polled. Never delete the ledger during active work.
- **Owner orders.** A receipt is written before an order takes effect. An
  interrupted dispatch is recorded as failed and never repeated. A later pass
  reuses the result in an existing receipt; check the slice before sending a
  replacement order.
- **Installs.** See step 3 above; inspect the run folder's `installs/` before asking again.
- **Chat turns.** The sessions service closes interrupted turns as failed sessions
  and preserves queued work; see [chat recovery](workshop.md#chat-recovery).
- **Backups.** The platform's `homelab-dump` dumps every database, including
  `factory`, daily, and the platform's restore rehearsal is the restore proof for it.

## Chat export recovery

The sessions service keeps each read-only copy's commit in the service-owned
`repos/.commits.json`, replaced atomically with mode 644. An old copy without an
entry is refreshed from an unknown commit; no migration is needed. A replacement
is staged inside `repos` under a reserved `.refresh:` name and exchanged atomically
with the published directory. Its swap journal identifies the incoming directory
by device and inode, so the next refresh can finish a swap interrupted before the
commit file was written, then remove the old tree. These refreshes never read agent
writable planning or workspace files. The directory exchange is shared with the
Workshop document exporter.

Keep this metadata with the copies during recovery. Logs identify a failed refresh
step without Git diagnostics, addresses or credentials. Existing chat messages,
sessions and installed instructions survive refreshes. User-visible freshness and
outage behaviour are in [repository copies](workshop.md#repository-copies).

## Chat instruction recovery

A renewal builds the new entries in a private `.instructions-` directory inside the
chat's folder and puts them in place one by one, `AGENTS.md` last. A leftover that
still holds `AGENTS.md` marks a renewal that stopped halfway; the next turn renews
again and removes it. No repair by hand is needed.

When a renewal fails, the sessions log names the chat's folder and the failed step,
without the error's text: `building` points to a broken skill file, role card or
Handbook layer, `staging` to the disk, and `replacing <entry>` to the folder. The
chat keeps working on its installed instructions, and each turn tries again.

The planning clone of a lost Home Lab folder is kept beside the new one as
`session-<id>.lost-<time>`, because it can hold commits that were never pushed.
Remove it when they are not needed.

## Planning copy recovery

A Home Lab chat's writable `planning` is [renewed](workshop.md#the-writable-planning-copy)
from the service's own clone, `planning-sessions/session-<id>`. Its refs under
`refs/factory/` are the record: `start` is the base of the copy, `delivered` its tip at
the last delivery, `import` its tip when it was last read, and `next` the base of a
renewal that has not ended. The service writes `next` before the copies change places;
afterwards one transaction moves `start` and `delivered` and deletes `next`.

The next turn repairs an interrupted renewal, without a repair by hand: it removes
`planning.next`, renames `planning.previous` back when `planning` is missing, and ends
the renewal when the copy starts at `next`, or drops `next` when it does not. A
renewal that ended this way is not followed by another in the same turn, so that
uncommitted changes stay in `planning.previous` until the chat was told.

The sessions log names the chat's folder and the failed step, without the error's
text: `leftovers`, `previous copy` and `exchange` point to the folder, `fetch` to
GitHub, `copy` to a `planning` that the agent replaced or removed, `bundle` to the
launcher or to a copy that is not on its branch, and `clone`, `next base` and `refs` to
the service's clone or the disk. Each turn tries again. The bundle of a check is made in
`planning-session-<id>-…` beside the run folders and removed at once; the next check
removes one that stayed.

To get an uncommitted file back, ask the chat to copy it from `planning.previous` into
`planning` and to commit it. The folder belongs to the agent's user with mode 700, so
the service cannot read it. On the node, read it as that user and not as root, because
the agent can put links there:

```sh
OLD=/srv/factory/work/session-<id>/planning.previous
sudo setpriv --reuid 21000 --regid 21000 --clear-groups ls "$OLD"
sudo setpriv --reuid 21000 --regid 21000 --clear-groups cat "$OLD/<file>" > <destination>
```

Do this before `main` moves again and the chat takes another turn: the next renewal
removes `planning.previous`. Copy files out; never run Git there, and never
rename the folder back to `planning`.

## Runner loop and exports

The `runner` service runs `cplane --actor runner run --every 60`: a pass, then a
60-second wait, until SIGTERM or SIGINT. A failed pass logs one line and the loop continues; what
the line says is in [runner](runner.md#failing-passes-and-the-heartbeat). A briefs pull that takes over 60 seconds fails the pass
like any other failure; the limits of the other git and `gh` calls are in
[runner](runner.md#github-calls-and-git-time-limits).
Without `--every`, `run` makes one pass and runs no
scheduled export.

- After every pass, the phone bot export writes `slices.json` and its outbox to
  `CPLANE_BOT_EXPORT`.
- The first pass after 03:45 local time each day writes
  `factory-YYYY-MM-DD.json` and its outbox to `CPLANE_EXPORT_DIR`, mode 0600, and
  keeps the seven newest pairs.
- The first pass in each local hour publishes features and briefs to the planning
  repository ([contracts.md](contracts.md#planning-export)).

Export schedules are kept in the process, so a restart can repeat an export in
the same period.

## Owner orders

At the start of each pass the runner collects confirmed owner orders from
`CPLANE_ORDERS_URL` ([contracts.md](contracts.md#orders-endpoint)); an empty value
turns collection off. Each order must still match the slice's state, pause flag and
attention kind and time, or it is dropped with a notice. Orders are applied with
actor `frontline` through the same locked update path as the commands. An
`orchestrator` order opens a tmux window and is refused on the node, where
`CPLANE_FENCE=1`. Each HTTP call has a ten-second timeout.

## Mac primer

`cplane prime` sends one minimal request to Claude and then Codex so that their
usage windows start on a schedule; it needs no state. `cplane install-primer`
installs a launchd job that runs it at 06:00, 11:00, 16:00 and 21:00, and
`uninstall-primer` removes it. A root wake daemon schedules wakes at 05:59, 10:59,
15:59 and 20:59. Install it once, from its printed plist:

```sh
D=/Library/LaunchDaemons/com.cplane.primer-wake.plist
T=$(mktemp)
uv run cplane primer-wake-plist > "$T"
sudo cp "$T" "$D"
sudo chown root:wheel "$D"
sudo chmod 644 "$D"
sudo launchctl bootstrap system "$D"
```

Remove it with `sudo launchctl bootout system "$D"` and `sudo rm "$D"`. As a
backstop, `sudo pmset repeat wake MTWRFSU 05:59:00` wakes the Mac before the first
run; undo it with `sudo pmset repeat cancel`.

After an install, the runner's best-effort browser check can report a verdict on
covered slices in Workshop. The first observed installed revision is a baseline;
the check does not gate the install. See [runner operation](runner.md#check-after-install)
for recovery and the saved check file.
