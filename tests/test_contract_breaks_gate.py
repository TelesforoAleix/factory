"""The merge gate on contracts/<name>/breaks.json, with a fake GitHub and usage endpoint."""
from cplane.events import entry as event_entry

import json

import pytest

from contracts import breaks
from contracts.canonical import dumps
from cplane import run_platform, state
from cplane.docs_verify import Snapshot
from cplane.runner import GitHub, GitHubReadError
from test_run_api_runner import BASE, TIP, block, current, edit, item, pr_reply, setup  # noqa: F401

PATH = 'contracts/run-api/breaks.json'
OTHER = 'contracts/other-api/breaks.json'
MERGE_BASE = 'd' * 40
CHANGES = [{'name': 'run-api', 'version': '2', 'users': ['TelesforoAleix/factory']}]
STEP = {'contract': 'run-api', 'shape': 'contract-1', 'expand': 'voice/expand'}


def schema(version):
    return {'openapi': '3.1.0', 'info': {'title': 'S', 'version': str(version)}, 'paths': {}}


def entry(slice_id='voice/W1', version=1):
    return breaks.make_entry(schema(version), schema(version + 1),
                             [('revision -> base', 'request-property-became-required')],
                             slice_id, 'Make contract optional')


class Files:
    """Commits by sha, each a dict of path -> text, served as API snapshots."""

    def __init__(self, gh):
        self.commits = {MERGE_BASE: {}, TIP: {}}
        gh.merge_base.return_value = MERGE_BASE
        gh.snapshot.side_effect = self.snapshot
        self.changed = []

        def changes(job, number):
            job['break_files'] = list(self.changed)
            return 1, []

        gh.changes.side_effect = changes

    def snapshot(self, repo, sha):
        files = self.commits.get(sha, {})
        snapshot = Snapshot(sha, files.get)
        snapshot.paths = tuple(files)
        return snapshot

    def set(self, path, base, head):
        for sha, entries in ((MERGE_BASE, base), (TIP, head)):
            if entries is None:
                self.commits[sha].pop(path, None)
            else:
                self.commits[sha][path] = entries if isinstance(entries, str) else dumps(entries)
        self.changed.append(path)


def deliver(setup, reply):
    """Run the slice to green CI and one merge attempt."""
    r, api, gh = setup
    r.run()
    api.finish(current(r), body=reply)
    r.run()
    job = r.jobs['voice/W1']
    api.finish(job['requests'][job['pr_review']]['run_id'],
               body=block({'verdict': 'pass', 'title': 'Reviewed', 'body': 'Passed'}))
    gh.checks.return_value = ('green', '')
    r.run()
    return r, gh


def refused(r, gh, words):
    attention = item(r)['attention']
    assert attention['kind'] == 'escalation' and words in attention['body']
    assert item(r)['state'] == 'escalated'
    gh.merge.assert_not_called()
    escalations = [e for e in item(r)['log'] if e['event'].startswith('escalation:')]
    assert len(escalations) == 1
    return attention['body']


@pytest.fixture
def files(setup):
    return Files(setup[2])


def test_expand_slice_passes(setup, files):
    files.set(PATH, [entry('other/old', 5)], [entry('other/old', 5), entry()])
    r, gh = deliver(setup, pr_reply(contract_changes=CHANGES))
    gh.merge.assert_called_once()
    gh.merge_base.assert_called_once_with('example/repo', item(r)['pr'], TIP)
    assert r.jobs['voice/W1']['break_files'] == [PATH]


def test_new_file_for_expand_slice_passes(setup, files):
    files.set(PATH, None, [entry()])
    r, gh = deliver(setup, pr_reply(contract_changes=CHANGES))
    gh.merge.assert_called_once()


def test_slice_with_neither_is_refused(setup, files):
    files.set(PATH, [], [entry()])
    r, gh = deliver(setup, pr_reply())
    body = refused(r, gh, 'neither an expand step naming "run-api"')
    assert 'Make contract optional' not in body and entry()['base'] not in body


def test_expand_for_another_contract_is_refused(setup, files):
    files.set(OTHER, [], [entry()])
    r, gh = deliver(setup, pr_reply(contract_changes=CHANGES))
    refused(r, gh, 'neither an expand step naming "other-api"')


def test_rewrite_of_an_old_entry_is_refused(setup, files):
    old = entry('other/old', 5)
    changed = dict(old, reason='Rewritten')
    files.set(PATH, [old], [changed, entry()])
    r, gh = deliver(setup, pr_reply(contract_changes=CHANGES))
    refused(r, gh, 'changes existing entries')


def test_removed_file_is_refused(setup, files):
    files.set(PATH, [entry('other/old', 5)], None)
    r, gh = deliver(setup, pr_reply(contract_changes=CHANGES))
    refused(r, gh, 'removed or renamed')


def test_mismatched_slice_is_refused(setup, files):
    files.set(PATH, [], [entry('voice/W2')])
    r, gh = deliver(setup, pr_reply(contract_changes=CHANGES))
    refused(r, gh, 'new entry for another slice')


