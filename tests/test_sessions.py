"""Synthetic session stores, archives and fenced launches; no real model calls."""
import io
import os
from pathlib import Path
import stat
import subprocess
import tarfile
from unittest.mock import Mock

import pytest

from cplane import prompts, sessions
from factory_ui import create_app
from test_stores import pg_store
from conftest import seed_model_choices


@pytest.mark.parametrize('initial', [None, '0', '1'])
def test_startup_forces_read_only_before_any_service_work(monkeypatch, initial):
    # Register restoration for the environment change performed by main itself.
    monkeypatch.setenv('CPLANE_GITHUB_READ_ONLY', '0')
    if initial is None:
        monkeypatch.delenv('CPLANE_GITHUB_READ_ONLY', raising=False)
    else:
        monkeypatch.setenv('CPLANE_GITHUB_READ_ONLY', initial)
    monkeypatch.setenv('CPLANE_GITHUB_AUTH', 'app')
    def stop():
        assert os.environ['CPLANE_GITHUB_READ_ONLY'] == '1'
        raise RuntimeError('startup reached database')
    monkeypatch.setattr(sessions, 'database_url', stop)
    with pytest.raises(RuntimeError, match='startup reached database'):
        sessions.main()


@pytest.mark.parametrize('auth', [None, 'token'])
def test_startup_refuses_token_mode_before_database(monkeypatch, auth):
    monkeypatch.setenv('CPLANE_GITHUB_READ_ONLY', '0')
    if auth is None:
        monkeypatch.delenv('CPLANE_GITHUB_AUTH', raising=False)
    else:
        monkeypatch.setenv('CPLANE_GITHUB_AUTH', auth)
    database = Mock()
    monkeypatch.setattr(sessions, 'database_url', database)
    with pytest.raises(sessions.StateError, match='token mode cannot be narrowed'):
        sessions.main()
    database.assert_not_called()
    assert os.environ['CPLANE_GITHUB_READ_ONLY'] == '1'


@pytest.mark.parametrize('override', [False, True])
def test_sessions_and_runner_guard_each_others_clean_root(tmp_path, monkeypatch, override):
    from cplane import fence
    runner_root = tmp_path / 'clean'
    runner_root.mkdir(mode=0o700)
    monkeypatch.setattr(fence, 'CLEAN_ROOT', runner_root)
    monkeypatch.delenv('CPLANE_SESSIONS_CLEAN_ROOT', raising=False)
    session_root = tmp_path / ('custom-sessions' if override else 'clean-sessions')
    if override:
        monkeypatch.setenv('CPLANE_SESSIONS_CLEAN_ROOT', str(session_root))
    runner = fence.Fence()
    chat = sessions.repository_fence()
    assert chat.clean_root == session_root
    assert runner.clean_root == runner_root
    assert session_root.stat().st_uid == os.geteuid()
    assert stat.S_IMODE(session_root.stat().st_mode) == 0o700
    runner_clean = runner.clean('example/repo')
    chat_clean = chat.clean('example/repo')
    assert runner_clean == runner_root / 'example/repo.git'
    assert chat_clean == session_root / 'example/repo.git'
    for adapter, own_clean, other_clean in ((runner, runner_clean, chat_clean), (chat, chat_clean, runner_clean)):
        own_clean.mkdir(mode=0o700)
        adapter.git(own_clean, 'init', '--bare', '--template=')
        assert adapter.git(own_clean, 'rev-parse', '--is-bare-repository').stdout.strip() == 'true'
        with pytest.raises(sessions.StateError, match='outside clean clones'):
            adapter.git(other_clean, 'status')
        traversal = adapter.clean_root / '..' / other_clean.relative_to(tmp_path)
        with pytest.raises(sessions.StateError, match='outside clean clones'):
            adapter.git(traversal, 'status')


@pytest.mark.parametrize('path', ['clean', 'clean/nested', '.'])
def test_sessions_refuses_overlapping_clean_roots(tmp_path, monkeypatch, path):
    monkeypatch.setattr(sessions.fence, 'CLEAN_ROOT', tmp_path / 'clean')
    monkeypatch.setenv('CPLANE_SESSIONS_CLEAN_ROOT', str(tmp_path / path))
    with pytest.raises(sessions.StateError, match='must be separate'):
        sessions.repository_fence()


def test_sessions_refuses_symlink_clean_root(tmp_path, monkeypatch):
    runner_root = tmp_path / 'clean'
    runner_root.mkdir(mode=0o700)
    monkeypatch.setattr(sessions.fence, 'CLEAN_ROOT', runner_root)
    root = tmp_path / 'linked'
    root.symlink_to(runner_root, target_is_directory=True)
    monkeypatch.setenv('CPLANE_SESSIONS_CLEAN_ROOT', str(root))
    with pytest.raises(sessions.StateError, match='link or non-directory'):
        sessions.repository_fence()


@pytest.fixture(autouse=True)
def choices(request):
    if 'pg_store' in request.fixturenames:
        seed_model_choices(request.getfixturevalue('pg_store'))


@pytest.fixture(autouse=True)
def synthetic_root(monkeypatch):
    monkeypatch.setattr('cplane.fence.ROOT_UID', os.getuid())
    original = Path.lstat
    def grouped(path):
        info = original(path)
        if path.parent == sessions.WORK_ROOT and path.name.removeprefix('session-').isdigit():
            fields = list(info)
            fields[5] = sessions.fence.CLI_GID
            return os.stat_result(fields)
        return info
    monkeypatch.setattr(Path, 'lstat', grouped)


def create(store, area='factory'):
    return store.create_session(area, 'Test', 'codex', 'synthetic-model', [])


