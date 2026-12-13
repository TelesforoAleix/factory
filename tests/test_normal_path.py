"""Exercise the runner through the GitHub client and the pinned run contract."""
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from unittest.mock import Mock

import jsonschema
import pytest

from cplane import state
from cplane.cli import main
from cplane.runner import GitHub, Runner
from test_run_api_runner import BASE, TIP, NOW, FakeRuns, block, current, edit, item, pr_reply

SCHEMA = json.loads((Path(__file__).resolve().parents[1] / 'pins/run-api/schema.json').read_text())
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker())
MERGE = 'c' * 40


def validate(value, schema):
    VALIDATOR.evolve(schema=schema).validate(value)


class CheckedRuns(FakeRuns):
    def __init__(self):
        super().__init__()
        self.ids = {}

    def request_key(self, key):
        return self.ids.get(key, key)

    def submit(self, body):
        schema = SCHEMA['paths']['/v1/runs']['post']['requestBody']['content']['application/json']['schema']
        validate(body, schema)
        key = super().submit(body)
        record = self.records[key]
        record.update(run_id=str(uuid5(NAMESPACE_URL, key)), application='factory',
                      attribution=body['attribution'], repository=body['repository'],
                      branch=body['branch'], mode=body['mode'], role=body['role'], level=body['level'],
                      configuration_hash=None, attempts=[], metrics={'requests': 0, 'tokens': {'fresh': None, 'cached': None, 'output': None}, 'usd': None, 'minutes': 0},
                      created_at=NOW.isoformat(), updated_at=NOW.isoformat(), started_at=None, finished_at=None)
        identity = record['run_id']
        self.ids[identity] = key
        validate({'run_id': identity}, {'$ref': '#/components/schemas/RunCreated'})
        return identity

    def find(self, request_id):
        return self.records[request_id]['run_id'] if request_id in self.records else None

    def get(self, key):
        record = super().get(self.request_key(key))
        validate(record, {'$ref': '#/components/schemas/RunRecord'})
        return record

    def finish(self, *args, **kwargs):
        key = self.request_key(args[0]) if args else next(reversed(self.records))
        self.records[key]['updated_at'] = '0'
        super().finish(key, *args[1:], **kwargs)
        self.records[key]['updated_at'] = NOW.isoformat()

    def message(self, key, body):
        schema = SCHEMA['paths']['/v1/runs/{run_id}/messages']['post']['requestBody']['content']['application/json']['schema']
        validate(body, schema)
        return super().message(self.request_key(key), body)


