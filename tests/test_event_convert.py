"""Whole-state conversion preserves history and refuses partial migrations."""
import copy
from unittest.mock import Mock

import pytest

from cplane import events, state
from cplane.cli import main
from test_stores import pg_store  # shared disposable Postgres 17 fixture

AT = '2026-12-12T12:00:00+00:00'


def old(sentence):
    return dict(at=AT, actor='synthetic', event=sentence)


@pytest.fixture(params=['file', 'postgres'])
def history(request, make_state, slice_data):
    first = copy.deepcopy(slice_data)
    first['log'] = [
        events.entry('started', 'runner', AT),
        old('collect: still running'),
        old('question: Which one?'),
        dict(old('opaque typed sentence'), kind='command', data=dict(command='start')),
    ]
    second = dict(copy.deepcopy(slice_data), id='voice/W2', log=[
        old('collected turn: ' + 'a' * 32),
        old("cut by Codex's usage limit; resumes after 03:45"),
        old('Installed ' + 'b' * 40),
        old('Submitted 2 tickets: [12, 34]'),
        old('start'),
        old('unreadable: ' + 'æ' * 100),
        old('another unknown sentence'),
    ])
    path = make_state([first, second])
    if request.param == 'postgres':
        backend = request.getfixturevalue('pg_store')
        backend.import_file(path)
        path.unlink()
    return path


REPORT = (
    'attention: 1\n'
    'collect-running: 1\n'
    'collected-turn-run: 1\n'
    'command: 1\n'
    'installed-sha: 1\n'
    'tickets-submitted-list: 1\n'
    'usage-cut: 1\n'
    'unreadable: voice/W2 log[6]: unreadable: ' + 'æ' * 68 + '\n'
    'unreadable: voice/W2 log[7]: another unknown sentence\n'
    '9 untyped events; 2 unreadable\n'
)


def test_preview_and_refusal_report_every_unreadable_without_saving(history, monkeypatch, capsys):
    before = state.snapshot(history)
    save = Mock(wraps=state.save)
    monkeypatch.setattr(state, 'save', save)
    assert main(['events', 'convert', '--state', str(history)]) == 0
    preview = capsys.readouterr()
    assert preview.out == REPORT
    assert preview.err == ''
    assert state.snapshot(history) == before
    assert main(['--state', str(history), 'events', 'convert', '--apply']) == 1
    refused = capsys.readouterr()
    assert refused.out == REPORT
    assert refused.err == 'cplane: event conversion refused: 2 unreadable events\n'
    assert state.snapshot(history) == before
    save.assert_not_called()


def test_apply_preserves_all_other_fields_saves_once_under_lock_and_is_idempotent(history, monkeypatch, capsys):
    with state.locked(history):
        before = state.load(history)
        before['slices'][1]['log'] = before['slices'][1]['log'][:-2]
        state.save(history, before)
    expected = copy.deepcopy(before)
    for item in expected['slices']:
        for entry in item['log']:
            if 'kind' not in entry:
                kind, data = events.parse(entry['event'])
                entry.update(kind=kind, data=data)
    notices_before = state.store(history).notices()
    original_save = state.save

    def locked_save(path, data, notices=()):
        assert state._ACTIVE.get() is not None
        original_save(path, data, notices)

    save = Mock(side_effect=locked_save)
    monkeypatch.setattr(state, 'save', save)
    assert main(['--state', str(history), 'events', 'convert', '--apply']) == 0
    assert capsys.readouterr().out.endswith('7 untyped events; 0 unreadable\nconverted 7 events\n')
    save.assert_called_once()
    after = state.load(history)
    assert after == expected
    assert state.store(history).notices() == notices_before
    for old_item, new_item in zip(before['slices'], after['slices']):
        for old_entry, new_entry in zip(old_item['log'], new_item['log']):
            assert all(new_entry[key] == old_entry[key] for key in ('at', 'actor', 'event'))
            assert set(new_entry) == {'at', 'actor', 'event', 'kind', 'data'}
            if 'kind' in old_entry:
                assert new_entry == old_entry
    snapshot = state.snapshot(history)
    save.reset_mock()
    assert main(['events', 'convert', '--apply', '--state', str(history)]) == 0
    assert capsys.readouterr().out == '0 untyped events; 0 unreadable\nconverted 0 events\n'
    assert main(['events', 'convert', '--state', str(history)]) == 0
    assert capsys.readouterr().out == '0 untyped events; 0 unreadable\n'
    assert state.snapshot(history) == snapshot
    save.assert_not_called()


def test_convert_empty_state(make_state, monkeypatch, capsys):
    path = make_state([])
    save = Mock()
    monkeypatch.setattr(state, 'save', save)
    assert main(['--state', str(path), 'events', 'convert', '--apply']) == 0
    assert capsys.readouterr().out == '0 untyped events; 0 unreadable\nconverted 0 events\n'
    save.assert_not_called()
