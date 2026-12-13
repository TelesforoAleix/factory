"""Vendor policy stays outside slice documents and only constrains slice runs."""
import copy
import json
import shutil
from pathlib import Path

import pytest

from cplane import state
from cplane.cli import main, parser
from cplane.runner import Runner
from contracts import sender
from test_run_api_runner import current, pr_reply, setup  # noqa: F401
from test_stores import pg_store  # noqa: F401


ADD = ['add', '--id', 'new/W2', '--repo', 'example/repo', '--feature', 'f',
       '--title', 'Task', '--no-feature', 'One-off']
PIN = Path(__file__).resolve().parent.parent / 'pins/run-api'


@pytest.mark.parametrize('vendor', ['codex', 'claude'])
def test_add_edit_clear_and_show_vendor(pg_store, vendor, capsys):
    assert main([*ADD, '--vendor', vendor, '--actor', 'planner']) == 0
    assert pg_store.slice_policy('new/W2') == dict(level='standard', vendor=vendor, overrides={})
    item = pg_store.load()['slices'][0]
    assert 'vendor' not in item and 'level' not in item
    assert item['log'][-1]['actor'] == 'planner'
    capsys.readouterr()
    assert main(['show', 'new/W2']) == 0
    assert f'vendor: "{vendor}"' in capsys.readouterr().out
    assert main(['show', 'new/W2', '--json']) == 0
    assert json.loads(capsys.readouterr().out)['vendor'] == vendor
    assert main(['edit', 'new/W2', '--level', 'strong']) == 0
    assert main(['edit', 'new/W2', '--id', 'new/W3']) == 0
    assert pg_store.slice_policy('new/W2') is None
    assert pg_store.slice_policy('new/W3') == dict(level='strong', vendor=vendor, overrides={})
    other = 'claude' if vendor == 'codex' else 'codex'
    assert main(['edit', 'new/W3', '--vendor', other]) == 0
    assert pg_store.slice_policy('new/W3')['vendor'] == other
    assert main(['edit', 'new/W3', '--vendor', 'any']) == 0
    assert pg_store.slice_policy('new/W3') == dict(level='strong', vendor=None, overrides={})
    capsys.readouterr()
    assert main(['show', 'new/W3']) == 0
    assert 'vendor:' not in capsys.readouterr().out


@pytest.mark.parametrize('status', ['issued', 'awaiting handover'])
@pytest.mark.parametrize('vendor', ['codex', 'claude', 'any'])
def test_active_vendor_edit_is_atomic(pg_store, status, vendor, capsys):
    assert main([*ADD, '--vendor', 'claude']) == 0
    data = pg_store.load()
    data['slices'][0]['state'] = status
    pg_store.save(data)
    before = pg_store.snapshot()
    assert main(['edit', 'new/W2', '--vendor', vendor, '--title', 'Changed']) == 1
    assert 'only --title and --depends-on' in capsys.readouterr().err
    assert pg_store.snapshot() == before
    assert pg_store.slice_policy('new/W2')['vendor'] == 'claude'


def test_vendor_write_rolls_back_with_invalid_document(pg_store):
    assert main([*ADD, '--vendor', 'claude']) == 0
    before = pg_store.snapshot()
    assert main(['edit', 'new/W2', '--vendor', 'codex', '--id', 'invalid']) == 1
    assert pg_store.snapshot() == before
    assert pg_store.slice_policy('new/W2')['vendor'] == 'claude'


@pytest.mark.parametrize('args', [[*ADD, '--vendor', 'any'], [*ADD, '--vendor', 'other'],
                                  ['edit', 'new/W2', '--vendor', 'other']])
def test_invalid_vendor_option(args):
    with pytest.raises(SystemExit):
        parser().parse_args(args)


def test_synthetic_store_refuses_vendor_without_writes(make_state):
    path = make_state([])
    before = path.read_bytes()
    assert main(['--state', str(path), *ADD, '--vendor', 'claude']) == 1
    assert path.read_bytes() == before


