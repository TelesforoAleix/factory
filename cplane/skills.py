"""Repository-owned skills and project switches. No runtime writes to the source."""
import json
import hashlib
import os
import stat
from pathlib import Path
import re

from .state import StateError

ROOT = Path(__file__).resolve().parent.parent / 'skills'
DEFAULTS = frozenset(('cut', 'slice-review', 'grilling', 'design', 'brief', 'sign-off', 'keep-moving', 'testing-review', 'talk-with-owner', 'diagnose', 'intake', 'choose-next', 'check-direction', 'keep-handbook', 'research', 'user-story'))
# The instructions of a chat folder, in the order in which a renewal puts them in place.
ENTRIES = ('.claude', '.agents', 'CLAUDE.md', 'AGENTS.md')


def catalog():
    result = []
    for path in sorted(ROOT.glob('*.md')):
        if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', path.stem) or path.is_symlink():
            raise StateError('Invalid skill file')
        raw = path.read_bytes()
        text = raw.decode()
        try:
            first = text.splitlines()[0]
            if not first.startswith('--- '):
                raise ValueError()
            metadata = json.loads(first[4:])
            if (metadata['name'] != path.stem or not isinstance(metadata['description'], str)
                    or not metadata['description'].strip()):
                raise ValueError()
        except (ValueError, KeyError, IndexError, TypeError):
            raise StateError('Invalid skill frontmatter') from None
        result.append(dict(name=path.stem, description=metadata['description'], sha256=hashlib.sha256(raw).hexdigest()))
    return result


def content(name):
    if name not in {skill['name'] for skill in catalog()}:
        raise StateError('Unknown skill')
    return (ROOT / (name + '.md')).read_text()


def instructions(name):
    return content(name).split('\n', 1)[1]


def render(name, *, text=None, description=None):
    if text is None:
        text = content(name)
        description = next(skill['description'] for skill in catalog() if skill['name'] == name)
    return '---\nname: ' + name + '\ndescription: ' + json.dumps(description) + '\n---\n' + text.partition('\n')[2]


def instruction_files(names, pack_text=""):
    """The instructions of a chat folder: each path with its mode and content.

    A directory has no content. AGENTS.md is last, so an installation that stops
    early has none."""
    available = {skill['name']: skill for skill in catalog()}
    if not isinstance(names, list) or any(name not in available for name in names):
        raise StateError('Unknown skill')
    files = {}
    lines = ['# Enabled skills', '', 'Read the relevant skill before using it.', '']
    for name in names:
        metadata = available[name]
        text = render(name, text=(ROOT / (name + '.md')).read_text(), description=metadata['description'])
        for harness in ('.claude', '.agents'):
            for directory in (harness, f'{harness}/skills', f'{harness}/skills/{name}'):
                files[directory] = (0o755, None)
            files[f'{harness}/skills/{name}/SKILL.md'] = (0o644, text.encode())
        lines.append(f"- {name}: {metadata['description']} (.claude/skills/{name}/SKILL.md)")
    instruction = pack_text + '\n'.join(lines) + '\n'
    for filename in ('CLAUDE.md', 'AGENTS.md'):
        files[filename] = (0o644, instruction.encode())
    return files


def install(folder, names, pack_text=""):
    """Only called on a new service-owned folder that the agent cannot enter."""
    for path, (mode, content) in instruction_files(names, pack_text).items():
        target = folder / path
        if content is None:
            target.mkdir(exist_ok=True)
        else:
            target.write_bytes(content)
        target.chmod(mode)


class InstructionsReplaced(StateError):
    """An entry of the instructions is not the service's own."""


def installed(folder, entries=ENTRIES):
    """Read what is installed, in the form of instruction_files; a missing entry is left out.

    The agent can create entries in the folder. Follow no link, open nothing before
    its owner, mode and type are known, and check again what was opened.
    """
    files = {}

    def check(info, directory):
        if (info.st_uid != os.geteuid() or info.st_gid not in (0, os.getegid())
                or info.st_mode & 0o7022
                or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
                or (not directory and info.st_nlink != 1)):
            raise InstructionsReplaced('Installed instructions replaced')

    def read(path, parent, directory=None):
        name = path.rpartition('/')[2]
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if directory is None:
            directory = stat.S_ISDIR(info.st_mode)
        check(info, directory)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                     | (os.O_DIRECTORY if directory else 0), dir_fd=parent)
        try:
            info = os.fstat(fd)
            check(info, directory)
            mode = stat.S_IMODE(info.st_mode)
            if directory:
                files[path] = (mode, None)
                for child in os.listdir(fd):
                    read(f'{path}/{child}', fd)
            else:
                with open(fd, 'rb', closefd=False) as stream:
                    files[path] = (mode, stream.read())
        finally:
            os.close(fd)

    root = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        present = os.listdir(root)
        for entry in entries:
            if entry in present:
                read(entry, root, directory=not entry.endswith('.md'))
    finally:
        os.close(root)
    return files


def same_instructions(one, other):
    """The first line of a pack names Factory's commit, which changes without the content."""
    def content(files):
        return {path: (mode, re.sub(rb'\AHandbook [^\n]*\n', b'', data, count=1)
                       if path in ('AGENTS.md', 'CLAUDE.md') else data)
                for path, (mode, data) in files.items()}
    return content(one) == content(other)


class SkillStore:
    def skill_project(self, repositories):
        if len(repositories) != 1:
            return None
        with self.locked():
            rows = list(self.connection.execute(
                'SELECT key FROM cplane_projects WHERE repository = %s',
                (repositories[0].split('/')[-1],)))
            return rows[0][0] if len(rows) == 1 else None

    def skill_list(self, project=None):
        from .cut import skills_version
        with self.locked():
            projects = [r[0] for r in self.connection.execute('SELECT key FROM cplane_projects ORDER BY key')]
            if project is not None and project not in projects:
                raise StateError('Unknown project')
            switches = {(p, s): enabled for p, s, enabled in self.connection.execute(
                'SELECT project, skill, enabled FROM cplane_project_skills')}
            version = skills_version()
            result = []
            for skill in catalog():
                enabled = [p for p in projects if switches.get((p, skill['name']), skill['name'] in DEFAULTS)]
                if project is None or project in enabled:
                    result.append(dict(**skill, version=version, projects=enabled))
            return result

    def skill_set(self, name, project, enabled):
        if name not in {s['name'] for s in catalog()}:
            raise StateError('Unknown skill')
        with self.mutation():
            if not self.connection.execute('SELECT 1 FROM cplane_projects WHERE key = %s', (project,)).fetchone():
                raise StateError('Unknown project')
            self.connection.execute(
                'INSERT INTO cplane_project_skills (project, skill, enabled) VALUES (%s, %s, %s) '
                'ON CONFLICT (project, skill) DO UPDATE SET enabled = EXCLUDED.enabled',
                (project, name, enabled))

    def session_skills(self, repositories):
        from .cut import skills_version
        project = self.skill_project(repositories)
        names = ([s['name'] for s in self.skill_list(project)] if project else
                 sorted(DEFAULTS))
        return names, skills_version()
