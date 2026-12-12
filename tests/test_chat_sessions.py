"""Working memories close without losing the chat or queued work."""
from cplane.events import entry as event_entry
from datetime import datetime, timezone

import pytest

from cplane.cli import main
from cplane.state import StateError
from test_stores import pg_store
from conftest import seed_model_choices


WORDS = dict(owner='you closed it', failed='the turn failed (Synthetic failure)',
             workspace='its folder was gone', settings='its model settings changed',
             handbook='the Handbook changed', quiet='it was quiet')


def test_note_format_and_bounds(monkeypatch):
    from cplane.stores import chat_session_note
    monkeypatch.setattr('cplane.times.LOCAL', timezone.utc)
    start = datetime(2026, 12, 1, 10, 5, tzinfo=timezone.utc)
    end = datetime(2026, 12, 2, 11, 6, tzinfo=timezone.utc)
    assert chat_session_note(start, end, 'you closed it', 'Question', 'Reply', [
        ('FAC-F1', 'Feature', 'add FAC-F1'), ('FAC-F1a', 'Slice', 'add_slice')]) == (
        'Session from 1 December 10:05 to 2 December 11:06, local time. Closed because you closed it.\n'
        'The owner\'s last message: "Question"\nThe last reply: "Reply"\n'
        'Changed in this session:\n- FAC-F1 Feature: add FAC-F1\n- FAC-F1a Slice: add_slice')
    note = chat_session_note(start, end, 'it was quiet', 'x' * 700, 'y' * 1100,
                             [('FAC-F1', 'T' * 200, 'E' * 500)] * 34)
    assert len(note) <= 4000
    assert '"' + 'x' * 600 + '"' in note and '"' + 'y' * 1000 + '"' in note
    assert all(': ' in line for line in note.splitlines() if line.startswith('- '))
    assert note.endswith('and 31 more')
    short = chat_session_note(start, end, 'it was quiet', None, None,
                              [('FAC-F1', 'Feature', 'add FAC-F1')] * 34)
    assert short.count('\n- ') == 30 and short.endswith('and 4 more')
    assert chat_session_note(start, end, 'it was quiet', None, None, []).endswith(
        'Closed because it was quiet.\nChanged in this session: nothing.')


def chat(store):
    seed_model_choices(store)
    return store.create_session('factory', 'Synthetic chat', 'codex', 'synthetic', [])


@pytest.mark.parametrize('reason', WORDS)
def test_close_each_reason(pg_store, reason, monkeypatch):
    monkeypatch.setattr('cplane.times.LOCAL', timezone.utc)
    sid = chat(pg_store)
    pg_store.session_messages('factory', sid, 'First')
    turn = pg_store.claim_session_turn()
    pg_store.finish_session_turn(turn, 'First reply', 'old-id')
    pg_store.session_messages('factory', sid, 'Last question')
    turn = pg_store.claim_session_turn()
    pg_store.finish_session_turn(turn, 'Last reply', 'old-id')
    with pg_store.mutation():
        opened = pg_store.connection.execute(
            'SELECT opened_at FROM cplane_chat_sessions WHERE chat = %s', (sid,)).fetchone()[0]
        note = pg_store.close_chat_session(sid, reason, cause='Synthetic failure')
    result = pg_store.chat_show(sid)
    record = result['closed_sessions'][0]
    closed = datetime.fromisoformat(record['closed_at'])
    stamp = lambda value: f'{value.day} {value:%B %H:%M}'
    assert note == (f'Session from {stamp(opened)} to {stamp(closed)}, local time. '
                    f'Closed because {WORDS[reason]}.\n'
                    'The owner\'s last message: "Last question"\nThe last reply: "Last reply"\n'
                    'Changed in this session: nothing.')
    message = pg_store.session_messages('factory', sid)[-1]
    assert (message['id'], message['text'], message['role'], message['status'], message['automatic']) == (
        record['message'], f'Session closed: {WORDS[reason]}.', 'system', 'done', True)
    assert record['note'] == note and record['reason'] == reason
    assert result['state'] == 'idle' and result['cli_session_id'] is None
    assert result['workspace_ready'] == (reason != 'workspace')
    with pg_store.locked():
        assert pg_store.connection.execute('SELECT tool_sessions FROM cplane_sessions WHERE id = %s',
                                          (sid,)).fetchone()[0] == {}
        assert pg_store.close_chat_session(sid, reason) is None
    assert pg_store.session_messages('factory', sid)[-1] == message


