"""Full compatibility: `oasdiff breaking` in both directions must report no error."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import breaks
from .canonical import ContractError, dumps, load, parse

OASDIFF_VERSION = '1.37.0'
LEVELS = {3: 'error', 2: 'warning', 1: 'info'}
# Level 3 findings that `compare` accepts, by direction (first, second), with the reader
# rule that makes each one safe. The same ids in the other direction stay breaking.
TOLERATED = {
    # A new operation: a user treats a 404 from a new endpoint as "not available yet".
    ('revision', 'base'): {'api-path-removed-without-deprecation', 'api-removed-without-deprecation'},
    # A new response enum value: a reader maps an unknown value to its fallback.
    ('base', 'revision'): {'response-property-enum-value-added'},
}


def find_oasdiff(explicit=None):
    """`--oasdiff`, then `OASDIFF`, then `PATH`."""
    candidate = explicit or os.environ.get('OASDIFF') or shutil.which('oasdiff')
    if not candidate or not (Path(candidate).is_file() or shutil.which(candidate)):
        raise ContractError(
            f'oasdiff not found: install oasdiff v{OASDIFF_VERSION} (github.com/oasdiff/oasdiff) '
            'and pass --oasdiff, set OASDIFF, or put it on PATH')
    return candidate


def read_base(spec):
    """A file path, or `git:REF:PATH` read with `git show` in the current repository."""
    if not spec.startswith('git:'):
        return load(spec)
    ref, separator, path = spec[4:].partition(':')
    if not separator or not ref or not path:
        raise ContractError(f'{spec}: expected git:REF:PATH')
    try:
        result = subprocess.run(['git', 'show', '--end-of-options', f'{ref}:{path}'],
                                capture_output=True, text=True)
    except OSError as error:
        raise ContractError(f'{spec}: {error}') from None
    if result.returncode:
        raise ContractError(f'{spec}: git show failed: {result.stderr.strip()}')
    return parse(result.stdout, spec)


def _breaking(oasdiff, first, second, folder):
    command = [oasdiff, 'breaking', str(first), str(second), '--fail-on', 'ERR',
               '--format', 'json', '--allow-external-refs=false']
    try:
        # A temporary folder and no OASDIFF_CONFIG: no local configuration can relax the rules.
        environment = {k: v for k, v in os.environ.items() if k != 'OASDIFF_CONFIG'}
        result = subprocess.run(command, capture_output=True, text=True, cwd=folder, env=environment)
    except OSError as error:
        raise ContractError(f'cannot run oasdiff: {error}') from None
    try:
        changes = json.loads(result.stdout) if result.stdout.strip() else []
        if not isinstance(changes, list):
            raise ValueError()
    except ValueError:
        changes = None
    failed = result.returncode == 1
    if (result.returncode not in (0, 1) or changes is None
            or failed and not any(isinstance(c, dict) and c.get('level') == 3 for c in changes)):
        raise ContractError(f'oasdiff failed (exit {result.returncode}): '
                            f'{(result.stderr or result.stdout).strip()[:2000]}')
    return changes


def _changes(base, revision, oasdiff):
    """{direction: [oasdiff finding dicts]} for both directions."""
    found = {}
    with tempfile.TemporaryDirectory(prefix='factory-contracts-') as folder:
        files = {}
        for name, value in (('base', base), ('revision', revision)):
            files[name] = Path(folder) / f'{name}.json'
            files[name].write_text(dumps(value), encoding='utf-8')
        for first, second in (('base', 'revision'), ('revision', 'base')):
            changes = _breaking(oasdiff, files[first], files[second], folder)
            found[(first, second)] = [c for c in changes if isinstance(c, dict)]
    return found


def _tolerated(pair, change):
    return change.get('level') == 3 and change.get('id') in TOLERATED[pair]


def breaking_findings(base, revision, oasdiff):
    """Every level 3 finding `compare` would fail on, as sorted (direction, id) pairs."""
    return sorted({(f'{first} -> {second}', c.get('id'))
                   for (first, second), changes in _changes(base, revision, oasdiff).items()
                   for c in changes
                   if c.get('level') == 3 and not _tolerated((first, second), c)})


def compare(base, revision, oasdiff, entries=None):
    """(passed, report lines) for two OpenAPI documents.

    With `entries` (a valid breaks list), a level 3 finding listed by an entry for
    exactly these two schemas passes as declared, and a listed finding that does
    not occur fails.
    """
    lines, passed = [], True
    declared = {}
    for entry in breaks.matching(entries or [], base, revision):
        for finding in entry['findings']:
            declared.setdefault((finding['direction'], finding['id']), entry['slice'])
    occurred = set()
    for (first, second), counted in _changes(base, revision, oasdiff).items():
        direction = f'{first} -> {second}'
        tolerated = [_tolerated((first, second), c) for c in counted]
        accepted = [c.get('level') == 3 and not ok and (direction, c.get('id')) in declared
                    for c, ok in zip(counted, tolerated)]
        occurred.update((direction, c.get('id')) for c in counted if c.get('level') == 3)
        failed = any(c.get('level') == 3 and not ok and not yes
                     for c, ok, yes in zip(counted, tolerated, accepted))
        passed = passed and not failed
        status = 'breaking' if failed else 'declared break' if any(accepted) else 'compatible'
        lines.append(f'{direction}: {status}')
        for change, ok, yes in zip(counted, tolerated, accepted):
            level = ('tolerated' if ok else 'declared' if yes
                     else LEVELS.get(change.get('level'), str(change.get('level'))))
            where = ' '.join(str(change.get(k)) for k in ('operation', 'path') if change.get(k))
            note = f' (slice {declared[(direction, change.get("id"))]})' if yes else ''
            lines.append(f'  {level} [{change.get("id")}] {where}: {change.get("text", "")}'.rstrip() + note)
    for (direction, rule), slice_id in declared.items():
        if (direction, rule) not in occurred:
            passed = False
            lines.append(f'  stale [{rule}] {direction}: declared by slice {slice_id} '
                         'but oasdiff does not report it')
    return passed, lines
