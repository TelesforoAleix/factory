"""Real synthetic repositories at the bundle/host trust boundary; no Docker/network."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from cplane import fence, planning, sessions
from cplane.state import StateError


@pytest.fixture(params=[False, True], ids=['default-root', 'custom-root'])
def delivery(tmp_path, monkeypatch, request):
    return prepared_delivery(tmp_path, monkeypatch, request.param)


def prepared_delivery(tmp_path, monkeypatch, sessions_root_override):
    monkeypatch.setattr(fence, 'ROOT_UID', os.getuid())
    monkeypatch.setattr(fence, 'CLI_UID', os.getuid())
    monkeypatch.setattr(fence, 'CLI_GID', os.getgid())
    clean_root = tmp_path / 'clean'
    clean_root.mkdir(mode=0o700)
    monkeypatch.setattr(fence, 'CLEAN_ROOT', clean_root)
    monkeypatch.delenv('CPLANE_SESSIONS_CLEAN_ROOT', raising=False)
    sessions_root = tmp_path / ('custom-sessions' if sessions_root_override else 'clean-sessions')
    if sessions_root_override:
        monkeypatch.setenv('CPLANE_SESSIONS_CLEAN_ROOT', str(sessions_root))
    monkeypatch.setenv('CPLANE_PLANNING_REMOTE', 'git@github.com:synthetic/planning.git')
    for role in ('AUTHOR', 'COMMITTER'):
        monkeypatch.setenv(f'GIT_{role}_NAME', 'Synthetic')
        monkeypatch.setenv(f'GIT_{role}_EMAIL', 'synthetic@example.invalid')
    real_run = subprocess.run

    def git(repo, *args):
        return real_run(['git', '-C', str(repo), '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false',
                         *map(str, args)], capture_output=True, text=True, check=True).stdout.strip()

    seed = tmp_path / 'seed'
    seed.mkdir(mode=0o700)
    git(seed, 'init', '-b', 'main', '--template=')
    (seed / 'brief.md').write_text('base\n')
    git(seed, 'add', '.')
    git(seed, 'commit', '-m', 'base')
    remote = tmp_path / 'remote.git'
    git(seed, 'clone', '--bare', seed, remote)
    adapter = planning.Planning(dict(id=1, area='homelab'))
    copy = tmp_path / 'copy'
    run = tmp_path / 'run'
    run.mkdir(mode=0o700)
    (run / 'io').mkdir(mode=0o700)
    calls = []
    selected = [None]

    def execute(args, **kwargs):
        calls.append((args, kwargs))
        for key in (planning.READ_KEY, planning.WRITE_KEY):
            assert str(key) not in str(args)
            assert str(key) not in str(kwargs.get('cwd', ''))
        ssh = kwargs.get('env', {}).get('GIT_SSH_COMMAND', '')
        if ssh:
            key = planning.WRITE_KEY if 'push' in args else planning.READ_KEY
            assert 'push' in args or 'fetch' in args
            assert f'-i {key}' in ssh
            assert '-o IdentitiesOnly=yes' in ssh
            assert f'-o UserKnownHostsFile={planning.KNOWN_HOSTS}' in ssh
        if args[0] == os.environ.get('CPLANE_FENCE_COMMAND', 'factory-cli'):
            assert not ssh
        if args[0] == os.environ.get('CPLANE_FENCE_COMMAND', 'factory-cli'):
            assert args[1] == 'bundle'
            repo, output = (Path(args[args.index(name) + 1]) for name in ('--repo', '--run'))
            assert repo.is_dir() and not repo.is_symlink(), 'the launcher rejects links'
            if selected[0]:
                shutil.copyfile(selected[0], output / 'branch.bundle')
            else:
                git(repo, 'bundle', 'create', output / 'branch.bundle', 'HEAD',
                    'refs/heads/' + adapter.branch)
            return subprocess.CompletedProcess(args, 0)
        assert args[:3] == ['git', '-C', str(adapter.clean)], 'host Git entered untrusted copy'
        if 'remote' in args and args[-3:-1] == ['add', 'origin']:
            args = [*args[:-1], str(remote)]
        return real_run(args, **kwargs)

    monkeypatch.setattr(subprocess, 'run', execute)
    adapter.prepare(copy)
    assert adapter.clean == sessions_root / 'planning-sessions/session-1'
    assert list(clean_root.iterdir()) == []
    with pytest.raises(FileExistsError):
        adapter.prepare(tmp_path / 'second-copy')
    base = git(remote, 'rev-parse', 'main')
    marker = tmp_path / 'HOST-HOOK-RAN'
    for repo in (copy, adapter.clean):
        hooks = repo / '.git/hooks'
        hooks.mkdir(exist_ok=True)
        for hook in ('pre-push', 'post-checkout', 'pre-rebase', 'post-rewrite', 'monitor'):
            script = hooks / hook
            script.write_text('#!/bin/sh\ntouch ' + str(marker) + '\n')
            script.chmod(0o755)
        git(repo, 'config', 'core.fsmonitor', str(hooks / 'monitor'))
    calls.clear()
    return dict(adapter=adapter, copy=copy, run=run, git=git, remote=remote, seed=seed,
                base=base, marker=marker, calls=calls, selected=selected, root=tmp_path)


def commit(d, name='brief.md', text='session\n'):
    path = d['copy'] / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    d['git'](d['copy'], 'add', '.')
    d['git'](d['copy'], 'commit', '-m', 'session change')
    return d['git'](d['copy'], 'rev-parse', 'HEAD')


def publish(d):
    return d['adapter'].deliver(d['copy'], d['run'])


def test_delivery_no_hooks_credentials_or_replay(delivery, caplog, monkeypatch):
    monkeypatch.setenv('CPLANE_FENCE_COMMAND', 'homelab-fence')
    d = delivery
    tip = commit(d)
    assert publish(d) == [tip]
    assert any(args[:2] == ['homelab-fence', 'bundle'] for args, _ in d['calls'])
    assert d['git'](d['remote'], 'rev-parse', 'main') == tip
    assert publish(d) == []
    tip2 = commit(d, 'next.md', 'next\n')
    assert publish(d) == [tip2]
    assert not d['marker'].exists()
    pushes = [(args, kw) for args, kw in d['calls'] if 'push' in args]
    assert len(pushes) == 2
    assert all(str(planning.WRITE_KEY) in kw['env']['GIT_SSH_COMMAND'] for _, kw in pushes)
    assert all(str(planning.WRITE_KEY) not in str(kw.get('env', {}))
               for args, kw in d['calls'] if 'push' not in args)
    fetches = [(args, kw) for args, kw in d['calls']
               if 'fetch' in args and 'origin' in args]
    assert len(fetches) == 2
    assert all(str(planning.READ_KEY) in kw['env']['GIT_SSH_COMMAND'] for _, kw in fetches)
    assert all(str(planning.READ_KEY) not in str(kw.get('env', {}))
               for args, kw in d['calls'] if not ('fetch' in args and 'origin' in args))
    for key in (planning.READ_KEY, planning.WRITE_KEY):
        assert str(key) not in caplog.text
    for path in d['root'].rglob('*'):
        if path.is_file():
            for key in (planning.READ_KEY, planning.WRITE_KEY):
                assert str(key).encode() not in path.read_bytes()


@pytest.mark.parametrize('name', ['code.py', '.github/readme.md', '.claude/guide.md',
                                 '.agents/guide.md', 'AGENTS.md', 'nested/AGENTS.md',
                                 'nested/.github/a.md', 'link.md'])
def test_forbidden_change_refuses_whole_delivery(delivery, name):
    d = delivery
    commit(d, 'allowed.md')
    if name == 'link.md':
        (d['copy'] / name).symlink_to('/etc/passwd')
        d['git'](d['copy'], 'add', '.')
        d['git'](d['copy'], 'commit', '-m', 'link')
    else:
        commit(d, name)
    with pytest.raises(StateError, match='refused'):
        publish(d)
    assert d['git'](d['remote'], 'rev-parse', 'main') == d['base']
    assert not any('push' in args for args, _ in d['calls'])
    assert not d['marker'].exists()


def test_transient_forbidden_change_is_refused(delivery):
    d = delivery
    commit(d, 'bad.py')
    d['git'](d['copy'], 'rm', 'bad.py')
    d['git'](d['copy'], 'commit', '-m', 'remove forbidden file')
    with pytest.raises(StateError, match='refused'):
        publish(d)
    assert d['git'](d['remote'], 'rev-parse', 'main') == d['base']


def test_unrelated_commit_is_refused(delivery):
    d = delivery
    d['git'](d['copy'], 'checkout', '--orphan', 'orphan')
    commit(d)
    d['git'](d['copy'], 'branch', '-f', d['adapter'].branch, 'HEAD')
    with pytest.raises(StateError, match='descend'):
        publish(d)
    assert d['git'](d['remote'], 'rev-parse', 'main') == d['base']


@pytest.mark.parametrize('conflict', [False, True])
def test_rebase_latest_main_and_conflict_stops(delivery, conflict):
    d = delivery
    commit(d)
    file = 'brief.md' if conflict else 'upstream.md'
    (d['seed'] / file).write_text('upstream\n')
    d['git'](d['seed'], 'add', '.')
    d['git'](d['seed'], 'commit', '-m', 'upstream')
    d['git'](d['seed'], 'push', str(d['remote']), 'main')
    latest = d['git'](d['remote'], 'rev-parse', 'main')
    if conflict:
        with pytest.raises(StateError, match='conflict'):
            publish(d)
        assert d['git'](d['remote'], 'rev-parse', 'main') == latest
        assert not any('push' in args for args, _ in d['calls'])
    else:
        pushed = publish(d)
        assert len(pushed) == 1
        assert d['git'](d['remote'], 'rev-parse', 'main^') == latest
        # Original copy stays on its own history; subsequent delivery replays
        # only the new commits, without duplicating the earlier rebased change.
        commit(d, 'second.md', 'second\n')
        assert len(publish(d)) == 1
        assert d['git'](d['remote'], 'rev-list', '--count', 'main') == '4'
    assert not d['marker'].exists()


@pytest.mark.parametrize('kind', ['extra', 'head'])
def test_bundle_ref_contract(delivery, kind):
    d = delivery
    commit(d)
    bundle = d['root'] / 'wrong.bundle'
    if kind == 'extra':
        d['git'](d['copy'], 'branch', 'extra')
        d['git'](d['copy'], 'bundle', 'create', bundle, '--all')
    else:
        d['git'](d['copy'], 'checkout', '--detach', 'HEAD~1')
        d['git'](d['copy'], 'bundle', 'create', bundle, 'HEAD', 'refs/heads/' + d['adapter'].branch)
    d['selected'][0] = bundle
    with pytest.raises(StateError, match='branch or HEAD'):
        publish(d)
    assert not any('push' in args for args, _ in d['calls'])


def test_factory_session_never_exports_or_pushes(delivery):
    d = delivery
    commit(d)
    d['adapter'].session['area'] = 'factory'
    assert publish(d) == []
    assert d['calls'] == []
    assert d['git'](d['remote'], 'rev-parse', 'main') == d['base']


@pytest.mark.parametrize(('step', 'notice'), [
    ('fetch', 'Planning fetch failed; no delivery confirmed.'),
    ('rebase', 'Planning rebase failed, possibly due to a conflict with main: nothing pushed. Resolve the conflicting changes in this session and try again.'),
    ('push', 'Planning push failed; no delivery confirmed.'),
])
def test_failed_delivery_step_has_safe_notice(delivery, monkeypatch, caplog, step, notice):
    d = delivery
    commit(d)
    execute = subprocess.run

    def fail_step(args, **kwargs):
        if args[0] == 'git' and step in args and (step != 'fetch' or 'origin' in args):
            return subprocess.CompletedProcess(args, 1, 'secret git output', 'secret git error')
        return execute(args, **kwargs)

    monkeypatch.setattr(subprocess, 'run', fail_step)
    with pytest.raises(StateError) as error:
        publish(d)
    assert str(error.value) == notice
    assert 'secret git' not in str(error.value)
    assert 'secret git' not in caplog.text


@pytest.mark.parametrize('shared_gid', [0, 1001, 21000], ids=['root-group', 'ci-group', 'fence-group'])
def test_homelab_workspace_git_copy_and_resume(delivery, monkeypatch, shared_gid):
    from unittest.mock import Mock
    d = delivery
    shutil.rmtree(d['adapter'].clean)
    # Exercise the fixture's substituted fence group independently of the host gid.
    monkeypatch.setattr(fence, 'CLI_GID', shared_gid)
    work = d['root'] / 'work'
    work.mkdir(mode=0o700)
    monkeypatch.setattr(sessions, 'WORK_ROOT', work)
    monkeypatch.setattr(sessions, 'Planning', lambda _: d['adapter'])
    monkeypatch.setattr(sessions.os, 'chown', Mock())
    # This fixture substitutes direct ownership; real privilege checks have separate coverage.
    monkeypatch.setattr('cplane.fence.require_ownership_support', lambda: None)
    real_lstat = Path.lstat

    def owner(path):
        info = real_lstat(path)
        if path == work / 'session-1':
            values = list(info)
            values[4] = os.geteuid()
            values[5] = fence.CLI_GID
            return os.stat_result(values)
        return info

    monkeypatch.setattr(Path, 'lstat', owner)
    session = dict(id=1, area='homelab', cli_session_id=None, repositories=[])
    folder, paths = sessions.workspace(session)
    assert paths == []
    sessions.os.chown.assert_called_with(folder, -1, shared_gid)
    assert sessions.session_directory(folder.lstat())
    assert (folder / 'planning/.git').is_dir()
    assert not (folder / 'planning/.git/hooks').exists()
    assert not (folder / 'planning/.git/objects/info/alternates').exists()
    assert d['git'](folder / 'planning', 'rev-parse', 'HEAD') == d['base']
    assert d['git'](folder / 'planning', 'remote', 'get-url', 'origin') == str(d['adapter'].clean)
    d['calls'].clear()
    session['cli_session_id'] = 'synthetic-resume'
    assert sessions.workspace(session) == (folder, paths)
    assert [('fetch' in args, 'push' in args) for args, kw in d['calls']
            if 'GIT_SSH_COMMAND' in kw['env']] == [(True, False)]


@pytest.mark.parametrize('notice', [None, 'Planning conflict with main: nothing pushed.'])
def test_turn_records_pushes_or_delivery_refusal(tmp_path, monkeypatch, notice):
    from unittest.mock import Mock
    monkeypatch.setattr(fence, 'ROOT_UID', os.getuid())
    turn = dict(id=7, text='synthetic', session=dict(
        id=1, area='homelab', tool='claude', model='synthetic', effort='medium', cli_session_id=None))
    monkeypatch.setattr(sessions, 'workspace', lambda _: (tmp_path, []))
    monkeypatch.setattr(sessions, 'RUNS', tmp_path)
    monkeypatch.setattr(sessions.os, 'chown', Mock())
    # This fixture substitutes direct ownership; real privilege checks have separate coverage.
    monkeypatch.setattr('cplane.fence.require_ownership_support', lambda: None)
    monkeypatch.setattr(sessions.subprocess, 'run', Mock(return_value=
                        subprocess.CompletedProcess([], 0, '{"session_id":"synthetic","result":"reply"}')))
    adapter = Mock()
    adapter.deliver.side_effect = StateError(notice) if notice else None
    adapter.deliver.return_value = ['a' * 40]
    monkeypatch.setattr(sessions, 'Planning', lambda _: adapter)
    store = Mock()
    store.fresh_session_context.return_value = 'background'
    sessions.execute_turn(turn, store)
    args = store.finish_session_turn.call_args
    assert args.args[2] == 'synthetic'
    assert args.kwargs == ({'delivery_notice': notice} if notice else {'planning_commits': ['a' * 40]})
    assert 'failed' not in args.kwargs


@pytest.mark.parametrize('override', [False, True])
@pytest.mark.parametrize('network', ['fetch', 'push'])
def test_planning_secret_settings(tmp_path, monkeypatch, override, network):
    import shlex
    from unittest.mock import Mock
    root = tmp_path / 'clean'
    root.mkdir(mode=0o700)
    monkeypatch.setattr(fence, 'CLEAN_ROOT', root)
    monkeypatch.setattr(fence, 'ROOT_UID', os.getuid())
    adapter = planning.Planning(dict(id=1))
    adapter.clean.mkdir(mode=0o700)
    settings = dict(CPLANE_BRIEFS_KEY=planning.READ_KEY,
                    CPLANE_PLANNING_WRITE_KEY=planning.WRITE_KEY,
                    CPLANE_BRIEFS_KNOWN_HOSTS=planning.KNOWN_HOSTS)
    for name in settings:
        monkeypatch.delenv(name, raising=False)
        if override:
            monkeypatch.setenv(name, str(tmp_path / (name + " quote's space")))
    execute = Mock(return_value=subprocess.CompletedProcess([], 0, '', ''))
    monkeypatch.setattr(planning.subprocess, 'run', execute)
    adapter.git(network, network=network)
    ssh = shlex.split(execute.call_args.kwargs['env']['GIT_SSH_COMMAND'])
    key_setting = 'CPLANE_PLANNING_WRITE_KEY' if network == 'push' else 'CPLANE_BRIEFS_KEY'
    expected_key = os.environ[key_setting] if override else str(settings[key_setting])
    expected_hosts = os.environ['CPLANE_BRIEFS_KNOWN_HOSTS'] if override else str(planning.KNOWN_HOSTS)
    assert ssh[ssh.index('-i') + 1] == expected_key
    assert 'UserKnownHostsFile=' + expected_hosts in ssh
    assert 'StrictHostKeyChecking=yes' in ssh
    other = 'CPLANE_BRIEFS_KEY' if network == 'push' else 'CPLANE_PLANNING_WRITE_KEY'
    assert (os.environ[other] if override else str(settings[other])) not in ssh


def test_default_planning_paths():
    assert str(planning.READ_KEY) == '/etc/factory/briefs-key/id_ed25519'
    assert str(planning.WRITE_KEY) == '/etc/factory/planning-write-key/id_ed25519'
    assert str(planning.KNOWN_HOSTS) == '/etc/factory/briefs-key/known_hosts'


@pytest.mark.parametrize('location', ['root', 'runner', 'traversal'])
def test_planning_git_stays_in_sessions_root(tmp_path, monkeypatch, location):
    runner_root = tmp_path / 'clean'
    monkeypatch.setattr(fence, 'CLEAN_ROOT', runner_root)
    monkeypatch.setenv('CPLANE_SESSIONS_CLEAN_ROOT', str(tmp_path / 'clean-sessions'))
    adapter = planning.Planning({'id': 1})
    adapter.clean = {
        'root': adapter.clean_root,
        'runner': runner_root / 'planning-sessions/session-1',
        'traversal': adapter.clean_root / '../clean/planning-sessions/session-1',
    }[location]
    with pytest.raises(StateError, match='outside clean clones'):
        adapter.git('status')


MOVED = 'The code you read changed since your last turn. Read a file again before you rely on it.\n'
ONLY_IN_PREVIOUS = 'Changes that were not committed are only in planning.previous, until the next renewal.'


class Crash(BaseException):
    """The service dies here: no handler of the code runs."""


@pytest.fixture
def home_lab(tmp_path, monkeypatch):
    """A Home Lab chat that had its first turn, on real repositories."""
    d = prepared_delivery(tmp_path, monkeypatch, False)
    shutil.rmtree(d['adapter'].clean)
    work, runs = d['root'] / 'work', d['root'] / 'runs'
    work.mkdir(mode=0o700)
    runs.mkdir(mode=0o700)
    monkeypatch.setattr(sessions, 'WORK_ROOT', work)
    monkeypatch.setattr(sessions, 'RUNS', runs)
    monkeypatch.setattr(sessions.os, 'chown', lambda *args, **kwargs: None)
    monkeypatch.setattr(fence, 'require_ownership_support', lambda: None)
    real_lstat = Path.lstat

    def grouped(path):
        info = real_lstat(path)
        if path != work / 'session-1':
            return info
        fields = list(info)
        fields[5] = fence.CLI_GID
        return os.stat_result(fields)

    monkeypatch.setattr(Path, 'lstat', grouped)
    d['session'] = dict(id=1, area='homelab', cli_session_id=None, repositories=[],
                        tool='codex', model='synthetic', effort='low')
    folder, _ = sessions.workspace(d['session'])
    d['session'].update(cli_session_id='saved', workspace_ready=True)
    d.update(folder=folder, copy=folder / 'planning', previous=folder / 'planning.previous',
             spare=folder / 'planning.next', runs=runs, delivered=0)
    d['calls'].clear()
    return d


def turn(d):
    """Prepare a turn; return what the chat is told before its message."""
    d['calls'].clear()
    sessions.workspace(d['session'])
    assert not any('push' in args for args, _ in d['calls']), 'nothing is pushed before a turn'
    assert not d['marker'].exists()
    prompt = sessions.turn_command(dict(id=1, text='MESSAGE', session=d['session']),
                                   d['folder'], [], d['runs'])[-1]
    return prompt.split('MESSAGE')[0].rstrip('\n')


def deliver(d):
    d['delivered'] += 1
    run = d['runs'] / f'session-turn-{d["delivered"]}'
    (run / 'io').mkdir(parents=True, mode=0o700)
    run.chmod(0o700)
    return planning.Planning(d['session']).deliver(d['copy'], run)


def upstream(d, name='upstream.md', text='upstream\n'):
    d['git'](d['seed'], 'pull', '-q', '--rebase', str(d['remote']), 'main')
    (d['seed'] / name).parent.mkdir(parents=True, exist_ok=True)
    (d['seed'] / name).write_text(text)
    d['git'](d['seed'], 'add', '.')
    d['git'](d['seed'], 'commit', '-m', 'upstream')
    d['git'](d['seed'], 'push', str(d['remote']), 'main')
    return main(d)


def main(d):
    return d['git'](d['remote'], 'rev-parse', 'main')


def tip(d, copy=None):
    return d['git'](copy or d['copy'], 'rev-parse', 'HEAD')


def ref(d, name):
    found = d['git'](d['adapter'].clean, 'for-each-ref', '--format=%(objectname)', 'refs/factory/' + name)
    return found or None


def count(d, what):
    return sum(what in args for args, _ in d['calls'])


def assert_renewed(d, base):
    assert tip(d) == base
    assert d['git'](d['copy'], 'rev-parse', '--abbrev-ref', 'HEAD') == 'session-1'
    assert d['git'](d['copy'], 'status', '--porcelain') == ''
    assert d['copy'].stat().st_mode & 0o777 == 0o700
    assert (ref(d, 'start'), ref(d, 'delivered'), ref(d, 'next')) == (base, base, None)
    assert not os.path.lexists(d['spare'])
    assert not list(d['runs'].glob('planning-*'))


def test_new_folder_is_not_refreshed_again(home_lab):
    d = home_lab
    shutil.rmtree(d['folder'])
    d['session'].update(cli_session_id=None, workspace_ready=False)
    assert turn(d) == ''
    assert sum('fetch' in args and 'origin' in args for args, _ in d['calls']) == 1


def test_main_unchanged_costs_one_fetch(home_lab):
    d = home_lab
    (d['copy'] / 'draft.md').write_text('not committed\n')
    inode = d['copy'].stat().st_ino
    assert turn(d) == ''
    assert (count(d, 'fetch'), count(d, 'bundle'), count(d, 'clone')) == (1, 0, 0)
    fetch, = [kw for args, kw in d['calls'] if 'fetch' in args]
    assert 0 < fetch['timeout'] <= 30
    assert d['copy'].stat().st_ino == inode and (d['copy'] / 'draft.md').exists()
    assert not os.path.lexists(d['previous'])


@pytest.mark.parametrize('resumed', [True, False])
def test_main_moved_renews_a_delivered_copy(home_lab, resumed):
    d = home_lab
    old, new = tip(d), upstream(d)
    if not resumed:
        d['session']['cli_session_id'] = None
    moved = f'planning moved from {old[:8]} to {new[:8]}. Changed files: upstream.md\n'
    assert turn(d) == (MOVED + moved if resumed else '') + ONLY_IN_PREVIOUS
    assert_renewed(d, new)
    assert tip(d, d['previous']) == old
    assert d['git'](d['copy'], 'remote', 'get-url', 'origin') == str(d['adapter'].clean)
    assert not (d['copy'] / '.git/objects/info/alternates').exists()
    assert turn(d) == ''
    assert count(d, 'bundle') == 0


def test_notice_is_one_block_with_the_other_copies(home_lab, monkeypatch):
    d = home_lab
    upstream(d)
    from cplane import chat_workspace
    original = chat_workspace.refresh_planning

    def others(session, folder, notices, remarks, failures):
        notices.append('repo moved from a to b.')
        failures.append('other could not be updated: you read commit unknown.')
        original(session, folder, notices, remarks, failures)

    monkeypatch.setattr(chat_workspace, 'refresh_planning', others)
    lines = turn(d).split('\n')
    assert lines[0] + '\n' == MOVED and lines[1].startswith('repo moved')
    assert lines[2].startswith('planning moved') and lines[3] == ONLY_IN_PREVIOUS
    assert lines[4].startswith('other could not') and len(lines) == 5


def test_own_fast_forward_delivery_needs_no_renewal(home_lab):
    d = home_lab
    commit(d)
    assert deliver(d) == [tip(d)]
    assert turn(d) == ''
    assert count(d, 'bundle') == 0


def test_own_rebased_delivery_renews_the_copy(home_lab):
    d = home_lab
    own = commit(d, 'own.md')
    upstream(d)
    pushed, = deliver(d)
    assert pushed == main(d) != own
    assert (ref(d, 'delivered'), tip(d)) == (own, own)
    assert f'planning moved from {own[:8]} to {pushed[:8]}. Changed files: upstream.md' in turn(d)
    assert_renewed(d, pushed)
    # The renewed copy pushes its own commit only, and nothing a second time.
    second = commit(d, 'second.md')
    assert deliver(d) == [second]
    assert deliver(d) == []
    assert d['git'](d['remote'], 'rev-list', '--count', 'main') == '4'


def test_waiting_commits_keep_the_copy_until_their_delivery(home_lab):
    d = home_lab
    old = tip(d)
    waiting = commit(d, 'brief.md', 'session\n')
    upstream(d, 'brief.md', 'upstream\n')
    with pytest.raises(StateError, match='conflict'):
        deliver(d)
    stays = (f'Your planning copy stays at {waiting[:8]}: it holds commits that are not delivered. '
             'Solve the delivery first.')
    for resume in ('saved', None):
        d['session']['cli_session_id'] = resume
        assert turn(d) == stays
        assert tip(d) == waiting and not os.path.lexists(d['previous'])
        assert (ref(d, 'start'), ref(d, 'delivered')) == (old, old)
    d['session']['cli_session_id'] = 'saved'
    # The chat solves it on its copy; the delivery and the next renewal follow.
    d['git'](d['copy'], 'reset', '-q', '--hard', old)
    solved = commit(d, 'other.md', 'session\n')
    assert turn(d) == stays.replace(waiting[:8], solved[:8])
    pushed = deliver(d)
    assert pushed == [main(d)]
    turn(d)
    assert_renewed(d, main(d))


def test_renewed_copy_delivers_only_its_own_commits(home_lab):
    d = home_lab
    # Other writers of main may change files that a chat may not.
    upstream(d, '.github/workflow.yml', 'protected\n')
    upstream(d, 'code.py', 'protected\n')
    turn(d)
    assert_renewed(d, main(d))
    before = main(d)
    own = commit(d, 'own.md')
    d['calls'].clear()
    assert deliver(d) == [own]
    assert d['git'](d['remote'], 'rev-list', f'{before}..main').split() == [own]
    # Every check still holds after a renewal.
    commit(d, 'bad.py')
    with pytest.raises(StateError, match='refused'):
        deliver(d)
    assert main(d) == own


def test_two_renewals_and_an_uncommitted_file(home_lab):
    d = home_lab
    (d['copy'] / 'draft.md').write_text('first\n')
    upstream(d, 'one.md')
    assert ONLY_IN_PREVIOUS in turn(d)
    assert not (d['copy'] / 'draft.md').exists()
    assert (d['previous'] / 'draft.md').read_text() == 'first\n'
    (d['copy'] / 'other.md').write_text('second\n')
    turn(d)  # Without movement the previous copy stays.
    assert (d['previous'] / 'draft.md').exists()
    new = upstream(d, 'two.md')
    assert ONLY_IN_PREVIOUS in turn(d)
    assert not (d['previous'] / 'draft.md').exists()
    assert (d['previous'] / 'other.md').read_text() == 'second\n'
    assert_renewed(d, new)


STEPS = ['checkout', 'clone', 'own', 'refs/factory/next', 'remove', 'old copy', 'new copy', '--stdin']


def crash_at(d, patch, step, after):
    """Die just before or just after one step of the renewal."""
    died = []

    def wrap(original, chosen):
        def run(*args, **kwargs):
            if died or not chosen(args):
                return original(*args, **kwargs)
            if after:
                original(*args, **kwargs)
            died.append(step)
            raise Crash()
        return run

    original_git = planning.Planning.git
    patch.setattr(planning.Planning, 'git', wrap(original_git, lambda args: step in args[1:]))
    patch.setattr(fence, 'own', wrap(fence.own, lambda args: step == 'own' and args[0] == d['spare']))
    patch.setattr(fence, 'remove', wrap(fence.remove, lambda args: step == 'remove' and args[0] == d['previous']))
    patch.setattr(os, 'rename', wrap(os.rename, lambda args: (Path(args[0]), Path(args[1])) == {
        'old copy': (d['copy'], d['previous']), 'new copy': (d['spare'], d['copy'])}.get(step)))
    return died


@pytest.mark.parametrize('moves_again', [False, True])
@pytest.mark.parametrize('after', [False, True], ids=['before', 'after'])
@pytest.mark.parametrize('step', STEPS)
def test_crash_at_each_step_of_a_renewal(home_lab, monkeypatch, step, after, moves_again):
    d = home_lab
    upstream(d, 'zero.md')
    turn(d)  # There is an older planning.previous.
    own = commit(d, 'own.md')
    upstream(d, 'one.md')
    base, = deliver(d)
    assert base != own
    (d['copy'] / 'draft.md').write_text('not committed\n')
    with monkeypatch.context() as patch:
        died = crash_at(d, patch, step, after)
        with pytest.raises(Crash):
            turn(d)
        assert died == [step]
    assert d['copy'].exists() or d['previous'].exists()
    if moves_again:
        upstream(d, 'two.md')
    told = turn(d)
    # Both copies of a finished exchange are complete; the rest starts again.
    swapped = (step, after) in (('new copy', True), ('--stdin', False), ('--stdin', True))
    finished = (step, after) == ('--stdin', True)
    if finished and not moves_again:
        assert told == ''  # The turn that died was the one to tell.
    else:
        assert ONLY_IN_PREVIOUS in told
    reached = base if swapped and not finished else main(d)
    if not finished:
        assert f'planning moved from {own[:8]} to {reached[:8]}' in told
    assert_renewed(d, reached)
    if not (finished and moves_again):
        assert (d['previous'] / 'draft.md').read_text() == 'not committed\n'
    turn(d)
    assert_renewed(d, main(d))
    before = main(d)
    last = commit(d, 'last.md')
    assert deliver(d) == [last]
    assert d['git'](d['remote'], 'rev-list', f'{before}..main').split() == [last]


@pytest.mark.parametrize('told_first', [False, True])
@pytest.mark.parametrize('rebased', [False, True])
def test_commits_on_an_unfinished_renewal_are_delivered(home_lab, monkeypatch, rebased, told_first):
    """The launcher is away at the turn after the crash, and the chat commits on the new copy."""
    d = home_lab
    if rebased:
        commit(d, 'own.md')
    upstream(d, 'code.py', 'protected\n')
    if rebased:
        deliver(d)
    with monkeypatch.context() as patch:
        crash_at(d, patch, 'new copy', True)
        with pytest.raises(Crash):
            turn(d)
    base = main(d)
    d['selected'][0] = d['root'] / 'missing.bundle'
    with pytest.raises(OSError):
        deliver(d)
    assert 'planning could not be updated' in turn(d)
    d['selected'][0] = None
    assert deliver(d) == []
    assert ref(d, 'next') == base == tip(d)  # The next turn ends it and tells the chat.
    if told_first:
        assert ONLY_IN_PREVIOUS in turn(d)
    own = commit(d, 'last.md')
    assert deliver(d) == [own]
    assert (ref(d, 'start'), ref(d, 'next')) == (base, None)
    assert turn(d) == ''


def test_foreign_next_is_dropped(home_lab):
    d = home_lab
    delivered = commit(d, 'own.md')
    deliver(d)
    waiting = commit(d, 'waiting.md')
    new = upstream(d)
    old = ref(d, 'start')
    turn(d)
    # An older base than the last delivery is what main has after a rewind.
    for base in (new, old):
        d['git'](d['adapter'].clean, 'update-ref', 'refs/factory/next', base)
        assert f'stays at {waiting[:8]}' in turn(d)
        assert (ref(d, 'start'), ref(d, 'delivered'), ref(d, 'next')) == (old, delivered, None)
    assert len(deliver(d)) == 1


@pytest.mark.parametrize('leftover', ['directory', 'file', 'link'])
def test_leftover_next_copy_is_removed(home_lab, leftover):
    d = home_lab
    outside = d['root'] / 'outside'
    outside.mkdir()
    (outside / 'marker').write_text('safe')
    if leftover == 'directory':
        shutil.copytree(outside, d['spare'])
    elif leftover == 'file':
        d['spare'].write_text('planted')
    else:
        d['spare'].symlink_to(outside, target_is_directory=True)
    assert turn(d) == ''
    assert not os.path.lexists(d['spare'])
    assert (outside / 'marker').read_text() == 'safe'


@pytest.mark.parametrize('planted', ['file', 'link'])
def test_planted_previous_is_replaced_without_following_it(home_lab, planted):
    d = home_lab
    outside = d['root'] / 'outside'
    outside.mkdir()
    (outside / 'marker').write_text('safe')
    d['previous'].symlink_to(outside) if planted == 'link' else d['previous'].write_text('planted')
    new = upstream(d)
    turn(d)
    assert_renewed(d, new)
    assert d['previous'].is_dir() and not d['previous'].is_symlink()
    assert (outside / 'marker').read_text() == 'safe'


@pytest.mark.parametrize('replaced', ['link', 'file', 'missing'])
def test_replaced_copy_is_never_followed(home_lab, replaced, caplog):
    d = home_lab
    old, aside = tip(d), d['root'] / 'aside'
    d['copy'].rename(aside)
    if replaced == 'link':
        d['copy'].symlink_to(aside, target_is_directory=True)
    elif replaced == 'file':
        d['copy'].write_text('planted')
    upstream(d)
    told = turn(d)
    assert told.startswith(f'planning could not be updated: you read commit {old[:8]} of ')
    assert count(d, 'bundle') == 0
    assert tip(d, aside) == old
    assert 'session-1 failed at copy' in caplog.text
    assert d['copy'].is_symlink() == (replaced == 'link')


def test_missing_copy_gets_the_previous_one_back(home_lab, monkeypatch):
    d = home_lab
    upstream(d, 'one.md')
    with monkeypatch.context() as patch:
        crash_at(d, patch, 'old copy', True)
        with pytest.raises(Crash):
            turn(d)
    assert not d['copy'].exists() and d['previous'].is_dir()
    # GitHub is away too: the turn still has the copy it had.
    d['git'](d['adapter'].clean, 'config', 'remote.origin.url', str(d['root'] / 'away.git'))
    assert 'planning could not be updated' in turn(d)
    assert tip(d) == d['base'] and not d['previous'].exists()


@pytest.mark.parametrize('resume', [None, 'saved'])
@pytest.mark.parametrize('failure', ['timeout', 'refused'])
def test_github_away_keeps_the_copy(home_lab, monkeypatch, caplog, failure, resume):
    d = home_lab
    old = tip(d)
    upstream(d)
    d['session']['cli_session_id'] = resume
    execute = subprocess.run

    def away(args, **kwargs):
        if args[0] == 'git' and 'fetch' in args and 'origin' in args:
            if failure == 'timeout':
                raise subprocess.TimeoutExpired('ssh secret@example.invalid', kwargs['timeout'])
            return subprocess.CompletedProcess(args, 128, '', 'secret address')
        return execute(args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, 'run', away)
        told = turn(d)
    assert told.startswith(f'planning could not be updated: you read commit {old[:8]} of ')
    assert '\n' not in told
    assert tip(d) == old
    assert 'Planning copy of session-1 failed at fetch' in caplog.text
    assert 'secret' not in caplog.text + told
    turn(d)
    assert_renewed(d, main(d))


def test_stale_notice_names_the_commit_of_the_copy(home_lab, monkeypatch):
    d = home_lab
    waiting = commit(d, 'brief.md')
    upstream(d, 'brief.md')
    with pytest.raises(StateError, match='conflict'):
        deliver(d)
    d['git'](d['adapter'].clean, 'config', 'remote.origin.url', str(d['root'] / 'away.git'))
    assert f'you read commit {waiting[:8]} of ' in turn(d)


@pytest.mark.parametrize('kind', ['launcher', 'head'])
def test_failed_bundle_keeps_the_copy(home_lab, monkeypatch, caplog, kind):
    d = home_lab
    old = tip(d)
    new = upstream(d)
    with monkeypatch.context() as patch:
        if kind == 'launcher':
            patch.setattr(fence, 'fence_command', lambda: [sys.executable, '-c', 'raise SystemExit(125)'])
            patch.setenv('CPLANE_FENCE_COMMAND', 'nothing')
            execute = subprocess.run
            patch.setattr(subprocess, 'run', lambda args, **kw: (
                subprocess.CompletedProcess(args, 125) if args[0] == sys.executable else execute(args, **kw)))
        else:
            d['git'](d['copy'], 'checkout', '-q', '-b', 'elsewhere')
            commit(d, 'elsewhere.md')
        told = turn(d)
    assert told.startswith(f'planning could not be updated: you read commit {old[:8]} of ')
    assert 'session-1 failed at bundle' in caplog.text
    assert not os.path.lexists(d['previous']) and ref(d, 'start') == old
    assert not list(d['runs'].glob('planning-*'))
    d['git'](d['copy'], 'checkout', '-q', 'session-1')
    turn(d)
    assert_renewed(d, new)


@pytest.mark.parametrize('step,log', [('clone', 'clone'), ('own', 'clone'), ('refs/factory/next', 'next base'),
                                      ('remove', 'previous copy'), ('old copy', 'exchange'),
                                      ('new copy', 'exchange')])
def test_failed_step_runs_on_the_old_copy_and_tries_again(home_lab, monkeypatch, caplog, step, log):
    d = home_lab
    upstream(d, 'zero.md')
    turn(d)
    old = tip(d)
    (d['copy'] / 'draft.md').write_text('not committed\n')
    new = upstream(d, 'one.md')
    with monkeypatch.context() as patch:
        monkeypatch.setattr(sys.modules[__name__], 'Crash', OSError)
        crash_at(d, patch, step, False)
        told = turn(d)
    assert told.startswith(f'planning could not be updated: you read commit {old[:8]} of ')
    assert tip(d) == old and (d['copy'] / 'draft.md').exists()
    assert f'session-1 failed at {log}' in caplog.text
    assert ONLY_IN_PREVIOUS in turn(d)
    assert_renewed(d, new)
    assert (d['previous'] / 'draft.md').exists()


def test_failed_refs_after_the_exchange_still_tell_where_changes_are(home_lab, monkeypatch, caplog):
    d = home_lab
    old = tip(d)
    (d['copy'] / 'draft.md').write_text('not committed\n')
    new = upstream(d)
    with monkeypatch.context() as patch:
        monkeypatch.setattr(sys.modules[__name__], 'Crash', OSError)
        crash_at(d, patch, '--stdin', False)
        told = turn(d)
    assert f'planning moved from {old[:8]} to {new[:8]}' in told and ONLY_IN_PREVIOUS in told
    assert f'planning could not be updated: you read commit {new[:8]} of ' in told
    assert 'session-1 failed at refs' in caplog.text
    own = commit(d, 'own.md')
    assert deliver(d) == [own]
    assert turn(d) == ''


def test_unavailable_service_clone_does_not_stop_the_turn(home_lab, caplog):
    d = home_lab
    shutil.rmtree(d['adapter'].clean)
    assert turn(d) == 'planning could not be updated: you read commit unknown.'
    assert 'Planning copy of session-1 failed at' in caplog.text


def test_failed_cleanup_of_the_bundle_folder_is_repaired(home_lab, monkeypatch, caplog):
    d = home_lab
    new = upstream(d)
    remove = fence.remove
    with monkeypatch.context() as patch:
        def refuse(path, role):
            if role == 'run':
                raise OSError('secret')
            remove(path, role)
        patch.setattr(fence, 'remove', refuse)
        assert ONLY_IN_PREVIOUS in turn(d)
    assert tip(d) == new and len(list(d['runs'].glob('planning-*'))) == 1
    assert 'secret' not in caplog.text
    new = upstream(d, 'two.md')
    turn(d)
    assert_renewed(d, new)


def test_clone_with_the_refs_of_today_is_renewed(home_lab):
    """Weeks old: several rebased deliveries, the clone left on its delivery branch."""
    d = home_lab
    for number in range(3):
        commit(d, f'own-{number}.md')
        upstream(d, f'other-{number}.md')
        deliver(d)
    clean = d['adapter'].clean
    assert ref(d, 'start') == d['base'] and ref(d, 'next') is None
    assert d['git'](clean, 'rev-parse', '--abbrev-ref', 'HEAD') == 'delivery'
    turn(d)
    assert_renewed(d, main(d))
    own = commit(d, 'last.md')
    assert deliver(d) == [own]


def test_launcher_gets_the_folders_of_a_renewal(home_lab, monkeypatch):
    """The service itself neither owns nor deletes a tree of the agent."""
    from cplane import launcher
    d = home_lab
    upstream(d, 'one.md')
    turn(d)
    upstream(d, 'two.md')
    requests = []

    def request(payload, descriptors=()):
        requests.append(payload)
        root = launcher.WORK_ROOT if payload['role'] == 'work' else launcher.RUN_ROOT
        path = root / payload['folder_id']
        assert path.is_dir() and not path.is_symlink()
        assert path.stat().st_mode & 0o777 == (0o750 if path.name == 'io' else 0o700)
        if payload['op'] == 'remove':
            shutil.rmtree(path)
        return {'ok': True}

    monkeypatch.setattr(launcher, 'WORK_ROOT', sessions.WORK_ROOT)
    monkeypatch.setattr(launcher, 'RUN_ROOT', d['runs'].parent)
    monkeypatch.setattr(launcher, 'request', request)
    monkeypatch.setattr(fence, 'socket_enabled', lambda: True)
    monkeypatch.setattr(fence, 'fence_command', lambda: ['factory-cli'])
    turn(d)
    assert_renewed(d, main(d))
    output = requests[0]['folder_id']
    assert output.startswith('runs/planning-session-1-') and output.endswith('/io')
    assert requests == [dict(op='own', role='run', folder_id=output),
                        dict(op='remove', role='run', folder_id=output),
                        dict(op='own', role='work', folder_id='session-1/planning.next'),
                        dict(op='remove', role='work', folder_id='session-1/planning.previous')]


@pytest.mark.parametrize('network,message', [
    (None, 'Planning Git operation failed; no delivery confirmed.'),
    ('fetch', 'Planning fetch failed; no delivery confirmed.'),
    ('push', 'Planning push failed; no delivery confirmed.')])
def test_git_without_a_limit_times_out_as_its_failed_step(delivery, monkeypatch, network, message):
    adapter = delivery['adapter']
    launch = []
    def run(args, **kwargs):
        launch.append(kwargs['timeout'])
        raise subprocess.TimeoutExpired(args, kwargs['timeout'], 'secret-output')
    monkeypatch.setattr(subprocess, 'run', run)
    with pytest.raises(StateError) as error:
        adapter.git('fetch', 'secret-argument', network=network)
    assert str(error.value) == message and error.value.__suppress_context__
    assert launch == [300]
    with pytest.raises(subprocess.TimeoutExpired):
        adapter.git('fetch', network=network, timeout=5)
    assert launch[-1] == 5


def test_bundle_time_out_is_refused(delivery, monkeypatch):
    d = delivery
    launch = []
    def run(args, **kwargs):
        launch.append(kwargs.get('timeout'))
        raise subprocess.TimeoutExpired(args, kwargs.get('timeout'), 'secret-output')
    monkeypatch.setattr(subprocess, 'run', run)
    with pytest.raises(StateError, match='^Planning bundle export refused; nothing pushed.$') as error:
        d['adapter'].copy_tip(d['copy'], d['run'])
    assert launch == [300] and error.value.__suppress_context__
