from cplane.events import entry as event_entry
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
    item['log'].append(event_entry('merged', 'runner', runner.at, sha='c' * 40))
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
    goal = request['work']['goal']
    assert ('Check what this page can show of the change. Then open Home, Pipeline, one slice, Library, '
            'Evals and Settings, and confirm that each shows its content without an error. List every changed '
            'behaviour that no page can show as not checked; that list does not change the verdict. The verdict '
            'is "pass" when everything you could see is right, "fail" when a page shows something wrong, and '
            '"inconclusive" only when a page did not load or a tool failed. This check\'s own result and the '
            'open install step of these slices are not on the page yet; do not look for them.') in goal
    assert 'Check only what this page can show; name every other changed behaviour as not checked.' not in goal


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
    other['log'].append(event_entry('merged', 'runner', runner.at, sha='c' * 40))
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


def test_refused_request_expires_and_next_commit_starts(active, monkeypatch):
    from datetime import timedelta
    runner, store, _ = active
    runner.client.submit.side_effect = OSError('refused')
    install_check.run(runner)
    runner.instant += timedelta(hours=2)
    install_check.run(runner)
    saved = json.loads((runner.path.parent / 'install-check.json').read_text())
    assert saved['checked'] == 'b' * 40 and saved['current'] is None
    assert store.install_check_record.call_args.args[1]['body'] == 'could not start: OSError'
    monkeypatch.setenv('CPLANE_REVISION', 'd' * 40)
    runner.client.submit.side_effect = None
    install_check.run(runner)
    assert runner.client.submit.call_args.args[0]['base_commit'] == 'd' * 40


def test_comparison_failure_expires_with_notice(active):
    from datetime import timedelta
    runner, _, _ = active
    comparison = json.loads(runner.github.call.return_value)
    comparison['total_commits'] = 2
    runner.github.call.return_value = json.dumps(comparison)
    install_check.run(runner)
    runner.instant += timedelta(hours=2)
    install_check.run(runner)
    saved = json.loads((runner.path.parent / 'install-check.json').read_text())
    assert saved['checked'] == 'b' * 40
    assert install_check.state.save.call_args.args[2][0]['text'] == 'install check: could not start at bbbbbbb'


def test_success_clears_waiting(active):
    runner, _, _ = active
    runner.client.submit.side_effect = [OSError('refused'), 'run-1']
    install_check.run(runner)
    assert 'waiting' in json.loads((runner.path.parent / 'install-check.json').read_text())
    install_check.run(runner)
    assert 'waiting' not in json.loads((runner.path.parent / 'install-check.json').read_text())


def test_large_comparison_starts(active):
    runner, _, _ = active
    comparison = json.loads(runner.github.call.return_value)
    comparison['files'] = [{'filename': f'docs/{i}'} for i in range(300)]
    runner.github.call.return_value = json.dumps(comparison)
    install_check.run(runner)
    assert '(more files changed than GitHub lists)' in runner.client.submit.call_args.args[0]['work']['goal']


def test_superseded_unsubmitted_request_is_found_not_sent(active, monkeypatch):
    runner, _, _ = active
    runner.client.submit.side_effect = OSError('lost')
    install_check.run(runner)
    runner.client.submit.reset_mock(side_effect=True)
    runner.client.find.return_value = None
    monkeypatch.setenv('CPLANE_REVISION', 'd' * 40)
    install_check.run(runner)
    runner.client.find.assert_called_once_with('install-check-' + 'b' * 40)
    assert runner.client.submit.call_count == 1
    assert runner.client.submit.call_args.args[0]['base_commit'] == 'd' * 40


def test_failed_cancel_does_not_stop_new_check(active, monkeypatch):
    runner, _, _ = active
    install_check.run(runner)
    runner.client.get.return_value = {'status': 'running'}
    runner.client.cancel.side_effect = OSError('failed')
    monkeypatch.setenv('CPLANE_REVISION', 'd' * 40)
    install_check.run(runner)
    assert runner.client.submit.call_count == 2


def test_question_is_cancelled_after_record(active):
    runner, store, _ = active
    install_check.run(runner)
    runner.client.get.return_value = {'status': 'question'}
    runner.client.cancel.side_effect = lambda identity: assert_recorded(store)
    install_check.run(runner)
    runner.client.cancel.assert_called_once_with('run-1')


def assert_recorded(store):
    assert store.install_check_record.called


def test_old_state_without_waiting_is_read(active):
    runner, _, _ = active
    install_check.run(runner)
    assert runner.client.submit.call_count == 1


def test_superseded_lost_response_cancels_found_run(active, monkeypatch):
    runner, _, _ = active
    runner.client.submit.side_effect = OSError('lost')
    install_check.run(runner)
    runner.client.submit.reset_mock(side_effect=True)
    runner.client.find.return_value = 'old-run'
    runner.client.get.return_value = {'status': 'running'}
    monkeypatch.setenv('CPLANE_REVISION', 'd' * 40)
    install_check.run(runner)
    runner.client.cancel.assert_called_once_with('old-run')
    assert runner.client.submit.call_args.args[0]['base_commit'] == 'd' * 40


def test_result_replay_deduplicates_kind_and_data(active):
    runner, _, data = active
    item = data['slices'][0]
    item['log'].append(event_entry('install-check', 'runner', runner.at, verdict='fail', revision='bbbbbbb'))
    item['log'][-1]['event'] = 'Display wording can differ'
    install_check._record_result(runner, dict(slices=[item['id']]), 'b' * 40, 'fail', 'Report')
    assert len(item['log']) == 2
    install_check.state.save.assert_called_once_with(runner.path, data, [])

@pytest.mark.parametrize('filename', ['cplane/runner.py', 'docs/runner.md'])
def test_covered_install_is_recorded_once_and_unblocks_dependency(active, filename, monkeypatch):
    from cplane.eligibility import eligibility, satisfied
    runner, _, data = active
    item = data['slices'][0]
    item['state'] = 'in review'
    monkeypatch.setenv('CPLANE_INSTALL_REPOS', item['repo'])
    assert not satisfied(item)
    comparison = json.loads(runner.github.call.return_value)
    comparison['files'] = [{'filename': filename}]
    runner.github.call.return_value = json.dumps(comparison)
    install_check.run(runner)
    records = [e for e in item['log'] if e['kind'] == 'installed-sha']
    assert len(records) == 1 and records[0]['data']['sha'] == 'c' * 40
    assert satisfied(item)
    dependent = planner.new_slice('factory/dependent')
    dependent.update(repo='other/repo', state='ready', depends_on=[item['id']])
    assert eligibility(dependent, {'slices': [item, dependent]})['status'] == 'ready'
    install_check.run(runner)
    assert len([e for e in item['log'] if e['kind'] == 'installed-sha']) == 1
