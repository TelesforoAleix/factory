"""Literal legacy sentences and typed fields for every slice event writer."""
import pytest

from cplane import events, state
from test_stores import pg_store

AT = '2026-12-12T12:00:00+00:00'
SAMPLES = [
    ('github-wait', {'error': 'failed'}, 'GitHub wait: failed'),
    ('github-wait-expired', {'error': 'failed'}, 'GitHub wait expired: failed'),
    ('platform-restart', {'reason': 'sandbox_error', 'attempt': 2}, 'platform restart attempt 2: sandbox_error'),
    ('pr-merged-recorded', {'pr': 12, 'sha': 'abc'}, 'PR #12 merged: abc'),
    ('started', {}, 'started'),
    ('resumed', {}, 'resumed'),
    ('finished', {}, 'finished'),
    ('checks-rerun', {'tip': 'abc'}, 'checks rerun: abc'),
    ('check-repair', {'repair': 1, 'failing': 'test'}, 'check repair 1: test'),
    ('checks', {'status': 'pending'}, 'checks: pending'),
    ('approval-checks', {'status': 'green'}, 'approval checks: green'),
    ('merged', {'sha': 'abc'}, 'merged: abc'),
    ('merged-outside', {'pr': 12}, 'PR #12 merged outside the runner'),
    ('opened-pr', {'pr': 12}, 'opened PR: 12'),
    ('review', {'verdict': 'pass'}, 'review: pass'),
    ('attention', {'attention_kind': 'question', 'first_line': 'What next?'}, 'question: What next?'),
    ('attention-closed', {'attention_kind': 'question', 'body': 'full', 'answer': None, 'approved': False, 'reason': 'cleared'}, 'attention closed: cleared'),
    ('installed-sha', {'sha': 'abc'}, 'Installed abc'),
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
    ('command', {'command': 'add'}, 'add'),
]


def test_every_kind_has_a_sample():
    assert {kind for kind, _, _ in SAMPLES} == set(events.KINDS)


@pytest.mark.parametrize('kind,data,sentence', SAMPLES)
def test_legacy_sentence_round_trip_and_schema(kind, data, sentence, slice_data):
    result = events.entry(kind, 'runner', AT, **data)
    assert result == dict(at=AT, actor='runner', event=sentence, kind=kind, data=data)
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
    assert result['kind'] == kind
    assert events.entry(result['kind'], 'runner', AT, **result['data']) == result
    assert runner.notices == [dict(at=AT, id=slice_data['id'],
                                   event=sentence.split(':')[0], text=sentence)]
    state.validate(dict(version=1, slices=[slice_data]))


def test_defer_deduplicates_kind_and_data(slice_data):
    from cplane.runner import Runner
    runner = Runner.__new__(Runner)
    runner.at, runner.notices = AT, []
    old = events.entry('deferred', 'runner', AT, reason='session unavailable')
    old['event'] = 'Display wording can differ'
    slice_data['log'] = [old]
    runner.defer(slice_data, 'deferred', reason='session unavailable')
    assert slice_data['log'] == [old]
    runner.defer(slice_data, 'waiting', reason='usage_limit', until=None)
    result = slice_data['log'][-1]
    assert result == dict(at=AT, actor='runner', event='waiting: usage_limit until None',
                          kind='waiting', data=dict(reason='usage_limit', until=None))


def test_failed_record_does_not_append(slice_data):
    with pytest.raises(ValueError):
        events.record(slice_data, 'opened-pr', 'runner', AT, pr=True)
    assert slice_data['log'] == []


LEGACY_SAMPLES = [
    ('truncated', {'prefix': 'question: text', 'omitted': 800}, 'question: text … [800 characters omitted]'),
    ('collect-running', {}, 'collect: still running'),
    ('collected-turn-run', {'run': 'ab12' * 8}, 'collected turn: ' + 'ab12' * 8),
    ('usage-cut', {'resumes_after': '03:45'}, "cut by Codex's usage limit; resumes after 03:45"),
    ('installed-sha', {'sha': 'ab12' * 10}, 'Installed ' + 'ab12' * 10),
    ('tickets-submitted-list', {'count': 2, 'ids': '[12, 34]'}, 'Submitted 2 tickets: [12, 34]'),
]


