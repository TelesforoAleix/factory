"""Planning delivery: untrusted bundles in, fast-forward Markdown commits out.

Before a turn the writable copy of a chat is renewed from the current main."""
from contextlib import contextmanager
import logging
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import tempfile

from . import fence
from .state import StateError

READ_KEY = Path('/etc/factory/briefs-key/id_ed25519')
WRITE_KEY = Path('/etc/factory/planning-write-key/id_ed25519')
KNOWN_HOSTS = Path('/etc/factory/briefs-key/known_hosts')
START = 'refs/factory/start'
DELIVERED = 'refs/factory/delivered'
IMPORTED = 'refs/factory/import'  # The tip of the copy when it was last read.
NEXT = 'refs/factory/next'  # The base of a renewal that has not ended.
FETCH_TIMEOUT = 30
GIT_TIMEOUT = 300
BUNDLE_TIMEOUT = 300
LOG = logging.getLogger(__name__)


def ssh_command(*, write=False):
    key = (os.environ.get('CPLANE_PLANNING_WRITE_KEY', WRITE_KEY) if write
           else os.environ.get('CPLANE_BRIEFS_KEY', READ_KEY))
    hosts = os.environ.get('CPLANE_BRIEFS_KNOWN_HOSTS', KNOWN_HOSTS)
    return (
        f'ssh -F /dev/null -i {shlex.quote(str(key))} -o IdentitiesOnly=yes -o BatchMode=yes '
        f'-o StrictHostKeyChecking=yes -o UserKnownHostsFile={shlex.quote(str(hosts))}')


def sessions_clean_root():
    root = Path(os.path.abspath(os.environ.get(
        'CPLANE_SESSIONS_CLEAN_ROOT', fence.CLEAN_ROOT.with_name('clean-sessions'))))
    runner_root = Path(os.path.abspath(fence.CLEAN_ROOT))
    if root.is_relative_to(runner_root) or runner_root.is_relative_to(root):
        raise StateError('Sessions clean root must be separate from the runner clean root')
    fence.trusted_directory(root.parent)
    root.mkdir(mode=0o700, exist_ok=True)
    return fence.trusted_directory(root)


def export_folder(run):
    """The one folder of a run that the bundle container writes."""
    folder = run / 'io'
    folder.mkdir(mode=0o750)
    folder.chmod(0o750)
    fence.own(folder, 'run')


def remove_bundle_folder(run):
    try:
        if os.path.lexists(run / 'io'):
            fence.remove(run / 'io', 'run')
        (run / 'export.bundle').unlink(missing_ok=True)
        run.rmdir()
    except (OSError, StateError):
        LOG.warning('Planning bundle folder %s failed at removal', run.name)


def discard(path):
    """Remove an entry that the agent may have planted; never follow a link."""
    if not os.path.lexists(path):
        return
    if stat.S_ISDIR(path.lstat().st_mode):
        fence.remove(path, 'work')
    else:
        path.unlink()


def restore(folder):
    """A crash or a failure between the two renames leaves only the old copy."""
    copy, previous = folder / 'planning', folder / 'planning.previous'
    if (not os.path.lexists(copy) and os.path.lexists(previous)
            and stat.S_ISDIR(previous.lstat().st_mode)):
        os.rename(previous, copy)


