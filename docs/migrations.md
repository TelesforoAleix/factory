# Adding a database migration

This document covers how to add a Postgres migration. Read it when a change needs
a new table, column, constraint, index or repair to stored data.

1. Add `cplane/migrations/NNN_name.sql` with the next unused number. Files run in
   name order, and each name is recorded once in `cplane_migrations`; never edit or
   rename a file that has been installed.
2. Keep the change additive: new tables, nullable columns, widened checks. The
   previous image must keep working against the migrated database, because
   rollback reinstalls the previous image without reversing migrations.
3. Paths under `cplane/migrations/` are change class 2 in `.github/change-classes`,
   so the PR gets the stronger checks.
4. Test it against a disposable PostgreSQL 17 database with
   `CPLANE_TEST_DATABASE_URL` set (the tests start the agent image's `test-database`
   by themselves where that command exists); CI's `test` job does the same.
5. On install, the deployer dumps the database and then runs `cplane migrate` in a
   new `ui` container ([operations.md](operations.md#install-after-a-merge)).

## Data repairs

Migration `037_truncated_attention_events.sql` restores `attention` kind and data
for stored `truncated` events whose sentences start with a planner attention kind
and `: `. It preserves each event's timestamp, actor and sentence, and log order.
Other events are unchanged, so the previous image can still read the same sentences.

## Slice vendor

Migration `038_slice_vendor.sql` adds a nullable vendor to `cplane_slice_levels`,
restricted to `codex` or `claude`. Existing rows stay null, and previous level
writers can still omit the column. The version 1 slice document is unchanged.

## Review reports

Migration `039_review_reports.sql` replaces the `cplane_inbox.source` check so it
also allows `review`; `phone` and `typed` stay allowed and existing rows are
unchanged. The previous image never writes `review`, so it can still read the table.
