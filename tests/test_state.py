import copy
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from jsonschema import Draft202012Validator

from cplane import state
from cplane.cli import change_for, main


def test_schema_is_valid():
    Draft202012Validator.check_schema(state.SCHEMA)


def test_log_event_requires_kind_and_data(make_state, slice_data):
    from cplane.events import entry
    event = entry('merged', 'runner', '2026-12-12T00:00:00Z', sha='abc')
    slice_data['log'] = [event]
    assert state.load(make_state())['slices'][0]['log'] == [event]
    for field in ('kind', 'data'):
        slice_data['log'] = [{k: v for k, v in event.items() if k != field}]
        with pytest.raises(state.StateError, match='invalid state'):
            state.load(make_state())


@pytest.mark.parametrize('field,value', [
    ('kind', 'Merged'), ('kind', ''), ('kind', 'a' * 41),
    ('data', []), ('data', {'nested': {}}), ('data', {'float': 1.5}),
    ('extra', True),
])
def test_log_event_kind_and_data_are_checked(make_state, slice_data, field, value):
    slice_data['log'] = [{'at': '2026-12-12T00:00:00Z', 'actor': 'runner',
                          'event': 'merged: abc', 'kind': 'merged', 'data': {'sha': 'abc'}, field: value}]
    with pytest.raises(state.StateError, match='invalid state'):
        state.load(make_state())


@pytest.mark.parametrize("field,value", [
    ("state", "unknown"), ("paused", 1), ("slot", "2026-10-15T12:00:00"),
    ("slot", "bad"), ("id", "bad"), ("executor", {"tool": "other", "model": "x"}),
    ("session", {"tool": "codex"}), ("pr", "1"), ("stop_before_merge", "yes"),
    ("depends_on", "other/W1"), ("attention", {"kind": "other"}), ("log", [{}]),
])
def test_schema_failure_keeps_bytes(make_state, field, value):
    path = make_state()
    before = path.read_bytes()
    def break_schema(item, data, at):
        item[field] = value
        return "notice", None
    with pytest.raises(state.StateError, match="invalid state"):
        state.update(path, "voice/W1", "test", "owner", break_schema)
    assert path.read_bytes() == before
    assert not Path(str(path) + ".outbox.jsonl").exists()


def test_duplicate_ids(make_state, slice_data):
    path = make_state([slice_data, copy.deepcopy(slice_data)])
    with pytest.raises(state.StateError, match="unique"):
        state.load(path)


def test_invalid_input_refused(make_state, capsys):
    path = make_state()
    path.write_text('{"version": 2, "slices": []}')
    before = path.read_bytes()
    assert main(["--state", str(path), "pause", "voice/W1"]) == 1
    assert path.read_bytes() == before
    assert len(capsys.readouterr().err.splitlines()) == 1




def test_mode_preserved(make_state):
    path = make_state()
    path.chmod(0o600)
    state.update(path, "voice/W1", "pause", "owner", change_for("pause"))
    assert path.stat().st_mode & 0o777 == 0o600




def test_outbox_append(make_state):
    path = make_state()
    for command in ("slot", "start"):
        state.update(path, "voice/W1", command, "owner", change_for(command, "2099-10-19T03:00:00+02:00"))
    lines = Path(str(path) + ".outbox.jsonl").read_text().splitlines()
    assert [json.loads(line)["event"] for line in lines] == ["slot", "start"]


def test_version_one_attention_without_review_still_validates(make_state, slice_data):
    from conftest import attention
    slice_data['attention'] = attention('merge')
    path = make_state()
    assert state.load(path) == dict(version=1, slices=[slice_data])


@pytest.mark.parametrize('review', [
    None, 'approved', {},
    {'verdict': 'OK', 'at': '2026-10-19T12:00:00+02:00'},
    {'verdict': 1, 'at': '2026-10-19T12:00:00+02:00', 'actor': 'planner'},
    {'verdict': 'OK', 'at': '2026-10-19T12:00:00', 'actor': 'planner'},
    {'verdict': 'OK', 'at': 'bad', 'actor': 'planner'},
    {'verdict': 'OK', 'at': '2026-10-19T12:00:00+02:00', 'actor': None},
    {'verdict': 'OK', 'at': '2026-10-19T12:00:00+02:00', 'actor': 'planner', 'extra': True},
])
def test_malformed_review_rejected(make_state, slice_data, review):
    from conftest import attention
    slice_data['attention'] = dict(attention('merge'), review=review)
    with pytest.raises(state.StateError, match='invalid state'):
        state.load(make_state())


def test_slice_final_is_optional_and_validated(make_state, slice_data):
    from cplane import state
    path = make_state()
    assert 'final' not in state.load(path)['slices'][0]
    slice_data['final'] = {'kind': 'handover', 'body': 'done', 'at': '2026-01-01T00:00:00Z'}
    state.save(path, {'version': 1, 'slices': [slice_data]})
    assert state.load(path)['slices'][0]['final'] == slice_data['final']


@pytest.mark.parametrize('brief_id, file_brief', [('FAC-F1-S2', None), ('FAC-F1-S1', 'file.md')])
def test_stored_brief_identity_is_unambiguous(slice_data, brief_id, file_brief):
    slice_data.update(id='FAC-F1-S1', brief_id=brief_id, brief=file_brief)
    with pytest.raises(state.StateError, match='stored brief'):
        state.validate(dict(version=1, slices=[slice_data]))


@pytest.mark.parametrize('source', ['variable', 'file', 'both', 'empty', 'missing', 'unset'])
def test_database_url_settings(tmp_path, monkeypatch, source):
    monkeypatch.delenv('CPLANE_DATABASE_URL', raising=False)
    monkeypatch.delenv('CPLANE_DATABASE_URL_FILE', raising=False)
    secret = 'postgresql://synthetic:private@example.invalid/test'
    path = tmp_path / 'database-url'
    path.write_text(' \n' + secret + '\n ' if source != 'empty' else ' \n')
    if source in ('variable', 'both'):
        monkeypatch.setenv('CPLANE_DATABASE_URL', secret)
    if source in ('file', 'both', 'empty', 'missing'):
        monkeypatch.setenv('CPLANE_DATABASE_URL_FILE', str(path))
    if source == 'missing':
        path.unlink()
    if source in ('both', 'empty', 'missing'):
        for resolve in (state.database_url, state.postgres):
            with pytest.raises(state.StateError) as error:
                resolve()
            assert secret not in str(error.value)
            assert str(path) not in str(error.value)
    else:
        assert state.database_url() == (None if source == 'unset' else secret)
        assert state.postgres() == (source != 'unset')


def test_store_uses_file_url(tmp_path, monkeypatch, synthetic_store):
    from unittest.mock import Mock
    path = tmp_path / 'url'
    path.write_text(' postgresql://synthetic \n')
    monkeypatch.delenv('CPLANE_DATABASE_URL', raising=False)
    monkeypatch.setenv('CPLANE_DATABASE_URL_FILE', str(path))
    factory = Mock()
    monkeypatch.setattr('cplane.stores.PostgresStore', factory)
    synthetic_store(None)
    factory.assert_called_once_with('postgresql://synthetic')
