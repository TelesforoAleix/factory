"""Chat turns read synthetic Git origins, never live repositories."""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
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
    monkeypatch.setattr(sessions.chat_workspace, 'refresh_instructions', lambda *_: False)
    # Only Linux has renameat2, and there the real exchange runs.
    if sys.platform != 'linux':
        def exchange(source, destination):
            spare = Path(f'{source}.spare')
            os.rename(source, spare)
            os.rename(destination, source)
            os.rename(spare, destination)
        monkeypatch.setattr(sessions.chat_workspace, 'exchange_directories', exchange)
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


# The instructions of a chat folder: the installed files are the record.
REFRESH = sessions.chat_workspace.refresh_instructions
INSTALL = sessions.skills.install
CHANGES = ['layer', 'card', 'skill', 'added', 'removed', 'switched', 'summary']


class Crash(BaseException):
    """The process ends here: no handler of the service runs."""


@pytest.fixture
def live(chat, tmp_path, monkeypatch):
    """A chat whose Handbook and skills are synthetic copies, installed for real."""
    from cplane import chat_workspace, handbook, skills
    monkeypatch.setattr(chat_workspace, 'refresh_instructions', REFRESH)
    monkeypatch.setattr(skills, 'install', INSTALL)
    handbook_root, skill_root, summary = (tmp_path / name for name in ('handbook', 'skills', 'summary'))
    (handbook_root / 'roles').mkdir(parents=True)
    skill_root.mkdir()
    summary.mkdir()
    (handbook_root / 'operating-system.md').write_text('# Core\nFirst rule.\n')
    (handbook_root / 'orchestration.md').write_text('# Orchestration\n')
    (summary / 'direction-summary.md').write_text('First direction.\n')
    monkeypatch.setattr(handbook, 'ROOT', handbook_root)
    monkeypatch.setattr(handbook, 'BRIEFS', summary)
    monkeypatch.setattr(skills, 'ROOT', skill_root)
    monkeypatch.setattr(sessions, 'RUNS', chat['work'])
    monkeypatch.setattr(sessions, 'WORKSHOP_KINDS', ())  # No store and no socket behind these turns.
    monkeypatch.setenv('CPLANE_REVISION', 'a' * 40)
    chat['session'].update(kind='project', skill_names=['brief', 'cut'])
    chat.update(handbook=handbook_root, skills=skill_root, summary=summary / 'direction-summary.md',
                store=Mock(), turns=0, names=['brief', 'cut'], folder=chat['work'] / 'session-1')
    chat['store'].fresh_session_context.return_value = 'background'
    for name in ('brief', 'cut'):
        write_skill(chat, name, 'First text')
    write_card(chat, ['brief', 'cut'])
    real_run = subprocess.run
    def launch(command, **kwargs):
        if command[0] == 'git':
            return real_run(command, **kwargs)
        chat['command'] = command
        output = ('{"session_id":"saved","result":"done"}' if chat['session']['tool'] == 'claude' else
                  '{"type":"thread.started","thread_id":"saved"}\n'
                  '{"type":"item.completed","item":{"type":"agent_message","text":"done"}}')
        return subprocess.CompletedProcess(command, 0, output)
    monkeypatch.setattr(sessions.subprocess, 'run', launch)
    return chat


def write_skill(live, name, text):
    (live['skills'] / f'{name}.md').write_text(
        '--- ' + json.dumps(dict(name=name, description=f'{name} description')) + f'\n{text}\n')


def write_card(live, names, text='First card'):
    (live['handbook'] / 'roles/project-orchestrator.md').write_text('--- ' + json.dumps(
        dict(role='project-orchestrator', orchestration=True, skills=names)) + f'\n# Card\n{text}\n')


def take(live):
    """One turn as the service claims and runs it; the row of the chat is kept as the store keeps it."""
    live['turns'] += 1
    live['store'].reset_mock()
    live['command'] = None
    row = live['session']
    current = None if live['names'] is None else dict(skill_names=live['names'], skill_version='now')
    session = dict(row, _restart=live['turns'] > 1, _current_skills=current)
    turn = dict(id=live['turns'], text='current', automatic=False, session=session)
    sessions.execute_turn(turn, live['store'])
    if live['command']:
        row.update(cli_session_id='saved', workspace_ready=True)
    return turn


