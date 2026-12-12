"""Automatic turns can end without erasing or replaying their messages."""
from cplane.events import entry as event_entry
import json

import pytest

from conftest import seed_model_choices
from cplane.cli import main
from cplane.state import StateError
from cplane.times import now
from factory_ui import create_app
from test_stores import pg_store


@pytest.fixture
def chat(pg_store):
    seed_model_choices(pg_store)
    return pg_store.chat_show(pg_store.create_session('factory', 'Synthetic', 'codex', 'synthetic', []))


def messages(store, chat):
    return store.session_messages(chat['area'], chat['id'])


@pytest.mark.parametrize('running', [False, True])
@pytest.mark.parametrize('queued', [0, 3])
def test_off_preserves_messages_and_running_turn(pg_store, chat, running, queued):
    sid = chat['id']
    turn = None
    if running:
        pg_store.system_message(sid, 'Already running')
        turn = pg_store.claim_session_turn()
    for i in range(queued):
        pg_store.system_message(sid, f'Queued {i}')
    before = messages(pg_store, chat)
    notices = len(pg_store.notices())
    result = pg_store.chat_automatic(sid, False, actor='chat:orchestrator')
    assert result['automatic'] is False and result['ended'] == queued
    after = messages(pg_store, chat)
    assert [(m['id'], m['text']) for m in after] == [(m['id'], m['text']) for m in before]
    assert [m['status'] for m in after] == (['running'] if running else []) + ['done'] * queued
    assert pg_store.chat_show(sid)['auto_paused']
    assert pg_store.claim_session_turn() is None
    if turn:
        pg_store.finish_session_turn(turn, 'Finished normally')
        assert messages(pg_store, chat)[-1]['status'] == 'done'
    audit = [n for _, n in pg_store.notices()][notices:]
    assert len(audit) == 1 and audit[0]['actor'] == 'chat:orchestrator'
    assert audit[0]['automatic'] is False and audit[0]['ended'] == queued
    # The previous chat_can_take query still holds this chat after rollback.
    with pg_store.locked():
        count, paused, _, archived = pg_store.connection.execute(
            'SELECT auto_turns, auto_paused, title, archived FROM cplane_sessions WHERE id = %s', (sid,)).fetchone()
        assert paused or archived or count >= pg_store.limit_show()['chat_auto_turns']


def test_owner_runs_while_off_and_on_does_not_replay(pg_store, chat):
    sid = chat['id']
    pg_store.system_message(sid, 'Old work')
    pg_store.chat_automatic(sid, False)
    pg_store.system_message(sid, 'Work while off')
    pg_store.session_messages(chat['area'], sid, 'Owner question')
    assert pg_store.chat_show(sid)['auto_paused']
    owner = pg_store.claim_session_turn()
    assert owner['role'] == 'owner' and not owner['automatic']
    assert pg_store.chat_show(sid)['auto_paused']
    pg_store.finish_session_turn(owner, 'Owner answer')
    assert pg_store.chat_show(sid)['automatic'] is False
    assert pg_store.claim_session_turn() is None
    result = pg_store.chat_automatic(sid, True)
    assert result['automatic'] and not result['auto_paused'] and result['auto_turns'] == 0
    assert result['ended'] == 0
    assert pg_store.claim_session_turn() is None
    pg_store.system_message(sid, 'New work')
    assert pg_store.claim_session_turn()['text'] == 'New work'


