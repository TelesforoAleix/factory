"""Skill catalog, locked switches and workspace snapshots on synthetic data."""
import json
import hashlib
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest

from cplane import cli, cut, run_records, skills, state
from factory_ui import create_app
from test_stores import pg_store


@pytest.fixture
def extra_skill(tmp_path, monkeypatch):
    root = tmp_path / 'skills'
    root.mkdir()
    for path in skills.ROOT.glob('*.md'):
        (root / path.name).write_text(path.read_text())
    (root / 'extra.md').write_text(
        '--- {"name": "extra", "description": "Synthetic optional skill."}\nExtra instructions.\n')
    monkeypatch.setattr(skills, 'ROOT', root)
    return root


def test_catalog_and_workspace_only_enabled(extra_skill, tmp_path):
    assert {s['name'] for s in skills.catalog()} == {*skills.DEFAULTS, 'judge', 'expand-contract', 'implement', 'check-after-install', 'extra'}
    assert {'design', 'sign-off', 'keep-moving'} <= skills.DEFAULTS
    folder = tmp_path / 'workspace'
    folder.mkdir()
    skills.install(folder, ['grilling', 'extra'])
    assert sorted(p.parent.name for p in folder.glob('.claude/skills/*/SKILL.md')) == ['extra', 'grilling']
    agent = (folder / 'AGENTS.md').read_text()
    assert '.claude/skills/grilling/SKILL.md' in agent
    assert '.claude/skills/cut/' not in agent
    text = (folder / '.claude/skills/extra/SKILL.md').read_text()
    assert text.startswith('---\nname: extra\ndescription: "Synthetic optional skill."\n---\n')
    assert text.endswith('Extra instructions.\n')
    with pytest.raises(state.StateError, match='Unknown skill'):
        skills.install(folder, ['../escape'])


def test_invalid_metadata_refused(extra_skill):
    (extra_skill / 'extra.md').write_text('--- {"name": "wrong", "description": "bad"}\n')
    with pytest.raises(state.StateError, match='frontmatter'):
        skills.catalog()


def test_version_is_repository_head_not_last_skill_commit(tmp_path):
    (tmp_path / 'skills').mkdir()
    (tmp_path / 'skills/a.md').write_text('fixture')
    def git(*args):
        return subprocess.check_output(['git', '-C', str(tmp_path), *args], text=True).strip()
    git('init', '-q')
    git('config', 'user.name', 'Test')
    git('config', 'user.email', 'test@example.test')
    git('add', '.')
    git('commit', '-qm', 'skills')
    first = cut.skills_version(tmp_path)
    git('commit', '--allow-empty', '-qm', 'code')
    assert cut.skills_version(tmp_path) == git('rev-parse', 'HEAD') != first


def test_switches_defaults_validation_and_api(pg_store, extra_skill, capsys):
    before = pg_store.skill_list()
    assert all(s['projects'] for s in before if s['name'] in skills.DEFAULTS)
    assert next(s for s in before if s['name'] == 'extra')['projects'] == []
    assert cli.main(['skill', 'on', 'extra', 'FAC']) == 0
    capsys.readouterr()
    assert {s['name'] for s in pg_store.skill_list('FAC')} == {*skills.DEFAULTS, 'extra'}
    assert cli.main(['skill', 'off', 'grilling', 'FAC']) == 0
    capsys.readouterr()
    assert 'grilling' not in {s['name'] for s in pg_store.skill_list('FAC')}
    assert 'grilling' in {s['name'] for s in pg_store.skill_list('LAB')}
    assert cli.main(['skill', 'list', '--project', 'FAC']) == 0
    assert 'extra' in {s['name'] for s in json.loads(capsys.readouterr().out)}
    snapshot = pg_store.skill_list()
    for name, project in [('missing', 'FAC'), ('extra', 'BAD'), ('../extra', 'FAC')]:
        with pytest.raises(state.StateError):
            pg_store.skill_set(name, project, True)
    assert pg_store.skill_list() == snapshot
    client = create_app(pg_store).test_client()
    response = client.get('/api/skills')
    assert response.status_code == 200
    assert response.json == snapshot
    assert set(response.json[0]) == {'name', 'description', 'version', 'projects', 'sha256'}
    expected = hashlib.sha256((extra_skill / 'extra.md').read_bytes()).hexdigest()
    assert next(s for s in response.json if s['name'] == 'extra')['sha256'] == expected
    assert client.get('/api/skills/extra').json['sha256'] == expected
    assert client.post('/api/skills', json={}).status_code == 403
    pg_store.migrate()
    assert pg_store.skill_list() == snapshot


