import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cplane import install_check, planner


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv('CPLANE_REVISION', 'a' * 40)
    monkeypatch.setattr(install_check.state, 'postgres', lambda: True)
    store = Mock()
    monkeypatch.setattr(install_check.state, 'store', lambda path: store)
    item = planner.new_slice('factory/one')
    item.update(repo='TelesforoAleix/factory', title='Example')
    runner = SimpleNamespace(path=tmp_path / 'state.json', client=Mock(), github=Mock(),
                             instant=datetime(2026, 1, 1, tzinfo=UTC), at='2026-01-01T00:00:00+00:00')
    return runner, store, item


def test_first_start_records_installed_revision(setup):
    runner, _, _ = setup
    install_check.run(runner)
    assert json.loads((runner.path.parent / 'install-check.json').read_text()) == {
        'checked': 'a' * 40, 'current': None}
    runner.client.submit.assert_not_called()


def test_same_commit_does_not_submit(setup):
    runner, _, _ = setup
    install_check.run(runner)
    install_check.run(runner)
    runner.client.submit.assert_not_called()


def test_missing_revision_does_nothing(setup, monkeypatch):
    runner, _, _ = setup
    monkeypatch.delenv('CPLANE_REVISION')
    install_check.run(runner)
    assert not (runner.path.parent / 'install-check.json').exists()


def test_json_store_does_nothing(setup, monkeypatch):
    runner, _, _ = setup
    monkeypatch.setattr(install_check.state, 'postgres', lambda: False)
    install_check.run(runner)
    assert not (runner.path.parent / 'install-check.json').exists()


@pytest.fixture
def active(setup, monkeypatch):
    from contextlib import nullcontext
    runner, store, item = setup
    data = {'version': 1, 'slices': [item]}
    item['log'].append({'at': runner.at, 'actor': 'runner', 'event': 'merged: ' + 'c' * 40})
    monkeypatch.setattr(install_check.state, 'locked', lambda path: nullcontext())
    monkeypatch.setattr(install_check.state, 'load', lambda path: data)
    monkeypatch.setattr(install_check.state, 'save', Mock())
    runner.read_brief = Mock(return_value='A brief')
    runner.github.call.return_value = json.dumps({'status': 'ahead', 'total_commits': 1,
        'commits': [{'sha': 'c' * 40}], 'files': [{'filename': 'cplane/runner.py'}]})
    runner.client.submit.return_value = 'run-1'
    install_check.run(runner)
    monkeypatch.setenv('CPLANE_REVISION', 'b' * 40)
    return runner, store, data


def test_covered_slice_sends_pinned_request(active):
    from pathlib import Path

    from contracts import sender
    runner, _, _ = active
    install_check.run(runner)
    request = runner.client.submit.call_args.args[0]
    assert sender.check(Path('pins/run-api'), 'POST', '/v1/runs', request) == []
    assert request['role'] == 'inspect' and request['branch'] is None
    assert request['base_commit'] == 'b' * 40
    assert 'A brief' in request['work']['goal']


@pytest.mark.parametrize('verdict', ['pass', 'fail', 'inconclusive'])
def test_finished_verdict(active, verdict):
    runner, store, data = active
    install_check.run(runner)
    runner.client.get.return_value = {'status': 'done', 'final_message': {'kind': 'handover',
        'body': '```json\n' + json.dumps({'verdict': verdict}) + '\n```\nreport'}}
    install_check.run(runner)
    assert store.install_check_record.call_args.args[1]['verdict'] == verdict
    assert data['slices'][0]['log'][-1]['event'] == f'install check: {verdict} at bbbbbbb'
    saved = json.loads((runner.path.parent / 'install-check.json').read_text())
    assert saved == {'checked': 'b' * 40, 'current': None}