@pytest.mark.parametrize('vendor', ['claude', 'codex', None])
def test_launch_snapshots_vendor_and_review_uses_recorded_builder(setup, pg_store, vendor):  # noqa: F811
    r, api, _ = setup
    pg_store.import_file(r.path)
    args = ['edit', 'voice/W1', '--level', 'strong', '--no-feature', 'One-off']
    if vendor:
        args += ['--vendor', vendor]
    assert main(args) == 0
    r.run()
    job = r.jobs['voice/W1']
    assert job['vendor'] == vendor and job['level'] == 'strong'
    assert json.loads((Path(job['run']) / 'job.json').read_text())['vendor'] == vendor
    request = api.requests[current(r)]
    if vendor:
        assert request['harness'] == vendor
    else:
        assert 'harness' not in request
    assert sender.check(PIN, 'POST', '/v1/runs', request) == []
    api.finish(current(r), body=pr_reply())
    r.run()
    review = next(body for body in api.calls if body['role'] == 'review')
    assert review['harness'] == 'claude'  # Fake platform reports a Codex builder.
    assert sender.check(PIN, 'POST', '/v1/runs', review) == []


@pytest.mark.parametrize('role', ['cut', 'ticket', 'review', 'inspect', 'check'])
def test_other_roles_never_send_harness(setup, role):  # noqa: F811
    r, _, _ = setup
    r.run()
    job = r.jobs['voice/W1']
    job['vendor'] = 'claude'
    item = state.load(r.path)['slices'][0]
    body = r.new_request(item, job, 'vendor-test', role, 'Synthetic goal')['request']
    assert 'harness' not in body


def test_vendor_request_is_durable_and_missing_job_vendor_is_compatible(setup):  # noqa: F811
    r, _, _ = setup
    r.run()
    job = r.jobs['voice/W1']
    item = state.load(r.path)['slices'][0]
    job.pop('vendor', None)
    original = copy.deepcopy(job['requests']['slice']['request'])
    assert r.new_request(item, job, 'old-slice', 'slice', original['work']['goal'])['request'] == {
        **original, 'request_id': r.request_id(item, job, 'old-slice')}
    job['vendor'] = 'claude'
    assert r.new_request(item, job, 'slice', 'slice', 'Changed goal')['request'] == original


def test_migration_preserves_existing_rows_and_old_writers(request, monkeypatch, tmp_path, slice_data):
    from cplane import stores
    old = tmp_path / 'old' / 'migrations'
    old.mkdir(parents=True)
    for migration in Path('cplane/migrations').glob('*.sql'):
        if migration.name < '038':
            shutil.copyfile(migration, old / migration.name)
    with monkeypatch.context() as patch:
        patch.setattr(stores, 'files', lambda _: old.parent)
        store = request.getfixturevalue('pg_store')
    items = []
    with store.mutation():
        for level in ('light', 'standard', 'strong'):
            item = dict(copy.deepcopy(slice_data), id='example/' + level)
            items.append(item)
            store.connection.execute(
                'INSERT INTO cplane_slice_levels (slice_id, level, overrides) VALUES (%s, %s, %s::jsonb)',
                (item['id'], level, '{"model":"legacy"}'))
        store.save(dict(version=1, slices=items))
    before = store.snapshot()
    store.migrate()
    store.migrate()
    assert store.snapshot() == before
    with store.locked():
        assert store.connection.execute('SELECT vendor FROM cplane_slice_levels').fetchall() == [(None,)] * 3
        assert store.connection.execute(
            "SELECT count(*) FROM cplane_migrations WHERE name = '038_slice_vendor.sql'").fetchone()[0] == 1
    runner = Runner(tmp_path / 'state')
    for item in items:
        level = item['id'].split('/')[1]
        assert store.slice_policy(item['id']) == dict(level=level, vendor=None, overrides={})
        assert runner.execution(item) == level
    store.slice_level('old/writer', 'light', {})
    assert store.slice_policy('old/writer') == dict(level='light', vendor=None, overrides={})
    with pytest.raises(state.StateError):
        with store.mutation():
            store.connection.execute("UPDATE cplane_slice_levels SET vendor = 'other'")
    assert store.slice_policy(items[0]['id'])['vendor'] is None
