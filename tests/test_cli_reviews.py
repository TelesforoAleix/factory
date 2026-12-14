# ruff: noqa: F811 - shared pytest fixtures
"""PR reviews use read runs; in the whole-slice flow only a pass on the current tip merges."""
import json
from datetime import timedelta
from pathlib import Path

import pytest
from test_stores import pg_store  # noqa: F401 - shared pytest fixture
from test_run_api_runner import NOW, PLAN, block, current, edit, item, pr_reply, setup  # noqa: F401

from cplane.cli import main

PASS = {'verdict': 'pass', 'title': 'Reviewed', 'body': 'Passed'}
NEW_TIP, NEXT_TIP = 'd' * 40, 'e' * 40


def test_review_records_verdict_and_retains_owner_gate(setup):
    r, api, gh = setup
    edit(r, lambda s: s.update(stop_before_merge=True))
    r.run()
    api.finish(current(r), 'done', 'handover', pr_reply())
    r.run()
    review = r.jobs['voice/W1']['requests']['review-1']['run_id']
    api.finish(review, body=block(PASS, 'Following prose.'))
    gh.checks.return_value = ('green', '')
    r.run()
    assert r.jobs['voice/W1']['review_verdict'] == 'pass'
    assert item(r)['attention']['kind'] == 'merge'
    gh.merge.assert_not_called()
    edit(r, lambda s: s['attention'].update(approved=True))
    r.run()
    gh.merge.assert_called_once()


def opened(setup, verdict_body, checks='green'):
    """Deliver the slice, finish review-1 with the given body, and run one pass."""
    r, api, gh = setup
    r.run()
    slice_run = current(r)
    api.finish(slice_run, 'done', 'handover', pr_reply())
    r.run()
    api.finish(r.jobs['voice/W1']['requests']['review-1']['run_id'], body=verdict_body)
    gh.checks.return_value = (checks, '')
    r.run()
    return r, api, gh, slice_run


def messages(api, run_id):
    return [body['text'] for (key, _), body in api.messages.items() if key == run_id]


def deliver_tip(r, api, gh, slice_run, tip):
    gh.branch_tip.return_value = tip
    gh.merge_info.return_value = {'state': 'OPEN', 'headRefOid': tip}
    api.finish(slice_run, 'done', 'handover', pr_reply())
    r.run()


def events(r):
    return [log['event'] for log in item(r)['log']]


def test_fix_sends_one_repair_then_new_tip_review_pass_merges(setup):
    r, api, gh, slice_run = opened(setup, block(dict(verdict='fix', **PLAN)))
    gh.merge.assert_not_called()
    job = r.jobs['voice/W1']
    assert job['review_verdict'] == 'fix' and job['review_repairs'] == 1
    assert 'review: fix, repair 1 sent' in events(r)
    [text] = messages(api, slice_run)
    assert text.startswith('The PR review asked for fixes on this branch.')
    for part in ('Ticket 1: Change 1', 'Ticket 2: Change 2', 'tests/test_contract.py'):
        assert part in text
    r.run()
    assert len(messages(api, slice_run)) == 1
    deliver_tip(r, api, gh, slice_run, NEW_TIP)
    job = r.jobs['voice/W1']
    assert job['requests']['review-2']['request']['base_commit'] == NEW_TIP
    assert 'review_verdict' not in job
    gh.merge.assert_not_called()
    api.finish(job['requests']['review-2']['run_id'], body=block(PASS))
    r.run()
    gh.merge.assert_called_once_with('example/repo', 12, expected=NEW_TIP)


def test_fix_with_a_format_error_reaches_the_executor(setup):
    ticket = dict(files=['docs/claims.json'], change='Move the range', check='pytest')
    r, api, gh, slice_run = opened(setup, block(dict(verdict='fix', tickets=[ticket], test_files=[])))
    assert r.jobs['voice/W1']['review_verdict'] == 'fix'
    assert 'review: fix, repair 1 sent' in events(r)
    [text] = messages(api, slice_run)
    assert 'Move the range' in text


def second_fix(setup):
    r, api, gh, slice_run = opened(setup, block(dict(verdict='fix', **PLAN)))
    deliver_tip(r, api, gh, slice_run, NEW_TIP)
    api.finish(r.jobs['voice/W1']['requests']['review-2']['run_id'],
               body=block(dict(verdict='fix', **PLAN)))
    r.run()
    return r, api, gh, slice_run