def test_queue_limit_order_and_failure(pg_store):
    ids = [create(pg_store) for _ in range(3)]
    for sid in ids:
        pg_store.session_messages('factory', sid, 'first')
    pg_store.session_messages('factory', ids[0], 'second')
    a, b = pg_store.claim_session_turn(), pg_store.claim_session_turn()
    assert a['session']['id'] != b['session']['id']
    assert pg_store.claim_session_turn() is None
    pg_store.finish_session_turn(a, 'reply', 'synthetic-resume')
    c = pg_store.claim_session_turn()
    assert c['session']['id'] == ids[2]
    pg_store.finish_session_turn(b, 'failed', failed=True)
    d = pg_store.claim_session_turn()
    assert d['session']['id'] == ids[0]
    assert d['session']['cli_session_id'] == 'synthetic-resume'
    assert d['text'] == 'second'
    assert len(pg_store.interrupted_session_turns()) == 2
    pg_store.session_messages('factory', ids[1], 'Retry')
    assert pg_store.chat_show(ids[1])['state'] == 'idle'


def test_routes_guard_and_area(pg_store):
    client = create_app(pg_store).test_client()
    path = '/api/homelab/sessions'
    data = dict(title='Test', tool='codex', model='synthetic', repositories=[])
    assert client.post(path, json=data).status_code == 403
    response = client.post(path, json=data, headers={'X-Factory-UI': '1'})
    assert response.status_code == 201
    sid = response.json['id']
    assert 'cli_session_id' not in client.get(path).json[0]
    factory_sessions = client.get('/api/factory/sessions').json
    assert [s['kind'] for s in factory_sessions] == ['secretary']
    assert all('cli_session_id' not in s for s in factory_sessions)
    messages = path + f'/{sid}/messages'
    assert client.post(messages, json={'text': 'hello'}).status_code == 403
    assert client.post(messages, json={'text': 'hello'}, headers={'X-Factory-UI': '1'}).json[0]['status'] == 'queued'
    assert client.get(f'/api/factory/sessions/{sid}/messages').status_code == 400
    assert client.post(path, json={**data, 'repositories': ['a/repo', 'b/repo']}, headers={'X-Factory-UI': '1'}).status_code == 400


def test_plain_export_and_planted_link(tmp_path):
    source = tmp_path / 'source'
    source.mkdir(mode=0o700)
    subprocess.run(['git', 'init', '-q', str(source)], check=True)
    (source / 'brief.md').write_text('synthetic')
    subprocess.run(['git', '-C', str(source), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(source), '-c', 'user.name=Test', '-c', 'user.email=test@example.test', 'commit', '-qm', 'fixture'], check=True)
    destination = tmp_path / 'export'
    sessions.export_tree(source, destination, 'HEAD')
    assert (destination / 'brief.md').read_text() == 'synthetic'
    assert not list(destination.rglob('.git'))
    outside = tmp_path / 'outside'
    outside.mkdir()
    planted = tmp_path / 'planted'
    planted.symlink_to(outside, target_is_directory=True)
    with pytest.raises(FileExistsError):
        sessions.export_tree(source, planted, 'HEAD')
    assert list(outside.iterdir()) == []
    (source / 'link').symlink_to('/etc/passwd')
    subprocess.run(['git', '-C', str(source), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(source), '-c', 'user.name=Test', '-c', 'user.email=test@example.test', 'commit', '-qm', 'link'], check=True)
    linked_export = tmp_path / 'linked-export'
    sessions.export_tree(source, linked_export, 'HEAD')
    assert (linked_export / 'brief.md').read_text() == 'synthetic'
    assert not os.path.lexists(linked_export / 'link')


@pytest.mark.parametrize('link_type', [tarfile.SYMTYPE, tarfile.LNKTYPE])
def test_export_omits_archive_links(tmp_path, monkeypatch, link_type):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w') as archive:
        regular = tarfile.TarInfo('brief.md')
        regular.size = 9
        archive.addfile(regular, io.BytesIO(b'synthetic'))
        link = tarfile.TarInfo('.claude/skills')
        link.type = link_type
        link.linkname = 'brief.md'
        archive.addfile(link)
    monkeypatch.setattr(sessions.subprocess, 'run', Mock(return_value=
                        subprocess.CompletedProcess([], 0, buffer.getvalue())))
    destination = tmp_path / 'export'
    sessions.export_tree(tmp_path, destination, 'HEAD')
    assert (destination / 'brief.md').read_text() == 'synthetic'
    assert not os.path.lexists(destination / '.claude/skills')
    assert not (destination / '.claude').exists()


@pytest.mark.parametrize('name,kind', [('/absolute', tarfile.REGTYPE),
                                     ('../escape', tarfile.REGTYPE),
                                     ('.git/config', tarfile.REGTYPE),
                                     ('pipe', tarfile.FIFOTYPE),
                                     ('/absolute-link', tarfile.SYMTYPE),
                                     ('../escape-link', tarfile.LNKTYPE)])
def test_export_still_refuses_unsafe_entries(tmp_path, monkeypatch, name, kind):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w') as archive:
        member = tarfile.TarInfo(name)
        member.type = kind
        member.linkname = 'brief.md'
        archive.addfile(member)
    monkeypatch.setattr(sessions.subprocess, 'run', Mock(return_value=
                        subprocess.CompletedProcess([], 0, buffer.getvalue())))
    destination = tmp_path / 'export'
    with pytest.raises(sessions.StateError, match='unsafe entries'):
        sessions.export_tree(tmp_path, destination, 'HEAD')
    assert not destination.exists()