def test_session_project_resolution_and_snapshot(pg_store, extra_skill):
    from conftest import seed_model_choices
    seed_model_choices(pg_store)
    pg_store.skill_set('extra', 'FAC', True)
    pg_store.skill_set('cut', 'FAC', False)
    sid = pg_store.create_session('factory', 'Synthetic', 'codex', 'model', ['owner/factory'])
    pg_store.session_messages('factory', sid, 'hello')
    turn = pg_store.claim_session_turn()
    session = turn['session']
    assert set(session['skill_names']) == (skills.DEFAULTS - {'cut'}) | {'extra'}
    assert session['skill_version'] == cut.skills_version()
    pg_store.finish_session_turn(turn, 'reply', 'resume-id')
    pg_store.skill_set('extra', 'FAC', False)
    pg_store.session_messages('factory', sid, 'again')
    resumed = pg_store.claim_session_turn()
    # A resumed session keeps its record; the claim brings the skills of now for the comparison.
    assert resumed['session']['skill_names'] == session['skill_names']
    assert resumed['session']['skill_version'] == session['skill_version']
    assert resumed['session']['_current_skills'] == dict(
        skill_names=sorted(skills.DEFAULTS - {'cut'}), skill_version=session['skill_version'])
    assert pg_store.chat_show(sid)['skill_names'] == session['skill_names']
    pg_store.restart_session_workspace(resumed, 'handbook')
    assert resumed['session']['skill_names'] == sorted(skills.DEFAULTS - {'cut'})
    assert pg_store.chat_show(sid)['skill_names'] == sorted(skills.DEFAULTS - {'cut'})
    assert pg_store.session_skills([])[0] == sorted(skills.DEFAULTS)
    assert pg_store.session_skills(['owner/unknown'])[0] == sorted(skills.DEFAULTS)
    assert pg_store.session_skills(['owner/factory', 'owner/homelab-v2'])[0] == sorted(skills.DEFAULTS)
    with pg_store.mutation():
        pg_store.connection.execute("UPDATE cplane_projects SET repository = 'factory' WHERE key = 'LAB'")
    assert pg_store.session_skills(['owner/factory'])[0] == sorted(skills.DEFAULTS)


@pytest.mark.parametrize('opened', [True, False])
def test_fresh_session_records_the_skills_of_now_and_survives_a_broken_one(pg_store, extra_skill, opened):
    from conftest import seed_model_choices
    seed_model_choices(pg_store)
    sid = pg_store.create_session('factory', 'Synthetic', 'codex', 'model', ['owner/factory'])
    pg_store.session_messages('factory', sid, 'hello')
    pg_store.finish_session_turn(pg_store.claim_session_turn(), 'reply', 'resume-id')
    before = pg_store.chat_show(sid)['skill_names']
    assert 'extra' not in before
    if not opened:
        pg_store.chat_close(sid)
    pg_store.skill_set('extra', 'FAC', True)
    original = (extra_skill / 'extra.md').read_text()
    (extra_skill / 'extra.md').write_text('broken')
    pg_store.session_messages('factory', sid, 'again')
    turn = pg_store.claim_session_turn()
    assert turn['text'] == 'again' and turn['session']['_current_skills'] is None
    assert turn['session']['skill_names'] == before == pg_store.chat_show(sid)['skill_names']
    pg_store.finish_session_turn(turn, 'reply', 'resume-id')
    (extra_skill / 'extra.md').write_text(original)
    if not opened:
        pg_store.chat_close(sid)
    pg_store.session_messages('factory', sid, 'and again')
    turn = pg_store.claim_session_turn()
    assert 'extra' in turn['session']['_current_skills']['skill_names']
    assert ('extra' in turn['session']['skill_names']) == (not opened)
    assert ('extra' in pg_store.chat_show(sid)['skill_names']) == (not opened)