def outcome(live):
    """What ended the working memory before the turn, and whether the turn resumed."""
    prompt = live['command'][-1]
    resumed = 'resume' in live['command'] or '--resume' in live['command']
    assert ('background\n\nCurrent message:\ncurrent' in prompt) == (not resumed)
    return [call.args[1] if len(call.args) > 1 else 'workspace'
            for call in live['store'].restart_session_workspace.call_args_list], resumed


def stored(folder, names=('AGENTS.md', 'CLAUDE.md', '.claude', '.agents')):
    """Identity, mode, time and content, so that any write shows."""
    result = {}
    for name in names:
        top = folder / name
        for path in [top, *(sorted(top.rglob('*')) if top.is_dir() else [])]:
            info = os.lstat(path)
            result[str(path.relative_to(folder))] = (
                info.st_ino, info.st_mode, info.st_mtime_ns, path.read_bytes() if path.is_file() else None)
    return result


def assert_current(live):
    from cplane import skills
    folder = live['folder']
    expected = skills.instruction_files(*sessions.chat_instructions(
        dict(live['session'], _current_skills=dict(skill_names=live['names'], skill_version='now'))))
    found = {path: (stat.S_IMODE(mode), content) for path, (_, mode, _, content) in stored(
        folder, [name for name in skills.ENTRIES if os.path.lexists(folder / name)]).items()}
    assert found == expected
    assert not list(folder.glob('.instructions-*'))


def change(live, what):
    if what == 'layer':
        (live['handbook'] / 'operating-system.md').write_text('# Core\nSecond rule.\n')
    elif what == 'card':
        write_card(live, ['brief', 'cut'], 'Second card')
    elif what == 'skill':
        write_skill(live, 'cut', 'Second text')
    elif what == 'added':
        write_skill(live, 'extra', 'New skill')
        write_card(live, ['brief', 'cut', 'extra'])
        live['names'] = ['brief', 'cut', 'extra']
    elif what == 'removed':
        (live['skills'] / 'cut.md').unlink()
        write_card(live, ['brief'])
        live['names'] = ['brief']
    elif what == 'switched':
        live['names'] = ['brief']
    elif what == 'summary':
        live['summary'].write_text('Second direction.\n')


@pytest.mark.parametrize('tool', ['codex', 'claude'])
def test_equal_instructions_of_another_commit_write_nothing(live, monkeypatch, tool):
    live['session']['tool'] = tool
    take(live)
    assert_current(live)
    before = stored(live['folder'])
    monkeypatch.setenv('CPLANE_REVISION', 'b' * 40)
    for _ in range(2):
        take(live)
        assert outcome(live) == ([], True)
        assert stored(live['folder']) == before
    assert (live['folder'] / 'AGENTS.md').read_text().startswith('Handbook ' + 'a' * 40 + '\n')


@pytest.mark.parametrize('tool', ['codex', 'claude'])
@pytest.mark.parametrize('opened', [True, False])
@pytest.mark.parametrize('what', CHANGES)
def test_changed_instructions_reach_the_next_turn(live, monkeypatch, tool, opened, what):
    live['session']['tool'] = tool
    take(live)
    folder = live['folder']
    (folder / 'notes').mkdir()
    (folder / 'notes/agent.md').write_text('The agent keeps this.')
    # The refresh of the copies rewrites only its own commit file.
    others = ['notes', 'repos/repo', 'repos/' + sessions.PLANNING_EXPORT, 'planning']
    kept = stored(folder, others)
    if not opened:
        live['session']['cli_session_id'] = None
    monkeypatch.setenv('CPLANE_REVISION', 'b' * 40)
    change(live, what)
    take(live)
    assert outcome(live) == (['handbook'] if opened else [], False)
    assert_current(live)
    assert (folder / 'CLAUDE.md').read_text().startswith('Handbook ' + 'b' * 40 + '\n')
    assert stored(folder, others) == kept
    renewed = stored(folder)
    take(live)
    assert outcome(live) == ([], True)
    assert stored(folder) == renewed


def test_renewed_session_gets_no_notice_of_moved_code(live):
    """The notice speaks of the last turn, which a fresh session does not remember."""
    take(live)
    commit(live['origins']['repo'], content='second')
    change(live, 'layer')
    take(live)
    assert outcome(live) == (['handbook'], False)
    assert 'moved from' not in live['command'][-1]
    assert (live['folder'] / 'repos/repo/content').read_text() == 'second'