@pytest.mark.parametrize('repository', ['../outside', 'owner/../../outside',
                                       '/absolute/repo', 'owner/repo/extra', '', None])
@pytest.mark.parametrize('resume', [None, 'saved-id'])
def test_turn_rejects_invalid_stored_repository(tmp_path, monkeypatch, repository, resume):
    monkeypatch.setattr(sessions, 'WORK_ROOT', tmp_path)
    export = Mock(side_effect=AssertionError('export must not run'))
    launch = Mock(side_effect=AssertionError('CLI must not run'))
    monkeypatch.setattr(sessions, 'export_tree', export)
    monkeypatch.setattr(sessions.subprocess, 'run', launch)
    turn = dict(id=7, text='synthetic', session=dict(
        id=1, cli_session_id=resume, repositories=[repository]))
    store = Mock()
    sessions.execute_turn(turn, store)
    store.finish_session_turn.assert_called_once_with(
        turn, 'Workspace could not be prepared.', failed=True)
    export.assert_not_called()
    launch.assert_not_called()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('resume_id', ['synthetic'])
@pytest.mark.parametrize('restart', [True, False])
def test_resume_rejects_link_without_host_write(tmp_path, monkeypatch, resume_id, restart):
    root = tmp_path / 'work'
    root.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    (root / 'session-1').symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(sessions, 'WORK_ROOT', root)
    with pytest.raises(Exception, match='Workspace unavailable'):
        sessions.workspace(dict(id=1, cli_session_id=resume_id, workspace_ready=not restart, _restart=restart, repositories=[]))
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize('tool', ['codex', 'claude'])
@pytest.mark.parametrize('resume', [None, 'saved-id'])
def test_one_message_and_resume(tool, resume, tmp_path, monkeypatch):
    monkeypatch.setenv('CPLANE_FENCE_COMMAND', 'homelab-fence')
    turn = dict(id=7, text='literal $(false)', session=dict(tool=tool, model='synthetic', effort='medium', cli_session_id=resume))
    args = sessions.turn_command(turn, tmp_path, [tmp_path / 'repos/name'], tmp_path / 'run')
    assert args[:2] == ['homelab-fence', 'run']
    assert args[-1] == turn['text']
    assert args[args.index('--read-only-path') + 1] == str(tmp_path / 'repos/name')
    assert (('--resume' if tool == 'claude' else 'resume') in args) == bool(resume)
    assert ('saved-id' in args) == bool(resume)
    if tool == 'codex':
        assert args[args.index('-c') + 1] == 'model_reasoning_effort="medium"'


@pytest.mark.parametrize('area', ['homelab', 'factory'])
@pytest.mark.parametrize('tool', ['codex', 'claude'])
@pytest.mark.parametrize('resume', [None, 'saved-id'])
def test_turn_prompt_instruction_does_not_change_stored_text(area, tool, resume, tmp_path):
    turn = dict(id=7, text='Owner message', session=dict(
        area=area, tool=tool, model='synthetic', effort='medium', cli_session_id=resume))
    prompt = sessions.turn_command(turn, tmp_path, [], tmp_path / 'run')[-1]
    assert turn['text'] == 'Owner message'
    if area == 'homelab':
        assert prompt == 'Owner message\n\n' + prompts.text('homelab')
        for phrase in ('planning/', 'main', 'git add', 'git commit', 'each agreed change',
                       'short message', 'unprotected Markdown'):
            assert phrase in prompt
    else:
        assert prompt == 'Owner message'


def test_timeout_short_failure_and_cleanup_uncertainty(tmp_path, monkeypatch):
    store = Mock()
    store.fresh_session_context.return_value = 'background'
    turn = dict(id=5, text='synthetic', session=dict(tool='codex', model='synthetic', effort='medium', cli_session_id=None))
    monkeypatch.setattr(sessions, 'workspace', lambda _: (tmp_path, []))
    monkeypatch.setattr(sessions, 'RUNS', tmp_path)
    monkeypatch.setattr(sessions.subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a, 124, '', 'private detail'))
    sessions.execute_turn(turn, store)
    assert store.finish_session_turn.call_args.args[1] == 'Turn timed out after 20 minutes.'
    store.reset_mock()
    turn['id'] = 8
    monkeypatch.setattr(sessions.subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a, 1, '', 'private detail'))
    sessions.execute_turn(turn, store)
    assert store.finish_session_turn.call_args.args[1] == 'The model tool exited with an error.'
    store.reset_mock()
    turn['id'] = 6
    monkeypatch.setattr(sessions.subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a, 125, '', ''))
    sessions.execute_turn(turn, store)
    assert store.finish_session_turn.call_args.kwargs['failed']


def test_web_has_no_execution_path():
    root = Path(__file__).resolve().parents[1]
    source = (root / 'factory_ui/__init__.py').read_text()
    assert 'subprocess' not in source and 'cplane.sessions' not in source


def test_cli_reply_parsing():
    assert sessions.parse_reply('claude', '{"session_id":"saved-id","result":"hello"}') == ('saved-id', 'hello')
    assert sessions.parse_reply('codex', '\n'.join([
        '{"type":"thread.started","thread_id":"saved-id"}',
        '{"type":"item.completed","item":{"type":"agent_message","text":"hello"}}',
    ])) == ('saved-id', 'hello')
    with pytest.raises(Exception):
        sessions.parse_reply('claude', '{"is_error":true,"result":"private error"}')
    with pytest.raises(Exception):
        sessions.parse_reply('codex', '{"type":"thread.started","thread_id":"../unsafe"}')