class Planning:
    # What the last refresh did, also when it failed.
    step = 'clone'
    moved = None  # The old and the new commit of a renewed copy.
    waiting = None  # The tip of a copy that holds commits to deliver.
    tip = None

    def __init__(self, session):
        self.session = session
        self.branch = f'session-{session["id"]}'
        self.clean_root = sessions_clean_root()
        parent = self.clean_root / 'planning-sessions'
        parent.mkdir(mode=0o700, exist_ok=True)
        fence.trusted_directory(parent)
        self.clean = parent / self.branch

    def git(self, *args, network=None, allow_failure=False, timeout=None, input=None):
        # FeatureExport inherits Git operations but keeps the runner's root.
        root = getattr(self, 'clean_root', fence.CLEAN_ROOT)
        clean = Path(os.path.abspath(self.clean))
        if clean == root or not clean.is_relative_to(root):
            raise StateError('Planning host Git refused outside clean clones.')
        fence.trusted_directory(self.clean)
        env = fence.host_environment()
        if network:
            # Only the push receives the write identity, in its private environment.
            env['GIT_SSH_COMMAND'] = ssh_command(write=network == 'push')
        message = {
            'fetch': 'Planning fetch failed; no delivery confirmed.',
            'push': 'Planning push failed; no delivery confirmed.',
        }.get(network, 'Planning Git operation failed; no delivery confirmed.')
        try:
            result = subprocess.run(
                ['git', '-C', str(self.clean), *fence.git_options(),
                 '-c', 'protocol.file.allow=always', '-c', 'user.name=Factory',
                 '-c', 'user.email=factory@localhost', *map(str, args)],
                capture_output=True, text=True, env=env,
                timeout=timeout if timeout is not None else GIT_TIMEOUT,
                **({'input': input} if input is not None else {}))
        except subprocess.TimeoutExpired:
            if timeout is not None:
                raise
            raise StateError(message) from None
        if result.returncode and not allow_failure:
            raise StateError(message)
        return result

    def prepare(self, destination):
        remote = os.environ.get('CPLANE_PLANNING_REMOTE', '')
        if not re.fullmatch(r'git@github\.com:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?', remote):
            raise StateError('Planning SSH remote unavailable or invalid.')
        self.clean.mkdir(mode=0o700)  # never reuse interrupted preparations
        self.git('init', '--template=')
        self.git('remote', 'add', 'origin', remote)
        self.git('fetch', '--no-tags', 'origin', 'refs/heads/main:refs/remotes/origin/main', network='fetch')
        base = self.git('rev-parse', 'refs/remotes/origin/main^{commit}').stdout.strip()
        self.git('update-ref', START, base)
        self.git('update-ref', DELIVERED, base)
        self.clone(base, destination)

    def clone(self, base, destination):
        # The working tree of this clone is only Factory's: a delivery left it elsewhere.
        self.git('checkout', '--force', '-B', self.branch, base)
        self.git('clone', '--no-hardlinks', '--template=', '--single-branch', '--branch', self.branch,
                 '--config', 'core.hooksPath=/dev/null', '--config', 'user.name=Factory',
                 '--config', 'user.email=factory@localhost', self.clean, destination)
        destination.chmod(0o700)

    def commit(self, ref):
        return self.git('rev-parse', '--verify', '--quiet', ref + '^{commit}', allow_failure=True).stdout.strip() or None

    def descends(self, commit, ancestor):
        return not self.git('merge-base', '--is-ancestor', ancestor, commit, allow_failure=True).returncode

    def fetch_main(self, timeout=None):
        self.git('fetch', '--no-tags', 'origin', '+refs/heads/main:refs/remotes/origin/main',
                 network='fetch', timeout=timeout)
        return self.git('rev-parse', 'refs/remotes/origin/main').stdout.strip()

    def copy_tip(self, copy, run):
        """The tip of the agent's copy, from a bundle that a container made in it."""
        try:
            result = subprocess.run([*fence.fence_command(), 'bundle', '--repo', str(copy),
                                     '--run', str(run / 'io'), '--branch', self.branch],
                                    cwd=run, capture_output=True, env=fence.host_environment(),
                                    timeout=BUNDLE_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise StateError('Planning bundle export refused; nothing pushed.') from None
        if result.returncode:
            raise StateError('Planning bundle export refused; nothing pushed.')
        bundle = fence.snapshot_bundle(run)
        heads = self.git('bundle', 'list-heads', bundle).stdout.splitlines()
        expected = 'refs/heads/' + self.branch
        if (len(heads) != 2 or len(set(heads)) != 2
                or {line.split(' ', 1)[1] for line in heads} != {'HEAD', expected}
                or len({line.split(' ', 1)[0] for line in heads}) != 1):
            raise StateError('Planning bundle refused: wrong branch or HEAD.')
        self.git('bundle', 'verify', bundle)
        self.git('fetch', '--no-tags', '--no-write-fetch-head', bundle, f'+{expected}:{IMPORTED}')
        return self.git('rev-parse', IMPORTED + '^{commit}').stdout.strip()

    def finish(self, base, tip):
        """The copy now starts at `base`: all its refs follow in one transaction."""
        old = self.commit(DELIVERED)
        if old != base:
            self.moved = (old, base)
        self.git('update-ref', '--stdin', input=(
            f'update {START} {base}\nupdate {DELIVERED} {base}\n'
            f'update {IMPORTED} {tip}\ndelete {NEXT}\n'))

    def settle(self, tip):
        """End a renewal that a crash interrupted, or drop it; tell whether it ended.

        The copy was exchanged when its tip is the next base. The chat may have
        committed on it since, when the bundle failed at the turn after the crash:
        then the tip descends from that base, by another way than the last delivery.
        """
        base = self.commit(NEXT)
        if base is None:
            return False
        if tip == base or self.descends(tip, base) and not (
                self.descends(DELIVERED, base) and self.descends(tip, DELIVERED)):
            self.finish(base, tip)
            return True
        self.git('update-ref', '-d', NEXT)
        return False

    @contextmanager
    def bundle_folder(self, runs):
        fence.trusted_directory(runs)
        prefix = f'planning-{self.branch}-'
        for left in runs.glob(prefix + '*'):
            remove_bundle_folder(left)
        run = Path(tempfile.mkdtemp(prefix=prefix, dir=runs))
        try:
            export_folder(run)
            yield run
        finally:
            remove_bundle_folder(run)

    def read_tip(self, copy, runs):
        self.step = 'copy'
        if not stat.S_ISDIR(copy.lstat().st_mode):
            raise StateError('Planning copy replaced')
        self.step = 'bundle'
        with self.bundle_folder(runs) as run:
            self.tip = self.copy_tip(copy, run)

    def refresh(self, folder, runs):
        """Renew the copy from the current main, unless it holds commits to deliver."""
        try:
            self._refresh(folder, runs)
        except Exception:
            restore(folder)  # The turn runs on the copy it had.
            raise

    def _refresh(self, folder, runs):
        copy = folder / 'planning'
        self.step = 'leftovers'
        restore(folder)
        discard(folder / 'planning.next')
        pending = self.commit(NEXT)
        if pending:
            self.read_tip(copy, runs)
            self.step = 'refs'
            if self.settle(self.tip) and self.tip == pending:
                # Not renewed again now: the chat does not know yet that its
                # uncommitted changes are in planning.previous.
                return
        self.step = 'fetch'
        main = self.fetch_main(FETCH_TIMEOUT)
        delivered = self.commit(DELIVERED)
        if main == delivered:
            return
        if self.tip is None:
            self.read_tip(copy, runs)
        if self.tip != delivered:
            self.waiting = self.tip
            return
        self.renew(folder, main)

    def renew(self, folder, base):
        copy, spare, previous = (folder / name for name in ('planning', 'planning.next', 'planning.previous'))
        self.step = 'clone'
        self.clone(base, spare)
        fence.own(spare, 'work', recursive=True)
        self.step = 'next base'
        self.git('update-ref', NEXT, base)
        self.step = 'previous copy'
        discard(previous)
        self.step = 'exchange'
        os.rename(copy, previous)
        os.rename(spare, copy)
        self.step, self.tip = 'refs', base
        self.finish(base, base)

    def known_commit(self):
        """The commit of the copy, as far as the service knows without reading it."""
        return self.tip or self.commit(IMPORTED) or self.commit(DELIVERED)

    def deliver(self, copy, run):
        if self.session['area'] != 'homelab':
            return []
        # The supervisor permits just one active turn per session. This clone is
        # dedicated to that session, so other sessions cannot alter its refs/index.
        tip = self.copy_tip(copy, run)
        if tip == self.commit(NEXT):
            return []  # A renewal that the next turn ends, and tells to the chat.
        self.settle(tip)
        for base in (START, DELIVERED):
            if self.git('merge-base', '--is-ancestor', base, tip, allow_failure=True).returncode:
                raise StateError('Planning bundle refused: commits do not descend from the session start or last delivery.')
        previous = self.git('rev-parse', DELIVERED).stdout.strip()
        if previous == tip:
            return []
        # Inspect every commit, including each merge parent and transient changes
        # later reverted. A forbidden commit refuses the entire delivery.
        commits = self.git('rev-list', f'{START}..{tip}').stdout.splitlines()
        for commit in commits:
            paths = self.git('diff-tree', '--root', '-m', '--no-commit-id', '--name-only',
                             '--no-renames', '-r', '-z', commit).stdout.split('\0')
            for name in filter(None, paths):
                path = Path(name)
                if (path.suffix != '.md' or any(part in ('.github', '.claude', '.agents', 'AGENTS.md')
                                              for part in path.parts)):
                    raise StateError('Planning commit refused: only unprotected *.md files may change; nothing pushed.')
            # Markdown symlinks and submodules must not smuggle non-document data.
            entries = self.git('ls-tree', '-r', '-z', commit).stdout.split('\0')
            for entry in filter(None, entries):
                mode, rest = entry.split(' ', 1)
                name = rest.split('\t', 1)[1]
                if Path(name).suffix == '.md' and mode not in ('100644', '100755'):
                    raise StateError('Planning commit refused: Markdown must be regular files; nothing pushed.')
        latest = self.fetch_main()
        self.git('checkout', '-B', 'delivery', tip)
        rebased = self.git('rebase', '--onto', latest, previous, allow_failure=True)
        if rebased.returncode:
            self.git('rebase', '--abort', allow_failure=True)
            raise StateError('Planning rebase failed, possibly due to a conflict with main: nothing pushed. Resolve the conflicting changes in this session and try again.')
        head = self.git('rev-parse', 'HEAD').stdout.strip()
        if self.git('merge-base', '--is-ancestor', latest, head, allow_failure=True).returncode:
            raise StateError('Planning delivery refused: push would not fast-forward.')
        pushed = self.git('rev-list', '--reverse', f'{latest}..{head}').stdout.splitlines()
        self.git('push', 'origin', f'{head}:refs/heads/main', network='push')
        self.git('update-ref', DELIVERED, tip)
        return pushed
