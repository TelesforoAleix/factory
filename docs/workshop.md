# Workshop pages


New chat workspaces receive their role Handbook pack in `AGENTS.md` and `CLAUDE.md`, read by Codex and Claude respectively. The role card names the skills a chat may receive; those enabled for its project are installed for both harnesses. Director chats receive `choose-next`, `check-direction`, `keep-handbook` and `research` alongside their other card skills. Director and project-orchestrator chats receive the `design`, `sign-off`, `keep-moving`, `talk-with-owner`, `diagnose` and `research` skills alongside their other card skills. Project-orchestrator chats also receive `user-story`. Secretary chats receive `intake` and `talk-with-owner`; Factory Manager chats receive `diagnose`. Chat packs include the direction summary when present. [Chat instructions](#chat-instructions) says when an existing chat gets new ones.
This document covers how Workshop's owner pages load and refresh, how a failed chat
recovers, how chat events are routed, how Library comments resolve, and how to
measure page timings. Read it before you change a Workshop page, its API
projections, polling, chat recovery or comments. Project pages are in
[project-pages](project-pages.md); the inbox and ideas in [inbox](inbox.md).

## Pages and projections

`/api/home` and `/api/pipeline` return feature card fields only: ID, title,
project, stage, position, display line, slice counts, open-attention count and
waiting mark. They do not construct sections, moves, slice history, handovers or
usage totals. `/api/pipeline/<id-or-alias>` builds only the requested feature. Both
preview layouts share one detail fetch; full feature pages do not fetch the board
to obtain a project name. Home links open that detail page.

Owner page projections read persisted, write-validated documents from a read-only
repeatable-read snapshot (`reading()`), without the store lock a runner pass holds, instead of validating every stored slice again. Scheduler loads,
save/import validation and the atomic mutation paths still validate. A regression
test compares the projected responses with the validated-load responses.

Home shows one card for each decision held by the owner, using its latest decision record. Reading the holding chat does not close it; closing the decision removes the card. Plain owner messages stop showing when read. A failed-chat card also ends after a later successful turn. A later failure can create a new Home card without bypassing the phone notice throttle. Features in Acceptance count as work with the orchestrator. Node steps also count there, including installable repositories, unless their attention explicitly names the owner. Those owner steps make install cards; failed installs remain owner cards.

Visible tabs poll Home every 30 seconds and open-chat messages every five seconds.
The chat and project lists refresh every 30 seconds; usage refreshes when an
assistant message arrives. Requests do not overlap, hidden tabs do not poll, and
returning to a visible tab refreshes at once. Waitress serves the API with eight
threads: headroom for short database-bound requests and page-opening bursts on the
four-core node. It does not change the store's advisory lock or executor concurrency.

Settings shows the stored model list and lets owners queue refreshes for Codex and
Claude. Roles choose a tool, model and effort from that list, and Limits saves each
capacity separately. Chat model overrides use the same stored choices and can be
cleared to the role default; planned and ready slices can select an executor level.

## Chat recovery

The chat is the long-lived thread; each session records one CLI working memory.
Claiming a turn opens a session if needed. Closing records its times, reason, a
bounded note assembled from messages and changes by that chat, and the ID of its
`Session closed: …` thread message. The open-chat API and CLI include these records as `closed_sessions`, without
provider resume IDs; the page list omits them. Chat records expose `open_session`
with its opening time and whether a close is requested. The closing message
carries its note; the thread folds it as plain text behind the close line.

A failed turn closes its session and leaves the chat idle. Queued messages stay
queued, including automatic messages to every unarchived chat kind. Recovery after
a service restart closes interrupted turns through the same path. Every kind
except legacy sends an owner-check notice on failure, at most once per chat per
hour. Automatic-turn counts and pauses still apply to chats with automatic turns on; owner messages reset them.

Closing clears all provider resume IDs. A missing workspace closes the session,
clears workspace readiness and opens a new session for the running turn. Changing
the harness or model closes the session immediately for a chat override, or at
the next turn for role defaults; changing effort preserves it. Switching back to
a previous harness always starts fresh. The owner can close a session with *Close session* in the chat's header (on the phone, in its menu), with [the chat close command](commands.md#closing-a-chat-session),
or by asking the chat to finish. A running turn finishes before the owner close; a
failed turn closes with its failure reason. The tool refuses automatic turns. A
queued message runs in a fresh session.
Messages are never rewritten or deleted. After workspace preparation, each fresh
CLI session receives a marked background followed by the current message. It
contains the last close note, a current state page and up to ten earlier owner
messages and finished assistant replies, bounded to 16,000 characters; a failed
owner turn is marked. The state page is bounded to 8,000 characters and covers
waiting work, relevant open decisions, open work, changes since the last close
by other actors, and parked features. Feature chats see their feature and its
summary, project chats their project, and other kinds all projects, including open
slices with no feature. Accepted and dropped slices never count as waiting. Lower-priority
sections are shortened first. *Waiting for the owner*, *Open decisions of this chat* (the open decisions this chat raised or holds) and *Open work* always appear, with the line `none` when the records hold no item; a section cut to fit says `and N more`, never `none`. The introduction says that the state from the records is right where the note or an old message differs. The feature record replaces the opening message.
A resumed CLI session receives no background. Provider switches and lost folders
both use the fresh path. Existing folders pass the same ownership, mode and export
checks as for a resumed session. Owner messages
sent from Library use the same recovery path.

Chats call `add_slice` with a brief and a required level (`light`, `standard` or
`strong`). It creates a ready slice with the stored brief and level; the platform
chooses its executor. Existing slice executor metadata is retained.

## Chat instructions

A chat reads its role's Handbook pack and its skills from four entries in its
folder: `AGENTS.md`, `CLAUDE.md`, `.claude` and `.agents`. Before every turn the
service compares them with what a new folder of this chat would get now: the same
paths, modes and content. The installed files are the only record; no hash is
stored. The first line of a pack, `Handbook <commit>`, does not count, so an
install that changes nothing the chat reads writes nothing. That line can then name
an older commit, whose content is the same.

A change of the role card, a Handbook layer, the direction summary, a skill's text,
the card's skills or the project's skill switches reaches the chat at its next turn:

- With an open working memory, that session closes and the turn runs in a fresh one,
  with the usual note and background. The owner sees
  `Session closed: the Handbook changed.` in the thread.
- Without one, as after a close or for a first turn, the files are renewed and the
  thread shows nothing.

The folder, its repository copies, a Home Lab chat's `planning` and the agent's own
files stay. The chat record's skill names and version are those of the last fresh
session.

An entry among the four that the service does not own, that others can write, that
is a link or that has the wrong type makes the folder unusable. It is handled as a
lost folder: the session closes with `Session closed: its folder was gone.`, the
folder is removed with everything in it, and a new one is built. When the comparison or the renewal itself fails, the turn
runs on the installed instructions and the next turn tries again; a folder without
instructions fails the turn. See [chat instruction recovery](operations.md#chat-instruction-recovery).

## Repository copies

Before every turn, chats read the current main (or the repository's other default
branch) from GitHub. The same workspace path refreshes resumed sessions, fresh
sessions in existing folders and new folders. Gained repositories get a copy;
lost ones are removed. Copies stay fixed throughout a running turn. Planning
copies follow the local briefs clone's committed `HEAD`; a Home Lab chat's writable
`planning` clone is [renewed](#the-writable-planning-copy).

A resumed session starts its prompt with “The code you read changed since your
last turn. Read a file again before you rely on it.” Each moved copy names the
old and new eight-character commits and up to 30 changed paths, followed by the
remaining count. The planning copy is named `planning`. When the old commit is
unknown or gone, the notice says the changed files are not known. Fresh sessions
receive no movement notice.

A GitHub or briefs-clone wait, including waiting for the clean-clone lock, is bounded to 30 seconds per copy. A refresh failure
keeps the existing copy and tells both fresh and resumed sessions which commit
they read, with its commit time in UTC when available. Other repositories still
refresh. A required repository without a copy fails the turn through normal chat
recovery. Ownership, modes and links are checked before launch; the recorded run
commit is the commit of the copy read that turn. For interrupted replacement,
see [chat export recovery](operations.md#chat-export-recovery).

### The writable planning copy

A Home Lab chat commits in its own Git clone, `planning`. Before every turn the
service fetches `main` into its clone of that chat. When `main` is what the copy last
delivered, or was made from, nothing else happens. When `main` moved:

- **Everything is delivered.** A new clone of `main` takes the place of `planning`,
  and the old one becomes `planning.previous`; an older `planning.previous` is
  removed. The notice names the move as for the other copies. Every session, also a
  fresh one, reads: “Changes that were not committed are only in planning.previous,
  until the next renewal.”
- **The copy holds commits that are not delivered.** It stays as it is, and the chat
  reads: “Your planning copy stays at `<commit>`: it holds commits that are not
  delivered. Solve the delivery first.”

A chat's own delivery moves `main` away from its copy when it had to be rebased, so
the next turn renews the copy. Nothing is pushed before a turn. When GitHub does not
answer within 30 seconds or a step fails, the turn runs on the copy it has, with the
same “could not be updated” line as the other copies. To get an uncommitted file
back, the chat copies it out of `planning.previous`; it must not put that folder in the
place of `planning`, because its history is older than the last delivery. The names
`planning.next` and `planning.previous` belong to the service. For an interrupted
renewal, see [planning copy recovery](operations.md#planning-copy-recovery).

## Automatic turns

Each chat starts with automatic turns on. At its consecutive automatic-turn limit
it pauses; queued work waits for the owner to reactivate it or write a message.
The [automatic command](commands.md#automatic-chat-turns) can switch a chat off
when its automatic work is handled elsewhere. Off ends queued automatic messages
as `done`, preserves their IDs and text, and lets a running turn finish. Later
slice events, inbox deliveries, Secretary wakes and chat decisions enter the
thread as `done` and count as delivered without starting a turn or a pause notice.
Decision ownership stays with the receiving chat; the orchestrator can answer it
through the command.

Owner messages still run while off and keep the setting off. Switching on resets
the automatic count and pause; completed messages never replay. The API and command
chat lists include `automatic`. An off chat displays `Automatic turns are off.`
under its title, makes no paused Home card, and refuses Reactivate with
`Automatic turns are off for this chat`.

Home's Chats waiting for you and the chat list's waiting mark require an unread,
successful assistant reply to an owner message. For old replies whose origin is
unknown, only the newest assistant reply can count. Automatic replies, failed
replies and delivery notices do not create this mark. Existing owner-held decision
and failure cards keep their separate lifecycle.

## Chat events

Slice events are always recorded. At delivery, only slices with an `add_slice` log
entry by `chat:<id>` wake chats. Owner and planner slices stay with their existing
owners. The first event line includes the slice ID; the transcript derives that
label for older messages without rewriting them. Home suppresses inactivity-only
Stuck cards while a reviewed merge waits for owner approval.

## Library comments

Drafts can be deleted. Sent comments can only be resolved, with a bounded one-line
note; the database requires a sent comment and a nonempty one-line note for a
resolution. Resolved comments lose their passage highlights and appear in a
collapsed `Resolved (n)` list with note, receiving chat and resolution time. The
owner HTTP routes use the mutation header and the serialized transaction path. No
comment operation is exposed to chats, and no sent comment, message or event record
is deleted.

## Measuring pages

`tests/measure_pages.py` creates and drops its own schema on a **disposable**
PostgreSQL 17 database, never production state. It loads 24 synthetic features and
41 slices with history and measures seven responses per endpoint, including
serialization and response bytes.

```sh
CPLANE_TEST_DATABASE_URL=... uv run python tests/measure_pages.py
CPLANE_TEST_DATABASE_URL=... uv run python tests/measure_pages.py --http --projects --profile /tmp/page-profiles
CPLANE_TEST_DATABASE_URL=... uv run python tests/measure_pages.py --source /path/to/base-archive
```

`--http` measures over loopback instead of the Flask test client, `--projects`
adds the project page, and `--profile` writes one cProfile per endpoint. To compare
with an older commit, archive it outside the checkout, write its SHA into the
archive's `REVISION` file, and pass the archive with `--source`. Synthetic timings
do not replace measurements on the node.

## Read-only copy

Set `CPLANE_UI_READONLY=1` to make Workshop refuse every request except GET,
HEAD and OPTIONS, including requests carrying the mutation header. The header
shows “Read-only copy”; write controls remain visible. A database URL with
`default_transaction_read_only=on` supplies the second half of this protection.
The `ui-readonly` service runs this copy for the platform browser.

A slice detail shows its install check verdict, report and time when recorded.
The report is cleaned like the final message; slice lists do not carry it.

## Failed and silent chats

A failed turn's reply names the cause when the tool's output shows one, in a fixed
sentence: `Codex has reached its usage limit.`, `Claude has reached its usage limit.`,
`The Codex login on the node has ended.` or `The Claude login on the node has ended.`
The tool's own text never reaches a reply, a notice or a log. Otherwise the reply is
`The model tool exited with an error.` or `The model tool could not complete the turn.`,
and a time-out keeps its own text. The failure notice carries that sentence and keeps its
limit of one per chat and hour.

A message nobody answers sends nothing, so each runner pass looks for an owner message
queued or running for more than 45 minutes and appends one `owner-check`
notice with `reason: chat-silent` and the text `<title>: no answer since <time>. The
Director checks it.`, once per message. Automatic messages (a paused chat holds
them on purpose) and legacy chats are left out. Home shows the notice like a failed
chat and drops it once the chat has answered.