@pytest.mark.parametrize('head', ['[', json.dumps([entry()]), dumps([{'base': 'secret'}])])
def test_invalid_or_non_canonical_head_is_refused(setup, files, head):
    files.set(PATH, [], head)
    r, gh = deliver(setup, pr_reply(contract_changes=CHANGES))
    assert 'secret' not in refused(r, gh, 'unreadable, not merging')


@pytest.mark.parametrize('failure', ['merge base', 'blob'])
def test_read_error_is_refused_once(setup, files, failure):
    files.set(PATH, [], [entry()])
    r, api, gh = setup
    if failure == 'merge base':
        gh.merge_base.side_effect = GitHubReadError('gh operation failed')
    else:
        files.commits[TIP][PATH] = None  # Listed in the tree, but the blob read fails.
    deliver(setup, pr_reply(contract_changes=CHANGES))
    refused(r, gh, 'unreadable, not merging')
    r.run()
    refused(r, gh, 'unreadable, not merging')


def test_unchanged_paths_skip_the_reads(setup, files):
    r, gh = deliver(setup, pr_reply())
    gh.merge.assert_called_once()
    gh.merge_base.assert_not_called()


class Usage:
    def __init__(self, monkeypatch):
        self.last = '2026-11-05'
        usage = self

        class Connection:
            def request(self, path):
                return dict(contract='run-api', schema='0' * 64, since='2026-10-01', unknown_fields=[],
                            shapes=[dict(application='factory', operation='POST /v1/runs',
                                         shape='contract-1', day=usage.last, count=2),
                                    {'application': 'factory', 'operation': 'POST /v1/runs',
                                     'shape': 'unversioned', 'day': '2026-11-20', 'count': 50}])

        monkeypatch.setattr(run_platform, 'Connection', Connection)


@pytest.fixture
def contract_step(setup, monkeypatch, slice_data):
    r = setup[0]
    (r.path.parent / 'contracts-catalog.json').write_text(json.dumps([dict(
        contract='run-api', provider='example/repo', provider_commit='a' * 40, sha256='0' * 64,
        users=[dict(repository='TelesforoAleix/factory', commit='a' * 40, sha256='0' * 64, current=True)])]))
    data = state.load(r.path)
    data['slices'][0]['contract_step'] = dict(STEP)
    data['slices'].append(dict(slice_data, id='voice/expand', state='accepted', log=[
        event_entry('command', 'planner', '2026-10-01T00:00:00+00:00', command='add'),
        event_entry('merged', 'runner', '2026-11-01T10:00:00+00:00', sha='f' * 40)]))
    state.save(r.path, data)
    return Usage(monkeypatch)


def test_contract_step_passes_after_the_drain(setup, files, contract_step):
    files.set(PATH, [entry('voice/expand')], [entry('voice/expand'), entry(version=3)])
    r, gh = deliver(setup, pr_reply())
    gh.merge.assert_called_once()


def test_contract_step_is_refused_before_the_drain(setup, files, contract_step):
    files.set(PATH, [entry('voice/expand')], [entry('voice/expand'), entry(version=3)])
    r, api, gh = setup
    r.run()  # Drained when the slice starts.
    assert r.jobs['voice/W1']
    contract_step.last = '2026-11-20'  # The old shape is used again before the merge.
    api.finish(current(r), body=pr_reply())
    r.run()
    job = r.jobs['voice/W1']
    api.finish(job['requests'][job['pr_review']]['run_id'],
               body=block({'verdict': 'pass', 'title': 'Reviewed', 'body': 'Passed'}))
    gh.checks.return_value = ('green', '')
    r.run()
    refused(r, gh, 'Contract step for "run-api" has not drained: 0 requests since the old shape was last used; 50 needed')


def test_contract_step_for_another_contract_is_refused(setup, files, contract_step):
    files.set(OTHER, [], [entry(version=3)])
    r, gh = deliver(setup, pr_reply())
    refused(r, gh, 'neither an expand step naming "other-api"')


def test_github_lists_break_files_and_reads_the_merge_base(monkeypatch):
    github = GitHub()
    answers = {
        'repos/o/r/git/trees/' + BASE + '?recursive=1': {'tree': []},
        'repos/o/r/pulls/7/files?per_page=100&page=1': [
            {'filename': PATH, 'status': 'modified'},
            {'filename': 'contracts/run-api/schema.json', 'status': 'modified'},
            {'filename': 'docs/x.md', 'status': 'renamed', 'previous_filename': OTHER}],
        'repos/o/r/pulls/7': {'head': {'sha': TIP}, 'base': {'sha': 'e' * 40}},
        f'repos/o/r/compare/{"e" * 40}...{TIP}': {'merge_base_commit': {'sha': MERGE_BASE}},
    }
    monkeypatch.setattr(github, 'call', lambda repo, api, path: json.dumps(answers[path]))
    monkeypatch.delenv('CPLANE_REVISION', raising=False)
    job = {'repository': 'o/r', 'base': BASE, 'tip': TIP}
    github.changes(job, 7)
    assert job['break_files'] == [OTHER, PATH]
    assert github.merge_base('o/r', 7, TIP) == MERGE_BASE
    with pytest.raises(GitHubReadError):
        github.merge_base('o/r', 7, 'f' * 40)