def test_chat_records_snapshot_version():
    store = Mock()
    turn = dict(id=2, text='hello', session=dict(id=1, tool='claude',
                repositories=[], skill_version='saved-revision'))
    run_records.chat_record(store, turn, {'outcome': 'interrupted'})
    assert store.run_record_add.call_args.kwargs['skill_version'] == 'saved-revision'


def test_skill_commands_need_postgres(monkeypatch, capsys):
    monkeypatch.delenv('CPLANE_DATABASE_URL', raising=False)
    assert cli.main(['skill', 'list']) == 1
    assert 'require Postgres' in capsys.readouterr().err


@pytest.mark.parametrize('tool', ['codex', 'claude'])
def test_private_service_umask_installs_readable_instructions(tmp_path, tool):
    import os
    import stat
    from cplane.sessions import turn_command

    folder = tmp_path / 'workspace'
    folder.mkdir(mode=0o700)
    # Unrelated workspace data must retain the service's private permissions.
    previous = os.umask(0o077)
    try:
        (folder / 'private').write_text('private')
        skills.install(folder, sorted(skills.DEFAULTS))
    finally:
        os.umask(previous)
    assert stat.S_IMODE((folder / 'private').stat().st_mode) == 0o600
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    paths = [folder / 'AGENTS.md', *folder.glob('.claude/skills/*/SKILL.md')]
    for path in paths:
        # Installation retains its trusted creator's ownership (root in service),
        # rather than recursively transferring or opening the rest of the tree.
        assert path.stat().st_uid == os.geteuid()
        assert path.stat().st_gid == os.getegid()
        assert stat.S_IMODE(path.stat().st_mode) == 0o644
    for path in [folder / '.claude', folder / '.claude/skills', *(p.parent for p in paths[1:])]:
        assert stat.S_IMODE(path.stat().st_mode) == 0o755
    if os.geteuid() == 0:
        # Match the actual service-to-container boundary on root-capable hosts.
        os.chown(folder, 21000, 21000)
        for ancestor in (tmp_path, tmp_path.parent, tmp_path.parent.parent):
            ancestor.chmod(0o755)
        process = dict(user=21000, group=21000, extra_groups=[])
    else:
        process = {}
    script = 'from pathlib import Path; import sys; [Path(p).read_text() for p in sys.argv[1:]]'
    result = subprocess.run(['python3', '-c', script, *map(str, paths)], capture_output=True, **process)
    assert result.returncode == 0, result.stderr
    turn = dict(id=1, text='Read skills', session=dict(tool=tool, model='synthetic', effort='medium', cli_session_id=None))
    command = turn_command(turn, folder, [], tmp_path / 'run')
    assert command[command.index('--repo') + 1] == str(folder)
    assert '--read-only-path' not in command


def own(monkeypatch, uid, gid, only=None):
    """Give the files another owner, as the service on the node sees them."""
    import os
    monkeypatch.setattr(os, 'geteuid', lambda: 21011)
    monkeypatch.setattr(os, 'getegid', lambda: 21011)
    for name in ('stat', 'fstat'):
        def owned(*args, _original=getattr(os, name), **kwargs):
            info = _original(*args, **kwargs)
            fields = list(info)
            fields[4:6] = (uid, gid) if only in (None, info.st_ino) else (21011, 21011)
            return os.stat_result(fields)
        monkeypatch.setattr(os, name, owned)