@pytest.mark.parametrize('automatic', [False, True])
def test_close_empty_running_and_queued_recovery(pg_store, automatic):
    sid = chat(pg_store)
    with pg_store.mutation():
        assert pg_store.close_chat_session(sid, 'owner') is None
    pg_store.session_messages('factory', sid, 'Fail')
    turn = pg_store.claim_session_turn()
    with pytest.raises(StateError, match='Chat has a running turn'), pg_store.mutation():
        pg_store.close_chat_session(sid, 'owner')
    for text in ('Queued one', 'Queued two'):
        if automatic:
            pg_store.system_message(sid, text)
        else:
            pg_store.session_messages('factory', sid, text)
    pg_store.finish_session_turn(turn, 'Synthetic failure', failed=True)
    assert pg_store.chat_show(sid)['state'] == 'idle'
    for text in ('Queued one', 'Queued two'):
        turn = pg_store.claim_session_turn()
        assert turn['text'] == text
        assert turn['session']['_restart']
        pg_store.finish_session_turn(turn, 'Recovered', 'fresh')
    assert pg_store.claim_session_turn() is None


def test_interrupted_turn_closes_and_keeps_queued_work(pg_store):
    from cplane.stores import PostgresStore
    sid = chat(pg_store)
    pg_store.session_messages('factory', sid, 'Running before restart')
    pg_store.claim_session_turn()
    pg_store.system_message(sid, 'Queued before restart')
    restarted = PostgresStore(pg_store._url)
    for turn in restarted.interrupted_session_turns():
        restarted.finish_session_turn(turn, 'Turn interrupted.', failed=True)
    assert restarted.chat_show(sid)['closed_sessions'][0]['reason'] == 'failed'
    assert restarted.claim_session_turn()['text'] == 'Queued before restart'


def test_close_records_only_this_chat_and_period(pg_store, slice_data):
    sid = chat(pg_store)
    actor = f'chat:{sid}'
    old = pg_store.feature_add('NEW', 'Old', actor=actor)
    pg_store.session_messages('factory', sid, 'Start')
    turn = pg_store.claim_session_turn()
    feature = pg_store.feature_add('NEW', 'Current', actor=actor)
    pg_store.feature_add('NEW', 'Other chat', actor='chat:999')
    slice_data['log'] = [event_entry('command', actor, datetime.now(timezone.utc).isoformat(), command='add_slice')]
    pg_store.save(dict(version=1, slices=[slice_data]))
    pg_store.finish_session_turn(turn, 'Done')
    with pg_store.mutation():
        note = pg_store.close_chat_session(sid, 'owner')
    assert f"- {feature['id']} Current: add {feature['id']}" in note
    assert '- voice/W1 First slice: add_slice' in note
    assert old['id'] not in note and 'Other chat' not in note


def test_default_model_changes_close_but_effort_does_not(pg_store):
    seed_model_choices(pg_store)
    pg_store.project_add('XYZ', 'Synthetic')
    sid = pg_store.chats(kind='project', project='XYZ')[0]['id']
    for model, effort, closed in [('synthetic', 'low', 0), ('synthetic', 'medium', 0),
                                  ('synthetic-b', 'medium', 1)]:
        pg_store.role_set('project', 'codex', model, effort)
        pg_store.session_messages('factory', sid, 'Next')
        turn = pg_store.claim_session_turn()
        assert turn['session']['model'] == model
        assert len(pg_store.chat_show(sid)['closed_sessions']) == closed
        assert bool(turn['session']['cli_session_id']) == (effort == 'medium' and not closed)
        pg_store.finish_session_turn(turn, 'Reply', 'saved')


def test_close_command_authority_and_public_history(pg_store, capsys):
    from factory_ui import create_app
    sid = chat(pg_store)
    pg_store.session_messages('factory', sid, 'Start')
    pg_store.finish_session_turn(pg_store.claim_session_turn(), 'Reply', 'private-id')
    assert main(['chat', 'close', str(sid), '--actor', 'chat:123']) == 1
    assert 'owner or chat:orchestrator' in capsys.readouterr().err
    assert main(['chat', 'close', str(sid), '--actor', 'chat:orchestrator']) == 0
    assert capsys.readouterr().out.startswith('Session from ')
    assert main(['chat', 'list']) == 0
    output = capsys.readouterr().out
    assert 'closed_sessions' in output and 'private-id' not in output and 'cli_session_id' not in output
    client = create_app(pg_store).test_client()
    for path in ('/api/chats', f'/api/chats/{sid}', f'/api/chats/{sid}/open', '/api/factory/sessions'):
        response = client.post(path, headers={'X-Factory-UI': '1'}) if path.endswith('/open') else client.get(path)
        assert response.status_code == 200
        assert ('closed_sessions' in response.text) == (path != '/api/chats')
        assert 'private-id' not in response.text


