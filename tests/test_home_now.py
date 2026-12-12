from cplane.events import entry as event_entry
from datetime import datetime, timezone

import pytest

from cplane.planner import new_slice
from factory_ui.home import home_data
from test_stores import pg_store


def test_home_now_projection():
    at = '2026-01-01T00:00:00+00:00'
    def item(identifier, state, feature=None, reason=None):
        s = new_slice(identifier)
        s.update(title=identifier, state=state, feature_id=feature)
        s['log'] = [event_entry('started', 'runner', at)]
        if reason:
            s['no_feature'] = reason
        return s
    slices = [item('run', 'issued', 'old'), item('drop', 'dropped', 'F1'),
              item('done', 'accepted', 'F1'), item('free', 'ready', reason='Maintenance'),
              item('free2', 'planned'), item('closed', 'dropped')]
    slices[0]['log'].append(event_entry('install-requested', 'owner', at, request='abc'))
    features = [dict(id='F2', title='Second', stage='building', project='P'),
                dict(id='F1', title='First', stage='building', project='P'),
                dict(id='N', title='Next', stage='next', project='P')]
    class Connection:
        def execute(self, query):
            return [] if 'cplane_feature_events' in query else [(7, datetime.fromisoformat(at), None)]
    class Store:
        connection = Connection()
        def load(self): return dict(slices=slices)
        def chats(self, **kwargs): return [dict(id=7, kind='project', project='P', title='Planning', feature=None, waiting=False)]
        def notices(self): return []
        def feature_links(self): return {'old': 'F1', 'F1': 'F1'}
        def ordered_slices(self, entries): return list(reversed(entries))
        def limit_show(self): return dict(waiting_limit=3)
    result = home_data(Store(), dict(features=features, projects=[]), lambda x: x, None)
    assert [(r['kind'], r['id']) for r in result['running_now']] == [('slice', 'run'), ('install', 'run'), ('chat', 7)]
    assert all(r['since'] == at for r in result['running_now'])
    assert result['running'] == [dict(id='run', title='run', feature='F1', project='P', since=at)]
    assert [f['id'] for f in result['building']] == ['F2', 'F1']
    assert (result['building'][1]['done'], result['building'][1]['total']) == (2, 3)
    assert [s['id'] for s in result['building'][1]['slices']] == ['done', 'drop', 'run']
    assert [f['id'] for f in result['features'] if f['stage'] == 'next'] == ['N']
    assert [(s['id'], s['no_feature']) for s in result['unlinked']] == [('free2', None), ('free', 'Maintenance')]


def test_home_endpoint_with_running_chat_postgres(pg_store):
    from conftest import seed_model_choices
    from factory_ui import create_app

    seed_model_choices(pg_store)
    chat = pg_store.create_session('factory', 'Synthetic chat', 'codex', 'synthetic-model', [])
    with pg_store.mutation():
        pg_store.connection.execute("UPDATE cplane_sessions SET state = 'running' WHERE id = %s", (chat,))
        pg_store.connection.execute(
            "INSERT INTO cplane_session_messages (session, role, text, status, time) VALUES (%s, 'owner', 'Test', 'running', '2026-01-01T00:00:00Z')", (chat,))
        pg_store.connection.execute(
            "INSERT INTO cplane_run_records (turn_key, kind, session_id, tool, started_at) VALUES ('test', 'chat', %s, 'codex', '2026-01-01T00:01:00Z')", (str(chat),))
    response = create_app(pg_store).test_client().get('/api/home')
    assert response.status_code == 200
    data = response.get_json()
    assert all(key in data for key in ('quick_chats', 'attention', 'projects', 'features', 'orchestrator_count', 'running', 'chats'))
    assert data['running'] == []
    assert data['running_now'] == [dict(kind='chat', id=chat, title='Synthetic chat', project=None, since='2026-01-01T00:01:00+00:00')]


