"""Refresh service-owned chat exports and instructions between turns; never use agent Git data."""
import ctypes
from datetime import datetime, timezone
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from . import skills
from .state import StateError
from .stores import REPOSITORY

REFRESH_TIMEOUT = 30
LOG = logging.getLogger(__name__)
HEAD = 'refs/factory/chat-head'
STAGING = '.refresh:'  # ':' cannot occur in a repository name.
RENEWAL = '.instructions-'
COMMIT = re.compile(r'[0-9a-f]{40,64}')


def exchange_directories(source, destination):
    """Keep the published path present across a process crash (Linux)."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(destination), 2) != 0:
        raise OSError(ctypes.get_errno(), 'Directory exchange failed')


def check_directory(path, message):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.geteuid())
            or info.st_mode & 0o022):
        raise StateError(message)
    return info


def read_json(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or info.st_nlink != 1 or info.st_mode & 0o022):
            raise StateError('Export metadata replaced')
        return json.load(stream)


def write_commits(repos, commits):
    fd, temporary = tempfile.mkstemp(prefix=STAGING, dir=repos)
    try:
        with os.fdopen(fd, 'w') as stream:
            os.fchmod(stream.fileno(), 0o644)
            json.dump(commits, stream, sort_keys=True)
            stream.write('\n')
        os.replace(temporary, repos / '.commits.json')
    finally:
        Path(temporary).unlink(missing_ok=True)


def recover(repos, commits):
    """A journal identifies a swapped tree even if its manifest write was lost."""
    stages = []
    for path in repos.iterdir():
        if not path.name.startswith(STAGING):
            continue
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode):
            path.unlink()  # Never read a planted link, file or FIFO.
            continue
        check_directory(path, 'Export staging replaced')
        stages.append(path)
        try:
            record = read_json(path / 'swap.json')
        except (FileNotFoundError, json.JSONDecodeError):
            continue  # An incomplete journal is always before the swap.
        name, commit = record['name'], record['commit']
        if (not REPOSITORY.fullmatch('owner/' + name) or not COMMIT.fullmatch(commit)):
            raise StateError('Invalid export journal')
        destination = repos / name
        if os.path.lexists(destination):
            current = check_directory(destination, 'Repository export replaced')
            if [current.st_dev, current.st_ino] == record['tree']:
                commits[name] = commit
    if stages:
        try:
            write_commits(repos, commits)
            for path in stages:
                shutil.rmtree(path)
        except OSError:
            LOG.warning('Chat exports failed at recovery')
            return False
    return True


def local_git(clone, *args, owner_uid=None, timeout=None):
    from . import sessions
    sessions._trusted_export_clone(clone, owner_uid)
    try:
        return subprocess.run(
            ['git', '-C', str(clone), '-c', f'safe.directory={clone}',
             '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false', *args],
            capture_output=True, check=True, text=True, env=sessions.host_environment(),
            timeout=timeout if timeout is not None else sessions.LOCAL_GIT_TIMEOUT).stdout
    except subprocess.TimeoutExpired:
        if timeout is not None:
            raise
        raise StateError('Local Git timed out') from None


def moved(name, old, new, git):
    prefix = f'{name} moved from {(old or "unknown")[:8]} to {new[:8]}.'
    if old:
        try:
            paths = git('diff', '--name-only', '--no-renames', '-z', old, new, '--').rstrip('\n').split('\0')
            paths = [path for path in paths if path]
            # Keep each repository on one line even for unusual Git path names.
            paths = [json.dumps(path, ensure_ascii=True) if any(c in path for c in '\n\r\t') else path
                     for path in paths]
            shown = paths[:30] + ([f'and {len(paths) - 30} more'] if len(paths) > 30 else [])
            return prefix + ' Changed files: ' + ', '.join(shown)
        except (OSError, StateError, subprocess.SubprocessError):
            pass
    return prefix + ' The changed files are not known.'


def stale(name, commit, git):
    suffix = ''
    if commit:
        try:
            at = datetime.fromtimestamp(int(git('show', '-s', '--format=%ct', commit)), timezone.utc)
            suffix = f' of {at.day} {at:%B %H:%M}'
        except (OSError, StateError, ValueError, subprocess.SubprocessError):
            pass
    return f'{name} could not be updated: you read commit {(commit or "unknown")[:8]}{suffix}.'


def refresh_planning(session, folder, notices, remarks, failures):
    """Renew the writable planning copy; every failure leaves the turn on the copy it has."""
    from . import sessions
    planning = commit = None
    def git(*args):
        return planning.git(*args).stdout
    try:
        planning = sessions.Planning(session)
        planning.refresh(folder, sessions.RUNS)
    except Exception:
        # Only the step: the error can hold addresses or the output of Git.
        LOG.warning('Planning copy of %s failed at %s', folder.name, planning.step if planning else 'clone')
        try:
            commit = planning and planning.known_commit()
        except (OSError, StateError):
            pass
        failures.append(stale('planning', commit, git))
    if planning and planning.moved:
        notices.append(moved('planning', *planning.moved, git))
        remarks.append('Changes that were not committed are only in planning.previous, until the next renewal.')
    if planning and planning.waiting:
        remarks.append(f'Your planning copy stays at {planning.waiting[:8]}: it holds commits that are not '
                       'delivered. Solve the delivery first.')


def refresh(session, folder, *, planning=False):
    """`planning` says that the folder has a writable planning copy from an earlier turn."""
    from . import sessions
    repos = folder / 'repos'
    message = 'Repository export replaced' if session['repositories'] else 'Planning export replaced'
    check_directory(repos, message)
    # Validate before touching anything, including copies about to be removed.
    for path in repos.iterdir():
        if REPOSITORY.fullmatch('owner/' + path.name):
            check_directory(path, 'Planning export replaced' if path.name == sessions.PLANNING_EXPORT
                            else 'Repository export replaced')
    commits = {}
    metadata_failed = False
    try:
        commits = read_json(repos / '.commits.json')
        if (not isinstance(commits, dict) or any(not isinstance(name, str)
                or not REPOSITORY.fullmatch('owner/' + name) or not isinstance(commit, str)
                or not COMMIT.fullmatch(commit) for name, commit in commits.items())):
            raise StateError('Invalid export commits')
    except FileNotFoundError:
        pass
    except (OSError, StateError, ValueError):
        LOG.warning('Chat exports failed at reading commits')
        commits = {}
        metadata_failed = True
    before = dict(commits)
    try:
        recovered = recover(repos, commits)
    except (OSError, StateError, ValueError, KeyError, TypeError):
        LOG.warning('Chat exports failed at recovery')
        # An unreadable journal cannot prove which commit is published.
        commits = {}
        recovered = False
    wanted = {repository.split('/')[1]: repository for repository in session['repositories']}
    if session.get('area') != 'homelab':
        wanted[sessions.PLANNING_EXPORT] = None
    notices, failures, missing = [], [], []
    for path in repos.iterdir():
        if REPOSITORY.fullmatch('owner/' + path.name) and path.name not in wanted:
            try:
                shutil.rmtree(path)
                commits.pop(path.name, None)
            except OSError:
                LOG.warning('Chat export %s failed at removal', path.name)
                failures.append(stale(path.name, commits.get(path.name), lambda *args: ''))
    # Retain metadata for a failed removal so the next turn can retry it.
    commits = {name: commit for name, commit in commits.items()
               if name in wanted or os.path.lexists(repos / name)}
    adapter = None
    session['_starting_commit'] = None
    session['_workspace_notice'] = ''
    for name, repository in wanted.items():
        destination = repos / name
        label = 'planning' if repository is None else name
        deadline = time.monotonic() + REFRESH_TIMEOUT
        def remaining():
            return max(0, deadline - time.monotonic())
        def git(*args):
            if repository is None:
                return local_git(sessions.BRIEFS, *args, owner_uid=sessions._briefs_owner_uid(),
                                 timeout=remaining())
            if adapter is None:
                raise StateError('Clean clone unavailable')
            return adapter.git(adapter.clean(repository), *args, timeout=remaining()).stdout
        step = 'fetch' if repository else 'planning HEAD'
        try:
            if repository:
                if adapter is None:
                    adapter = sessions.repository_fence()
                with adapter.locked_clean(repository, timeout=remaining(),
                                          fetch_refspecs=('+HEAD:' + HEAD,)) as clean:
                    step = 'HEAD'
                    head = adapter.git(clean, 'rev-parse', '--verify', HEAD + '^{commit}',
                                       timeout=remaining()).stdout.strip()
                    _replace(session, repos, destination, head, commits, before, label,
                             clean, git, remaining, notices)
            else:
                head = git('rev-parse', '--verify', 'HEAD^{commit}').strip()
                _replace(session, repos, destination, head, commits, before, label,
                         sessions.BRIEFS, git, remaining, notices,
                         owner_uid=sessions._briefs_owner_uid())
        except Exception:
            # Steps are constants; neither subprocess diagnostics nor URLs are logged.
            LOG.warning('Chat export %s failed at %s', label, session.pop('_refresh_step', step))
            if not os.path.lexists(destination):
                missing.append(name)
            else:
                check_directory(destination, 'Repository export replaced')
                failures.append(stale(label, commits.get(name), git))
        finally:
            session.pop('_refresh_step', None)
        if (metadata_failed or not recovered) and name not in missing and not any(line.startswith(label + ' could not') for line in failures):
            failures.append(stale(label, commits.get(name), git))
        if len(session['repositories']) == 1 and repository:
            session['_starting_commit'] = commits.get(name)
    try:
        write_commits(repos, commits)
    except OSError:
        LOG.warning('Chat exports failed at commits')
        for name, repository in wanted.items():
            label = 'planning' if repository is None else name
            if name not in missing and not any(line.startswith(label + ' could not') for line in failures):
                failures.append(stale(label, commits.get(name), lambda *args: ''))
    if missing:
        raise StateError('Repository export unavailable')
    remarks = []
    if planning:
        # Last, so that a turn that cannot run has renewed nothing.
        refresh_planning(session, folder, notices, remarks, failures)
    failures[:0] = remarks
    if session.get('cli_session_id') and notices:
        failures[:0] = ['The code you read changed since your last turn. Read a file again before you rely on it.\n'
                        + '\n'.join(notices)]
    session['_workspace_notice'] = '\n'.join(failures)


def _replace(session, repos, destination, head, commits, before, label, clone, git,
             remaining, notices, owner_uid=None):
    from . import sessions
    if not COMMIT.fullmatch(head):
        raise StateError('Invalid export commit')
    name = destination.name
    old = before.get(name)
    exists = os.path.lexists(destination)
    if not exists or commits.get(name) != head:
        session['_refresh_step'] = 'copy'
        staging = Path(tempfile.mkdtemp(prefix=STAGING, dir=repos))
        tree = staging / 'tree'
        sessions.export_tree(clone, tree, head, owner_uid=owner_uid, timeout=remaining())
        tree.chmod(0o755)
        info = tree.lstat()
        with (staging / 'swap.json').open('x') as stream:
            json.dump(dict(name=name, commit=head, tree=[info.st_dev, info.st_ino]), stream)
        session['_refresh_step'] = 'swap'
        if exists:
            exchange_directories(tree, destination)
        else:
            os.rename(tree, destination)
        commits[name] = head  # From now on this is the copy the turn actually reads.
        if old != head:
            session['_refresh_step'] = 'changed files'
            notices.append(moved(label, old, head, git))
            old = head
        session['_refresh_step'] = 'commits'
        write_commits(repos, commits)
        session['_refresh_step'] = 'cleanup'
        shutil.rmtree(staging)
    if old != head:
        session['_refresh_step'] = 'changed files'
        notices.append(moved(label, old, head, git))


def place(new, old):
    """One rename or one exchange: a crash leaves the old entry or the new one."""
    if not os.path.lexists(new):
        if os.path.lexists(old):
            os.rename(old, new)
    elif new.is_dir() and os.path.lexists(old):
        exchange_directories(new, old)
    else:
        os.replace(new, old)


def leftovers(folder):
    """Private directories of the service from a renewal that did not end.

    The agent can use the same name, but not the owner."""
    found = []
    for path in folder.iterdir():
        if path.name.startswith(RENEWAL):
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700:
                found.append(path)
    return found


def remove_leftover(path):
    try:
        shutil.rmtree(path)
    except OSError:
        LOG.warning('Chat instructions of %s failed at cleanup', path.parent.name)


def refresh_instructions(folder, current):
    """Renew installed instructions that differ from the current ones; tell whether they did.

    `current` returns the skill names and the pack of now. An entry that is not the
    service's own raises InstructionsReplaced. Any other failure keeps a folder that
    has instructions usable, and the next turn tries again.
    """
    step = 'reading'
    try:
        found = skills.installed(folder)
        old = leftovers(folder)
        step = 'building'
        names, text = current()
        # AGENTS.md is the last entry put in place: a leftover that still has it
        # marks a renewal that stopped between two entries.
        changed = (any(os.path.lexists(path / 'AGENTS.md') for path in old)
                   or not skills.same_instructions(found, skills.instruction_files(names, text)))
        if changed:
            step = 'staging'
            staging = Path(tempfile.mkdtemp(prefix=RENEWAL, dir=folder))
            try:
                skills.install(staging, names, text)
            except Exception:
                remove_leftover(staging)
                raise
            for path in old:
                remove_leftover(path)
            old = [staging]
            for name in skills.ENTRIES:
                step = 'replacing ' + name
                place(staging / name, folder / name)
    except skills.InstructionsReplaced:
        raise
    except Exception:
        # Only the step: the error can hold paths or the text of a file.
        LOG.warning('Chat instructions of %s failed at %s', folder.name, step)
        if not skills.installed(folder, ('AGENTS.md',)):
            raise StateError('Chat instructions unavailable') from None
        return False
    for path in old:
        remove_leftover(path)
    return changed
