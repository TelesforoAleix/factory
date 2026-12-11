"""Chat turns read synthetic Git origins, never live repositories."""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
from unittest.mock import Mock

import pytest

from cplane import fence, sessions
from conftest import seed_model_choices
from test_stores import pg_store


def git(path, *args):
    return subprocess.run(['git', '-C', str(path), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def commit(path, **files):
    for name, text in files.items():
        (path / name).write_text(text)
    git(path, 'add', '.')
    git(path, '-c', 'user.name=Test', '-c', 'user.email=test@example.test', 'commit', '-qm', 'fixture')
    return git(path, 'rev-parse', 'HEAD')


@pytest.fixture
def chat(tmp_path, monkeypatch):
    origins = {}
    for name in ('repo', 'other', 'briefs'):
        source = tmp_path / name
        source.mkdir(mode=0o700)
        git(source, 'init', '-q', '-b', 'main')
        commit(source, content='first')
        origins[name] = source
    work = tmp_path / 'work'
    work.mkdir(mode=0o700)
    clean = tmp_path / 'clean'
    clean.mkdir(mode=0o700)
    adapter = fence.Fence(clean_root=clean)
    calls = []
    original_git = adapter.git
    def local(clean, *args, **kwargs):
        calls.append((args, kwargs.copy()))
        if args[:3] == ('remote', 'add', 'origin'):
            args = (*args[:3], str(origins[clean.name.removesuffix('.git')]))
        kwargs.pop('auth', None)
        return original_git(clean, *args, **kwargs)
    monkeypatch.setattr(adapter, 'git', local)
    monkeypatch.setattr(sessions, 'repository_fence', lambda: adapter)
    monkeypatch.setattr(sessions, 'WORK_ROOT', work)
    monkeypatch.setattr(sessions, 'BRIEFS', origins['briefs'])
    monkeypatch.setattr(sessions.skills, 'install', lambda *_: None)
    monkeypatch.setattr(sessions.skills, 'ensure_readable', lambda *_: None)
    monkeypatch.setattr(fence, 'require_ownership_support', lambda: None)
    monkeypatch.setattr(sessions.os, 'chown', lambda *_: None)
    original_lstat = Path.lstat
    def lstat(path):
        info = original_lstat(path)
        if path.parent == work and path.name.startswith('session-'):
            fields = list(info)
            fields[5] = fence.CLI_GID
            return os.stat_result(fields)
        return info
    monkeypatch.setattr(Path, 'lstat', lstat)
    session = dict(id=1, area='factory', cli_session_id=None, repositories=['owner/repo'],
                   tool='codex', model='synthetic', effort='low')
    return dict(origins=origins, session=session, calls=calls, adapter=adapter, work=work)


def prepare(chat):
    folder, paths = sessions.workspace(chat['session'])
    chat['session'].update(cli_session_id='saved', workspace_ready=True)
    return folder, paths


def prompt(chat):
    return sessions.turn_command(dict(id=1, text='current', session=chat['session']),
                                 chat['work'], [], chat['work'])[-1]


def test_unchanged_does_not_copy_and_fetches_once(chat, monkeypatch):
    folder, paths = prepare(chat)
    inode = paths[0].stat().st_ino
    chat['calls'].clear()
    monkeypatch.setattr(sessions, 'export_tree', Mock(side_effect=AssertionError('new copy')))
    assert sessions.workspace(chat['session']) == (folder, paths)
    assert paths[0].stat().st_ino == inode
    assert sum(kw.get('auth', False) for _, kw in chat['calls']) == 1
    assert prompt(chat) == 'current'


def test_moved_copy_notice_manifest_and_run_commit(chat):
    folder, paths = prepare(chat)
    old = git(chat['origins']['repo'], 'rev-parse', 'HEAD')
    inode = paths[0].stat().st_ino
    new = commit(chat['origins']['repo'], content='second', added='new')
    sessions.workspace(chat['session'])
    assert prompt(chat) == (
        'The code you read changed since your last turn. Read a file again before you rely on it.\n'
        f'repo moved from {old[:8]} to {new[:8]}. Changed files: added, content\n\ncurrent')
    assert paths[0].stat().st_ino != inode
    assert (paths[0] / 'content').read_text() == 'second'
    assert not list((folder / 'repos').glob('.refresh:*'))
    manifest = folder / 'repos/.commits.json'
    assert json.loads(manifest.read_text()) == dict(repo=new, **{sessions.PLANNING_EXPORT: git(chat['origins']['briefs'], 'rev-parse', 'HEAD')})
    assert stat.S_IMODE(manifest.stat().st_mode) == 0o644
    assert chat['session']['_starting_commit'] == new
    sessions.workspace(chat['session'])
    assert prompt(chat) == 'current'


def test_planning_and_default_branch_change(chat):
    prepare(chat)
    old = git(chat['origins']['briefs'], 'rev-parse', 'HEAD')
    new = commit(chat['origins']['briefs'], plan='updated')
    git(chat['origins']['repo'], 'checkout', '-qb', 'trunk')
    tip = commit(chat['origins']['repo'], content='new default')
    sessions.workspace(chat['session'])
    assert f'planning moved from {old[:8]} to {new[:8]}. Changed files: plan' in prompt(chat)
    assert chat['session']['_starting_commit'] == tip


@pytest.mark.parametrize('old', [None, 'f' * 40])
def test_unknown_or_gone_old_commit(chat, old):
    folder, _ = prepare(chat)
    manifest = folder / 'repos/.commits.json'
    data = json.loads(manifest.read_text())
    if old:
        data['repo'] = old
    else:
        del data['repo']
    manifest.write_text(json.dumps(data))
    sessions.workspace(chat['session'])
    assert f'repo moved from {(old or "unknown")[:8]} to ' in prompt(chat)
    assert 'The changed files are not known.' in prompt(chat)


def test_changed_paths_bounded(chat):
    prepare(chat)
    commit(chat['origins']['repo'], **{f'file-{i:02}': 'text' for i in range(35)})
    sessions.workspace(chat['session'])
    assert 'Changed files: ' + ', '.join(f'file-{i:02}' for i in range(30)) + ', and 5 more' in prompt(chat)
    assert 'file-30' not in prompt(chat)


def test_gained_and_lost_repository(chat):
    folder, _ = prepare(chat)
    chat['session']['repositories'] = ['owner/other']
    _, paths = sessions.workspace(chat['session'])
    assert (paths[0] / 'content').read_text() == 'first'
    assert not (folder / 'repos/repo').exists()
    assert set(json.loads((folder / 'repos/.commits.json').read_text())) == {'other', sessions.PLANNING_EXPORT}


@pytest.mark.parametrize('resume', [None, 'saved'])
def test_remote_failure_keeps_copy_and_refreshes_others(chat, monkeypatch, caplog, resume):
    folder, paths = prepare(chat)
    old = git(chat['origins']['repo'], 'rev-parse', 'HEAD')
    chat['session']['cli_session_id'] = resume
    original = chat['adapter'].git
    def unavailable(clean, *args, **kwargs):
        if kwargs.get('auth'):
            raise subprocess.TimeoutExpired('https://credential@example.test', 30)
        return original(clean, *args, **kwargs)
    monkeypatch.setattr(chat['adapter'], 'git', unavailable)
    commit(chat['origins']['briefs'], content='new plan')
    assert sessions.workspace(chat['session']) == (folder, paths)
    notice = prompt(chat)
    assert f'repo could not be updated: you read commit {old[:8]} of ' in notice
    assert (paths[-1] / 'content').read_text() == 'new plan'
    assert chat['session']['_starting_commit'] == old
    assert 'fetch' in caplog.text and 'credential' not in caplog.text


def test_remote_failure_without_copy_fails(chat, monkeypatch):
    monkeypatch.setattr(chat['adapter'], 'locked_clean', Mock(side_effect=OSError('offline')))
    with pytest.raises(sessions.StateError):
        sessions.workspace(chat['session'])


@pytest.mark.parametrize('step', ['exchange', 'commits'])
def test_interrupted_refresh_recovers_actual_copy(chat, monkeypatch, step):
    from cplane import chat_workspace
    folder, paths = prepare(chat)
    old = git(chat['origins']['repo'], 'rev-parse', 'HEAD')
    new = commit(chat['origins']['repo'], content='second')
    target = 'exchange_directories' if step == 'exchange' else 'write_commits'
    with monkeypatch.context() as patch:
        patch.setattr(chat_workspace, target, Mock(side_effect=OSError('interrupted')))
        sessions.workspace(chat['session'])
    expected = old if step == 'exchange' else new
    assert chat['session']['_starting_commit'] == expected
    assert (paths[0] / 'content').read_text() == ('first' if step == 'exchange' else 'second')
    sessions.workspace(chat['session'])
    assert chat['session']['_starting_commit'] == new
    assert json.loads((folder / 'repos/.commits.json').read_text())['repo'] == new
    assert not list((folder / 'repos').glob('.refresh:*'))


@pytest.mark.parametrize('kind', ['link', 'file'])
def test_planted_temporary_name_never_followed(chat, kind):
    folder, _ = prepare(chat)
    outside = chat['work'] / 'outside'
    outside.mkdir()
    (outside / 'marker').write_text('safe')
    planted = folder / 'repos/.refresh:planted'
    if kind == 'link':
        planted.symlink_to(outside, target_is_directory=True)
    else:
        planted.write_text('planted')
    sessions.workspace(chat['session'])
    assert (outside / 'marker').read_text() == 'safe'
    assert not os.path.lexists(planted)


def test_fresh_session_existing_folder_and_missing_folder(chat):
    folder, paths = prepare(chat)
    chat['session']['cli_session_id'] = None
    commit(chat['origins']['repo'], content='fresh code')
    sessions.workspace(chat['session'])
    assert (paths[0] / 'content').read_text() == 'fresh code'
    assert prompt(chat) == 'current'
    shutil.rmtree(folder)
    sessions.workspace(chat['session'])
    assert (paths[0] / 'content').read_text() == 'fresh code'
    assert chat['session']['cli_session_id'] is None


def test_two_queued_turns_refresh_only_between_launches(chat, monkeypatch):
    folder, paths = prepare(chat)
    monkeypatch.setattr(sessions, 'RUNS', chat['work'])
    store = Mock()
    old = git(chat['origins']['repo'], 'rev-parse', 'HEAD')
    seen = []
    real_run = subprocess.run
    def launch(command, **kwargs):
        if command[0] == 'git':
            return real_run(command, **kwargs)
        seen.append((command[-1], (paths[0] / 'content').read_text()))
        commit(chat['origins']['repo'], content='second')
        assert (paths[0] / 'content').read_text() == seen[-1][1]
        return subprocess.CompletedProcess(command, 0, '{"type":"thread.started","thread_id":"saved"}\n'
            '{"type":"item.completed","item":{"type":"agent_message","text":"done"}}')
    monkeypatch.setattr(sessions.subprocess, 'run', launch)
    sessions.execute_turn(dict(id=1, text='first', session=chat['session']), store)
    # The second launch leaves the origin alone.
    def second(command, **kwargs):
        if command[0] == 'git':
            return real_run(command, **kwargs)
        seen.append((command[-1], (paths[0] / 'content').read_text()))
        return subprocess.CompletedProcess(command, 1, '')
    monkeypatch.setattr(sessions.subprocess, 'run', second)
    sessions.execute_turn(dict(id=2, text='second', session=chat['session']), store)
    assert seen[0] == ('first', 'first')
    assert f'repo moved from {old[:8]}' in seen[1][0]
    assert seen[1][1] == 'second'


def test_planning_outage_uses_copy(chat, monkeypatch):
    prepare(chat)
    old = git(chat['origins']['briefs'], 'rev-parse', 'HEAD')
    chat['origins']['briefs'].rename(chat['work'] / 'offline-briefs')
    sessions.workspace(chat['session'])
    assert f'planning could not be updated: you read commit {old[:8]}.' in prompt(chat)


def test_missing_copy_does_not_stop_other_refreshes(chat, monkeypatch):
    chat['session']['repositories'] = ['owner/repo', 'owner/other']
    original = chat['adapter'].git
    def unavailable(clean, *args, **kwargs):
        if clean.name == 'repo.git' and kwargs.get('auth'):
            raise OSError('offline')
        return original(clean, *args, **kwargs)
    monkeypatch.setattr(chat['adapter'], 'git', unavailable)
    with pytest.raises(sessions.StateError):
        sessions.workspace(chat['session'])
    assert (chat['work'] / 'session-1/repos/other/content').read_text() == 'first'
    assert (chat['work'] / 'session-1/repos/factory-planning-export/content').read_text() == 'first'


def test_recovery_manifest_write_failure_still_runs(chat, monkeypatch):
    from cplane import chat_workspace
    folder, paths = prepare(chat)
    new = commit(chat['origins']['repo'], content='second')
    with monkeypatch.context() as patch:
        patch.setattr(chat_workspace, 'write_commits', Mock(side_effect=OSError('disk')))
        sessions.workspace(chat['session'])
        sessions.workspace(chat['session'])
        assert chat['session']['_starting_commit'] == new
        assert (paths[0] / 'content').read_text() == 'second'
        assert f'repo could not be updated: you read commit {new[:8]}' in prompt(chat)
    sessions.workspace(chat['session'])
    assert json.loads((folder / 'repos/.commits.json').read_text())['repo'] == new


@pytest.mark.parametrize('component', ['repos', 'repos/repo', 'repos/factory-planning-export'])
def test_export_link_rejected_without_writing_target(chat, component):
    folder, _ = prepare(chat)
    path = folder / component
    shutil.rmtree(path)
    target = chat['work'] / 'target'
    target.mkdir()
    (target / 'marker').write_text('safe')
    path.symlink_to(target, target_is_directory=True)
    with pytest.raises(sessions.StateError, match='export replaced'):
        sessions.workspace(chat['session'])
    assert [p.name for p in target.iterdir()] == ['marker']


def test_failed_lost_copy_removal_keeps_turn_and_refreshes_others(chat, monkeypatch):
    from cplane import chat_workspace
    folder, paths = prepare(chat)
    chat['session']['repositories'].append('owner/other')
    sessions.workspace(chat['session'])
    chat['session']['repositories'] = ['owner/repo']
    new = commit(chat['origins']['repo'], content='second')
    remove = chat_workspace.shutil.rmtree
    def fail_lost(path, *args, **kwargs):
        if Path(path) == folder / 'repos/other':
            raise OSError('disk')
        return remove(path, *args, **kwargs)
    monkeypatch.setattr(chat_workspace.shutil, 'rmtree', fail_lost)
    sessions.workspace(chat['session'])
    assert (paths[0] / 'content').read_text() == 'second'
    assert chat['session']['_starting_commit'] == new
    assert 'other could not be updated:' in prompt(chat)


def test_run_record_names_refreshed_copy(chat, monkeypatch):
    prepare(chat)
    new = commit(chat['origins']['repo'], content='second')
    monkeypatch.setattr(sessions, 'RUNS', chat['work'])
    real_run = subprocess.run
    def launch(command, **kwargs):
        if command[0] == 'git':
            return real_run(command, **kwargs)
        return subprocess.CompletedProcess(command, 1, '')
    monkeypatch.setattr(sessions.subprocess, 'run', launch)
    store = Mock()
    sessions.execute_turn(dict(id=9, text='current', session=chat['session']), store)
    assert store.run_record_add.call_args.kwargs['starting_commit'] == new


def test_interrupted_journal_write_removed_before_refresh(chat):
    folder, paths = prepare(chat)
    stage = folder / 'repos/.refresh:interrupted'
    stage.mkdir(mode=0o700)
    (stage / 'swap.json').write_text('{"name":')
    (stage / 'tree').mkdir()
    new = commit(chat['origins']['repo'], content='second')
    sessions.workspace(chat['session'])
    assert (paths[0] / 'content').read_text() == 'second'
    assert chat['session']['_starting_commit'] == new
    assert not stage.exists()


def test_busy_clean_clone_waits_for_release(chat):
    import fcntl
    import threading
    prepare(chat)
    clean = chat['adapter'].clean('owner/repo')
    with (clean.parent / '.repo.git.lock').open('r') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        timer = threading.Timer(0.1, lambda: fcntl.flock(lock, fcntl.LOCK_UN))
        timer.start()
        try:
            sessions.workspace(chat['session'])
        finally:
            timer.join()
    assert 'could not be updated' not in prompt(chat)


def test_busy_clean_clone_times_out(chat, monkeypatch):
    import fcntl
    from cplane import chat_workspace
    prepare(chat)
    monkeypatch.setattr(chat_workspace, 'REFRESH_TIMEOUT', 0.1)
    clean = chat['adapter'].clean('owner/repo')
    with (clean.parent / '.repo.git.lock').open('r') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        sessions.workspace(chat['session'])
    assert 'repo could not be updated: you read commit ' in prompt(chat)


def test_metadata_read_failure_uses_safe_copy(chat, monkeypatch):
    from cplane import chat_workspace
    prepare(chat)
    read = chat_workspace.read_json
    def unavailable(path):
        if path.name == '.commits.json':
            raise OSError('disk')
        return read(path)
    monkeypatch.setattr(chat_workspace, 'read_json', unavailable)
    sessions.workspace(chat['session'])
    assert 'repo could not be updated: you read commit ' in prompt(chat)


def test_linked_metadata_never_read_or_written_through(chat):
    folder, _ = prepare(chat)
    metadata = folder / 'repos/.commits.json'
    metadata.unlink()
    target = chat['work'] / 'outside.json'
    target.write_text('private synthetic marker')
    metadata.symlink_to(target)
    sessions.workspace(chat['session'])
    assert target.read_text() == 'private synthetic marker'
    assert not metadata.is_symlink()
    assert 'repo' in json.loads(metadata.read_text())


def test_queued_database_turns_refresh_between_claims(chat, pg_store, monkeypatch):
    seed_model_choices(pg_store)
    sid = pg_store.create_session('factory', 'Synthetic', 'codex', 'synthetic', ['owner/repo'])
    pg_store.session_messages('factory', sid, 'first')
    pg_store.session_messages('factory', sid, 'second')
    first = pg_store.claim_session_turn()
    assert first['session']['id'] == sid
    assert pg_store.claim_session_turn() is None
    monkeypatch.setattr(sessions, 'RUNS', chat['work'])
    seen = []
    real_run = subprocess.run
    def launch(command, **kwargs):
        if command[0] == 'git':
            return real_run(command, **kwargs)
        content = chat['work'] / f'session-{sid}/repos/repo/content'
        seen.append((command[-1], content.read_text()))
        if len(seen) == 1:
            commit(chat['origins']['repo'], content='second')
            assert content.read_text() == 'first'
        return subprocess.CompletedProcess(command, 0, '{"type":"thread.started","thread_id":"saved"}\n'
            '{"type":"item.completed","item":{"type":"agent_message","text":"done"}}')
    monkeypatch.setattr(sessions.subprocess, 'run', launch)
    sessions.execute_turn(first, pg_store)
    second = pg_store.claim_session_turn()
    assert second['text'] == 'second' and second['session']['cli_session_id'] == 'saved'
    sessions.execute_turn(second, pg_store)
    assert seen[0][1] == 'first' and seen[1][1] == 'second'
    assert 'repo moved from ' in seen[1][0]
    messages = pg_store.session_messages('factory', sid)
    assert [row['text'] for row in messages] == ['first', 'second', 'done', 'done']
    assert pg_store.chat_show(sid)['closed_sessions'] == []


def test_planning_changed_paths_preserve_whitespace(chat):
    prepare(chat)
    commit(chat['origins']['briefs'], **{' leading.md': 'new', 'line\nname.md': 'new'})
    sessions.workspace(chat['session'])
    assert 'Changed files:  leading.md, "line\\nname.md"' in prompt(chat)


def test_folder_checked_again_after_refresh(chat, monkeypatch):
    folder, _ = prepare(chat)
    commit(chat['origins']['repo'], content='second')
    export = sessions.export_tree
    def replaced(*args, **kwargs):
        result = export(*args, **kwargs)
        folder.chmod(0o1777)
        return result
    monkeypatch.setattr(sessions, 'export_tree', replaced)
    with pytest.raises(sessions.StateError, match='Workspace unavailable'):
        sessions.workspace(chat['session'])