def test_off_event_delivery_stays_owned_and_no_pause_card(pg_store, chat, slice_data):
    feature = pg_store.feature_add('NEW', 'Synthetic feature')
    with pg_store.mutation():
        pg_store.connection.execute("UPDATE cplane_sessions SET kind='feature', project='NEW', feature=%s WHERE id=%s",
                                    (pg_store._feature(feature['id'])['feature'], chat['id']))
        pg_store.append_notices([dict(event='chat-paused', at=now().isoformat(), chat=chat['id'], text='Paused')])
    slice_data.update(feature_id=feature['id'], attention=dict(kind='question', body='Choose',
        since='2026-12-01T00:00:00Z', answer=None, approved=False))
    slice_data['log'].append(event_entry('command', f"chat:{chat['id']}", '2026-12-01T00:00:00Z', command='add_slice'))
    pg_store.save(dict(version=1, slices=[slice_data]))
    pg_store.chat_automatic(chat['id'], False)
    before = len(pg_store.notices())
    pg_store.route_chat_events()
    pg_store.route_chat_events()
    assert len(messages(pg_store, chat)) == 1
    assert messages(pg_store, chat)[0]['status'] == 'done'
    assert pg_store.chat_attention(slice_data)['chat_id'] == chat['id']
    with pg_store.locked():
        assert pg_store.connection.execute('SELECT bool_and(delivered) FROM cplane_chat_events').fetchone()[0]
    assert pg_store.claim_session_turn() is None
    assert len(pg_store.notices()) == before
    client = create_app(pg_store).test_client()
    assert not any(c.get('reactivate') for c in client.get('/api/home').json['attention'])
    response = client.post(f"/api/chats/{chat['id']}/reactivate", headers={'X-Factory-UI': '1'})
    assert response.status_code == 400
    assert response.json['error'] == 'Automatic turns are off for this chat'
    assert client.get('/api/chats').json[-1]['automatic'] is False


def test_secretary_arrival_and_inbox_delivery_while_off(pg_store):
    secretary = pg_store.chats(kind='secretary')[0]
    target = pg_store.chats(kind='orchestrator')[0]
    for chat in (secretary, target):
        pg_store.chat_automatic(chat['id'], False)
    notices = len(pg_store.notices())
    entry = pg_store.inbox_add('Synthetic arrival', source='phone')
    assert messages(pg_store, secretary)[-1]['status'] == 'done'
    pg_store._inbox_message(target['id'], 'Inbox delivery')
    assert messages(pg_store, target)[-1]['status'] == 'done'
    assert pg_store.claim_session_turn() is None
    assert not any(n.get('event') == 'chat-paused' for _, n in pg_store.notices()[notices:])
    assert pg_store.inbox_show(entry['id'])['route'] == 'New'
    # Even a previous writer's queued arrival cannot bypass off at claim.
    with pg_store.mutation():
        pg_store.connection.execute("UPDATE cplane_session_messages SET status='queued' WHERE session=%s", (secretary['id'],))
    assert pg_store.claim_session_turn() is None


@pytest.mark.parametrize('origin,automatic,status,latest,expected', [
    (False, False, 'done', False, True),
    (True, False, 'done', True, False),
    (None, False, 'done', True, True),
    (None, False, 'done', False, False),
    (False, False, 'failed', True, False),
    (None, True, 'done', True, False),
    (False, True, 'done', True, False),
    (True, False, 'failed', True, False),
])
def test_waiting_depends_on_reply_origin(pg_store, chat, origin, automatic, status, latest, expected):
    with pg_store.mutation():
        pg_store.connection.execute(
            "INSERT INTO cplane_session_messages(session,role,text,status,automatic,reply_automatic) "
            "VALUES (%s,'assistant','Reply',%s,%s,%s)", (chat['id'], status, automatic, origin))
        if not latest:
            pg_store.connection.execute(
                "INSERT INTO cplane_session_messages(session,role,text,status,reply_automatic) "
                "VALUES (%s,'assistant','Later automatic reply','done',true)", (chat['id'],))
    assert pg_store.chat_show(chat['id'])['waiting'] is expected
    assert bool(create_app(pg_store).test_client().get('/api/home').json['chats']) is expected
    pg_store.chat_read(chat['id'])
    assert not pg_store.chat_show(chat['id'])['waiting']


