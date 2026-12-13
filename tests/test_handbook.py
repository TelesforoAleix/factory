import pytest

from cplane import handbook
from cplane.state import StateError


@pytest.mark.parametrize('role,orchestration', [
    ('director', True), ('project-orchestrator', True), ('secretary', True),
    ('factory-manager', True), ('executor', False), ('reviewer', False),
])
def test_layers(role, orchestration, tmp_path, monkeypatch):
    monkeypatch.setattr(handbook, 'BRIEFS', tmp_path)
    (tmp_path / 'direction-summary.md').write_text('---\nstatus: active\n---\nPRIVATE SUMMARY')
    text, skills = handbook.pack(role)
    chat, _ = handbook.pack(role, chat=True)
    assert text.startswith('Handbook ')
    assert text.index('# The operating system: core') < text.index('# Role card:')
    assert ('# The operating system: orchestration' in text) == orchestration
    assert 'PRIVATE SUMMARY' not in text
    assert 'PRIVATE SUMMARY' in chat and 'status: active' not in chat
    assert all(set(skill) == {'name', 'description', 'sha256'} for skill in skills)
    (tmp_path / 'direction-summary.md').unlink()
    assert 'PRIVATE SUMMARY' not in handbook.pack(role, chat=True)[0]


def test_missing_skill_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(handbook, 'ROOT', tmp_path)
    (tmp_path / 'roles').mkdir()
    (tmp_path / 'roles' / 'executor.md').write_text('--- {"role":"executor","orchestration":false,"skills":["absent"]}\ncard')
    with pytest.raises(StateError):
        handbook.pack('executor')


def test_reviewer_card_includes_check_after_install():
    text, skills = handbook.pack('reviewer')
    assert '# Role card: Reviewer' in text
    assert [skill['name'] for skill in skills] == ['slice-review', 'check-after-install']


@pytest.mark.parametrize(('role', 'expected'), [
    ('director', ['grilling', 'design', 'brief', 'sign-off', 'keep-moving', 'testing-review', 'talk-with-owner', 'diagnose', 'choose-next', 'check-direction', 'keep-handbook', 'research']),
    ('project-orchestrator', ['grilling', 'design', 'brief', 'cut', 'sign-off', 'keep-moving', 'testing-review', 'talk-with-owner', 'diagnose', 'research', 'user-story']),
    ('secretary', ['intake', 'talk-with-owner']),
    ('factory-manager', ['diagnose']),
])
def test_planner_chat_receives_card_skills(role, expected, tmp_path, monkeypatch):
    from cplane import skills

    monkeypatch.setattr(handbook, 'BRIEFS', tmp_path)
    packed, metadata = handbook.pack(role, chat=True)
    assert [skill['name'] for skill in metadata] == expected
    assert set(expected) <= {skill['name'] for skill in skills.catalog()}
    assert all(skill['description'] for skill in metadata)


@pytest.mark.parametrize('kind,role,playbook', [
    ('slice', 'executor', 'implement'), ('cut', 'project-orchestrator', 'cut'),
    ('review', 'reviewer', 'slice-review'),
])
def test_run_goals(kind, role, playbook, tmp_path, monkeypatch):
    from cplane.runner import Runner
    from cplane.skills import instructions

    monkeypatch.setattr(handbook, 'BRIEFS', tmp_path)
    (tmp_path / 'direction-summary.md').write_text('PRIVATE SUMMARY')
    job = {'brief': 'SYNTHETIC BRIEF', 'branch': 'slice/example', 'base': 'abc'}
    goal = Runner.review_goal(job) if kind == 'review' else Runner.work_goal(job, kind)
    text, _ = handbook.pack(role)
    openings = {
        'slice': 'Follow the `implement` skill.\n',
        'cut': 'You cut this slice into tickets. Before anything else, open the `cut` skill and follow it. The brief below is what the tickets must build; do not build it yourself.\n',
        'review': 'You are the Reviewer of this slice. Before anything else, open the `slice-review` skill and follow it. Change nothing.\nThe brief and the answers below were written for the executor. Check the work against them; do not carry them out.\n',
    }
    assert goal.startswith(text + openings[kind])
    assert instructions(playbook) not in goal
    assert goal.index('SYNTHETIC BRIEF') > len(text)
    assert 'PRIVATE SUMMARY' not in goal
    assert ('Also allowed in every slice:' in goal) == (kind == 'slice')


def test_slice_goal_unchanged():
    from cplane.runner import Runner

    job = {'brief': 'Brief', 'branch': 'slice/example', 'base': 'abc'}
    text, _ = handbook.pack('executor')
    assert Runner.work_goal(job, 'slice') == text + (
        'Follow the `implement` skill.\nBrief\n\n'
        'Also allowed in every slice: any file under tests/, docs/claims.json and DECISIONS.md. Change a test only where this slice\'s behaviour requires it, and list each changed test file with the reason in your handover.\n\n'
        'Runner assignment: use branch slice/example. This assigned branch overrides any branch named in the brief. '
        'The pinned base commit is abc. Commit all of your work on this branch, in one or more commits with plain messages, before you end. '
        'Do not push and do not open a PR: the platform delivers your commits, and Factory opens the PR.\n'
        'For this run, end with kind "handover" (superseding any brief final kind). Begin the body with a fenced JSON object '
        'with branch, title, body (PR description), node_steps (text or null) and contract_changes. '
        'Set contract_changes to null, or, when the PR changes the shape or meaning of a contract listed in '
        'docs/contracts.md, to a non-empty list of {"name": contract, "version": new version, '
        '"users": ["owner/name", ...]} with every user repository named. '
        'Factory opens the PR, checks CI, obtains required approval, and merges it. '
        'If blocked before committing, commit nothing and explain why in the PR body; Factory raises that as a question. '
        'A message "merged as <sha>" asks you for your final handover.'
    )


def test_harness_files(tmp_path):
    from cplane import skills

    skills.install(tmp_path, ['brief'], 'PACK TEXT\n')
    for filename in ('AGENTS.md', 'CLAUDE.md'):
        assert (tmp_path / filename).read_text().startswith('PACK TEXT\n')
    for harness in ('.agents', '.claude'):
        assert (tmp_path / harness / 'skills/brief/SKILL.md').is_file()


def test_job_records_pack_and_preserves_old_request(tmp_path):
    from unittest.mock import Mock

    from cplane.runner import Runner

    runner = object.__new__(Runner)
    runner.save_job = Mock()
    from cplane.docs_verify import Snapshot
    runner.github = Mock()
    snapshot = Snapshot('a' * 40, lambda path: None)
    snapshot.paths, snapshot.modes = (), {}
    runner.github.snapshot.return_value = snapshot
    item = {'id': 'example/one', 'repo': 'owner/example'}
    job = {'requests': {}, 'base': 'a' * 40, 'branch': 'slice/example', 'level': 'low'}
    goal = Runner.work_goal({'brief': 'Brief', **job}, 'slice')
    entry = runner.new_request(item, job, 'slice', 'slice', goal)
    assert job['pack']['role'] == 'executor'
    assert job['pack']['skills'][0]['name'] == 'implement'
    assert len(job['pack']['skills'][0]['sha256']) == 64
    del job['pack']
    assert runner.new_request(item, job, 'slice', 'slice', 'changed') is entry
    assert entry['request']['work']['goal'] == goal
    assert 'pack' not in job