def test_every_legacy_kind_has_a_sample():
    assert {kind for kind, _, _ in LEGACY_SAMPLES} == set(events.LEGACY_KINDS)


@pytest.mark.parametrize('kind,data,sentence', LEGACY_SAMPLES)
def test_old_forms_are_read_only_and_round_trip(kind, data, sentence):
    assert events.LEGACY_KINDS[kind][0].format(**data) == sentence
    if kind == 'installed-sha':
        assert events.entry(kind, 'runner', AT, **data)['event'] == sentence
    else:
        with pytest.raises(ValueError, match='legacy event kind'):
            events.entry(kind, 'runner', AT, **data)


def test_bare_command_catalogue_covers_every_writer():
    """New dynamic writer sites must say where their possible names come from."""
    import ast
    from pathlib import Path
    from cplane import cli, orders

    root = Path(__file__).resolve().parents[1]
    seen = set()
    dynamic = set()
    for folder in ('cplane', 'factory_ui'):
        for path in sorted((root / folder).rglob('*.py')):
            relative = path.relative_to(root).as_posix()
            if relative in ('cplane/events.py', 'cplane/state.py'):
                continue  # catalogue and shared validated dispatch, not producers
            tree = ast.parse(path.read_text())
            parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
            for call in ast.walk(tree):
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                    continue
                owner, method = ast.unparse(call.func.value), call.func.attr
                keywords = {kw.arg: kw.value for kw in call.keywords}
                if owner == 'events' and method in ('entry', 'record'):
                    offset = int(method == 'record')
                    if not (isinstance(call.args[offset], ast.Constant)
                            and call.args[offset].value == 'command'):
                        continue
                    command = keywords['command']
                elif owner == 'state' and method in ('update', 'update_locked'):
                    kind = keywords.get('kind')
                    if kind is not None and not (isinstance(kind, ast.Constant) and kind.value == 'command'):
                        # CLI chooses command or state in its planner branch.
                        if not (relative == 'cplane/cli.py' and ast.unparse(kind) == 'kind'):
                            continue
                    command = call.args[2]
                else:
                    continue
                if isinstance(command, ast.Constant):
                    seen.add(command.value)
                    continue
                expression = ast.unparse(command)
                dynamic.add((relative, expression))
                if relative == 'cplane/cli.py' and expression == 'args.command':
                    # The final CLI fallback dispatches COMMANDS; the planner
                    # branch names its own commands in the enclosing condition.
                    seen.update(cli.COMMANDS)
                    parent = parents[call]
                    while parent is not None:
                        if (isinstance(parent, ast.If) and isinstance(parent.test, ast.Compare)
                                and ast.unparse(parent.test.left) == expression
                                and isinstance(parent.test.ops[0], ast.In)):
                            seen.update(set(ast.literal_eval(parent.test.comparators[0])) - {'state'})
                            break
                        parent = parents.get(parent)
                elif relative == 'cplane/orders.py' and expression == 'action':
                    seen.update(orders.ACTIONS - {'orchestrator'})
                elif relative == 'factory_ui/__init__.py' and expression == 'command':
                    action = next(node for node in ast.walk(tree)
                                  if isinstance(node, ast.FunctionDef) and node.name == 'action')
                    guard = next(node.test for node in ast.walk(action)
                                 if isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
                                 and ast.unparse(node.test.left) == 'command'
                                 and isinstance(node.test.ops[0], ast.NotIn))
                    seen.update(ast.literal_eval(guard.comparators[0]))
                elif relative == 'cplane/workshop.py' and expression == 'name':
                    parent = parents[call]
                    while not (isinstance(parent, ast.If) and isinstance(parent.test, ast.Compare)
                               and ast.unparse(parent.test.left) == 'name'
                               and isinstance(parent.test.ops[0], ast.In)):
                        parent = parents[parent]
                    seen.update(ast.literal_eval(parent.test.comparators[0]))
                else:
                    pytest.fail(f'{relative}:{call.lineno}: unresolved bare command {expression}')
    assert dynamic == {
        ('cplane/cli.py', 'args.command'), ('cplane/orders.py', 'action'),
        ('factory_ui/__init__.py', 'command'), ('cplane/workshop.py', 'name'),
    }
    assert seen == events.COMMANDS