@pytest.mark.parametrize('opened', [True, False])
def test_folder_of_the_first_day_is_renewed(live, opened):
    take(live)
    folder = live['folder']
    (folder / 'CLAUDE.md').unlink()
    shutil.rmtree(folder / '.agents')
    (folder / 'AGENTS.md').write_text('# Enabled skills\n')
    if not opened:
        live['session']['cli_session_id'] = None
    take(live)
    assert outcome(live) == (['handbook'] if opened else [], False)
    assert_current(live)


def test_chat_without_a_role_follows_its_skills_only(live):
    live['session']['kind'] = 'legacy'
    take(live)
    assert_current(live)
    assert (live['folder'] / 'AGENTS.md').read_text().startswith('# Enabled skills\n')
    before = stored(live['folder'])
    change(live, 'layer')
    take(live)
    assert outcome(live) == ([], True) and stored(live['folder']) == before
    change(live, 'skill')
    take(live)
    assert outcome(live) == (['handbook'], False)
    assert_current(live)


def test_chat_losing_its_last_skill_loses_both_skill_folders(live):
    take(live)
    live['names'] = []
    take(live)
    assert outcome(live) == (['handbook'], False)
    assert_current(live)
    assert not (live['folder'] / '.claude').exists() and not (live['folder'] / '.agents').exists()


def test_private_umask_and_private_files_are_renewed_readable(live):
    take(live)
    (live['folder'] / 'AGENTS.md').chmod(0o600)  # The agent could not read this.
    previous = os.umask(0o077)
    try:
        take(live)
    finally:
        os.umask(previous)
    assert outcome(live) == (['handbook'], False)
    assert_current(live)


@pytest.mark.parametrize('opened', [True, False])
@pytest.mark.parametrize('kind', ['owner', 'link', 'type', 'hardlink', 'writable'])
@pytest.mark.parametrize('entry', ['AGENTS.md', 'CLAUDE.md', '.claude', '.agents'])
def test_entry_that_is_not_the_service_s_loses_the_folder(live, monkeypatch, entry, kind, opened):
    take(live)
    folder, outside = live['folder'], live['work'] / 'outside'
    outside.mkdir()
    (outside / 'private').write_text('never read')
    path = folder / entry
    directory = path.is_dir()
    foreign = set()
    if kind == 'link':
        shutil.rmtree(path) if directory else path.unlink()
        path.symlink_to(outside if directory else outside / 'private')
    elif kind == 'type':
        shutil.rmtree(path) if directory else path.unlink()
        path.write_text('a file') if directory else path.mkdir()
    elif kind == 'hardlink':
        if directory:
            pytest.skip('directories have no hard links')
        path.unlink()
        os.link(outside / 'private', path)
    elif kind == 'writable':
        path.chmod(0o775 if directory else 0o664)
    else:
        foreign.add(os.lstat(path).st_ino)
        for name in ('stat', 'fstat'):
            def owner(*args, _original=getattr(os, name), **kwargs):
                info = _original(*args, **kwargs)
                if info.st_ino not in foreign:
                    return info
                fields = list(info)
                fields[4] = os.geteuid() + 1
                return os.stat_result(fields)
            monkeypatch.setattr(os, name, owner)
    removed = []
    def remove(target, role):
        removed.append((target, role))
        foreign.clear()
        shutil.rmtree(target)
    monkeypatch.setattr(fence, 'remove', remove)
    (folder / 'agent-file').write_text('lost with the folder')
    if not opened:
        live['session']['cli_session_id'] = None
    take(live)
    assert removed == [(folder, 'work')]
    assert outcome(live) == (['workspace'], False)
    assert_current(live)
    assert not (folder / 'agent-file').exists()
    assert (outside / 'private').read_text() == 'never read'
    take(live)
    assert outcome(live) == ([], True) and len(removed) == 1