def test_owner_decision_survives_read_and_ends_on_close():
    chat = dict(id=7, kind='project', project='P', title='Planning', feature=None,
                waiting=False, last_read_at='2026-01-03T00:00:00+00:00')
    record = dict(event='workshop-decision', decision='d1', status='owner', origin=7,
                  origin_title='Planning', holder=7, text='Choose?', recommendation='A',
                  at='2026-01-01T00:00:00+00:00')
    duplicate = dict(event='owner-check', chat=7, text='Decision: d1\nChoose?', at=record['at'])
    class Store:
        def load(self): return dict(slices=[])
        def chats(self, **kwargs): return [chat]
        def notices(self): return list(enumerate([duplicate, record]))
        def limit_show(self): return dict(waiting_limit=3)
    board = dict(features=[dict(id='F', title='Checks', stage='acceptance', project='P')], projects=[])
    result = home_data(Store(), board, lambda x: x, None)
    assert result['attention'] == [dict(kind='decision', id='d1', since=record['at'], project='P',
                                        chat=7, title='Planning', text='Choose?', recommendation='A')]
    assert result['orchestrator_count'] == 1
    record['status'] = 'closed'
    assert home_data(Store(), board, lambda x: x, None)['attention'] == []


def test_plain_owner_check_is_read_and_failed_chat_recovers():
    chat = dict(id=7, kind='project', project='P', title='Planning', feature=None,
                waiting=False, last_read_at=None)
    notices = [dict(event='owner-check', chat=7, text='Please read', at='2026-01-01T00:00:00+00:00'),
               dict(event='owner-check', chat=7, text='Failed', reason='chat-failed', at='2026-01-02T00:00:00+00:00')]
    class Store:
        def load(self): return dict(slices=[])
        def chats(self, **kwargs): return [chat]
        def notices(self): return list(enumerate(notices))
        def chat_last_successes(self): return {7: '2026-01-03T00:00:00+00:00'}
        def limit_show(self): return dict(waiting_limit=3)
    board = dict(features=[], projects=[])
    assert [a['text'] for a in home_data(Store(), board, lambda x: x, None)['attention']] == ['Please read']
    chat['last_read_at'] = '2026-01-03T00:00:00+00:00'
    assert home_data(Store(), board, lambda x: x, None)['attention'] == []


def test_failed_chat_card_ends_when_later_turn_succeeds(pg_store):
    from conftest import seed_model_choices
    from factory_ui import create_app
    seed_model_choices(pg_store)
    with pg_store.mutation():
        pg_store.connection.execute('UPDATE cplane_projects SET repository = NULL')
    chat = pg_store.create_project_chat('FAC')['id']
    pg_store.session_messages('factory', chat, 'Start')
    pg_store.finish_session_turn(pg_store.claim_session_turn(), 'Failed', failed=True)
    client = create_app(pg_store).test_client()
    assert any('chat failed' in item['text'] for item in client.get('/api/home').json['attention'])
    pg_store.session_messages('factory', chat, 'Try again')
    pg_store.finish_session_turn(pg_store.claim_session_turn(), 'Recovered')
    assert not any('chat failed' in item['text'] for item in client.get('/api/home').json['attention'])
    pg_store.session_messages('factory', chat, 'Try again later')
    pg_store.finish_session_turn(pg_store.claim_session_turn(), 'Failed again', failed=True)
    assert any('chat failed' in item['text'] for item in client.get('/api/home').json['attention'])
    failures = [n for _, n in pg_store.notices() if n.get('reason') == 'chat-failed']
    assert [n['event'] for n in failures] == ['owner-check', 'chat-failure']
    pg_store.chat_open(chat)
    assert not any('chat failed' in item['text'] for item in client.get('/api/home').json['attention'])
    pg_store.session_messages('factory', chat, 'Try after reading')
    pg_store.finish_session_turn(pg_store.claim_session_turn(), 'Failed once more', failed=True)
    assert any('chat failed' in item['text'] for item in client.get('/api/home').json['attention'])
    assert sum(n['event'] == 'owner-check' and n.get('reason') == 'chat-failed' for _, n in pg_store.notices()) == 1