def test_concurrent_claims_respect_global_capacity(pg_store):
    from concurrent.futures import ThreadPoolExecutor
    from cplane.stores import PostgresStore
    for _ in range(6):
        sid = create(pg_store)
        pg_store.session_messages('factory', sid, 'synthetic')
    with ThreadPoolExecutor(max_workers=6) as pool:
        turns = list(pool.map(lambda _: PostgresStore(pg_store._url).claim_session_turn(), range(6)))
    claimed = [turn for turn in turns if turn]
    assert len(claimed) == 2
    assert len({turn['session']['id'] for turn in claimed}) == 2


@pytest.mark.parametrize('resume_id', ['saved-id', None])
@pytest.mark.parametrize('kind,tool', [(None, None), ('project', 'codex'), ('orchestrator', 'claude')])
def test_session_exports_remote_default_and_resume_fetches_once(tmp_path, monkeypatch, resume_id, kind, tool):
    from cplane import fence

    source = tmp_path / 'source'
    source.mkdir(mode=0o700)
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(source)], check=True)
    (source / 'content').write_text('default branch')
    subprocess.run(['git', '-C', str(source), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(source), '-c', 'user.name=Test', '-c',
                    'user.email=test@example.test', 'commit', '-qm', 'fixture'], check=True)
    work = tmp_path / 'work'
    clean_root = tmp_path / 'clean'
    work.mkdir(mode=0o700)
    clean_root.mkdir(mode=0o700)
    monkeypatch.setattr(sessions, 'WORK_ROOT', work)
    monkeypatch.setattr(sessions, 'BRIEFS', source)
    monkeypatch.setattr(fence, 'CLEAN_ROOT', clean_root)
    # Exercise the real Fence Git operations against a local synthetic origin.
    original_git = fence.Fence.git
    calls = []

    def local_git(self, clean, *args, **kwargs):
        calls.append(args)
        if args[:3] == ('remote', 'add', 'origin'):
            args = (*args[:3], str(source))
        kwargs.pop('auth', None)
        return original_git(self, clean, *args, **kwargs)

    monkeypatch.setattr(fence.Fence, 'git', local_git)
    monkeypatch.setattr(sessions.os, 'chown', Mock())
    # This fixture substitutes direct ownership; real privilege checks have separate coverage.
    monkeypatch.setattr('cplane.fence.require_ownership_support', lambda: None)
    # Simulate root-owned read-only exports when tests run without root.
    original_lstat = Path.lstat

    def export_lstat(path):
        info = original_lstat(path)
        if path == work / 'session-1':
            fields = list(info)
            fields[4] = os.geteuid()
            fields[5] = 21000
            return os.stat_result(fields)
        if path in (work / 'session-1/repos', work / 'session-1/repos/repo',
                    work / 'session-1/repos/factory-planning-export'):
            fields = list(info)
            fields[4] = 0
            return os.stat_result(fields)
        return info

    monkeypatch.setattr(Path, 'lstat', export_lstat)
    session = dict(id=1, area='factory', cli_session_id=None, repositories=['owner/repo'], kind=kind, tool=tool)
    folder, paths = sessions.workspace(session)
    clean = tmp_path / 'clean-sessions/owner/repo.git'
    assert clean.is_dir()
    assert list(clean_root.iterdir()) == []
    assert subprocess.run(['git', '-C', str(clean), 'rev-parse', '--verify', 'HEAD'],
                          capture_output=True).returncode != 0
    assert (paths[0] / 'content').read_text() == 'default branch'
    assert (folder / 'planning/content').read_text() == 'default branch'
    assert paths[-1] == folder / 'repos/factory-planning-export'
    assert paths[-1].stat().st_mode & 0o777 == 0o755
    assert not (folder / 'planning/.git').exists()
    assert sum(args[0] == 'fetch' for args in calls) == 1
    from cplane import skills
    installed = {p.parent.name for p in folder.glob('.claude/skills/*/SKILL.md')}
    if kind is None:
        expected = set(skills.DEFAULTS)
    else:
        from cplane import handbook
        role = 'project-orchestrator' if kind == 'project' else 'director'
        _, selected = handbook.pack(role)
        expected = {skill['name'] for skill in selected} & set(skills.DEFAULTS)
    assert installed == expected
    if kind:
        instruction_file = 'AGENTS.md' if tool == 'codex' else 'CLAUDE.md'
        assert (folder / instruction_file).read_text().startswith('Handbook ')
        assert {p.parent.name for p in folder.glob('.agents/skills/*/SKILL.md')} == expected
    original_instructions = (folder / 'AGENTS.md').read_bytes()
    monkeypatch.setattr(skills, 'install', Mock(side_effect=AssertionError('resume wrote skills')))
    calls.clear()
    session['cli_session_id'] = resume_id
    session['workspace_ready'] = True
    session['skill_names'] = sorted(skills.DEFAULTS)
    assert sessions.workspace(session) == (folder, paths)
    assert sum(args[0] == 'fetch' for args in calls) == 1
    assert not any(args[0] == 'ls-remote' for args in calls)
    assert (folder / 'AGENTS.md').read_bytes() == original_instructions
    # A historical first turn can have failed before saving its CLI ID.
    calls.clear()
    session.update(cli_session_id=None, workspace_ready=False, _restart=True)
    assert sessions.workspace(session) == (folder, paths)
    assert sum(args[0] == 'fetch' for args in calls) == 1
    assert not any(args[0] == 'ls-remote' for args in calls)
    assert (folder / 'AGENTS.md').read_bytes() == original_instructions