def test_installed_reads_back_what_was_installed(tmp_path, monkeypatch):
    skills.install(tmp_path, ['brief', 'testing-review'], 'Handbook one\n\nPack\n')
    (tmp_path / 'agent.md').write_text('not an instruction')
    own(monkeypatch, 21011, 21011)
    wanted = skills.instruction_files(['brief', 'testing-review'], 'Handbook one\n\nPack\n')
    assert list(wanted)[-1] == 'AGENTS.md'
    assert skills.installed(tmp_path) == wanted
    assert skills.installed(tmp_path, ('AGENTS.md',)) == {'AGENTS.md': wanted['AGENTS.md']}


def test_installed_without_skills_or_without_anything(tmp_path, monkeypatch):
    own(monkeypatch, 21011, 21011)
    assert skills.installed(tmp_path) == {}
    skills.install(tmp_path, [])
    assert set(skills.installed(tmp_path)) == {'AGENTS.md', 'CLAUDE.md'}


def test_same_instructions_ignores_only_the_first_line_of_the_pack():
    def files(text, names=('brief',)):
        return skills.instruction_files(list(names), text)
    base = files('Handbook one\n\nPack\n')
    assert skills.same_instructions(base, files('Handbook two\n\nPack\n'))
    for other in (files('Handbook one\n\nOther\n'), files('Pack\n'), files('Handbook one\nHandbook two\n\nPack\n'),
                  files('Handbook one\n\nPack\n', ()),
                  {**base, 'AGENTS.md': (0o600, base['AGENTS.md'][1])},
                  {path: data for path, data in base.items() if path != 'CLAUDE.md'},
                  {**base, '.claude/skills/empty': (0o755, None)},
                  {**base, '.claude/skills/brief/SKILL.md': (0o644, b'Handbook one\n')}):
        assert not skills.same_instructions(base, other)


@pytest.mark.parametrize('replacement', ['symlink', 'hardlink', 'fifo', 'agent-owned', 'writable'])
def test_replaced_skill_file_is_never_read(tmp_path, monkeypatch, replacement):
    import os
    folder = tmp_path / 'workspace'
    folder.mkdir()
    skills.install(folder, ['brief'])
    target = folder / '.agents/skills/brief/SKILL.md'
    outside = tmp_path / 'outside'
    outside.write_text('Never open access to this file')
    outside.chmod(0o600)
    if replacement == 'writable':
        target.chmod(0o666)
    elif replacement != 'agent-owned':
        target.unlink()
        dict(symlink=lambda: target.symlink_to(outside), hardlink=lambda: os.link(outside, target),
             fifo=lambda: os.mkfifo(target))[replacement]()
    planted = target.lstat().st_ino
    own(monkeypatch, 21000, 21000, only=planted if replacement == 'agent-owned' else -1)
    real_open, opened = os.open, []
    def track(path, *args, **kwargs):
        opened.append((path, kwargs.get('dir_fd') is not None))
        return real_open(path, *args, **kwargs)
    monkeypatch.setattr(os, 'open', track)
    with pytest.raises(skills.InstructionsReplaced):
        skills.installed(folder, ('.agents',))
    assert ('SKILL.md', True) not in opened
    assert outside.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize('uid,gid,accepted', [
    (21011, 21011, True), (21011, 0, True), (0, 0, False),
    (21000, 21011, False), (21011, 21000, False),
])
def test_installed_instructions_belong_to_the_service(tmp_path, monkeypatch, uid, gid, accepted):
    skills.install(tmp_path, ['brief'])
    own(monkeypatch, uid, gid)
    if accepted:
        assert 'AGENTS.md' in skills.installed(tmp_path)
    else:
        with pytest.raises(skills.InstructionsReplaced, match='Installed instructions replaced'):
            skills.installed(tmp_path)