@pytest.mark.parametrize('kind,fields', [
    ('opened-pr', {'pr': 10 ** 600}),
    ('installed', {'sha': 'a' * 600}),
    ('state-forced', {'target': 'planned', 'reason': 'x' * 600}),
])
def test_runner_refuses_overflow_without_a_final_string_field(slice_data, kind, fields):
    from cplane.runner import Runner
    runner = Runner.__new__(Runner)
    runner.at, runner.notices = AT, []
    with pytest.raises(AssertionError):
        runner.log(slice_data, kind, **fields)
    assert slice_data['log'] == []


def test_migration_restores_cut_attention_events(pg_store, slice_data):
    from psycopg.types.json import Jsonb
    from cplane.planner import KINDS
    from cplane.text_bounds import LOG_LIMIT, cut_line
    import copy

    migration = '037_truncated_attention_events.sql'
    before = []
    for kind in KINDS:
        sentence = cut_line(kind + ': ' + 'æ' * 1000, LOG_LIMIT)
        prefix, omitted = sentence.rsplit(' … [', 1)
        before.append(dict(at=AT, actor='runner', event=sentence, kind='truncated',
                           data=dict(prefix=prefix, omitted=int(omitted.split(' ')[0]))))
        before.append(events.entry('attention', 'planner', AT,
                                   attention_kind=kind, first_line=sentence[len(kind) + 2:]))
    before.append(dict(at=AT, actor='runner', event='unrelated … [100 characters omitted]',
                       kind='truncated', data=dict(prefix='unrelated', omitted=100)))
    item = dict(copy.deepcopy(slice_data), log=before)
    with pg_store.mutation():
        pg_store.connection.execute('INSERT INTO cplane_slices (id, position, document) VALUES (%s, 0, %s)',
                                    (item['id'], Jsonb(item)))
        pg_store.connection.execute('DELETE FROM cplane_migrations WHERE name = %s', (migration,))
    pg_store.migrate()
    after = pg_store.load()['slices'][0]
    assert len(after['log']) == len(before)
    assert {k: v for k, v in after.items() if k != 'log'} == {k: v for k, v in item.items() if k != 'log'}
    for i, (old, new) in enumerate(zip(before, after['log'])):
        assert all(new[k] == old[k] for k in ('at', 'actor', 'event'))
        if i < len(KINDS) * 2:
            kind = KINDS[i // 2]
            assert new['kind'] == 'attention'
            assert new['data'] == dict(attention_kind=kind, first_line=old['event'][len(kind) + 2:])
            assert events.entry('attention', new['actor'], new['at'], **new['data']) == new
        else:
            assert new == old
    with pg_store.mutation():
        from pathlib import Path
        pg_store.connection.execute((Path('cplane/migrations') / migration).read_text())
    assert pg_store.load()['slices'][0] == after
    pg_store.migrate()
    assert pg_store.load()['slices'][0] == after


@pytest.mark.parametrize('kind,fields', [
    ('installed', {}), ('installed-by-hand', {}),
    ('installed-by-hand-note', {'note': 'Checked'}), ('installed-sha', {}),
])
def test_install_evidence_readers_keep_each_stored_form(slice_data, monkeypatch, kind, fields):
    from cplane.eligibility import satisfied
    from cplane.installation import review_status
    monkeypatch.setenv('CPLANE_INSTALL_REPOS', slice_data['repo'])
    slice_data['log'] = [events.entry('merged', 'runner', AT, sha='abc'),
                         events.entry('attention', 'runner', AT,
                                      attention_kind='node-step', first_line='Install')]
    assert satisfied(slice_data) is False
    assert review_status(slice_data)['status'] == 'unconfirmed'
    slice_data['log'].append(events.entry(kind, 'runner', AT, sha='abc', **fields))
    assert satisfied(slice_data) is True
    assert review_status(slice_data)['status'] == 'finished'
    for event in slice_data['log']:
        event['event'] = 'Display wording can differ'
    assert satisfied(slice_data) is True
    assert review_status(slice_data)['status'] == 'finished'


@pytest.mark.parametrize('kind,fields', [
    ('started', {}), ('resumed', {}), ('state', {'target': 'issued'}),
    ('state-forced', {'target': 'issued', 'reason': 'Recovery'}),
])
def test_issuance_readers_keep_each_stored_form(slice_data, kind, fields):
    from cplane.features import slice_movable
    slice_data['log'] = [events.entry(kind, 'planner', AT, **fields)]
    assert slice_movable(slice_data) is False
    slice_data['log'][0]['event'] = 'Display wording can differ'
    assert slice_movable(slice_data) is False


def test_merge_time_provenance_pack_and_level_readers_use_typed_fields(slice_data, monkeypatch):
    from cplane.chats import chat_added
    from cplane.contract_drain import _merged_at
    from cplane.eligibility import merged_since_start
    from cplane.runner import Runner, pack_attention
    monkeypatch.setattr(state, 'postgres', lambda: False)
    slice_data['log'] = [events.entry('command', 'chat:1', AT, command='add_slice'),
                         events.entry('started', 'runner', AT),
                         events.entry('merged', 'runner', AT, sha='abc'),
                         events.entry('skill-pack-failure', 'runner', AT),
                         events.entry('level', 'planner', AT, level='strong')]
    slice_data['attention'] = dict(kind='escalation', since=AT)
    runner = Runner.__new__(Runner)
    runner.path = None
    for opaque in (False, True):
        if opaque:
            for event in slice_data['log']:
                event['event'] = 'Display wording can differ'
        assert chat_added(slice_data) is True
        assert _merged_at(slice_data).isoformat() == '2026-12-12T12:00:00+00:00'
        assert merged_since_start(slice_data) is True
        assert pack_attention(slice_data) is True
        assert runner.execution(slice_data) == 'strong'
    slice_data['log'].append(events.entry('started', 'runner', AT))
    assert merged_since_start(slice_data) is False


def test_install_request_readers_use_actor_interval_and_typed_request(slice_data):
    from cplane.installation import chat_requested, pending
    slice_data['attention'] = dict(kind='node-step', since=AT)
    slice_data['log'] = [events.entry('install-proposed', 'chat:1', AT, request='proposal'),
                         events.entry('install-requested', 'chat:2', AT, request='legacy'),
                         events.entry('install-requested', 'owner', AT, request='owner')]
    for opaque in (False, True):
        if opaque:
            for event in slice_data['log']:
                event['event'] = 'Display wording can differ'
        assert chat_requested(slice_data) is True
        assert [(item['id'], request) for item, request in pending(dict(slices=[slice_data]))] == [('voice/W1', 'owner')]
    slice_data['log'].append(events.entry('install-finished', 'runner', AT, request='owner'))
    assert list(pending(dict(slices=[slice_data]))) == []
    slice_data['attention']['since'] = '2026-12-12T12:01:00+00:00'
    assert chat_requested(slice_data) is False


def test_restart_request_reader_stops_at_latest_start(slice_data):
    from cplane.runner import Runner
    job = dict(active='slice', requests={'slice': dict(run_id='run', request=dict(request_id='request'),
                                                    record=dict(status='running'))})
    slice_data['log'] = [events.entry('started', 'runner', AT),
                         events.entry('restart-requested', 'planner', AT, session='request')]
    assert Runner.restartable(job, slice_data) is True
    slice_data['log'][-1]['event'] = 'Display wording can differ'
    assert Runner.restartable(job, slice_data) is True
    slice_data['log'].append(events.entry('started', 'runner', AT))
    assert Runner.restartable(job, slice_data) is False


def test_bounded_defer_deduplicates_retained_data(slice_data):
    from cplane.runner import Runner
    runner = Runner.__new__(Runner)
    runner.at, runner.notices = AT, []
    runner.defer(slice_data, 'deferred', reason='æ' * 1000)
    runner.defer(slice_data, 'deferred', reason='æ' * 1000)
    assert len(slice_data['log']) == 1
    assert slice_data['log'][0]['kind'] == 'deferred'


@pytest.mark.parametrize('kind,fields,_sentence', SAMPLES)
def test_cut_uses_only_the_final_string_field(kind, fields, _sentence):
    from string import Formatter
    from cplane.text_bounds import LOG_LIMIT, cut_line
    _literal, last, _format, _conversion = list(Formatter().parse(events.KINDS[kind][0]))[-1]
    if last is None or type(fields[last]) is not str:
        return  # The overflow assertion has its own integer and suffix cases.
    data = dict(fields, **{last: 'æ : … [12 characters omitted] ' * 100})
    full = events.entry(kind, 'runner', AT, **data)['event']
    bounded = events.bounded_data(kind, data, LOG_LIMIT)
    assert {k: v for k, v in bounded.items() if k != last} == {k: v for k, v in data.items() if k != last}
    assert events.entry(kind, 'runner', AT, **bounded)['event'].encode() == cut_line(full, LOG_LIMIT).encode()
    assert data[last] == 'æ : … [12 characters omitted] ' * 100


def test_cut_install_failure_still_counts_in_digest(slice_data):
    from datetime import datetime
    from cplane.digest import build
    from cplane.runner import Runner
    runner = Runner.__new__(Runner)
    runner.at, runner.notices = AT, []
    runner.log(slice_data, 'attention', True, attention_kind='escalation',
               first_line='Install failed: ' + 'æ' * 1000)
    assert build(dict(slices=[slice_data]), [], datetime.fromisoformat('2026-12-12T13:00:00+00:00')) == (
        'Install failed or rolled back: 1 (voice/W1)')


@pytest.mark.parametrize('attempt', [None, 2])
def test_collected_turn_deduplicates_kind_and_data(slice_data, attempt):
    from unittest.mock import Mock
    from cplane.runner import Runner
    runner = Runner.__new__(Runner)
    runner.session = Mock()
    runner.save_job = Mock()
    slice_data['state'] = 'issued'
    kind = 'collected-turn' if attempt is None else 'attempt-collected-turn'
    fields = dict(active='slice', turn=1)
    job = dict(active='slice', requests={'slice': dict(turn=1, record=dict(status='done'))})
    if attempt is not None:
        job['attempt'] = fields['attempt'] = attempt
    slice_data['log'] = [events.entry(kind, 'runner', AT, **fields)]
    slice_data['log'][0]['event'] = 'Display wording can differ'
    runner.apply_record(slice_data, job)
    assert len(slice_data['log']) == 1
    assert job['requests']['slice']['turn'] == 1
    runner.save_job.assert_not_called()


def test_restore_merge_deduplicates_kind_and_data(slice_data):
    from unittest.mock import Mock
    from cplane.runner import Runner
    runner = Runner.__new__(Runner)
    runner.log, runner.after_merge = Mock(), Mock()
    job = dict(sha='abc', pr=7)
    slice_data['log'] = [events.entry('merged', 'runner', AT, sha='abc')]
    slice_data['log'][0]['event'] = 'Display wording can differ'
    runner.restore_merge(slice_data, job)
    assert slice_data['pr'] == 7
    runner.log.assert_not_called()
    runner.after_merge.assert_not_called()
