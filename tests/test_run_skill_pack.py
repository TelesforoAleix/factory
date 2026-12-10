import hashlib
import json
from unittest.mock import Mock

import pytest

from cplane import skills
from cplane.docs_verify import Snapshot
from cplane.runner import Runner


def snapshot(files, sha='a' * 40):
    result = Snapshot(sha, files.get)
    result.paths = tuple(files)
    result.modes = {path: '100644' for path in files}
    return result


def project(name, body='Project instructions', description='Project skill'):
    return '--- ' + json.dumps({'name': name, 'description': description}) + '\n' + body + '\n'


def runner(files=None):
    r = object.__new__(Runner)
    r.save_job = Mock()
    r.github = Mock()
    r.github.default_tip.return_value = 'd' * 40
    r.github.snapshot.side_effect = lambda repo, sha: snapshot(files or {}, sha)
    return r


@pytest.mark.parametrize('role,card', [('slice', 'executor'), ('cut', 'project-orchestrator'), ('review', 'reviewer')])
def test_assets_for_each_role(role, card):
    r = runner({'.factory/skills/extra.md': project('extra')})
    item = {'id': 'example/one', 'repo': 'owner/example'}
    job = {'requests': {}, 'base': 'a' * 40, 'branch': 'slice/example', 'level': 'low'}
    entry = r.new_request(item, job, role, role, 'goal', base='b' * 40 if role == 'review' else None)
    assets = entry['request']['assets']
    assert job['pack']['role'] == card
    assert {a['name'] for a in assets} == {s['name'] for s in job['pack']['skills']}
    assert all(a['type'] == 'skill' and a['sha256'] == hashlib.sha256(a['text'].encode()).hexdigest() for a in assets)
    assert {c['name'] for c in entry['context']} == {a['name'] for a in assets}
    assert next(a for a in assets if a['name'] == 'extra')['version'] == ('d' if role == 'review' else 'a') * 40


def test_project_replaces_card_skill():
    r = runner({'.factory/skills/implement.md': project('implement')})
    item = {'id': 'example/one', 'repo': 'owner/example'}
    job = {'requests': {}, 'base': 'a' * 40, 'branch': 'slice/example', 'level': 'low'}
    entry = r.new_request(item, job, 'slice', 'slice', 'goal')
    assert 'Project instructions' in next(a for a in entry['request']['assets'] if a['name'] == 'implement')['text']
    assert next(s for s in job['pack']['skills'] if s['name'] == 'implement')['source'] == 'project'


def test_shared_render_keeps_chat_bytes(tmp_path):
    skills.install(tmp_path, ['brief'])
    expected = ('---\nname: brief\ndescription: ' + json.dumps(next(s for s in skills.catalog() if s['name'] == 'brief')['description']) + '\n---\n' + skills.instructions('brief')).encode()
    assert (tmp_path / '.claude/skills/brief/SKILL.md').read_bytes() == expected
    assert skills.render('brief').encode() == expected


@pytest.mark.parametrize('files,reason', [
    ({'.factory/skills/bad.md': 'broken'}, 'Invalid project skill: .factory/skills/bad.md'),
    ({'.agents/skills/implement/SKILL.md': ''}, 'Skill name taken by the repository: implement'),
    ({f'.factory/skills/s{i}.md': project(f's{i}') for i in range(32)}, 'Too many skills: 33'),
    ({'.factory/skills/extra.md': project('extra', 'x' * 200001)}, 'Skill pack too large:'),
])
def test_invalid_packs_do_not_create_request(files, reason):
    from cplane.runner import SkillPackError
    r = runner(files)
    item = {'id': 'example/one', 'repo': 'owner/example'}
    job = {'requests': {}, 'base': 'a' * 40, 'branch': 'slice/example', 'level': 'low'}
    with pytest.raises(SkillPackError, match=reason):
        r.new_request(item, job, 'slice', 'slice', 'goal')
    assert job['requests'] == {}
    r.save_job.assert_not_called()