@pytest.mark.parametrize('opened', [True, False])
@pytest.mark.parametrize('what', ['layer', 'skill'])
@pytest.mark.parametrize('placed', range(5))
def test_crash_after_each_rename_is_repaired(live, monkeypatch, placed, what, opened):
    from cplane import chat_workspace
    take(live)
    change(live, what)
    original, done = chat_workspace.place, []
    with monkeypatch.context() as patch:
        def place(*args):
            if len(done) == placed:
                raise Crash()
            original(*args)
            done.append(args)
        def remove(*args):
            raise Crash()
        patch.setattr(chat_workspace, 'place', place)
        if placed == 4:
            patch.setattr(chat_workspace, 'remove_leftover', remove)
        with pytest.raises(Crash):
            take(live)
    assert len(done) == placed
    assert len(list(live['folder'].glob('.instructions-*'))) == 1
    if not opened:
        live['session']['cli_session_id'] = None
    take(live)
    # All four are in place after the last rename: only the leftover goes.
    changed = placed < 4
    assert outcome(live) == (['handbook'] if changed and opened else [], opened and not changed)
    assert_current(live)
    take(live)
    assert outcome(live) == ([], True)


def test_leftovers_go_and_the_agent_s_entries_stay(live, monkeypatch):
    take(live)
    folder = live['folder']
    empty, own, link = (folder / f'.instructions-{name}' for name in ('empty', 'agent', 'link'))
    empty.mkdir(mode=0o700)
    (empty / '.claude').mkdir()
    own.mkdir(mode=0o755)
    link.symlink_to(live['work'], target_is_directory=True)
    before = stored(folder)
    take(live)
    assert outcome(live) == ([], True)
    assert stored(folder) == before
    assert not empty.exists() and own.is_dir() and link.is_symlink()


@pytest.mark.parametrize('failure', ['broken skill', 'unknown skills', 'missing card', 'disk', 'full staging', 'rename'])
def test_failure_runs_on_the_installed_instructions_and_tries_again(live, monkeypatch, caplog, failure):
    from cplane import chat_workspace, skills
    take(live)
    folder = live['folder']
    before = stored(folder)
    change(live, 'layer')
    full = Mock(side_effect=OSError('PRIVATE disk full'))
    with monkeypatch.context() as patch:
        if failure == 'broken skill':
            (live['skills'] / 'cut.md').write_text('PRIVATE broken')
            step = 'building'
        elif failure == 'unknown skills':
            patch.setitem(live, 'names', None)
            step = 'building'
        elif failure == 'missing card':
            card = live['handbook'] / 'roles/project-orchestrator.md'
            card.rename(card.with_suffix('.away'))
            step = 'building'
        elif failure == 'disk':
            patch.setattr(chat_workspace.tempfile, 'mkdtemp', full)
            step = 'staging'
        elif failure == 'full staging':
            patch.setattr(skills, 'install', full)
            step = 'staging'
        else:
            patch.setattr(chat_workspace, 'place', full)
            step = 'replacing .claude'
        take(live)
        assert outcome(live) == ([], True)
        assert stored(folder) == before
        assert f'session-1 failed at {step}' in caplog.text and 'PRIVATE' not in caplog.text
    if failure == 'broken skill':
        write_skill(live, 'cut', 'First text')
    if failure == 'missing card':
        card.with_suffix('.away').rename(card)
    take(live)
    assert outcome(live) == (['handbook'], False)
    assert_current(live)


def test_failure_between_renames_closes_the_session_when_it_ends(live, monkeypatch):
    """The index does not name the text of a skill: only the leftover tells what is missing."""
    from cplane import chat_workspace
    take(live)
    change(live, 'skill')
    original = chat_workspace.place
    def place(new, old):
        if old.name == 'AGENTS.md':
            raise OSError('synthetic')
        original(new, old)
    with monkeypatch.context() as patch:
        patch.setattr(chat_workspace, 'place', place)
        for _ in range(3):
            take(live)
            assert outcome(live) == ([], True)
        assert len(list(live['folder'].glob('.instructions-*'))) == 1
    take(live)
    assert outcome(live) == (['handbook'], False)
    assert_current(live)


def test_failed_cleanup_does_not_close_the_next_session(live, monkeypatch, caplog):
    from cplane import chat_workspace
    take(live)
    change(live, 'layer')
    with monkeypatch.context() as patch:
        patch.setattr(chat_workspace.shutil, 'rmtree', Mock(side_effect=OSError('synthetic')))
        take(live)
        assert outcome(live) == (['handbook'], False)
        assert 'session-1 failed at cleanup' in caplog.text
        take(live)
        assert outcome(live) == ([], True)
    take(live)
    assert outcome(live) == ([], True)
    assert_current(live)