def test_silent_chat_notice_once_and_ends_with_an_answer(pg_store):
    from datetime import datetime, timedelta, timezone
    from conftest import seed_model_choices
    from factory_ui import create_app
    seed_model_choices(pg_store)
    with pg_store.mutation():
        pg_store.connection.execute('UPDATE cplane_projects SET repository = NULL')
    chat = pg_store.create_project_chat('FAC')['id']
    pg_store.session_messages('factory', chat, 'Hello')
    with pg_store.locked():
        queued = pg_store.connection.execute('SELECT max(id) FROM cplane_session_messages').fetchone()[0]
    now = datetime.now(timezone.utc)

    def age(minutes):
        with pg_store.mutation():
            pg_store.connection.execute('UPDATE cplane_session_messages SET time = %s WHERE id = %s',
                                        (now - timedelta(minutes=minutes), queued))

    def sweep():
        notices = pg_store.silent_chat_notices(now.isoformat())
        pg_store.append_notices(notices)
        return notices

    age(44)
    assert sweep() == []
    age(46)
    [notice] = sweep()
    assert notice['id'] == f'chat:{chat}' and notice['chat'] == chat and notice['event'] == 'owner-check'
    assert notice['reason'] == 'chat-silent' and notice['message'] == queued
    assert notice['text'].endswith(': no answer since ' + notice['text'].split('since ')[1])
    assert 'The Director checks it.' in notice['text']
    assert sweep() == []
    client = create_app(pg_store).test_client()
    assert any('no answer since' in a['text'] for a in client.get('/api/home').json['attention'])
    pg_store.finish_session_turn(pg_store.claim_session_turn(), 'Answered')
    assert not any('no answer since' in a['text'] for a in client.get('/api/home').json['attention'])


@pytest.mark.parametrize(('role', 'automatic', 'status', 'count'), [
    ('owner', False, 'queued', 1), ('owner', False, 'running', 1),
    ('system', True, 'queued', 0), ('system', True, 'running', 0)])
def test_silent_notice_counts_owner_messages_only(pg_store, role, automatic, status, count):
    from datetime import datetime, timedelta, timezone
    from conftest import seed_model_choices
    seed_model_choices(pg_store)
    with pg_store.mutation():
        pg_store.connection.execute('UPDATE cplane_projects SET repository = NULL')
    project = pg_store.create_project_chat('FAC')['id']
    now = datetime.now(timezone.utc)
    with pg_store.mutation():
        legacy = pg_store.connection.execute(
            "INSERT INTO cplane_sessions (area, title, tool, model) VALUES ('factory', 'Old', 'codex', 'm') RETURNING id, kind").fetchone()
        assert legacy[1] == 'legacy'
        for chat in (project, legacy[0]):
            pg_store.connection.execute(
                "INSERT INTO cplane_session_messages (session, role, text, status, automatic, time) "
                "VALUES (%s, %s, 'Hello', %s, %s, %s)", (chat, role, status, automatic, now - timedelta(minutes=46)))
    assert [n['chat'] for n in pg_store.silent_chat_notices(now.isoformat())] == [project] * count


@pytest.mark.parametrize('kind,fields,expected', [
    ('started', {}, '2026-01-01T01:00:00+00:00'),
    ('resumed', {}, '2026-01-01T01:00:00+00:00'),
    ('state', {'target': 'issued'}, '2026-01-01T01:00:00+00:00'),
    ('state-forced', {'target': 'issued', 'reason': 'Recovery'}, '2026-01-01T00:00:00+00:00'),
    ('command', {'command': 'edit'}, '2026-01-01T00:00:00+00:00'),
])
def test_home_running_since_keeps_issuance_forms(slice_data, kind, fields, expected):
    slice_data.update(state='issued', log=[
        event_entry('started', 'runner', '2026-01-01T00:00:00+00:00'),
        event_entry(kind, 'planner', '2026-01-01T01:00:00+00:00', **fields)])
    class Store:
        def load(self): return dict(slices=[slice_data])
        def chats(self, **kwargs): return []
        def notices(self): return []
        def limit_show(self): return dict(waiting_limit=3)
    result = home_data(Store(), dict(features=[], projects=[]), lambda x: x, None)
    assert result['running'][0]['since'] == expected