def test_migration_from_previous_schema_and_old_writers(pg_store):
    store = pg_store
    with store.mutation():
        store.connection.execute('DROP TABLE cplane_chat_sessions')
        store.connection.execute("DELETE FROM cplane_migrations WHERE name = '035_chat_sessions.sql'")
        store.connection.execute('DELETE FROM cplane_session_messages')
        store.connection.execute('DELETE FROM cplane_sessions')
        feature = store.connection.execute(
            "INSERT INTO cplane_features (id, project, title, stage, position) VALUES ('NEW-F1', 'NEW', 'Feature', 'shortlist', 0) RETURNING feature").fetchone()[0]
        ids = []
        for kind, status, archived in [('legacy', 'idle', False), ('project', 'running', False),
                                       ('feature', 'failed', False), ('orchestrator', 'idle', False),
                                       ('secretary', 'failed', True), ('legacy', 'idle', True),
                                       ('legacy', 'idle', False)]:
            sid = store.connection.execute(
                'INSERT INTO cplane_sessions (area,title,tool,model,kind,project,feature,state,archived,cli_session_id,tool_sessions) '
                'VALUES (%s,%s,\'codex\',\'synthetic\',%s,%s,%s,%s,%s,%s,\'{"codex":"saved"}\') RETURNING id',
                ('homelab' if kind == 'orchestrator' else 'factory', kind, kind,
                 'NEW' if kind in ('project', 'feature') else None,
                 feature if kind == 'feature' else None, status, archived,
                 None if len(ids) == 6 else 'saved')).fetchone()[0]
            ids.append(sid)
        for text, day in [('First', 1), ('New session started', 2), ('Earlier tool context was reset.', 3)]:
            store.connection.execute(
                "INSERT INTO cplane_session_messages (session,role,text,status,time) VALUES (%s,'system',%s,'done',%s)",
                (ids[0], text, f'2026-12-0{day}T10:00:00Z'))
        store.connection.execute(
            "INSERT INTO cplane_session_messages (session,role,text,status,time) VALUES (%s,'owner','First','running','2026-12-01T10:00:00Z')", (ids[1],))
        before = store.connection.execute('SELECT * FROM cplane_session_messages ORDER BY id').fetchall()
    store.migrate()
    store.migrate()
    with store.mutation():
        rows = store.connection.execute('SELECT chat,opened_at FROM cplane_chat_sessions ORDER BY chat').fetchall()
        assert [r[0] for r in rows] == ids[:4]
        assert rows[0][1].day == 3 and rows[1][1].day == 1
        assert store.connection.execute('SELECT * FROM cplane_session_messages ORDER BY id').fetchall() == before
        assert store.connection.execute("SELECT state,cli_session_id,tool_sessions FROM cplane_sessions WHERE id = ANY(%s)",
                                        ([ids[2], ids[4]],)).fetchall() == [('idle', None, {})] * 2
        # Statements used by the previous image remain valid after the expansion.
        store.connection.execute("UPDATE cplane_sessions SET state='failed',cli_session_id='old',tool_sessions=jsonb_set(tool_sessions, ARRAY[tool], to_jsonb('old'::text)) WHERE id=%s", (ids[0],))
        store.connection.execute("INSERT INTO cplane_session_messages(session,role,text,status,automatic) VALUES (%s,'system','New session started','done',true)", (ids[0],))
        store.connection.execute("UPDATE cplane_sessions SET state='idle',cli_session_id=NULL,tool_sessions=tool_sessions-tool WHERE id=%s", (ids[0],))
    for statement in [
        'INSERT INTO cplane_chat_sessions(chat) VALUES (%s)',
        "UPDATE cplane_chat_sessions SET reason='owner' WHERE chat=%s",
        "UPDATE cplane_chat_sessions SET closed_at=clock_timestamp(),note='note' WHERE chat=%s",
        "UPDATE cplane_chat_sessions SET closed_at=clock_timestamp(),reason='invalid',note='note' WHERE chat=%s",
    ]:
        with pytest.raises(StateError), store.mutation():
            store.connection.execute(statement, (ids[0],))