def test_pushed_commits_are_session_messages(pg_store):
    sid = create(pg_store, 'homelab')
    pg_store.session_messages('homelab', sid, 'write the brief')
    turn = pg_store.claim_session_turn()
    commits = ['a' * 40, 'b' * 40]
    pg_store.finish_session_turn(turn, 'Updated.', 'synthetic', planning_commits=commits)
    rows = pg_store.session_messages('homelab', sid)
    assert [row['text'] for row in rows][-3:] == [
        'Updated.', *['Planning pushed commit ' + commit for commit in commits]]
    assert all(row['role'] == 'assistant' and row['status'] == 'done' for row in rows[-3:])


@pytest.mark.parametrize('area', ['factory', 'homelab'])
def test_failed_message_rolls_over_once_with_bounded_records(pg_store, tmp_path, area):
    sid = create(pg_store, area)
    pg_store.session_messages(area, sid, 'Prior owner decision')
    first = pg_store.claim_session_turn()
    pg_store.finish_session_turn(first, 'Prior answer', 'failed-resume')
    pg_store.session_messages(area, sid, 'x' * 32000)
    failed = pg_store.claim_session_turn()
    pg_store.finish_session_turn(failed, 'Failed reply', failed=True)
    before = pg_store.session_messages(area, sid)
    client = create_app(pg_store).test_client()
    url = f'/api/{area}/sessions/{sid}/messages'
    assert client.post(url, json={'text':'Retry'}, headers={'X-Factory-UI':'1'}).status_code == 200
    rows = pg_store.session_messages(area, sid)
    assert rows[:len(before)] == before
    assert rows[-2]['role'] == 'system' and rows[-2]['text'] == 'Session closed: the turn failed (Failed reply).'
    assert rows[-2]['status'] == 'done' and rows[-1]['status'] == 'queued'
    assert pg_store.chat_show(sid)['state'] == 'idle'
    pg_store.session_messages(area, sid, 'Next queued message')
    assert sum(m['text'].startswith('Session closed:') for m in pg_store.session_messages(area, sid)) == 1
    turn = pg_store.claim_session_turn()
    assert turn['text'] == 'Retry' and turn['session']['cli_session_id'] is None
    assert 'context' not in turn
    turn['context'] = pg_store.fresh_session_context(turn)
    assert 'its turn failed' in turn['context']
    command = sessions.turn_command(turn, tmp_path, [], tmp_path)
    assert 'resume' not in command and '--resume' not in command
    assert 'Current message:\nRetry' in command[-1]
    pg_store.finish_session_turn(turn, 'Recovered', 'new-resume')
    assert pg_store.claim_session_turn()['session']['cli_session_id'] == 'new-resume'


def test_failed_first_turn_restarts_without_resume(pg_store):
    sid = create(pg_store)
    pg_store.session_messages('factory', sid, 'First decision')
    first = pg_store.claim_session_turn()
    pg_store.finish_session_turn(first, 'First turn failed', failed=True)
    assert not pg_store.chat_show(sid)['workspace_ready']
    pg_store.session_messages('factory', sid, 'Try again')
    retry = pg_store.claim_session_turn()
    assert retry['session']['_restart'] and retry['session']['cli_session_id'] is None
    assert retry['session']['skill_names'] == first['session']['skill_names']
    assert retry['session']['skill_version'] == first['session']['skill_version']
    assert 'First decision' in pg_store.fresh_session_context(retry)


def test_restart_removes_unsuitable_workspace(tmp_path, monkeypatch):
    work = tmp_path / 'work'
    work.mkdir()
    old = work / 'session-1'
    old.mkdir()
    (old / 'marker').write_text('preserved')
    monkeypatch.setattr(sessions, 'WORK_ROOT', work)
    def export(_clone, destination, _ref, **_kwargs):
        destination.mkdir()
    monkeypatch.setattr(sessions, 'export_tree', export)
    monkeypatch.setattr(sessions.chat_workspace, 'local_git', lambda *args, **kwargs: 'a' * 40)
    monkeypatch.setattr(sessions.skills, 'install', lambda *_args: None)
    monkeypatch.setattr(sessions.os, 'chown', lambda *_args, **_kwargs: None)
    # This fixture substitutes direct ownership; real privilege checks have separate coverage.
    monkeypatch.setattr('cplane.fence.require_ownership_support', lambda: None)
    original = Path.lstat
    def lstat(path):
        info = original(path)
        if path in (work / 'session-1/repos', work / 'session-1/repos/factory-planning-export'):
            fields = list(info); fields[4] = 0
            return os.stat_result(fields)
        return info
    monkeypatch.setattr(Path, 'lstat', lstat)
    folder, _ = sessions.workspace(dict(id=1, cli_session_id=None, _restart=True, repositories=[]))
    assert folder == old
    assert not (folder / 'marker').exists()
    assert not list(work.glob('session-1-abandoned-*'))


def test_reserved_planning_export_and_collision(tmp_path, monkeypatch):
    from cplane import launcher
    assert launcher.RUN_ID.fullmatch(sessions.PLANNING_EXPORT)
    monkeypatch.setattr(sessions, 'WORK_ROOT', tmp_path)
    with pytest.raises(sessions.StateError, match='collides'):
        sessions.workspace(dict(id=1, cli_session_id=None, repositories=['owner/FACTORY-PLANNING-EXPORT']))
    assert list(tmp_path.iterdir()) == []


