"""Literal legacy sentences and typed fields for every slice event writer."""
import pytest

from cplane import events, state

AT = '2026-12-12T12:00:00+00:00'
SAMPLES = [
    ('started', {}, 'started'),
    ('resumed', {}, 'resumed'),
    ('finished', {}, 'finished'),
    ('checks', {'status': 'pending'}, 'checks: pending'),
    ('approval-checks', {'status': 'green'}, 'approval checks: green'),
    ('merged', {'sha': 'abc'}, 'merged: abc'),
    ('merged-outside', {'pr': 12}, 'PR #12 merged outside the runner'),
    ('opened-pr', {'pr': 12}, 'opened PR: 12'),
    ('review', {'verdict': 'pass'}, 'review: pass'),
    ('attention', {'attention_kind': 'question', 'first_line': 'What next?'}, 'question: What next?'),
    ('deferred', {'reason': 'session unavailable'}, 'deferred: session unavailable'),
    ('waiting', {'reason': 'usage_limit', 'until': None}, 'waiting: usage_limit until None'),
    ('collected-turn', {'active': 'slice', 'turn': 2}, 'collected turn: slice:2'),
    ('attempt-collected-turn', {'attempt': 3, 'active': 'slice', 'turn': 2}, 'attempt 3: collected turn: slice:2'),
    ('docs-graph', {'result': 'pass', 'sha': 'abc'}, 'docs-graph: pass at abc'),
    ('install-check', {'verdict': 'pass', 'revision': 'abcdef0'}, 'install check: pass at abcdef0'),
    ('state', {'target': 'ready'}, 'state: ready'),
    ('state-forced', {'target': 'planned', 'reason': 'Replan'}, 'state: planned (forced: Replan)'),
    ('skill-pack-failure', {}, 'skill pack failure'),
    ('review-cancelled', {'purpose': 'review-1'}, 'review: cancelled review-1 before the resume'),
    ('review-pass-recorded', {'reviewer': 'planner'}, 'review: pass recorded by planner'),
    ('merge-approved', {'slice_id': 'voice/W1', 'review_id': 7, 'login': 'owner', 'tip': 'abc'}, 'Approved merge for voice/W1 by GitHub review 7 from owner on abc'),
    ('restart-branch', {'branch': 'slice/voice-W1-attempt-2'}, 'restart: new branch slice/voice-W1-attempt-2; the old branch is behind main'),
    ('restart', {'reason': 'allowed files changed'}, 'restart: allowed files changed'),
    ('handover-open-pr', {}, 'handover with open PR: continuing review'),
    ('docs-graph-error', {'error': 'ValueError'}, 'docs-graph: could not run: ValueError'),
    ('review-kept', {'purpose': 'review-1', 'tip': 'abc'}, 'review: kept review-1 on abc (tests only)'),
    ('review-superseded', {'purpose': 'review-1', 'reviewed': 'abc', 'tip': 'def'}, 'review: superseded review-1 on abc by def'),
    ('review-retried', {}, 'review: missing, retried'),
    ('review-repair', {'repair': 2}, 'review: fix, repair 2 sent'),
    ('tickets-submitted', {'count': 3}, 'Submitted 3 tickets'),
    ('level', {'level': 'standard'}, 'level: standard'),
    ('restart-requested', {'session': 'run-1'}, 'restart requested: run-1'),
    ('install-requested', {'request': 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'}, 'install requested: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'),
    ('install-proposed', {'request': 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'}, 'install proposed: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'),
    ('install-finished', {'request': 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'}, 'install finished: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'),
    ('install-started', {'request': 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'}, 'install started: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'),
    ('installed', {'sha': 'abc'}, 'Installed abc. Node steps are done. End with kind handover.'),
    ('installed-by-hand', {'sha': 'abc'}, 'Installed abc. By hand.'),
    ('installed-by-hand-note', {'sha': 'abc', 'note': 'Done\nchecked'}, 'Installed abc. By hand: Done\nchecked'),
    ('hand-install-recorded', {}, 'hand install recorded'),
    ('install-check-not-needed', {'revision': 'abcdef0'}, 'install check: not needed at abcdef0 (no running code changed)'),
    ('place-before', {'slice_id': 'voice/W1', 'anchor': 'voice/W2'}, 'place voice/W1 before voice/W2'),
    ('place-after', {'slice_id': 'voice/W1', 'anchor': 'voice/W2'}, 'place voice/W1 after voice/W2'),
    ('pipeline-pause', {'feature': 'voice/F1'}, 'pipeline pause: voice/F1'),
    ('pipeline-unslot', {'feature': 'voice/F1'}, 'pipeline unslot: voice/F1'),
    ('pipeline-stage', {'source': 'building', 'target': 'acceptance', 'feature': 'voice/F1'}, 'stage building to acceptance: voice/F1'),
    ('pipeline-resume', {'feature': 'voice/F1'}, 'pipeline resume: voice/F1'),
    ('pipeline-start', {'feature': 'voice/F1'}, 'start: voice/F1'),
    ('slice-linked', {'corrects': 'voice/W2'}, 'slice link: corrects voice/W2'),
    ('cut-submitted', {'version': 'abc'}, 'cut-submit: skills abc'),
    ('contract-pr', {'pr': 12, 'head': 'abc'}, 'contract PR #12 head abc'),
    ('unknown-field-reported', {}, 'unknown field reported'),
    ('truncated', {'prefix': 'question: text', 'omitted': 800}, 'question: text … [800 characters omitted]'),
    ('command', {'command': 'add'}, 'add'),
]


def test_every_kind_has_a_sample():
    assert {kind for kind, _, _ in SAMPLES} == set(events.KINDS)


@pytest.mark.parametrize('kind,data,sentence', SAMPLES)
def test_legacy_sentence_round_trip_and_schema(kind, data, sentence, slice_data):
    result = events.entry(kind, 'runner', AT, **data)
    assert result == dict(at=AT, actor='runner', event=sentence, kind=kind, data=data)
    assert events.parse(sentence) == (kind, data)
    assert events.record(slice_data, kind, 'runner', AT, **data) == result
    state.validate(dict(version=1, slices=[slice_data]))


@pytest.mark.parametrize('kind,data', [
    ('unknown', {}), ('merged', {}), ('started', {'extra': 'x'}),
    ('merged', {'sha': 3}), ('opened-pr', {'pr': True}),
    ('opened-pr', {'pr': 1.0}), ('merged', {'sha': None}),
    ('waiting', {'reason': 'usage_limit', 'until': 12}),
])
def test_entry_refuses_invalid_data(kind, data):
    with pytest.raises(ValueError):
        events.entry(kind, 'runner', AT, **data)


def test_specific_forms_precede_generic_templates():
    assert events.parse('review: missing, retried') == ('review-retried', {})
    assert events.parse('state: planned (forced: Replan)') == (
        'state-forced', dict(target='planned', reason='Replan'))
    assert events.parse('restart: new branch abc; the old branch is behind main') == (
        'restart-branch', dict(branch='abc'))


def test_parse_preserves_empty_fields_and_multiline_text():
    assert events.parse('restart requested: ') == ('restart-requested', dict(session=''))
    assert events.parse('question: first\nsecond') == (
        'attention', dict(attention_kind='question', first_line='first\nsecond'))


def test_parse_only_returns_exact_renderings():
    sentence = 'opened PR: 012'
    kind, data = events.parse(sentence)
    assert kind != 'opened-pr'
    assert events.entry(kind, 'runner', AT, **data)['event'] == sentence


@pytest.mark.parametrize('kind,data', [
    ('attention', dict(attention_kind='question', first_line='x' * 1000)),
    ('merge-approved', dict(slice_id='voice/W1', review_id=7, login='owner', tip='a' * 1000)),
])
def test_runner_preserves_bounded_sentences_and_notices(kind, data, slice_data):
    from cplane.runner import Runner
    from cplane.text_bounds import LOG_LIMIT, cut_line
    runner = Runner.__new__(Runner)
    runner.at, runner.notices = AT, []
    sentence = cut_line(events.entry(kind, 'runner', AT, **data)['event'], LOG_LIMIT)
    runner.log(slice_data, kind, True, **data)
    result = slice_data['log'][-1]
    assert result['event'] == sentence
    assert result['kind'] == 'truncated'
    assert events.entry(result['kind'], 'runner', AT, **result['data']) == result
    assert events.parse(sentence) == (result['kind'], result['data'])
    assert runner.notices == [dict(at=AT, id=slice_data['id'],
                                   event=sentence.split(':')[0], text=sentence)]
    state.validate(dict(version=1, slices=[slice_data]))


def test_defer_deduplicates_an_untyped_legacy_event(slice_data):
    from cplane.runner import Runner
    runner = Runner.__new__(Runner)
    runner.at, runner.notices = AT, []
    old = dict(at=AT, actor='runner', event='deferred: session unavailable')
    slice_data['log'] = [old]
    runner.defer(slice_data, 'deferred', reason='session unavailable')
    assert slice_data['log'] == [old]
    runner.defer(slice_data, 'waiting', reason='usage_limit', until=None)
    result = slice_data['log'][-1]
    assert result == dict(at=AT, actor='runner', event='waiting: usage_limit until None',
                          kind='waiting', data=dict(reason='usage_limit', until=None))
    assert events.parse(result['event']) == ('waiting', result['data'])


def test_failed_record_does_not_append(slice_data):
    with pytest.raises(ValueError):
        events.record(slice_data, 'opened-pr', 'runner', AT, pr=True)
    assert slice_data['log'] == []


def test_parse_backtracks_past_delimiters_inside_text_fields():
    data = dict(prefix='question: … [12 characters omitted] more text', omitted=600)
    sentence = 'question: … [12 characters omitted] more text … [600 characters omitted]'
    assert events.entry('truncated', 'runner', AT, **data)['event'] == sentence
    assert events.parse(sentence) == ('truncated', data)
