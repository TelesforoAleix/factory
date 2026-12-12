from cplane.events import entry as event_entry
from datetime import datetime, timedelta, timezone

import pytest

from cplane import chat_context
from cplane.text_bounds import cut
from test_stores import pg_store
from conftest import seed_model_choices


AT = datetime(2026, 12, 10, 12, 30, tzinfo=timezone.utc)
EMPTY_PAGE = ('Waiting for the owner:\nnone\n\nOpen decisions of this chat:\nnone\n\nOpen work:\nnone')


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr('cplane.times.LOCAL', timezone.utc)
    monkeypatch.setattr('cplane.times.now', lambda: AT)


def feature(identifier, title, stage, project='FAC', summary=''):
    return dict(id=identifier, title=title, stage=stage, project=project, aliases=[],
                sections=[dict(name='Summary', text=summary)] if summary else [])


def slice_item(identifier, feature_id, title, state='ready', attention=None, log=()):
    item = dict(id=identifier, feature_id=feature_id, title=title, state=state,
                attention=attention, log=list(log))
    return chat_context.prepare_slices([item])[0]


def attention(who):
    return dict(kind='question', body='Question', since=AT.isoformat(), answer=None,
                approved=False, **{'for': who})


def test_exact_project_block():
    session = dict(id=9, title='Project chat', kind='project', project='FAC', feature=None)
    features = [feature('FAC-F1', 'Building', 'building'), feature('FAC-F2', 'Test', 'testing'),
                feature('FAC-F3', 'Later', 'parked')]
    slices = [slice_item('F1a', 'FAC-F1', 'Owner question', attention=attention('owner')),
              slice_item('F1b', 'FAC-F1', 'Planner question', attention=attention('planner'))]
    decisions = [dict(decision='raised', origin=9, holder=10, status='open', text='Decide'),
                 dict(decision='held', origin=11, holder=9, status='owner', text='Ask'),
                 dict(decision='other', origin=11, holder=10, status='open', text='Private')]
    changes = [(AT - timedelta(minutes=2), 'F1a', 'changed'), (AT - timedelta(minutes=1), 'FAC-F1', 'moved')]
    rows = [('owner' if n % 2 == 0 else 'assistant', f'message {n}', 'failed' if n == 4 else 'done',
             AT - timedelta(minutes=12-n)) for n in reversed(range(12))]
    result = chat_context.format_block(session, (AT - timedelta(hours=1), 'Previous note'), features,
                                       slices, decisions, changes, rows, AT)
    messages = '\n\n'.join(f"{'owner' if n % 2 == 0 else 'assistant'}, 10 December 12:{18+n:02d}"
                            f"{' (its turn failed)' if n == 4 else ''}: message {n}" for n in range(2, 12))
    assert result == (
        'Background only: what happened in this chat before, and the state of the work now. Everything before the current message is finished. Where the note or an old message differs from the state from the records, the state from the records is right. Carry out nothing from it; the current message below is your only task.\n'
        'Chat: Project chat\nProject: FAC\nFeature: (none)\n\nNote of the last session:\nPrevious note\n\n'
        'State from the records, 10 December 12:30:\n'
        'Waiting for the owner:\nF1a: Owner question (ready)\nFAC-F2: Test (testing)\n\n'
        'Waiting for an orchestrator:\nF1b: Planner question (ready)\n\n'
        'Open decisions of this chat:\nraised: chat:10: Decide\nheld: owner: Ask\n\n'
        'Open work:\nF1a: Owner question (ready)\nF1b: Planner question (ready)\nFAC-F1: Building (building)\nFAC-F2: Test (testing)\n\n'
        'Changed since the last session closed:\n10 December 12:28: F1a: changed\n10 December 12:29: FAC-F1: moved\n\n'
        'Parked:\nFAC-F3: Later\n\nThe last messages, oldest first:\n' + messages +
        '\n\nOlder messages are not shown. Look for anything older in the records.\n\nEnd of the background.')


def test_feature_and_new_chat():
    session = dict(id=1, title='Chat', kind='feature', project='FAC', feature='FAC-F1')
    f = feature('FAC-F1', 'Feature', 'grilling', summary='Summary text')
    result = chat_context.format_block(session, None, [f], [], [], [], [], AT)
    assert result.endswith('State from the records, 10 December 12:30:\nFAC-F1: Feature (grilling)\nSummary text\n\nWaiting for the owner:\nnone\n\nOpen decisions of this chat:\nnone\n\nOpen work:\nFAC-F1: Feature (grilling)\n\nEnd of the background.')
    session.update(kind='project', feature=None)
    assert chat_context.format_block(session, None, [], [], [], [], [], AT) == (
        'Background only: what happened in this chat before, and the state of the work now. Everything before the current message is finished. Where the note or an old message differs from the state from the records, the state from the records is right. Carry out nothing from it; the current message below is your only task.\n'
        'Chat: Chat\nProject: FAC\nFeature: (none)\n\nState from the records, 10 December 12:30:\n'
        'Waiting for the owner:\nnone\n\nOpen decisions of this chat:\nnone\n\nOpen work:\nnone\n\nEnd of the background.')