def test_second_fix_escalates_and_an_answer_sends_one_more_repair(setup):
    r, api, gh, slice_run = second_fix(setup)
    attention = item(r)['attention']
    assert attention['kind'] == 'escalation'
    assert attention['body'].startswith('Review still asks for fixes after one repair')
    assert 'Ticket 1: Change 1' in attention['body']
    assert len(messages(api, slice_run)) == 1
    gh.merge.assert_not_called()
    r.run()
    assert len(messages(api, slice_run)) == 1
    edit(r, lambda s: s['attention'].update(answer='Use the shared helper instead.'))
    r.run()
    assert messages(api, slice_run)[-1] == 'Use the shared helper instead.'
    assert len(messages(api, slice_run)) == 2 and item(r)['attention'] is None
    deliver_tip(r, api, gh, slice_run, NEXT_TIP)
    review = r.jobs['voice/W1']['requests']['review-3']
    assert review['request']['base_commit'] == NEXT_TIP
    api.finish(review['run_id'], body=block(dict(verdict='fix', **PLAN)))
    r.run()
    assert item(r)['attention']['body'].startswith('Review still asks for fixes after one repair')
    assert len(messages(api, slice_run)) == 2
    gh.merge.assert_not_called()


def test_missing_review_is_retried_once_then_escalates(setup):
    r, api, gh, slice_run = opened(setup, 'Malformed verdict')
    job = r.jobs['voice/W1']
    assert 'review: missing' in events(r) and 'review: missing, retried' in events(r)
    assert job['review_retries'] == {'tip': 'b' * 40, 'count': 1, 'first': 0}
    assert job['requests']['review-2']['request']['base_commit'] == 'b' * 40
    assert 'review_verdict' not in job
    gh.merge.assert_not_called()
    api.finish(job['requests']['review-2']['run_id'], body='Still malformed')
    r.run()
    attention = item(r)['attention']
    assert attention['kind'] == 'escalation' and attention['body'].startswith('Review missing twice')
    assert 'review-3' not in r.jobs['voice/W1']['requests']
    r.run()
    gh.merge.assert_not_called()
    assert messages(api, slice_run) == []


def test_missing_twice_says_how_it_ended(setup):
    r, api, gh, _ = opened(setup, 'Malformed verdict')
    api.finish(r.jobs['voice/W1']['requests']['review-2']['run_id'], body='Still malformed')
    r.run()
    body = item(r)['attention']['body']
    assert body.startswith('Review missing twice on ' + 'b' * 40 + ': it ended after 0 seconds without a verdict. `cplane review ')
    assert body.endswith("Check the reviewer's login on the node.")


def test_missing_twice_after_a_time_out_names_minutes(setup):
    from datetime import timedelta
    from test_run_api_runner import NOW
    r, api, gh, _ = opened(setup, 'Malformed verdict')
    r.clock = lambda: NOW + timedelta(minutes=30)
    r.run()
    body = item(r)['attention']['body']
    assert body.startswith('Review missing twice on ' + 'b' * 40 + ': it ran out of time after 30 minutes. `cplane review ')
    assert "login" not in body


def test_tests_only_repair_after_fix_starts_new_review(setup):
    r, api, gh, slice_run = opened(setup, block(dict(verdict='fix', **PLAN)))
    gh.compare_files.return_value = [{'filename': 'tests/test_extra.py', 'status': 'modified'}]
    deliver_tip(r, api, gh, slice_run, NEW_TIP)
    job = r.jobs['voice/W1']
    assert job['requests']['review-2']['request']['base_commit'] == NEW_TIP
    assert 'review_verdict' not in job
    assert item(r)['attention'] is None
    api.finish(job['requests']['review-2']['run_id'], body=block(PASS))
    r.run()
    gh.merge.assert_called_once_with('example/repo', 12, expected=NEW_TIP)


def test_tests_only_move_after_pass_merges_without_new_review(setup):
    r, _, gh, _ = opened(setup, block(PASS), checks='pending')
    gh.compare_files.return_value = [{'filename': 'tests/test_extra.py', 'status': 'modified'}]
    gh.branch_tip.return_value = NEW_TIP
    gh.merge_info.return_value = {'state': 'OPEN', 'headRefOid': NEW_TIP}
    gh.checks.return_value = ('green', '')
    r.run()
    assert 'review-2' not in r.jobs['voice/W1']['requests']
    gh.merge.assert_called_once_with('example/repo', 12, expected=NEW_TIP)


def not_resumable(setup):
    r, api, gh, slice_run = opened(setup, block(dict(verdict='fix', **PLAN)), checks='pending')
    api.records[slice_run]['resumable'] = False
    gh.checks.return_value = ('green', '')
    r.run()
    return r, api, gh, slice_run


