"""A provider's declared breaks: `contracts/<name>/breaks.json`, append-only, canonical.

Each entry declares level 3 findings between two exact schemas, named by the sha256
of their canonical form, for one Factory slice. `compat --breaks` accepts a finding
only when such an entry lists it, and fails when a listed finding does not occur.
Errors name positions and keys only, never a value from the file.
"""
import hashlib
import os
import re
import tempfile
from pathlib import Path

from .canonical import ContractError, dumps, parse

KEYS = ('base', 'findings', 'reason', 'revision', 'slice')
DIRECTIONS = ('base -> revision', 'revision -> base')
REASON_LIMIT = 200
HASH = re.compile(r'[0-9a-f]{64}')
FINDING_ID = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
# The slice id pattern of schema/slices.schema.json.
SLICE = re.compile(r'(?:[^/\s]+/[^/\s]+|[A-Z]{3}-F[1-9][0-9]*-S[1-9][0-9]*)')


def digest(value):
    """The sha256 of a schema's canonical form, as `pins.write` records it."""
    return hashlib.sha256(dumps(value).encode()).hexdigest()


def _entry_errors(entry, where):
    if not isinstance(entry, dict) or sorted(entry) != sorted(KEYS):
        return [f'{where} must have exactly the keys {", ".join(KEYS)}']
    errors = []
    for key in ('base', 'revision'):
        if not isinstance(entry[key], str) or not HASH.fullmatch(entry[key]):
            errors.append(f'{where}: {key} must be a sha256 in lower-case hex')
    if not isinstance(entry['slice'], str) or not SLICE.fullmatch(entry['slice']):
        errors.append(f'{where}: slice must be a Factory slice id')
    reason = entry['reason']
    if (not isinstance(reason, str) or not reason.strip() or len(reason) > REASON_LIMIT
            or any(c in reason for c in '\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029')):
        errors.append(f'{where}: reason must be one non-empty line of at most {REASON_LIMIT} characters')
    findings = entry['findings']
    if not isinstance(findings, list) or not findings:
        return errors + [f'{where}: findings must be a non-empty list']
    seen = set()
    for index, finding in enumerate(findings):
        if (not isinstance(finding, dict) or sorted(finding) != ['direction', 'id']
                or finding['direction'] not in DIRECTIONS
                or not isinstance(finding['id'], str) or not FINDING_ID.fullmatch(finding['id'])):
            errors.append(f'{where}: findings[{index}] must be {{"direction": "base -> revision" '
                          f'or "revision -> base", "id": an oasdiff id}}')
        elif (finding['direction'], finding['id']) in seen:
            errors.append(f'{where}: findings[{index}] repeats a finding')
        else:
            seen.add((finding['direction'], finding['id']))
    return errors


def check(entries):
    """The problems of a parsed breaks list, empty when it is valid."""
    if not isinstance(entries, list):
        return ['breaks.json must be a JSON array']
    errors, pairs = [], set()
    for index, entry in enumerate(entries):
        where = f'entry {index}'
        found = _entry_errors(entry, where)
        errors.extend(found)
        if not found:
            pair = (entry['base'], entry['revision'])
            if pair in pairs:
                errors.append(f'{where}: repeats the base and revision of an earlier entry')
            pairs.add(pair)
    return errors


def parse_text(text, where):
    """A valid, canonical breaks list from text, else ContractError."""
    entries = parse(text, where)
    errors = check(entries)
    if errors:
        raise ContractError(f'{where}: ' + '; '.join(errors[:5])
                            + (f'; {len(errors) - 5} more problems' if len(errors) > 5 else ''))
    if text != dumps(entries):
        raise ContractError(f'{where} is not in canonical form')
    return entries


def load(path, *, missing_ok=False):
    try:
        text = Path(path).read_text(encoding='utf-8')
    except FileNotFoundError:
        if missing_ok:
            return []
        raise ContractError(f'{path}: no such breaks file') from None
    except (OSError, UnicodeDecodeError) as error:
        raise ContractError(f'{path}: {error}') from None
    return parse_text(text, str(path))


def matching(entries, base, revision):
    """Entries for exactly these two schemas, by canonical hash."""
    base_hash, revision_hash = digest(base), digest(revision)
    return [e for e in entries if e['base'] == base_hash and e['revision'] == revision_hash]


def make_entry(base, revision, findings, slice_id, reason):
    entry = dict(base=digest(base), revision=digest(revision), slice=slice_id, reason=reason,
                 findings=sorted(({'direction': d, 'id': i} for d, i in set(findings)),
                                 key=lambda f: (DIRECTIONS.index(f['direction']), f['id'])))
    errors = _entry_errors(entry, 'the entry')
    if errors:
        raise ContractError('; '.join(errors))
    return entry


def append(path, entries, entry):
    """Write entries plus one new entry atomically, in canonical form."""
    for existing in entries:
        if (existing['base'], existing['revision']) == (entry['base'], entry['revision']):
            raise ContractError(f'{path}: an entry for these base and revision schemas exists already')
    text = dumps([*entries, entry])
    path = Path(path)
    try:
        descriptor, temporary = tempfile.mkstemp(prefix='.breaks-', dir=path.parent)
    except OSError as error:
        raise ContractError(f'{path}: {error}') from None
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            stream.write(text)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