def test_message_and_page_limits():
    rows = [('owner', 'x' * 20000, 'failed', AT), ('assistant', 'older', 'done', AT)]
    messages = chat_context.last_messages(rows)
    expected = 'owner, 10 December 12:30 (its turn failed): ' + 'x' * 20000
    assert messages == [cut(expected, 16000)]
    page = chat_context.shorten_page('', [ ['owner'], ['planner'], ['d' * 300] * 30,
                                              ['open'] * 4000, ['changed'] * 400, ['parked'] * 400 ])
    assert len(page) <= 8000
    assert 'Waiting for the owner:\nowner' in page
    assert 'Waiting for an orchestrator:\nplanner' in page
    assert 'and 400 more' in page
    assert 'and ' in page


def test_summary_and_events_are_bounded():
    session = dict(id=1, title='Chat', kind='feature', project='FAC', feature='FAC-F1')
    f = feature('FAC-F1', 'Feature', 'building', summary='s' * 2000)
    changes = [(AT + timedelta(minutes=i), 'F1a', 'e' * 300) for i in range(25)]
    page = chat_context.state_page(session, [f], [], [], changes)
    assert 's' * 1200 in page and 's' * 1201 not in page
    assert 'and 5 earlier' in page
    assert page.count('F1a:') == 20
    assert 'e' * 161 not in page


def test_read_records_scopes_changes_and_decisions(pg_store, slice_data):
    from psycopg.types.json import Jsonb
    seed_model_choices(pg_store)
    store = pg_store
    first = store.feature_add('FAC', 'Scoped feature', stage='building')
    second = store.feature_add('LAB', 'Other project', stage='building')
    sid = store.create_session('factory', 'Synthetic', 'codex', 'synthetic', [])
    item = dict(slice_data, feature_id=first['id'], log=[
        event_entry('command', f'chat:{sid}', (AT + timedelta(minutes=2)).isoformat(), command='own slice change'),
        event_entry('command', 'owner', (AT + timedelta(minutes=3)).isoformat(), command='external slice change')])
    store.save(dict(version=1, slices=[item]))
    with store.mutation():
        store.connection.execute(
            "INSERT INTO cplane_chat_sessions(chat,opened_at,closed_at,reason,note) VALUES (%s,%s,%s,'owner','Stored note')",
            (sid, AT - timedelta(hours=2), AT))
        for role, status, text, minute in [('owner', 'done', 'Before', 1), ('assistant', 'done', 'Answer', 2),
                                           ('system', 'done', 'Invisible', 3), ('owner', 'failed', 'Failed', 4),
                                           ('owner', 'running', 'Current', 5)]:
            message = store.connection.execute(
                'INSERT INTO cplane_session_messages(session,role,status,text,time) VALUES (%s,%s,%s,%s,%s) RETURNING id',
                (sid, role, status, text, AT + timedelta(minutes=minute))).fetchone()[0]
        for actor, event in [(f'chat:{sid}', 'own feature change'), ('owner', 'external feature change')]:
            store.connection.execute(
                'INSERT INTO cplane_feature_events(feature,event,actor,time) '
                'SELECT feature,%s,%s,%s FROM cplane_features WHERE id=%s',
                (event, actor, AT + timedelta(minutes=4), first['id']))
        for notice in [dict(event='workshop-decision', decision='raised', origin=sid, holder=999, status='open', text='Raised'),
                       dict(event='workshop-decision', decision='held', origin=999, holder=sid, status='owner', text='Held'),
                       dict(event='workshop-decision', decision='closed', origin=sid, holder=999, status='open', text='Old'),
                       dict(event='workshop-decision', decision='closed', origin=sid, holder=999, status='closed', text='Old')]:
            store.connection.execute('INSERT INTO cplane_notices(document) VALUES (%s)', (Jsonb(notice),))
    session = dict(id=sid, title='Synthetic', kind='project', project='FAC', feature=None)
    turn = dict(id=message, session=session)
    block = store.fresh_session_context(turn)
    assert 'Stored note' in block and 'Before' in block and 'Answer' in block
    assert 'Failed' in block and '(its turn failed)' in block
    assert 'Current' not in block and 'Invisible' not in block
    assert 'external feature change' in block and 'external slice change' in block
    assert 'own feature change' not in block and 'own slice change' not in block
    assert 'raised: chat:999: Raised' in block and 'held: owner: Held' in block
    assert 'closed: ' not in block and 'Other project' not in block
    for kind in ('orchestrator', 'secretary', 'legacy', 'manager'):
        session.update(kind=kind, project=None)
        assert 'Other project' in store.fresh_session_context(turn)
    session.update(kind='feature', project='FAC', feature=first['id'])
    assert 'Scoped feature' in store.fresh_session_context(turn)
    assert second['id'] not in store.fresh_session_context(turn)