ESCALATIONS = {
    'fix-again': (second_fix, 'Review still asks for fixes after one repair'),
    'missing-twice': (None, 'Review missing twice'),
    'not-resumable': (not_resumable, 'Review asks for fixes; the slice run is not resumable'),
}


def escalate(setup, case):
    make, prefix = ESCALATIONS[case]
    if make is None:
        r, api, gh, _ = opened(setup, 'Malformed verdict')
        api.finish(r.jobs['voice/W1']['requests']['review-2']['run_id'], body='Malformed')
        r.run()
    else:
        r, api, gh, _ = make(setup)
    assert item(r)['attention']['body'].startswith(prefix)
    gh.merge.assert_not_called()
    return r, api, gh


@pytest.mark.parametrize('case', ESCALATIONS)
def test_orchestrator_pass_on_review_escalation_merges(setup, case):
    r, _, gh = escalate(setup, case)
    assert main(['--state', str(r.path), '--actor', 'planner', 'review', 'voice/W1', 'fix it']) == 1
    assert main(['--state', str(r.path), '--actor', 'planner', 'review', 'voice/W1', 'pass']) == 0
    assert item(r)['attention']['review']['verdict'] == 'pass'
    r.run()
    job = r.jobs['voice/W1']
    assert job['review_override']['actor'] == 'planner'
    assert 'review: pass recorded by planner' in events(r)
    r.run()
    gh.merge.assert_called_once()
    assert item(r)['attention'] is None


@pytest.mark.parametrize('case', ESCALATIONS)
def test_orchestrator_pass_on_guard_slice_still_needs_owner_approval(setup, case):
    r, _, gh = escalate(setup, case)
    gh.changes.return_value = (4, ['compose.yaml'])
    assert main(['--state', str(r.path), 'review', 'voice/W1', 'pass']) == 0
    r.run()
    r.run()
    assert item(r)['attention']['kind'] == 'merge'
    gh.merge.assert_not_called()
    gh.owner_approval.return_value = 3
    r.run()
    gh.merge.assert_called_once()


def test_override_is_dropped_when_the_tip_moves(setup):
    r, _, gh = escalate(setup, 'missing-twice')
    assert main(['--state', str(r.path), 'review', 'voice/W1', 'pass']) == 0
    gh.checks.return_value = ('pending', '')
    r.run()
    assert 'review_override' in r.jobs['voice/W1']
    gh.compare_files.return_value = [{'filename': 'cplane/runner.py', 'status': 'modified'}]
    gh.branch_tip.return_value = NEW_TIP
    gh.merge_info.return_value = {'state': 'OPEN', 'headRefOid': NEW_TIP}
    r.run()
    assert 'review_override' not in r.jobs['voice/W1']


def test_review_without_review_or_merge_attention_is_refused(setup):
    r = setup[0]
    assert main(['--state', str(r.path), 'review', 'voice/W1', 'pass']) == 1


@pytest.mark.parametrize('verdict', ['fix', 'missing'])
def test_job_without_counters_counts_as_zero(setup, verdict):
    body = block(dict(verdict='fix', **PLAN)) if verdict == 'fix' else 'Malformed verdict'
    r, api, gh, slice_run = opened(setup, body, checks='pending')
    job_file = Path(r.jobs['voice/W1']['run']) / 'job.json'
    saved = json.loads(job_file.read_text())
    assert saved['review_verdict'] == verdict
    for key in ('review_repairs', 'review_retries', 'review_test_files'):
        saved.pop(key, None)
    job_file.write_text(json.dumps(saved))
    gh.checks.return_value = ('green', '')
    r.run()
    gh.merge.assert_not_called()
    assert item(r)['attention'] is None
    if verdict == 'fix':
        assert r.jobs['voice/W1']['review_repairs'] == 1
        [text] = messages(api, slice_run)
        assert 'Ticket 1: Change 1' in text and 'Test files' not in text
    else:
        assert r.jobs['voice/W1']['review_retries']['count'] == 1
        assert 'review-2' in r.jobs['voice/W1']['requests']


def late_review(setup, body=None, status='done'):
    r, api, gh = setup
    r.run()
    slice_run = current(r)
    api.finish(slice_run, 'done', 'handover', pr_reply())
    r.run()
    review = r.jobs['voice/W1']['requests']['review-1']['run_id']
    if body is not None:
        api.finish(review, status, 'handover', body)
    gh.checks.return_value = ('green', '')
    return r, api, gh, slice_run, review


