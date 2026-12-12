"""Storage implementations; the state module remains the public command facade."""
from contextlib import contextmanager
from importlib.resources import files
import json
import re
from pathlib import Path
from typing import Protocol, ContextManager

from . import state
from .features import FeatureStore
from .run_records import RunRecordStore
from .skills import SkillStore
from .chats import ChatStore, chat_added
from .models import ModelStore
from .roles import RoleStore
from .inbox import InboxStore
from .library import LibraryStore


class Store(Protocol):
    def locked(self) -> ContextManager: ...
    def reading(self) -> ContextManager: ...
    def mutation(self) -> ContextManager: ...
    def load(self) -> dict: ...
    def save(self, data, notices=()) -> None: ...
    def append_notices(self, notices, *, ensure_ascii=False) -> None: ...
    def notices(self, after=0) -> list: ...
    def snapshot(self): ...
    def size(self) -> int: ...
    def commit(self, command, slice_id) -> None: ...


# One scheduler per database. All writers and runner passes take this same
# transaction-scoped lock, including migration/import. It needs no sentinel row.
LOCK_KEY = 0x43504C414E45


def chat_session_note(opened, closed, words, owner, reply, changes):
    from .times import LOCAL
    def stamp(value):
        value = value.astimezone(LOCAL)
        return f'{value.day} {value:%B %H:%M}'
    note = f'Session from {stamp(opened)} to {stamp(closed)}, local time. Closed because {words[:1000]}.\n'
    if owner is not None:
        note += f'The owner\'s last message: "{owner[:600]}"\n'
    if reply is not None:
        note += f'The last reply: "{reply[:1000]}"\n'
    if not changes:
        return note + 'Changed in this session: nothing.'
    note += 'Changed in this session:\n'
    # Keep complete changes, reserving room to count any omitted records.
    lines = []
    for identifier, title, event in changes[:30]:
        candidate = [*lines, f'- {identifier} {title}: {event}']
        extra = [f'and {len(changes) - len(candidate)} more'] if len(candidate) < len(changes) else []
        if len(note + '\n'.join(candidate + extra)) > 4000:
            break
        lines = candidate
    tail = [f'and {len(changes) - len(lines)} more'] if len(lines) < len(changes) else []
    return note + '\n'.join(lines + tail)