def test_owner_close_waits_and_preserves_queued_turn(pg_store):
    sid = chat(pg_store)
    with pytest.raises(StateError, match='No open session'):
        pg_store.chat_close(sid)
    pg_store.session_messages('factory', sid, 'First')
    turn = pg_store.claim_session_turn()
    assert pg_store.chat_close(sid) is None
    assert pg_store.chat_close(sid) is None
    assert pg_store.chat_show(sid)['open_session']['close_requested']
    pg_store.session_messages('factory', sid, 'Next')
    pg_store.finish_session_turn(turn, 'Reply')
    closed = pg_store.chat_show(sid)['closed_sessions'][-1]
    assert closed['reason'] == 'owner' and 'Reply' in closed['note']
    assert pg_store.session_messages('factory', sid)[-1]['note'] == closed['note']
    assert pg_store.claim_session_turn()['text'] == 'Next'


def test_owner_close_idle_and_failed_turn(pg_store, capsys):
    sid = chat(pg_store)
    pg_store.session_messages('factory', sid, 'First')
    pg_store.finish_session_turn(pg_store.claim_session_turn(), 'Reply')
    assert pg_store.chat_show(sid)['open_session']['close_requested'] is False
    assert main(['chat', 'close', str(sid)]) == 0
    assert capsys.readouterr().out.startswith('Session from ')
    assert pg_store.chat_show(sid)['open_session'] is None
    assert main(['chat', 'close', str(sid)]) == 1
    assert 'No open session' in capsys.readouterr().err
    pg_store.session_messages('factory', sid, 'Fail')
    turn = pg_store.claim_session_turn()
    assert main(['chat', 'close', str(sid)]) == 0
    assert capsys.readouterr().out.strip() == 'The session closes when the running turn ends.'
    pg_store.finish_session_turn(turn, 'Synthetic failure', failed=True)
    assert pg_store.chat_show(sid)['closed_sessions'][-1]['reason'] == 'failed'


def test_close_endpoint_and_list_projection(pg_store):
    from factory_ui import create_app
    sid = chat(pg_store)
    pg_store.session_messages('factory', sid, 'First')
    pg_store.finish_session_turn(pg_store.claim_session_turn(), 'Reply')
    client = create_app(pg_store).test_client()
    assert client.post(f'/api/chats/{sid}/close').status_code == 403
    response = client.post(f'/api/chats/{sid}/close', headers={'X-Factory-UI': '1'})
    assert response.status_code == 200 and response.json['open_session'] is None
    rows = client.get('/api/chats').json
    assert 'closed_sessions' not in next(row for row in rows if row['id'] == sid)
    messages = client.get(f'/api/factory/sessions/{sid}/messages').json
    assert messages[-1]['note'] == pg_store.chat_show(sid)['closed_sessions'][-1]['note']
    assert client.post(f'/api/chats/{sid}/close', headers={'X-Factory-UI': '1'}).status_code == 400


@pytest.mark.parametrize('tool', ['codex', 'claude'])
def test_changed_handbook_closes_the_session_under_its_running_turn(pg_store, tmp_path, tool):
    from cplane import sessions
    seed_model_choices(pg_store)
    sid = pg_store.create_session('factory', 'Synthetic chat', tool, 'synthetic', [])
    pg_store.session_messages('factory', sid, 'First question')
    pg_store.finish_session_turn(pg_store.claim_session_turn(), 'First reply', 'old-id')
    pg_store.session_messages('factory', sid, 'Second question')
    pg_store.session_messages('factory', sid, 'Queued question')
    turn = pg_store.claim_session_turn()
    assert turn['session']['cli_session_id'] == 'old-id'
    pg_store.restart_session_workspace(turn, 'handbook')
    chat_row = pg_store.chat_show(sid)
    closed, = chat_row['closed_sessions']
    assert closed['reason'] == 'handbook'
    assert 'Closed because the Handbook changed.' in closed['note'] and 'First reply' in closed['note']
    line = pg_store.session_messages('factory', sid)[-1]
    assert line['text'] == 'Session closed: the Handbook changed.' and line['note'] == closed['note']
    assert chat_row['state'] == 'running' and chat_row['workspace_ready'] and chat_row['cli_session_id'] is None
    assert chat_row['open_session']['close_requested'] is False
    turn['session']['cli_session_id'] = None
    turn['context'] = pg_store.fresh_session_context(turn)
    assert closed['note'] in turn['context'] and 'First question' in turn['context']
    command = sessions.turn_command(turn, tmp_path, [], tmp_path)
    assert 'resume' not in command and '--resume' not in command
    assert 'Current message:\nSecond question' in command[-1]
    pg_store.finish_session_turn(turn, 'Second reply', 'new-id')
    texts = [(m['text'], m['status']) for m in pg_store.session_messages('factory', sid)]
    assert ('Queued question', 'queued') in texts and ('Second reply', 'done') in texts
    following = pg_store.claim_session_turn()
    assert following['text'] == 'Queued question' and following['session']['cli_session_id'] == 'new-id'