class GitHubCalls:
    def __init__(self, red=False):
        self.calls = []
        self.red = red
        self.merged = False

    def __call__(self, repo, *args, raw=False):
        self.calls.append(args)
        assert repo == 'example/repo' and not raw
        path = f'repos/{repo}'
        info = {'state': 'MERGED' if self.merged else 'OPEN', 'headRefOid': TIP,
                'title': 'Deliver slice', 'body': 'Implemented and tested.', 'isDraft': False,
                'mergeStateStatus': 'UNKNOWN' if self.merged else 'CLEAN',
                'mergeable': 'UNKNOWN' if self.merged else 'MERGEABLE', 'mergeCommit': {'oid': MERGE}}
        if args == ('api', path):
            value = {'visibility': 'private', 'default_branch': 'main'}
        elif args == ('api', path + '/commits/main'):
            value = {'sha': BASE}
        elif args == ('api', path + '/commits/slice%2Fvoice-W1'):
            value = {'sha': TIP}
        elif args in [('api', path + f'/git/trees/{BASE}?recursive=1'), ('api', path + f'/git/trees/{MERGE}?recursive=1'), ('api', path + f'/git/trees/{TIP}?recursive=1')]:
            value = {'tree': [], 'truncated': False}
        elif args == ('api', path + '/pulls/12/files?per_page=100&page=1'):
            value = [{'filename': 'src/example.py', 'status': 'modified'}]
        elif args == ('pr', 'list', '--head', 'slice/voice-W1', '--state', 'open', '--json', 'number'):
            value = []
        elif args == ('pr', 'create', '--head', 'slice/voice-W1', '--title', 'Deliver slice', '--body', 'Implemented and tested.'):
            return 'https://example.test/pr/12'
        elif args in [('pr', 'view', '12', '--json', fields) for fields in (
            'headRefOid,state,title,body,isDraft,mergeStateStatus,mergeable',
            'state,mergeCommit,title,body,isDraft,headRefOid,mergeStateStatus,mergeable',
            'state,mergeCommit')]:
            value = info
        elif args == ('api', path + f'/actions/runs?head_sha={TIP}&per_page=100'):
            value = {'total_count': 1, 'workflow_runs': [{'id': 42, 'name': 'CI', 'head_sha': TIP, 'status': 'completed', 'conclusion': 'failure' if self.red else 'success'}]}
        elif args == ('api', path + '/actions/runs/42/jobs?per_page=100'):
            value = {'total_count': 2, 'jobs': [{'id': 1, 'run_id': 42, 'name': 'test', 'status': 'completed', 'conclusion': 'failure' if self.red else 'success'}, {'id': 2, 'run_id': 42, 'name': 'image-gitleaks', 'status': 'completed', 'conclusion': 'success'}]}
        elif args == ('api', '-X', 'POST', path + '/actions/runs/42/rerun-failed-jobs'):
            self.red = False
            return ''
        elif args == ('pr', 'merge', '12', '--squash', '--match-head-commit', TIP):
            self.merged = True
            return ''
        else:
            pytest.fail(f'unexpected gh call: {repo!r} {args!r} raw={raw!r}')
        return json.dumps(value)


@pytest.fixture
def normal(tmp_path, slice_data, make_state):
    slice_data.update(slot=NOW.isoformat(), stop_before_merge=False)
    path = make_state()
    brief = tmp_path / 'briefs/W1.md'
    brief.parent.mkdir()
    brief.write_text('# Task\n\n## Allowed changes\nsrc, tests.\n')
    api, gh, calls = CheckedRuns(), GitHub(), GitHubCalls()
    gh.call = calls
    r = Runner(path, run_client=api, github=gh, git=Mock(), clock=lambda: NOW,
               runs=tmp_path / 'runs', repos=tmp_path / 'repos')
    r.repos.mkdir()
    return r, api, calls


def open_pr(r, api, node_steps=None):
    r.run()
    original = current(r)
    api.finish(original, body=pr_reply(node_steps))
    r.run()
    review = r.jobs['voice/W1']['requests']['review-1']['run_id']
    api.finish(review, body=block({'verdict': 'pass', 'title': 'Reviewed', 'body': 'Tests pass'}))
    return original


def test_normal_path(normal):
    r, api, calls = normal
    original = open_pr(r, api, 'Install the revision')
    r.run()
    assert item(r)['attention']['kind'] == 'node-step'
    edit(r, lambda s: s['attention'].update(answer='Installed ' + MERGE))
    r.run()
    assert any(key[0] == api.request_key(original) and msg['text'] == 'Installed ' + MERGE
               for key, msg in api.messages.items())
    api.finish(original, body='Final handover')
    r.run()
    assert item(r)['state'] == 'in review'
    assert main(['--state', str(r.path), '--actor', 'planner', 'state', 'voice/W1', 'accepted']) == 0
    assert item(r)['state'] == 'accepted'
    assert [e['kind'] for e in item(r)['log']] == [
        'started', 'opened-pr', 'attempt-collected-turn', 'checks', 'review',
        'checks', 'merged', 'attention', 'attention-closed', 'resumed',
        'finished', 'attempt-collected-turn', 'state',
    ]
    assert [e['data']['attention_kind'] for e in item(r)['log'] if e['kind'] == 'attention'] == ['node-step']


def test_red_then_green(normal):
    r, api, calls = normal
    open_pr(r, api)
    calls.red = True
    r.run()
    assert item(r)['attention'] is None
    r.run()
    assert calls.merged
    assert item(r)['attention'] is None
    assert sum('rerun-failed-jobs' in arg for call in calls.calls for arg in call) == 1