@pytest.mark.parametrize('stage', ['existing', 'new'])
def test_failure_without_instructions_fails_the_turn(live, stage):
    if stage == 'existing':
        take(live)
        (live['folder'] / 'AGENTS.md').unlink()
    (live['skills'] / 'cut.md').write_text('broken')
    turn = take(live)
    assert live['command'] is None
    live['store'].finish_session_turn.assert_called_once_with(turn, 'Workspace could not be prepared.', failed=True)
    live['session']['cli_session_id'] = None
    write_skill(live, 'cut', 'First text')
    take(live)
    assert outcome(live) == ([], False)
    assert_current(live)


@pytest.mark.parametrize('lost', [False, True])
def test_home_lab_planning_stays_and_a_lost_folder_is_prepared_again(live, monkeypatch, lost):
    monkeypatch.setattr(sessions, 'own', lambda *args, **kwargs: None)
    prepared, refreshed = [], []
    class Planning:
        moved = waiting = None
        def __init__(self, session):
            self.clean = live['work'] / 'planning-clone'
        def prepare(self, destination):
            self.clean.mkdir()  # As the real one: an existing clone is refused.
            (self.clean / 'number').write_text(str(len(prepared)))
            destination.mkdir()
            (destination / 'plan.md').write_text('committed')
            prepared.append(destination)
        def refresh(self, folder, runs):
            refreshed.append((folder, runs))
        def deliver(self, copy, run):
            return []
    monkeypatch.setattr(sessions, 'Planning', Planning)
    monkeypatch.setattr(fence, 'own', lambda *args, **kwargs: None)
    live['session'].update(area='homelab', kind='project')
    take(live)
    planning = live['folder'] / 'planning'
    assert refreshed == []  # A new copy is current.
    (planning / 'plan.md').write_text('not committed yet')
    before = stored(live['folder'], ['planning'])
    if lost:
        shutil.rmtree(live['folder'] / '.agents')
        (live['folder'] / '.agents').write_text('planted')
    else:
        change(live, 'layer')
    take(live)
    assert_current(live)
    if lost:
        assert outcome(live) == (['workspace'], False)
        assert len(prepared) == 2 and (planning / 'plan.md').read_text() == 'committed'
        aside, = live['work'].glob('planning-clone.lost-*')
        assert (aside / 'number').read_text() == '0' and refreshed == []
    else:
        assert refreshed == [(live['folder'], sessions.RUNS)]
        assert outcome(live) == (['handbook'], False)
        assert len(prepared) == 1 and stored(live['folder'], ['planning']) == before


def test_copy_that_a_turn_needs_is_missing_renews_no_planning(chat, monkeypatch):
    """The notice of a renewal would be lost with the turn."""
    from cplane import chat_workspace
    folder, _ = prepare(chat)
    renewed = Mock()
    monkeypatch.setattr(chat_workspace, 'refresh_planning', renewed)
    sessions.workspace(chat['session'])
    renewed.assert_not_called()  # Only a Home Lab chat has a writable copy.
    chat['session'].update(area='homelab', repositories=['owner/other'])
    monkeypatch.setattr(chat['adapter'], 'locked_clean', Mock(side_effect=OSError('offline')))
    with pytest.raises(sessions.StateError, match='unavailable'):
        sessions.workspace(chat['session'])
    renewed.assert_not_called()
    chat['session']['repositories'] = []
    sessions.workspace(chat['session'])
    assert renewed.call_args.args[:2] == (chat['session'], folder)


def test_local_git_that_does_not_return(tmp_path, monkeypatch):
    from cplane import chat_workspace
    monkeypatch.setattr(sessions, '_trusted_export_clone', lambda clone, owner_uid: clone)
    limits = []
    def run(args, **kwargs):
        limits.append(kwargs['timeout'])
        raise subprocess.TimeoutExpired(args, kwargs['timeout'], 'secret-output')
    monkeypatch.setattr(chat_workspace.subprocess, 'run', run)
    with pytest.raises(sessions.StateError) as error:
        chat_workspace.local_git(tmp_path / 'secret-clone', 'rev-parse', 'HEAD')
    assert 'secret' not in str(error.value) and error.value.__suppress_context__
    with pytest.raises(subprocess.TimeoutExpired):
        chat_workspace.local_git(tmp_path / 'secret-clone', 'rev-parse', 'HEAD', timeout=5)
    assert limits == [60, 5]