def test_review_failure_keeps_bookkeeping():
    from cplane.runner import SkillPackError
    r = runner({'.factory/skills/bad.md': 'broken'})
    item = {'id': 'example/one', 'repo': 'owner/example', 'paused': False}
    job = {'requests': {'slice': {'request': {'request_id': 'old'}}}, 'base': 'a' * 40,
           'tip': 'b' * 40, 'branch': 'slice/example', 'level': 'low', 'brief': 'brief',
           'active': 'slice', 'phase': 'pr'}
    import copy
    before = copy.deepcopy(job)
    with pytest.raises(SkillPackError):
        r.launch_review(item, job, record_only=True)
    assert job == before
    r.save_job.assert_not_called()


def test_review_uses_default_tip_not_pr_head():
    r = runner()
    default = snapshot({'.factory/skills/implement.md': project('implement', 'trusted')}, 'd' * 40)
    head = snapshot({'.factory/skills/implement.md': project('implement', 'untrusted')}, 'b' * 40)
    r.github.snapshot.side_effect = lambda repo, sha: default if sha == 'd' * 40 else head
    item = {'id': 'example/one', 'repo': 'owner/example'}
    job = {'requests': {}, 'base': 'a' * 40, 'branch': 'slice/example', 'level': 'low'}
    assets = r.new_request(item, job, 'review-1', 'review', 'goal', base='b' * 40)['request']['assets']
    text = next(a['text'] for a in assets if a['name'] == 'implement')
    assert 'trusted' in text and 'untrusted' not in text


def test_old_request_is_not_rebuilt():
    r = runner()
    old = {'request': {'work': {'goal': 'pasted skill'}, 'assets': []}, 'run_id': None}
    item = {'id': 'example/one', 'repo': 'owner/example'}
    job = {'requests': {'slice': old}}
    assert r.new_request(item, job, 'slice', 'slice', 'new goal') is old
    assert old['request'] == {'work': {'goal': 'pasted skill'}, 'assets': []}
    r.github.snapshot.assert_not_called()
    r.save_job.assert_not_called()


def test_project_symlink_is_invalid():
    from cplane.runner import SkillPackError
    r = runner()
    snap = snapshot({'.factory/skills/extra.md': project('extra')})
    snap.modes['.factory/skills/extra.md'] = '120000'
    r.github.snapshot.side_effect = None
    r.github.snapshot.return_value = snap
    with pytest.raises(SkillPackError, match='Invalid project skill: .factory/skills/extra.md'):
        r.skill_pack({'repo': 'owner/example'}, {}, 'slice', 'a' * 40)


def test_rehearsal_prints_metadata_without_sending(tmp_path, monkeypatch, capsys):
    from cplane import cli
    fake = runner({'.factory/skills/extra.md': project('extra')})
    fake.runs = tmp_path / 'runs'
    fake._client = Mock()
    monkeypatch.setattr('cplane.runner.Runner', lambda path: fake)
    monkeypatch.setattr('cplane.state.load', lambda path: {'slices': [{'id': 'example/one', 'repo': 'owner/example'}]})
    assert cli.main(['--state', str(tmp_path / 'state'), 'runs', 'pack', 'example/one', '--role', 'slice']) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['total'] > 0
    assert next(a for a in result['assets'] if a['name'] == 'extra')['source'] == 'project'
    assert all(set(a) == {'name', 'source', 'version', 'sha256', 'bytes'} for a in result['assets'])
    fake.client.submit.assert_not_called()


def test_review_checks_name_collision_at_pr_head():
    from cplane.runner import SkillPackError
    r = runner()
    default = snapshot({}, 'd' * 40)
    head = snapshot({'.agents/skills/slice-review/SKILL.md': ''}, 'b' * 40)
    r.github.snapshot.side_effect = lambda repo, sha: default if sha == 'd' * 40 else head
    with pytest.raises(SkillPackError, match='Skill name taken by the repository: slice-review'):
        r.skill_pack({'repo': 'owner/example'}, {}, 'review', 'b' * 40)