def test_turn_renews_old_files_once_against_the_store(pg_store, tmp_path, monkeypatch):
    """Claim, files and records together; only the model and the repository copies are synthetic."""
    import os
    import shutil
    import subprocess
    from cplane import chat_workspace, fence, handbook, sessions
    work, runs, root = (tmp_path / name for name in ('work', 'runs', 'handbook'))
    for path in (work, runs, root / 'roles'):
        path.mkdir(mode=0o700, parents=True)
    (root / 'operating-system.md').write_text('First rule')
    (root / 'orchestration.md').write_text('Orchestration')
    (root / 'roles/project-orchestrator.md').write_text(
        '--- {"role": "project-orchestrator", "orchestration": true, "skills": ["brief", "cut"]}\nCard')
    monkeypatch.setattr(handbook, 'ROOT', root)
    monkeypatch.setattr(handbook, 'BRIEFS', tmp_path)
    monkeypatch.setattr(sessions, 'WORK_ROOT', work)
    monkeypatch.setattr(sessions, 'RUNS', runs)
    monkeypatch.setattr(sessions, 'WORKSHOP_KINDS', ())
    monkeypatch.setattr(fence, 'require_ownership_support', lambda: None)
    monkeypatch.setattr(fence, 'CLI_GID', os.lstat(work).st_gid)
    monkeypatch.setattr(sessions, 'export_tree', lambda clone, dest, ref, **kwargs: dest.mkdir())
    monkeypatch.setattr(chat_workspace, 'local_git', lambda *args, **kwargs: 'a' * 40)
    real_run, commands = subprocess.run, []
    def launch(command, **kwargs):
        if command[0] == 'git':
            return real_run(command, **kwargs)
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, '{"type":"thread.started","thread_id":"saved"}\n'
            '{"type":"item.completed","item":{"type":"agent_message","text":"answer"}}')
    monkeypatch.setattr(sessions.subprocess, 'run', launch)
    seed_model_choices(pg_store)
    pg_store.project_add('XYZ', 'Synthetic')
    pg_store.role_set('project', 'codex', 'synthetic', 'medium')
    sid = pg_store.chats(kind='project', project='XYZ')[0]['id']
    def ask(text):
        pg_store.session_messages('factory', sid, text)
        sessions.execute_turn(pg_store.claim_session_turn(), pg_store)
        return pg_store.chat_show(sid)
    assert ask('one')['closed_sessions'] == []
    folder = work / f'session-{sid}'
    (folder / 'agent.md').write_text('kept')
    # The folder of a first day: no CLAUDE.md, no skills for Codex, no Handbook.
    (folder / 'CLAUDE.md').unlink()
    shutil.rmtree(folder / '.agents')
    (folder / 'AGENTS.md').write_text('# Enabled skills\n')
    renewed = ask('two')
    assert [c['reason'] for c in renewed['closed_sessions']] == ['handbook']
    assert 'resume' not in commands[-1] and 'Current message:\ntwo' in commands[-1][-1]
    assert 'First rule' in (folder / 'CLAUDE.md').read_text()
    assert (folder / '.agents/skills/brief/SKILL.md').is_file() and (folder / 'agent.md').read_text() == 'kept'
    identity = os.lstat(folder / 'AGENTS.md').st_ino
    assert len(ask('three')['closed_sessions']) == 1
    assert 'resume' in commands[-1] and os.lstat(folder / 'AGENTS.md').st_ino == identity
    (root / 'operating-system.md').write_text('Second rule')
    assert [c['reason'] for c in ask('four')['closed_sessions']] == ['handbook', 'handbook']
    assert 'Second rule' in (folder / 'AGENTS.md').read_text()
    assert [m['text'] for m in pg_store.session_messages('factory', sid) if m['role'] != 'system'] == [
        'one', 'answer', 'two', 'answer', 'three', 'answer', 'four', 'answer']