def test_two_slices_share_run(active):
    runner, _, data = active
    other = planner.new_slice('factory/two')
    other.update(repo='TelesforoAleix/factory', title='Other')
    other['log'].append({'at': runner.at, 'actor': 'runner', 'event': 'merged: ' + 'c' * 40})
    data['slices'].append(other)
    install_check.run(runner)
    assert runner.client.submit.call_count == 1
    saved = json.loads((runner.path.parent / 'install-check.json').read_text())
    assert set(saved['current']['slices']) == {'factory/one', 'factory/two'}


def test_rollback_records_revision_without_run(active):
    runner, _, _ = active
    runner.github.call.return_value = json.dumps({'status': 'behind'})
    install_check.run(runner)
    runner.client.submit.assert_not_called()
    assert json.loads((runner.path.parent / 'install-check.json').read_text())['checked'] == 'b' * 40


def test_documents_only_logs_without_run(active):
    runner, _, data = active
    comparison = json.loads(runner.github.call.return_value)
    comparison['files'] = [{'filename': 'docs/runner.md'}]
    runner.github.call.return_value = json.dumps(comparison)
    install_check.run(runner)
    runner.client.submit.assert_not_called()
    assert 'no running code changed' in data['slices'][0]['log'][-1]['event']


def test_new_install_cancels_old(active, monkeypatch):
    runner, _, _ = active
    install_check.run(runner)
    monkeypatch.setenv('CPLANE_REVISION', 'd' * 40)
    runner.client.get.return_value = {'status': 'running'}
    install_check.run(runner)
    runner.client.cancel.assert_called_once_with('run-1')
    assert runner.client.submit.call_count == 2


def test_lost_post_reuses_exact_request(active):
    runner, _, _ = active
    runner.client.submit.side_effect = [OSError('lost'), 'run-1']
    install_check.run(runner)
    install_check.run(runner)
    assert runner.client.submit.call_args_list[0] == runner.client.submit.call_args_list[1]


def test_failed_run_is_inconclusive(active):
    runner, store, _ = active
    install_check.run(runner)
    runner.client.get.return_value = {'status': 'failed', 'status_reason': 'error'}
    install_check.run(runner)
    result = store.install_check_record.call_args.args[1]
    assert result['verdict'] == 'inconclusive' and result['body'] == 'failed: error'


def test_timeout_cancels(active):
    from datetime import timedelta
    runner, store, _ = active
    install_check.run(runner)
    runner.instant += timedelta(hours=2)
    runner.client.get.return_value = {'status': 'running'}
    install_check.run(runner)
    runner.client.cancel.assert_called_once_with('run-1')
    assert store.install_check_record.call_args.args[1]['verdict'] == 'inconclusive'


def test_job_failure_is_best_effort(setup, capsys):
    runner, _, _ = setup
    runner.client = Mock()
    install_check.run(runner)
    runner.github.call.side_effect = ValueError('private detail')
    import os
    os.environ['CPLANE_REVISION'] = 'b' * 40
    install_check.run(runner)
    assert capsys.readouterr().err == 'cplane: install check failed: ValueError\n'


def test_failed_comparison_retries(active):
    runner, _, _ = active
    response = runner.github.call.return_value
    runner.github.call.side_effect = [OSError('unavailable'), response]
    install_check.run(runner)
    runner.client.submit.assert_not_called()
    install_check.run(runner)
    runner.client.submit.assert_called_once()


def test_job_failure_does_not_stop_pass(monkeypatch, capsys):
    from cplane import contract_drain, contract_updates
    from cplane.runner import Runner
    runner = Runner.__new__(Runner)
    runner.path = 'unused'
    runner._run_pass = Mock()
    monkeypatch.setattr(contract_updates, 'run', Mock())
    monkeypatch.setattr(contract_drain, 'findings', Mock())
    monkeypatch.setattr('cplane.runner.export_bot', Mock())
    monkeypatch.setattr(install_check, '_run', Mock(side_effect=RuntimeError('private')))
    runner.run()
    runner._run_pass.assert_called_once()
    assert capsys.readouterr().err == 'cplane: install check failed: RuntimeError\n'