class PostgresStore(ModelStore, RoleStore, InboxStore, FeatureStore, RunRecordStore, SkillStore, ChatStore, LibraryStore):
    def __init__(self, url):
        if not url:
            raise state.StateError("Postgres connection failed")
        global psycopg, Jsonb
        try:
            import psycopg
            from psycopg.types.json import Jsonb
        except ImportError:
            raise state.StateError('Postgres requires psycopg 3 and system libpq') from None
        self._url = url
        self.connection = None

    @contextmanager
    def locked(self):
        if self.connection is not None:
            try:
                yield self
            except psycopg.Error:
                raise state.StateError('Postgres operation failed') from None
            return
        # libpq diagnostics may contain the entire DSN or password. Never expose
        # them, even as exception context, to CLI or runner failure persistence.
        try:
            connection = psycopg.connect(self._url)
        except (psycopg.Error, ValueError):
            raise state.StateError('Postgres connection failed') from None
        try:
            with connection:
                self.connection = connection
                connection.execute('SELECT pg_advisory_xact_lock(%s)', (LOCK_KEY,))
                yield self
        except psycopg.Error:
            raise state.StateError('Postgres operation failed') from None
        finally:
            self.connection = None

    @contextmanager
    def reading(self):
        """A read-only snapshot without the global lock, for pages and other projections.

        A writer replaces rows inside one transaction, so a repeatable-read snapshot sees either
        all of a pass's writes or none. Inside locked() or mutation() it uses that connection.
        """
        if self.connection is not None:
            with self.locked():
                yield self
            return
        try:
            connection = psycopg.connect(self._url)
        except (psycopg.Error, ValueError):
            raise state.StateError('Postgres connection failed') from None
        try:
            with connection:
                self.connection = connection
                connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
                yield self
        except psycopg.Error:
            raise state.StateError('Postgres operation failed') from None
        finally:
            self.connection = None

    @contextmanager
    def mutation(self):
        with self.locked():
            try:
                # Recover an individual failed order without aborting the pass.
                with self.connection.transaction():
                    yield
            except psycopg.Error:
                raise state.StateError('Postgres operation failed') from None

    def load(self):
        with self.locked():
            data = {'version': 1, 'slices': [row[0] for row in self.connection.execute(
                'SELECT document FROM cplane_slices ORDER BY position')]}
            state.validate(data)
            return data

    def page_state(self):
        """Read persisted documents for owner projections, like feature_cards.

        save/import validate before persistence. Scheduler and mutation loads still
        validate via load(); read-only pages do not repeat full schema traversal.
        """
        with self.reading():
            return {'version': 1, 'slices': [row[0] for row in self.connection.execute(
                'SELECT document FROM cplane_slices ORDER BY position')]}

    def save(self, data, notices=()):
        state.validate(data)
        with self.mutation():
            self.capture_chat_events(data)
            self.connection.execute('DELETE FROM cplane_slices')
            with self.connection.cursor() as cursor:
                cursor.executemany('INSERT INTO cplane_slices (id, position, document) VALUES (%s, %s, %s)',
                                   [(item['id'], i, Jsonb(item)) for i, item in enumerate(data['slices'])])
            self.append_notices(notices)

    def append_notices(self, notices, *, ensure_ascii=False):
        with self.mutation():
            # Suppress only notices for an event actually taken in this transaction.
            # Previously exported notices remain append-only.
            retained = []
            for notice in notices:
                owner_install = (notice.get('event') == 'escalation' and
                                 notice.get('text', '').startswith(('Install ', 'escalation: Install ')))
                taken = not owner_install and notice.get('event') in ('question', 'escalation') and self.connection.execute(
                    'SELECT 1 FROM cplane_chat_events WHERE slice_id = %s AND attention_since = %s '
                    'AND kind = %s AND delivered AND chat IS NOT NULL LIMIT 1',
                    (notice.get('id'), notice.get('at'), notice.get('event'))).fetchone()
                if taken:
                    row = self.connection.execute('SELECT document FROM cplane_slices WHERE id = %s',
                                                  (notice.get('id'),)).fetchone()
                    taken = bool(row and chat_added(row[0]))
                if not taken:
                    retained.append(notice)
            notices = retained
            with self.connection.cursor() as cursor:
                cursor.executemany('INSERT INTO cplane_notices (document) VALUES (%s)',
                                   [(Jsonb(notice),) for notice in notices])

    def notices(self, after=0):
        with self.locked():
            return list(self.connection.execute(
                'SELECT id, document FROM cplane_notices WHERE id > %s ORDER BY id', (after,)))

    def home_notices(self, slices, chats):
        """Read only notices that can affect the current Home projection."""
        stalled = [s['id'] for s in slices if s['state'] == 'issued']
        chat_ids = [str(c['id']) for c in chats]
        with self.reading():
            return list(self.connection.execute(
                "SELECT id, document FROM cplane_notices WHERE "
                "(document->>'event' = 'stuck' AND document->>'id' = ANY(%s)) OR "
                "(document->>'event' IN ('owner-check', 'chat-paused', 'chat-failure') AND document->>'chat' = ANY(%s)) OR "
                "document->>'event' = 'workshop-decision' "
                "ORDER BY id", (stalled, chat_ids)))

    def chat_last_successes(self):
        with self.reading():
            return {chat: at.isoformat() for chat, at in self.connection.execute(
                "SELECT session, max(time) FROM cplane_session_messages "
                "WHERE role = 'assistant' AND status = 'done' AND NOT automatic GROUP BY session")}

    def snapshot(self):
        with self.locked():
            return self.load(), self.notices()

    def size(self):
        return len((json.dumps(self.load(), indent=2, ensure_ascii=False) + '\n').encode())

    def commit(self, command, slice_id):
        pass

    def migrate(self):
        with self.locked():
            self.connection.execute('CREATE TABLE IF NOT EXISTS cplane_migrations (name text PRIMARY KEY)')
            directory = files('cplane').joinpath('migrations')
            for migration in sorted(directory.iterdir(), key=lambda p: p.name):
                if not migration.name.endswith('.sql'):
                    continue
                applied = self.connection.execute('SELECT 1 FROM cplane_migrations WHERE name = %s', (migration.name,)).fetchone()
                if not applied:
                    self.connection.execute(migration.read_text())
                    self.connection.execute('INSERT INTO cplane_migrations VALUES (%s)', (migration.name,))

    def import_file(self, path):
        path = Path(path).expanduser().resolve()
        data = state._file_load(path)
        outbox = Path(str(path) + ".outbox.jsonl")
        notices = [(i, json.loads(line)) for i, line in enumerate(outbox.read_text().splitlines(), 1)] if outbox.exists() else []
        with self.mutation():
            if self.connection.execute('SELECT EXISTS (SELECT 1 FROM cplane_slices) OR EXISTS (SELECT 1 FROM cplane_notices)').fetchone()[0]:
                raise state.StateError('import requires an empty database')
            self.save(data, [notice for _, notice in notices])

    def sessions(self, area=None, session_id=None, *, include_closed=True):
        with self.reading():
            rows = self.connection.execute(
                'SELECT id, area, title, tool, model, state, cli_session_id, repositories, '
                'skill_names, skill_version, kind, project, (SELECT f.id FROM cplane_features f WHERE f.feature = s.feature) AS feature, archived, last_read_at, workspace_ready, auto_turns, auto_paused, '
                "EXISTS (SELECT 1 FROM cplane_session_messages m WHERE m.session = s.id AND m.role = 'assistant' "
                "AND m.status = 'done' AND NOT m.automatic "
                'AND (m.reply_automatic = false OR (m.reply_automatic IS NULL AND m.id = '
                "(SELECT max(r.id) FROM cplane_session_messages r WHERE r.session = s.id AND r.role = 'assistant'))) "
                'AND (s.last_read_at IS NULL OR m.time > s.last_read_at)) AS waiting '
                ', effort, role_overrides, automatic FROM cplane_sessions s WHERE (%s::text IS NULL OR area = %s) '
                'AND (%s::bigint IS NULL OR s.id = %s) ORDER BY s.id',
                (area, area, session_id, session_id))
            keys = ('id', 'area', 'title', 'tool', 'model', 'state', 'cli_session_id', 'repositories', 'skill_names', 'skill_version',
                    'kind', 'project', 'feature', 'archived', 'last_read_at', 'workspace_ready', 'auto_turns', 'auto_paused', 'waiting', 'effort', 'role_overrides', 'automatic')
            result = [dict(zip(keys, row)) for row in rows]
            for chat in result:
                self.resolve_chat(chat)
                if include_closed:
                    closed = self.connection.execute(
                        'SELECT id, opened_at, closed_at, reason, note, message FROM cplane_chat_sessions '
                        'WHERE chat = %s AND closed_at IS NOT NULL ORDER BY id', (chat['id'],)).fetchall()
                    chat['closed_sessions'] = [dict(id=r[0], opened_at=r[1].isoformat(), closed_at=r[2].isoformat(),
                                                    reason=r[3], note=r[4], message=r[5]) for r in closed]
                opened = self.connection.execute(
                    'SELECT opened_at, close_requested FROM cplane_chat_sessions '
                    'WHERE chat = %s AND closed_at IS NULL', (chat['id'],)).fetchone()
                chat['open_session'] = (dict(opened_at=opened[0].isoformat(), close_requested=opened[1])
                                        if opened else None)
                if chat['last_read_at'] is not None:
                    chat['last_read_at'] = chat['last_read_at'].isoformat()
            return result

    def create_session(self, area, title, tool, model, repositories, *, effort=None):
        title, tool, model, repositories = validate_session(
            dict(title=title, tool=tool, model=model, repositories=repositories), area)
        with self.mutation():
            selected_effort = self.role_get('legacy')['effort'] if effort is None else effort
            model = self.model_choice(tool, model, selected_effort)
            overrides = dict(tool=tool, model=model)
            if effort is not None:
                overrides['effort'] = effort
            return self.connection.execute(
                'INSERT INTO cplane_sessions (area, title, tool, model, repositories, role_overrides) '
                'VALUES (%s, %s, %s, %s, %s, %s) RETURNING id',
                (area, title, tool, model, Jsonb(repositories), Jsonb(overrides))).fetchone()[0]

    def chat_close(self, chat_id):
        with self.mutation():
            self.chat_show(chat_id)
            row = self.connection.execute(
                'SELECT id FROM cplane_chat_sessions WHERE chat = %s AND closed_at IS NULL',
                (chat_id,)).fetchone()
            if row is None:
                raise state.StateError('No open session')
            running = self.connection.execute(
                "SELECT 1 FROM cplane_session_messages WHERE session = %s AND status = 'running'", (chat_id,)).fetchone()
            if running:
                self.connection.execute('UPDATE cplane_chat_sessions SET close_requested = true WHERE id = %s', (row[0],))
                return None
            return self.close_chat_session(chat_id, 'owner')

    def close_chat_session(self, chat_id, reason, *, cause=None):
        """Close one working memory under the caller's mutation."""
        words = dict(owner='you closed it', failed=f'the turn failed ({cause})',
                     workspace='its folder was gone', settings='its model settings changed',
                     handbook='the Handbook changed', quiet='it was quiet')
        if reason not in words:
            raise state.StateError('Unknown session close reason')
        running = self.connection.execute(
            "SELECT id FROM cplane_session_messages WHERE session = %s AND status = 'running'", (chat_id,)).fetchone()
        if running and running[0] != getattr(self, '_closing_turn', None):
            raise state.StateError('Chat has a running turn')
        row = self.connection.execute(
            'SELECT id, opened_at, clock_timestamp() FROM cplane_chat_sessions '
            'WHERE chat = %s AND closed_at IS NULL', (chat_id,)).fetchone()
        if row is None:
            return
        session_id, opened, closed = row
        messages = dict(self.connection.execute(
            "SELECT DISTINCT ON (role) role, text FROM cplane_session_messages "
            "WHERE session = %s AND time >= %s AND time <= %s AND role IN ('owner', 'assistant') "
            'ORDER BY role, id DESC', (chat_id, opened, closed)).fetchall())
        changes = self.connection.execute(
            'SELECT time, f.id, f.title, e.event FROM cplane_feature_events e '
            'JOIN cplane_features f ON f.feature = e.feature '
            'WHERE e.actor = %s AND e.time >= %s AND e.time <= %s ORDER BY e.time, e.id',
            (f'chat:{chat_id}', opened, closed)).fetchall()
        from datetime import datetime
        for (item,) in self.connection.execute('SELECT document FROM cplane_slices ORDER BY position'):
            for entry in item['log']:
                at = datetime.fromisoformat(entry['at'])
                if entry['actor'] == f'chat:{chat_id}' and opened <= at <= closed:
                    changes.append((at, item['id'], item['title'], entry['event']))
        changes.sort(key=lambda change: change[0])
        note = chat_session_note(opened, closed, words[reason], messages.get('owner'), messages.get('assistant'),
                                 [(identifier, title, event) for _, identifier, title, event in changes])
        message = self.connection.execute(
            "INSERT INTO cplane_session_messages (session, role, text, status, automatic) "
            "VALUES (%s, 'system', %s, 'done', true) RETURNING id",
            (chat_id, f'Session closed: {words[reason]}.')).fetchone()[0]
        self.connection.execute(
            'UPDATE cplane_chat_sessions SET closed_at = %s, reason = %s, note = %s, message = %s WHERE id = %s',
            (closed, reason, note, message, session_id))
        self.connection.execute(
            "UPDATE cplane_sessions SET state = 'idle', cli_session_id = NULL, "
            "tool_sessions = '{}'::jsonb, workspace_ready = workspace_ready AND %s WHERE id = %s",
            (reason != 'workspace', chat_id))
        return note

    def _open_chat_session(self, chat_id):
        self.connection.execute(
            'INSERT INTO cplane_chat_sessions (chat) SELECT %s WHERE NOT EXISTS '
            '(SELECT 1 FROM cplane_chat_sessions WHERE chat = %s AND closed_at IS NULL)', (chat_id, chat_id))

    def _save_current_skills(self, session):
        """A fresh session starts with the skills of now; a resumed one keeps its record."""
        current = session.get('_current_skills')
        if current:
            self.connection.execute(
                'UPDATE cplane_sessions SET skill_names = %s, skill_version = %s WHERE id = %s',
                (Jsonb(current['skill_names']), current['skill_version'], session['id']))
            session.update(current)

    def restart_session_workspace(self, turn, reason='workspace'):
        """Close the working memory of a claimed turn and open a fresh one for it."""
        with self.mutation():
            self._closing_turn = turn['id']
            try:
                self.close_chat_session(turn['session']['id'], reason)
                self._open_chat_session(turn['session']['id'])
                self._save_current_skills(turn['session'])
                self.connection.execute("UPDATE cplane_sessions SET state = 'running' WHERE id = %s",
                                        (turn['session']['id'],))
            finally:
                del self._closing_turn

    def session_messages(self, area, session_id, text=None):
        with self.mutation():
            sessions = self.sessions(area, session_id)
            if not sessions:
                raise state.StateError('Session not found')
            if text is not None:
                from .features import bounded
                bounded(text, 'Message', 32000)
                self.connection.execute(
                    "INSERT INTO cplane_session_messages (session, role, text, status) VALUES (%s, 'owner', %s, 'queued')",
                    (session_id, text))
                self.connection.execute('UPDATE cplane_sessions SET auto_turns = 0, auto_paused = NOT automatic WHERE id = %s', (session_id,))
            rows = self.connection.execute(
                'SELECT m.id, m.role, m.text, m.status, m.time, m.automatic, c.note '
                'FROM cplane_session_messages m LEFT JOIN cplane_chat_sessions c ON c.message = m.id '
                'WHERE m.session = %s ORDER BY m.id',
                (session_id,))
            return [dict(id=r[0], role=r[1], text=r[2], status=r[3], time=r[4].isoformat(), automatic=r[5],
                         **({'note': r[6]} if r[6] is not None else {})) for r in rows]

    def chat_automatic(self, chat_id, automatic, *, actor='owner'):
        from .times import now
        if actor not in ('owner', 'chat:orchestrator'):
            raise state.StateError('chat automatic actor must be owner or chat:orchestrator')
        if type(automatic) is not bool:
            raise state.StateError('Automatic must be a boolean')
        with self.mutation():
            chat = self.chat_show(chat_id)
            if chat['archived']:
                raise state.StateError('Chat is archived')
            ended = 0
            if not automatic:
                ended = self.connection.execute(
                    "UPDATE cplane_session_messages SET status = 'done' "
                    "WHERE session = %s AND automatic AND status = 'queued'", (chat_id,)).rowcount
            self.connection.execute(
                'UPDATE cplane_sessions SET automatic = %s, auto_paused = %s, '
                'auto_turns = CASE WHEN %s THEN 0 ELSE auto_turns END WHERE id = %s',
                (automatic, not automatic, automatic, chat_id))
            self.append_notices([dict(at=now().isoformat(), id=f'chat:{chat_id}', chat=chat_id,
                                     event='chat-automatic', actor=actor, automatic=automatic, ended=ended)])
            return dict(self.chat_show(chat_id), ended=ended)

    def chat_reactivate(self, chat_id):
        """Owner action: reset automation without adding or claiming a message."""
        from .times import now
        with self.mutation():
            if not self.chat_show(chat_id)['automatic']:
                raise state.StateError('Automatic turns are off for this chat')
            self.connection.execute(
                'UPDATE cplane_sessions SET auto_turns = 0, auto_paused = false WHERE id = %s', (chat_id,))
            self.append_notices([dict(at=now().isoformat(), id=f'chat:{chat_id}', chat=chat_id,
                                      event='chat-reactivated', actor='owner')])
            return self.chat_show(chat_id)

    def document_notes(self, document, text=None):
        with self.mutation():
            if text is not None:
                self.connection.execute(
                    'INSERT INTO cplane_document_notes (document, text) VALUES (%s, %s)',
                    (document, text))
            rows = self.connection.execute(
                'SELECT id, text, time FROM cplane_document_notes WHERE document = %s ORDER BY id',
                (document,))
            return [dict(id=r[0], text=r[1], time=r[2].isoformat()) for r in rows]

    def send_document_note(self, document, note_id, session_id):
        with self.mutation():
            row = self.connection.execute(
                'SELECT text FROM cplane_document_notes WHERE document = %s AND id = %s',
                (document, note_id)).fetchone()
            if row is None:
                raise state.StateError('Note not found')
            return self.session_messages('homelab', session_id,
                                         f'Owner note on {document}:\n\n{row[0]}')

    def create_grill(self, fields, message):
        with self.mutation():
            sid = self.create_session('homelab', *fields)
            self.session_messages('homelab', sid, message)
            return sid

    def fresh_session_context(self, turn):
        from .chat_context import build
        with self.locked():
            return build(self, turn['session'], turn['id'])

    def claim_session_turn(self):
        with self.mutation():
            if self.connection.execute("SELECT count(*) FROM cplane_session_messages WHERE status = 'running'").fetchone()[0] >= 2:
                return None
            rows = self.connection.execute(
                "SELECT m.id, m.session, m.text, s.area, m.role, m.automatic FROM cplane_session_messages m "
                "JOIN cplane_sessions s ON s.id = m.session WHERE m.status = 'queued' AND m.role IN ('owner', 'system') "
                "AND s.state = 'idle' AND (NOT s.archived OR m.role = 'owner') "
                "ORDER BY (m.role = 'owner') DESC, m.id").fetchall()
            active = {repository.lower() for chat in self.sessions() if chat['state'] == 'running'
                      for repository in chat['repositories']}
            for row in rows:
                session = self.sessions(row[3], row[1])[0]
                if row[5] and not session['automatic']:
                    self.connection.execute("UPDATE cplane_session_messages SET status = 'done' WHERE id = %s", (row[0],))
                    continue
                if row[5] and row[4] == 'system' and not self.chat_event_owned(row[2]):
                    self.connection.execute("UPDATE cplane_session_messages SET status = 'done' WHERE id = %s", (row[0],))
                    continue
                arrival = bool(row[5] and session['kind'] == 'secretary' and self.connection.execute(
                    'SELECT 1 FROM cplane_inbox WHERE wake = %s', (row[0],)).fetchone())
                if row[5] and not arrival and not self.chat_can_take(session['id']):
                    continue
                repositories = self.resolve_chat_repositories(session['repositories'])
                if any(not REPOSITORY.fullmatch(r) for r in repositories):
                    self.connection.execute("UPDATE cplane_session_messages SET status = 'failed' WHERE id = %s", (row[0],))
                    self.connection.execute(
                        "INSERT INTO cplane_session_messages (session, role, text, status, automatic) "
                        "VALUES (%s, 'system', 'Repository is unknown; cannot run this message.', 'done', true)",
                        (row[1],))
                    continue
                if any(r.lower() in active for r in repositories):
                    continue
                if repositories != session['repositories']:
                    self.connection.execute('UPDATE cplane_sessions SET repositories = %s WHERE id = %s',
                                            (Jsonb(repositories), session['id']))
                    session['repositories'] = repositories
                break
            else:
                return None
            previous = self.connection.execute(
                'SELECT tool, model FROM cplane_sessions WHERE id = %s', (session['id'],)).fetchone()
            if previous != (session['tool'], session['model']):
                self.close_chat_session(session['id'], 'settings')
                session['cli_session_id'] = None
            self._open_chat_session(session['id'])
            self.connection.execute(
                'UPDATE cplane_sessions SET tool = %s, model = %s, effort = %s, cli_session_id = %s WHERE id = %s',
                (session['tool'], session['model'], session['effort'], session['cli_session_id'], session['id']))
            try:
                with self.mutation():
                    names, version = self.session_skills(session['repositories'])
                session['_current_skills'] = dict(skill_names=names, skill_version=version)
            except (state.StateError, OSError, ValueError):
                # A broken skill file must not stop the claims. The workspace step
                # reports it and runs the turn on the installed instructions.
                session['_current_skills'] = None
            if not session['cli_session_id']:
                self._save_current_skills(session)
            if row[5] and not arrival:
                self.connection.execute('UPDATE cplane_sessions SET auto_turns = auto_turns + 1 WHERE id = %s', (row[1],))
            elif not row[5]:
                self.connection.execute('UPDATE cplane_sessions SET auto_turns = 0, auto_paused = NOT automatic WHERE id = %s', (row[1],))
            self.connection.execute("UPDATE cplane_session_messages SET status = 'running' WHERE id = %s", (row[0],))
            self.connection.execute("UPDATE cplane_sessions SET state = 'running' WHERE id = %s", (row[1],))
            owner_message = self.connection.execute(
                "SELECT max(id) FROM cplane_session_messages WHERE session = %s AND role = 'owner'",
                (row[1],)).fetchone()[0]
            session['_restart'] = self.connection.execute(
                'SELECT EXISTS (SELECT 1 FROM cplane_chat_sessions WHERE chat = %s AND closed_at IS NOT NULL)',
                (row[1],)).fetchone()[0]
            return dict(id=row[0], session=session, text=row[2], role=row[4], automatic=row[5],
                        owner_message=owner_message)

    def finish_session_turn(self, turn, reply, cli_id=None, failed=False, *,
                            planning_commits=(), delivery_notice=None):
        with self.mutation():
            status = 'failed' if failed else 'done'
            self.connection.execute('UPDATE cplane_session_messages SET status = %s WHERE id = %s', (status, turn['id']))
            self.connection.execute(
                "INSERT INTO cplane_session_messages (session, role, text, status, automatic, reply_automatic) VALUES (%s, 'assistant', %s, %s, %s, %s)",
                (turn['session']['id'], reply, status, failed, turn['automatic']))
            for notice in ([delivery_notice] if delivery_notice else []) + [
                    'Planning pushed commit ' + commit for commit in planning_commits]:
                self.connection.execute(
                    "INSERT INTO cplane_session_messages (session, role, text, status, automatic, reply_automatic) VALUES (%s, 'assistant', %s, 'done', true, %s)",
                    (turn['session']['id'], notice, turn['automatic']))
            self.connection.execute(
                'UPDATE cplane_sessions SET state = %s, cli_session_id = COALESCE(%s, cli_session_id), '
                'workspace_ready = workspace_ready OR %s::text IS NOT NULL, '
                'tool_sessions = CASE WHEN %s::text IS NULL THEN tool_sessions '
                'ELSE jsonb_set(tool_sessions, ARRAY[tool], to_jsonb(%s::text)) END WHERE id = %s',
                ('idle', cli_id, cli_id, cli_id, cli_id, turn['session']['id']))
            if failed:
                self.close_chat_session(turn['session']['id'], 'failed', cause=reply)
            elif self.connection.execute(
                'SELECT close_requested FROM cplane_chat_sessions WHERE chat = %s AND closed_at IS NULL',
                (turn['session']['id'],)).fetchone() == (True,):
                self.close_chat_session(turn['session']['id'], 'owner')
            if failed and turn['session']['kind'] != 'legacy':
                from .times import now
                chat = turn['session']
                recent = self.connection.execute(
                    "SELECT 1 FROM cplane_notices WHERE document->>'event' = 'owner-check' "
                    "AND document->>'reason' = 'chat-failed' AND document->>'chat' = %s "
                    "AND (document->>'at')::timestamptz > clock_timestamp() - interval '1 hour' LIMIT 1",
                    (str(chat['id']),)).fetchone()
                event = 'owner-check' if not recent else None
                if recent:
                    latest = self.connection.execute(
                        "SELECT document->>'at' FROM cplane_notices "
                        "WHERE document->>'reason' = 'chat-failed' AND document->>'chat' = %s "
                        "ORDER BY id DESC LIMIT 1", (str(chat['id']),)).fetchone()
                    recovered = self.connection.execute(
                        "SELECT EXISTS (SELECT 1 FROM cplane_session_messages WHERE session = %s "
                        "AND role = 'assistant' AND status = 'done' AND NOT automatic AND time > %s::timestamptz) "
                        "OR COALESCE((SELECT last_read_at > %s::timestamptz FROM cplane_sessions WHERE id = %s), false)",
                        (chat['id'], latest[0], latest[0], chat['id'])).fetchone()[0]
                    if recovered:
                        event = 'chat-failure'
                if event:
                    self.append_notices([dict(at=now().isoformat(), id=f"chat:{chat['id']}",
                                              chat=chat['id'], event=event, reason='chat-failed',
                                              text=f"{chat['title']}: the chat failed: {reply.rstrip('.')}. The next message starts a fresh session.")])
            if not failed:
                self.finish_testing_review(turn)
                self.finish_inbox_turn(turn, reply)
            self.chat_can_take(turn['session']['id'])

    def silent_chat_notices(self, at, minutes=45):
        """Notices for owner messages queued, or any message running, past the limit; once per message."""
        from datetime import datetime, timedelta
        from .times import LOCAL
        moment = datetime.fromisoformat(at)
        with self.locked():
            rows = self.connection.execute(
                "SELECT m.id, m.session, s.title, m.time FROM cplane_session_messages m "
                "JOIN cplane_sessions s ON s.id = m.session WHERE s.kind <> 'legacy' AND m.time < %s "
                "AND m.status IN ('queued', 'running') AND m.role = 'owner' AND NOT m.automatic "
                "AND NOT EXISTS (SELECT 1 FROM cplane_notices n WHERE n.document->>'reason' = 'chat-silent' "
                "AND n.document->>'message' = m.id::text) ORDER BY m.id",
                (moment - timedelta(minutes=minutes),)).fetchall()
        return [dict(at=at, id=f'chat:{chat}', chat=chat, event='owner-check', message=message, reason='chat-silent',
                     text=f"{title}: no answer since {sent.astimezone(LOCAL).strftime('%H:%M')}. The Director checks it.")
                for message, chat, title, sent in rows]

    def interrupted_session_turns(self):
        with self.locked():
            rows = list(self.connection.execute(
                "SELECT m.id, s.id, s.area, m.text, m.automatic FROM cplane_session_messages m JOIN cplane_sessions s ON s.id = m.session WHERE m.status = 'running'"))
            return [dict(id=r[0], session=self.sessions(r[2], r[1])[0], text=r[3], automatic=r[4]) for r in rows]


REPOSITORY = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*')


def validate_session(payload, area):
    if area not in ('homelab', 'factory') or not isinstance(payload, dict):
        raise ValueError('Invalid session')
    title, tool, model = (payload.get(key) for key in ('title', 'tool', 'model'))
    repositories = payload.get('repositories', [])
    if (not isinstance(title, str) or not title.strip() or len(title) > 200
            or tool not in ('codex', 'claude') or not isinstance(model, str)
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,99}', model)
            or not isinstance(repositories, list) or len(repositories) > 20
            or any(not isinstance(r, str) or not REPOSITORY.fullmatch(r) for r in repositories)
            or len({r.split('/')[1] for r in repositories}) != len(repositories)):
        raise ValueError('Invalid session fields')
    return title.strip(), tool, model, repositories