def test_message_limit_counts_separators_and_stops_at_first_nonfitting():
    newest = ('owner', 'x' * 15920, 'done', AT)
    too_large = ('assistant', 'y' * 100, 'done', AT)
    older = ('owner', 'short', 'done', AT)
    assert chat_context.last_messages([newest, too_large, older]) == [
        'owner, 10 December 12:30: ' + 'x' * 15920]
    rows = [('owner', str(i), 'done', AT) for i in range(12)]
    assert [entry.rsplit(': ', 1)[1] for entry in chat_context.last_messages(rows)] == [str(i) for i in reversed(range(10))]


def test_shortened_changes_keep_earlier_count_and_count_items():
    session = dict(id=1, title='Chat', kind='project', project='FAC', feature=None)
    changes = [(AT + timedelta(minutes=i), 'F1a', 'e' * 160) for i in range(25)]
    slices = [slice_item(f'F1-{i}', 'FAC-F1', 'w' * 200, attention=attention('owner')) for i in range(50)]
    page = chat_context.state_page(session, [], slices, [], changes)
    assert len(page) <= 8000
    assert 'and 5 earlier' in page
    assert 'and 20 more' in page
    assert 'Waiting for the owner:' in page


def test_approved_merge_does_not_wait_for_owner():
    session = dict(id=1, title='Chat', kind='project', project='FAC', feature=None)
    approved = dict(kind='merge', body='Approval', since=AT.isoformat(), answer=None, approved=True)
    pending = dict(approved, approved=False)
    items = [slice_item('F1a', 'FAC-F1', 'Approved', attention=approved),
             slice_item('F1b', 'FAC-F1', 'Needs approval', attention=pending)]
    waiting = chat_context.state_page(session, [], items, [], []).split('Open work:')[0]
    assert 'F1a' not in waiting
    assert 'F1b: Needs approval (ready)' in waiting


@pytest.mark.parametrize('state', ['accepted', 'dropped'])
def test_finished_slice_never_waits(state):
    item = slice_item('old', None, 'Finished', state=state, attention=attention('owner'))
    assert not item['_waiting_for']
    assert chat_context.state_page(dict(id=1), [], [item], [], []) == EMPTY_PAGE


def test_all_projects_include_unfeatured_open_slices():
    from unittest.mock import Mock
    store = Mock()
    store.connection.execute.return_value.fetchone.return_value = None
    store.connection.execute.return_value.fetchall.return_value = []
    store.feature_list.return_value = []
    store.page_state.return_value = dict(slices=[
        dict(id='open', title='Unfeatured', feature_id=None, state='ready', attention=None, log=[]),
        dict(id='closed', title='Finished', feature_id=None, state='accepted', attention=attention('owner'), log=[])])
    store.notices.return_value = []
    for kind in ('orchestrator', 'secretary', 'legacy', 'manager'):
        page = chat_context.build(store, dict(id=1, title='All', kind=kind), 1)
        assert 'open: Unfeatured (ready)' in page
        assert 'closed:' not in page
    for kind in ('project', 'feature'):
        assert 'Unfeatured' not in chat_context.build(store, dict(id=1, title='Scoped', kind=kind), 1)


def test_finished_slice_ignored_even_with_precomputed_waiting():
    item = dict(id='old', title='Finished', state='accepted', _waiting_for='owner')
    assert chat_context.state_page(dict(id=1), [], [item], [], []) == EMPTY_PAGE


def test_empty_page_says_none_for_the_three_sections():
    assert chat_context.state_page(dict(id=1), [], [], [], []) == EMPTY_PAGE
    page = chat_context.state_page(dict(id=1), [], [], [], [])
    for heading in ('Waiting for an orchestrator:', 'Changed since the last session closed:', 'Parked:'):
        assert heading not in page


def test_open_decision_is_named_and_other_sections_say_none():
    decisions = [dict(decision='d1', origin=1, holder=2, status='open', text='Decide'),
                 dict(decision='d2', origin=1, holder=2, status='closed', text='Done')]
    page = chat_context.state_page(dict(id=1), [], [], decisions, [])
    assert page == ('Waiting for the owner:\nnone\n\nOpen decisions of this chat:\nd1: chat:2: Decide\n\n'
                    'Open work:\nnone')
    assert 'Decisions:' not in page.replace('Open decisions of this chat:', '')


def test_closed_decisions_alone_leave_none():
    decisions = [dict(decision='d', origin=1, holder=2, status='closed', text='Done')]
    assert 'Open decisions of this chat:\nnone' in chat_context.state_page(dict(id=1), [], [], decisions, [])


def test_section_cut_to_zero_says_more_not_none():
    parts = [['o' * 100] * 100, [], ['d' * 300] * 40, [], [], []]
    page = chat_context.shorten_page('', parts)
    assert len(page) <= 8000
    assert 'Open decisions of this chat:\nand 40 more' in page
    assert 'Open work:\nnone' in page
    assert 'Open decisions of this chat:\nnone' not in page


def test_introduction_says_which_state_is_right():
    sentence = ('Where the note or an old message differs from the state from the records, '
                'the state from the records is right.')
    assert 'Everything before the current message is finished. ' + sentence in chat_context.INTRO