def test_old_resume_workspace_resets_context(tmp_path, monkeypatch):
    old = tmp_path / 'session-1'
    old.mkdir(mode=0o700)
    (old / 'old-file').write_text('old context')
    monkeypatch.setattr(sessions, 'WORK_ROOT', tmp_path)
    monkeypatch.setattr(sessions, 'RUNS', tmp_path)
    monkeypatch.setattr(sessions, 'export_tree', lambda clone, dest, ref, **kwargs: dest.mkdir())
    monkeypatch.setattr(sessions.chat_workspace, 'local_git', lambda *args, **kwargs: 'a' * 40)
    monkeypatch.setattr(sessions.skills, 'install', lambda *args: None)
    monkeypatch.setattr(sessions.fence, 'require_ownership_support', lambda: None)
    monkeypatch.setattr(sessions.os, 'chown', lambda *args, **kwargs: None)
    store = Mock()
    store.fresh_session_context.return_value = 'background'
    turn = dict(id=42, text='hello', session=dict(id=1, area='factory', repositories=[],
                cli_session_id='old-id', workspace_ready=True, tool='codex', model='m', effort='low'))
    launch = Mock(return_value=subprocess.CompletedProcess([], 1, ''))
    monkeypatch.setattr(sessions.subprocess, 'run', launch)
    sessions.execute_turn(turn, store)
    store.restart_session_workspace.assert_called_once_with(turn)
    assert turn['session']['cli_session_id'] is None
    assert not (old / 'old-file').exists()
    assert (old / 'planning').is_symlink()
    assert 'resume' not in launch.call_args.args[0]


def test_supervisor_reaps_failed_turn_and_continues():
    from concurrent.futures import Future
    failed, completed = Future(), Future()
    failed.set_exception(RuntimeError('synthetic'))
    completed.set_result(None)
    turn = dict(id=1, session=dict(id=1))
    active = {failed: turn, completed: dict(id=2)}
    store = Mock()
    sessions.reap_turns(active, store)
    assert not active
    store.finish_session_turn.assert_called_once_with(turn, 'Turn failed unexpectedly.', failed=True)


def test_workspace_close_during_turn_preserves_messages(pg_store):
    sid = pg_store.create_session('factory', 'Example', 'codex', 'synthetic', [])
    pg_store.session_messages('factory', sid, 'Original message')
    turn = pg_store.claim_session_turn()
    pg_store.finish_session_turn(turn, 'Original answer', 'saved-id')
    pg_store.session_messages('factory', sid, 'Next message')
    turn = pg_store.claim_session_turn()
    pg_store.restart_session_workspace(turn)
    chat = pg_store.sessions('factory', sid)[0]
    assert chat['cli_session_id'] is None
    messages = pg_store.session_messages('factory', sid)
    assert [m['text'] for m in messages] == ['Original message', 'Original answer', 'Next message', 'Session closed: its folder was gone.']
    assert chat['state'] == 'running'
    assert len(chat['closed_sessions']) == 1
    with pg_store.locked():
        assert pg_store.connection.execute('SELECT count(*) FROM cplane_chat_sessions WHERE chat = %s AND closed_at IS NULL', (sid,)).fetchone()[0] == 1


@pytest.mark.parametrize('kind', ['project', 'secretary', 'feature', 'orchestrator', 'legacy'])
def test_failed_turn_notice_rate_limit(pg_store, kind):
    with pg_store.mutation():
        pg_store.connection.execute('UPDATE cplane_projects SET repository = NULL')
    if kind == 'feature':
        pg_store.feature_add('FAC', 'Synthetic feature', stage='grilling')
        chat = pg_store.chats(kind='feature')[0]
    elif kind == 'project':
        chat = pg_store.create_project_chat('FAC')
    elif kind == 'legacy':
        chat = pg_store.chat_show(create(pg_store))
    else:
        chat = pg_store.chats(kind=kind)[0]
    sid = chat['id']
    for number in range(3):
        pg_store.session_messages(chat['area'], sid, f'Try {number}')
        turn = pg_store.claim_session_turn()
        assert turn['session']['id'] == sid
        pg_store.finish_session_turn(turn, 'Synthetic failure.', failed=True)
        if number == 1:
            with pg_store.mutation():
                pg_store.connection.execute("UPDATE cplane_notices SET document=jsonb_set(document, '{at}', to_jsonb((clock_timestamp() - interval '61 minutes')::text)) WHERE document->>'event'='owner-check' AND document->>'chat'=%s", (str(sid),))
    notices = [n for _, n in pg_store.notices() if n['event'] == 'owner-check' and n.get('chat') == sid]
    assert len(notices) == (0 if kind == 'legacy' else 2)
    if notices:
        assert notices[0]['text'] == f"{chat['title']}: the chat failed: Synthetic failure. The next message starts a fresh session."


@pytest.mark.parametrize('tool', ['codex', 'claude'])
@pytest.mark.parametrize('resume', [None, 'old-id'])
def test_missing_ready_workspace_runs_fresh(tmp_path, monkeypatch, tool, resume):
    monkeypatch.setattr(sessions, 'WORK_ROOT', tmp_path)
    monkeypatch.setattr(sessions, 'RUNS', tmp_path)
    monkeypatch.setattr(sessions, 'export_tree', lambda clone, dest, ref, **kwargs: dest.mkdir())
    monkeypatch.setattr(sessions.chat_workspace, 'local_git', lambda *args, **kwargs: 'a' * 40)
    monkeypatch.setattr(sessions.skills, 'install', lambda *args: None)
    monkeypatch.setattr(sessions.fence, 'require_ownership_support', lambda: None)
    monkeypatch.setattr(sessions.os, 'chown', lambda *args, **kwargs: None)
    output = ('{"session_id":"new-id","result":"answer"}' if tool == 'claude' else
              '{"type":"thread.started","thread_id":"new-id"}\n'
              '{"type":"item.completed","item":{"type":"agent_message","text":"answer"}}')
    launch = Mock(return_value=subprocess.CompletedProcess([], 0, output))
    monkeypatch.setattr(sessions.subprocess, 'run', launch)
    store = Mock()
    store.fresh_session_context.return_value = 'background'
    turn = dict(id=42, text='current', context='background', session=dict(
        id=1, area='factory', repositories=[], cli_session_id=resume, workspace_ready=True,
        tool=tool, model='m', effort='low'))
    sessions.execute_turn(turn, store)
    assert (tmp_path / 'session-1' / 'planning').is_symlink()
    command = launch.call_args.args[0]
    assert 'resume' not in command and '--resume' not in command
    assert 'background\n\nCurrent message:\ncurrent' in command[-1]
    store.fresh_session_context.assert_called_once_with(turn)
    store.finish_session_turn.assert_called_once_with(turn, 'answer', 'new-id')