@pytest.mark.parametrize('status', ['done', 'waiting'])
@pytest.mark.parametrize('verdict', ['pass', 'fix'])
def test_finished_review_after_deadline_counts(setup, status, verdict):
    body = block(PASS if verdict == 'pass' else dict(verdict='fix', **PLAN))
    r, api, gh, slice_run, review = late_review(setup, body, status)
    if status == 'waiting':
        api.records[review]['status_reason'] = 'client_step'
    r.clock = lambda: NOW + timedelta(minutes=31)
    r.run()
    job = r.jobs['voice/W1']
    assert job['review_verdict'] == verdict
    assert 'review-2' not in job['requests']
    assert item(r)['attention'] is None
    if verdict == 'pass':
        gh.merge.assert_called_once()
        assert messages(api, slice_run)[0].startswith('merged as ')
    else:
        gh.merge.assert_not_called()
        assert 'Ticket 1: Change 1' in messages(api, slice_run)[0]


@pytest.mark.parametrize('override,seconds', [(None, 1800), ('60', 60)])
def test_running_review_deadline_cancels_and_retries(setup, monkeypatch, override, seconds):
    monkeypatch.delenv('CPLANE_REVIEW_TIMEOUT_SECONDS', raising=False)
    if override is not None:
        monkeypatch.setenv('CPLANE_REVIEW_TIMEOUT_SECONDS', override)
    r, api, gh, _, review = late_review(setup)
    r.clock = lambda: NOW + timedelta(seconds=seconds - 1)
    r.run()
    assert review not in api.cancels
    r.clock = lambda: NOW + timedelta(seconds=seconds)
    r.run()
    assert review in api.cancels
    assert 'review-2' in r.jobs['voice/W1']['requests']
    assert 'review: missing, retried' in events(r)
    assert item(r)['attention'] is None
    gh.merge.assert_not_called()

@pytest.mark.parametrize(('executor', 'expected'), [
    ({'harness': 'codex'}, 'claude'),
    ({'harness': 'claude'}, 'codex'),
    (None, None),
    ({}, None),
])
def test_review_uses_other_builder_vendor_and_validates_request(setup, executor, expected):
    import jsonschema

    r, api, _ = setup
    r.run()
    run = current(r)
    api.finish(run, body=pr_reply(), executor=executor)
    r.run()
    request = r.jobs['voice/W1']['requests']['review-1']['request']
    assert request.get('harness') == expected
    if expected is None:
        assert 'harness' not in request
    schema = json.loads(Path('pins/run-api/schema.json').read_text())
    request_schema = schema['paths']['/v1/runs']['post']['requestBody']['content']['application/json']['schema']
    jsonschema.validate(request, {**schema, **request_schema})


def test_repair_review_uses_original_builder_vendor(setup):
    r, api, gh = setup
    r.run()
    run = current(r)
    api.finish(run, body=pr_reply(), executor={'harness': 'claude'})
    r.run()
    job = r.jobs['voice/W1']
    assert job['requests']['review-1']['request']['harness'] == 'codex'
    api.finish(job['requests']['review-1']['run_id'], body=block(dict(verdict='fix', **PLAN)))
    r.run()
    deliver_tip(r, api, gh, run, NEW_TIP)
    assert r.jobs['voice/W1']['requests']['review-2']['request']['harness'] == 'codex'


def test_review_without_slice_record_leaves_harness_unspecified(setup):
    r, api, _ = setup
    r.run()
    run = current(r)
    api.finish(run, body=pr_reply())
    r.run()
    job = r.jobs['voice/W1']
    job['requests']['slice']['record'] = None
    r.launch_review(item(r), job, record_only=True)
    assert 'harness' not in job['requests']['review-2']['request']


def test_reviewer_harness_is_recorded_with_review_outcome(setup, pg_store):
    r, api, _ = setup
    pg_store.import_file(r.path)
    r.run()
    slice_run = current(r)
    api.finish(slice_run, body=pr_reply(), executor={'harness': 'codex'})
    r.run()
    review = r.jobs['voice/W1']['requests']['review-1']
    assert review['request']['harness'] == 'claude'
    api.finish(review['run_id'], body=block(PASS), executor={'harness': 'claude'})
    r.run()

    records = pg_store.run_record_list(slice_id='voice/W1')
    review_record, = [record for record in records if record['role'] == 'review']
    assert review_record['tool'] == 'claude'
    assert review_record['verdict'] == 'pass'