@pytest.mark.parametrize('automatic', [False, True])
def test_finish_records_origin_and_delivery_notice_never_waits(pg_store, chat, automatic):
    if automatic:
        pg_store.system_message(chat['id'], 'Automatic question')
    else:
        pg_store.session_messages(chat['area'], chat['id'], 'Owner question')
    pg_store.finish_session_turn(pg_store.claim_session_turn(), 'Answer', delivery_notice='Delivered', planning_commits=['a' * 40])
    with pg_store.locked():
        origins = pg_store.connection.execute(
            "SELECT reply_automatic FROM cplane_session_messages WHERE session=%s AND role='assistant' ORDER BY id",
            (chat['id'],)).fetchall()
    assert origins == [(automatic,)] * 3
    assert pg_store.chat_show(chat['id'])['waiting'] is (not automatic)


@pytest.mark.parametrize('actor', ['owner', 'chat:orchestrator'])
def test_command_setting_count_and_actor(pg_store, chat, actor, capsys):
    pg_store.system_message(chat['id'], 'Queued')
    assert main(['chat', 'automatic', str(chat['id']), 'off', '--actor', actor]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['automatic'] is False and result['ended'] == 1
    assert pg_store.notices()[-1][1]['actor'] == actor
    assert main(['chat', 'list']) == 0
    assert json.loads(capsys.readouterr().out)[-1]['automatic'] is False
    assert main(['chat', 'automatic', str(chat['id']), 'on', '--actor', actor]) == 0
    assert json.loads(capsys.readouterr().out)['automatic'] is True


def test_command_refusals_are_atomic(pg_store, chat, capsys):
    args = ['chat', 'automatic', str(chat['id']), 'off']
    before = pg_store.chat_show(chat['id'])
    notices = pg_store.notices()
    assert main([*args, '--actor', 'chat:123']) == 1
    assert 'actor' in capsys.readouterr().err
    assert pg_store.chat_show(chat['id']) == before and pg_store.notices() == notices
    assert main(['chat', 'automatic', '999999', 'off']) == 1
    assert 'Chat not found' in capsys.readouterr().err
    pg_store.chat_archive(chat['id'])
    assert main(args) == 1
    assert 'archived' in capsys.readouterr().err
    with pytest.raises(StateError):
        pg_store.chat_automatic(chat['id'], 'off')


def test_additive_migration_on_filled_previous_schema_and_old_writers(pg_store, chat):
    store = pg_store
    sid = chat['id']
    with store.mutation():
        store.connection.execute('ALTER TABLE cplane_sessions DROP COLUMN automatic')
        store.connection.execute('ALTER TABLE cplane_session_messages DROP COLUMN reply_automatic')
        store.connection.execute("DELETE FROM cplane_migrations WHERE name='036_chat_automatic.sql'")
        store.connection.execute('UPDATE cplane_sessions SET auto_paused=true, auto_turns=10 WHERE id=%s', (sid,))
        for role, status, automatic in [('system', 'queued', True), ('owner', 'running', False),
                                         ('assistant', 'done', False), ('assistant', 'failed', True)]:
            store.connection.execute(
                'INSERT INTO cplane_session_messages(session,role,text,status,automatic) VALUES (%s,%s,%s,%s,%s)',
                (sid, role, role, status, automatic))
        old = store.connection.execute('SELECT * FROM cplane_session_messages ORDER BY id').fetchall()
        old_chats = store.connection.execute('SELECT * FROM cplane_sessions ORDER BY id').fetchall()
    store.migrate()
    store.migrate()
    with store.mutation():
        assert store.connection.execute('SELECT automatic,auto_paused,auto_turns FROM cplane_sessions WHERE id=%s',
                                        (sid,)).fetchone() == (True, True, 10)
        assert [r[:-1] for r in store.connection.execute('SELECT * FROM cplane_sessions ORDER BY id')] == old_chats
        rows = store.connection.execute('SELECT * FROM cplane_session_messages ORDER BY id').fetchall()
        assert [r[:-1] for r in rows] == old and all(r[-1] is None for r in rows)
        # Execute the previous image's actual insert/update forms on the expanded schema.
        previous = store.connection.execute(
            "INSERT INTO cplane_sessions(area,title,tool,model,repositories,role_overrides) "
            "VALUES ('factory','Previous','codex','synthetic','[]','{}') RETURNING id").fetchone()[0]
        store.connection.execute("INSERT INTO cplane_session_messages(session,role,text,status) VALUES (%s,'owner','Owner','queued')", (previous,))
        store.connection.execute("INSERT INTO cplane_session_messages(session,role,text,status,automatic) VALUES (%s,'system','Event','queued',true)", (previous,))
        store.connection.execute("UPDATE cplane_sessions SET auto_turns=0,auto_paused=false WHERE id=%s", (previous,))
        store.connection.execute("INSERT INTO cplane_session_messages(session,role,text,status,automatic) VALUES (%s,'assistant','Reply','done',false)", (previous,))
        assert store.connection.execute('SELECT automatic FROM cplane_sessions WHERE id=%s', (previous,)).fetchone()[0]
        assert store.connection.execute("SELECT reply_automatic FROM cplane_session_messages WHERE session=%s AND role='assistant'", (previous,)).fetchone() == (None,)


def test_off_does_not_end_queued_owner_message(pg_store, chat):
    pg_store.system_message(chat['id'], 'Automatic')
    pg_store.session_messages(chat['area'], chat['id'], 'Already queued owner')
    result = pg_store.chat_automatic(chat['id'], False)
    assert result['ended'] == 1
    assert [m['status'] for m in messages(pg_store, chat)] == ['done', 'queued']
    turn = pg_store.claim_session_turn()
    assert turn['text'] == 'Already queued owner'
    pg_store.finish_session_turn(turn, 'Answer')
    assert not pg_store.chat_show(chat['id'])['automatic']


def test_ten_automatic_turn_limit_still_applies_when_on(pg_store, chat):
    pg_store.limit_set('chat_auto_turns', 10)
    for number in range(11):
        pg_store.system_message(chat['id'], f'Event {number}')
    for number in range(10):
        turn = pg_store.claim_session_turn()
        assert turn['text'] == f'Event {number}'
        pg_store.finish_session_turn(turn, 'Automatic answer')
    assert pg_store.claim_session_turn() is None
    assert pg_store.chat_show(chat['id'])['automatic']
    assert pg_store.chat_show(chat['id'])['auto_paused']
    assert messages(pg_store, chat)[10]['status'] == 'queued'
    assert sum(n['event'] == 'chat-paused' for _, n in pg_store.notices()) == 1


@pytest.mark.parametrize('kind', ['testing', 'in review', 'question', 'escalation'])
def test_feature_events_while_off_are_delivered_once(pg_store, chat, kind):
    feature = pg_store.feature_add('NEW', 'Synthetic')
    with pg_store.mutation():
        feature_key = pg_store._feature(feature['id'])['feature']
        pg_store.connection.execute("UPDATE cplane_sessions SET kind='feature', project='NEW', feature=%s WHERE id=%s",
                                    (feature_key, chat['id']))
        pg_store._chat_event(feature_key, None, kind, 'Synthetic event')
    pg_store.chat_automatic(chat['id'], False)
    pg_store.route_chat_events()
    pg_store.route_chat_events()
    event, = messages(pg_store, chat)
    assert event['status'] == 'done' and f'Event: {kind}' in event['text']
    assert pg_store.claim_session_turn() is None
    pg_store.chat_automatic(chat['id'], True)
    pg_store.route_chat_events()
    assert pg_store.claim_session_turn() is None


def test_failed_turn_records_origin_and_interrupted_turn_keeps_it(pg_store, chat):
    pg_store.system_message(chat['id'], 'Interrupted automatic work')
    pg_store.claim_session_turn()
    turn, = pg_store.interrupted_session_turns()
    assert turn['automatic'] is True
    pg_store.finish_session_turn(turn, 'Interrupted.', failed=True)
    with pg_store.locked():
        assert pg_store.connection.execute(
            "SELECT reply_automatic FROM cplane_session_messages WHERE session=%s AND role='assistant'",
            (chat['id'],)).fetchone() == (True,)
    assert not pg_store.chat_show(chat['id'])['waiting']