def test_recovery_context_filters_and_labels_history(pg_store):
    pg_store.project_add('XYZ', 'Synthetic')
    sid = pg_store.chats(kind='project', project='XYZ')[0]['id']
    pg_store.session_messages('factory', sid, 'origin')
    turn = pg_store.claim_session_turn()
    pg_store.finish_session_turn(turn, 'first answer', 'old-id')
    for i in range(5):
        pg_store.session_messages('factory', sid, f'good {i}')
        turn = pg_store.claim_session_turn()
        assert turn['session']['cli_session_id'] == 'old-id'
        assert 'context' not in turn
        pg_store.finish_session_turn(turn, f'answer {i}', 'old-id')
    pg_store.session_messages('factory', sid, 'failed request')
    turn = pg_store.claim_session_turn()
    pg_store.finish_session_turn(turn, 'Workspace could not be prepared.', failed=True)
    pg_store.session_messages('factory', sid, 'current')
    turn = pg_store.claim_session_turn()
    context = pg_store.fresh_session_context(turn)
    assert context.splitlines()[0].startswith('Background only: what happened in this chat before, and the state')
    assert context.splitlines()[-1] == 'End of the background.'
    assert 'Conversation origin:' not in context
    assert 'Workspace could not be prepared.' not in context.split('The last messages, oldest first:')[1]
    assert 'good 2' in context
    feature = pg_store.feature_add('XYZ', 'Synthetic feature')
    with pg_store.mutation():
        pg_store.connection.execute("UPDATE cplane_sessions SET kind = 'feature', feature = (SELECT feature FROM cplane_features WHERE id = %s) WHERE id = %s", (feature['id'], sid))
        pg_store.connection.execute("UPDATE cplane_session_messages SET status = 'queued' WHERE id = %s", (turn['id'],))
        pg_store.connection.execute("UPDATE cplane_sessions SET state = 'idle' WHERE id = %s", (sid,))
    assert 'Conversation origin:' not in pg_store.fresh_session_context(pg_store.claim_session_turn())


def test_workspace_with_wrong_owner_is_refused(tmp_path, monkeypatch):
    folder = tmp_path / 'session-1'
    folder.mkdir(mode=0o700)
    monkeypatch.setattr(sessions, 'WORK_ROOT', tmp_path)
    original = Path.lstat
    def wrong_owner(path):
        info = original(path)
        if path == folder:
            fields = list(info)
            fields[4] = os.geteuid() + 1
            return os.stat_result(fields)
        return info
    monkeypatch.setattr(Path, 'lstat', wrong_owner)
    with pytest.raises(sessions.StateError, match='Workspace unavailable'):
        sessions.workspace(dict(id=1, cli_session_id='old-id', workspace_ready=True, repositories=[]))


@pytest.mark.parametrize('tool', ['codex', 'claude'])
@pytest.mark.parametrize(('resume', 'lost_during_workspace'), [(None, False), ('saved-id', False), ('saved-id', True)])
def test_context_loaded_only_for_fresh_turn_after_workspace(tmp_path, monkeypatch, tool, resume, lost_during_workspace):
    monkeypatch.setattr(sessions, 'RUNS', tmp_path)
    store = Mock()
    store.fresh_session_context.return_value = 'End of the background.'
    turn = dict(id=45, text='yes', session=dict(id=1, area='factory', repositories=[],
                cli_session_id=resume, workspace_ready=False, tool=tool, model='m', effort='low'))
    def prepare(session):
        store.fresh_session_context.assert_not_called()
        if lost_during_workspace:
            session['cli_session_id'] = None
        return tmp_path, []
    monkeypatch.setattr(sessions, 'workspace', prepare)
    if resume:
        monkeypatch.setattr(sessions, 'trusted_directory', lambda _: None)
        monkeypatch.setattr(sessions, 'session_directory', lambda _: True)
        monkeypatch.setattr(sessions.chat_workspace, 'refresh_instructions', lambda *_: False)
        monkeypatch.setattr(sessions.Path, 'lstat', lambda _: Mock())
    output = ('{"session_id":"new-id","result":"answer"}' if tool == 'claude' else
              '{"type":"thread.started","thread_id":"new-id"}\n'
              '{"type":"item.completed","item":{"type":"agent_message","text":"answer"}}')
    launch = Mock(return_value=subprocess.CompletedProcess([], 0, output))
    monkeypatch.setattr(sessions.subprocess, 'run', launch)
    sessions.execute_turn(turn, store)
    prompt = launch.call_args.args[0][-1]
    if resume and not lost_during_workspace:
        store.fresh_session_context.assert_not_called()
        assert 'End of the background.' not in prompt
        assert prompt == 'yes'
    else:
        store.fresh_session_context.assert_called_once_with(turn)
        assert prompt == 'End of the background.\n\nCurrent message:\nyes'


def test_turn_launch_that_does_not_return_ends_the_turn(tmp_path, monkeypatch):
    store = Mock()
    store.fresh_session_context.return_value = 'background'
    turn = dict(id=5, text='synthetic', session=dict(tool='codex', model='synthetic', effort='medium', cli_session_id=None))
    monkeypatch.setattr(sessions, 'workspace', lambda _: (tmp_path, []))
    monkeypatch.setattr(sessions, 'RUNS', tmp_path)
    recorded = []
    monkeypatch.setattr(sessions.run_records, 'chat_record', lambda store, turn, accounting: recorded.append(accounting))
    calls = []
    def run(args, **kwargs):
        calls.append((args, kwargs))
        if 'session-cleanup' in args:
            return subprocess.CompletedProcess(args, 0)
        raise subprocess.TimeoutExpired(args, kwargs['timeout'], 'secret-output')
    monkeypatch.setattr(sessions.subprocess, 'run', run)
    sessions.execute_turn(turn, store)
    assert calls[0][1]['timeout'] == 1500
    assert calls[1][0][-2:] == ['session-cleanup', '5'] and calls[1][1]['timeout'] == 120
    assert store.finish_session_turn.call_args.args[1] == 'Turn timed out after 20 minutes.'
    assert store.finish_session_turn.call_args.kwargs['failed']
    assert recorded[0].get('output') is None and 'ended' in recorded[0]


def test_cleanup_that_does_not_return_is_a_failed_cleanup(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, 'RUNS', tmp_path)
    def run(args, **kwargs):
        raise subprocess.TimeoutExpired(args, kwargs['timeout'], 'secret-output')
    monkeypatch.setattr(sessions.subprocess, 'run', run)
    with pytest.raises(sessions.CleanupError) as error:
        sessions.cleanup_interrupted_turn(dict(id=7))
    assert 'session-cleanup' not in str(error.value) and error.value.__suppress_context__


def test_document_reads_that_do_not_return(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, '_trusted_export_clone', lambda clone, owner_uid: clone)
    monkeypatch.setattr(sessions, '_briefs_owner_uid', lambda: None)
    limits = []
    def run(args, **kwargs):
        limits.append(kwargs['timeout'])
        raise subprocess.TimeoutExpired(args, kwargs['timeout'], 'secret-output')
    monkeypatch.setattr(sessions.subprocess, 'run', run)
    with pytest.raises(sessions.StateError) as error:
        sessions.export_tree(tmp_path / 'secret-clone', tmp_path / 'export', 'HEAD')
    assert 'secret' not in str(error.value) and error.value.__suppress_context__
    with pytest.raises(subprocess.TimeoutExpired):
        sessions.export_tree(tmp_path / 'secret-clone', tmp_path / 'export', 'HEAD', timeout=5)
    with pytest.raises(sessions.StateError) as error:
        sessions.DocumentExporter(tmp_path / 'secret-clone', tmp_path / 'docs').refresh()
    assert 'secret' not in str(error.value) and error.value.__suppress_context__
    assert limits == [60, 5, 60]
    assert not (tmp_path / 'export').exists()


SECRET = 'sk-made-up-secret-123'
CODEX_LIMIT = '{"type":"turn.failed","error":{"message":"You hit your usage limit. ' + SECRET + ' try again at Dec 12th"}}'
CODEX_LOGIN = '{"type":"turn.failed","error":{"message":"401 Unauthorized: please log in again ' + SECRET + '"}}'
CLAUDE_LIMIT = '{"is_error":true,"result":"You\'ve hit your weekly limit \u00b7 resets Dec 12, 6am ' + SECRET + '"}'
CLAUDE_LOGIN = '{"is_error":true,"result":"Invalid API key \u00b7 Please run /login ' + SECRET + '"}'


@pytest.mark.parametrize('tool,output,code,expected', [
    ('codex', CODEX_LIMIT, 1, 'Codex has reached its usage limit.'),
    ('codex', CODEX_LOGIN, 1, 'The Codex login on the node has ended.'),
    ('claude', CLAUDE_LIMIT, 1, 'Claude has reached its usage limit.'),
    ('claude', CLAUDE_LOGIN, 1, 'The Claude login on the node has ended.'),
    ('claude', CLAUDE_LIMIT, 0, 'Claude has reached its usage limit.'),
    ('claude', CLAUDE_LOGIN, 0, 'The Claude login on the node has ended.'),
    ('codex', '{"type":"turn.failed","error":{"message":"boom ' + SECRET + '"}}', 1, 'The model tool exited with an error.'),
    ('claude', '{"is_error":true,"result":"boom ' + SECRET + '"}', 0, 'The model tool could not complete the turn.'),
])
def test_failed_turn_names_its_cause_without_the_tool_text(tmp_path, monkeypatch, caplog, tool, output, code, expected):
    store = Mock()
    store.fresh_session_context.return_value = 'background'
    turn = dict(id=5, text='synthetic', session=dict(tool=tool, model='synthetic', effort='medium', cli_session_id=None))
    monkeypatch.setattr(sessions, 'workspace', lambda _: (tmp_path, []))
    monkeypatch.setattr(sessions, 'RUNS', tmp_path)
    monkeypatch.setattr(sessions.subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a, code, output, ''))
    sessions.execute_turn(turn, store)
    args = store.finish_session_turn.call_args
    assert args.args[1] == expected and args.kwargs['failed']
    assert SECRET not in repr(store.mock_calls) and SECRET not in caplog.text
