"""Slice review validation and fresh copies, using only the clean clone for Git."""
from importlib.resources import files
import json
import re

from jsonschema import Draft202012Validator

from . import cut, fence
from .state import StateError


VALIDATOR = Draft202012Validator(
    json.loads(files('schema').joinpath('review.schema.json').read_text()))


def validate(answer, *, store=None, job=None):
    if not VALIDATOR.is_valid(answer):
        raise StateError('invalid review: expected pass with title/body or fix with tickets/test_files')
    if answer['verdict'] == 'fix':
        cut.check_paths(answer)

    if store is not None and job is not None:
        from .run_records import outcome
        outcome(store, job, verdict=answer['verdict'])


def prepare(adapter, previous, copy_id):
    with adapter.locked_clean(previous['repository'], fetch=False) as clean:
        branch = previous['branch']
        adapter.git(clean, 'fetch', '--prune', 'origin',
                    '+refs/heads/*:refs/remotes/origin/*', auth=True)
        tip = adapter.git(clean, 'rev-parse', '--verify',
                          f'refs/remotes/origin/{branch}^{{commit}}').stdout.strip()
        if previous.get('record_only') and tip != previous['tip']:
            raise StateError('review PR tip differs from delivered bundle')
        if adapter.git(clean, 'merge-base', '--is-ancestor', previous['base'], tip,
                       allow_failure=True).returncode:
            raise StateError('review branch does not descend from the slice base')
        adapter.git(clean, 'update-ref', f'refs/heads/{branch}', tip)
        fence.trusted_directory(fence.WORK_ROOT)
        copy = fence.WORK_ROOT / copy_id
        if copy.exists() or copy.is_symlink():
            raise StateError('review copy already exists')
        adapter.git(clean, 'clone', '--no-hardlinks', '--template=', '--single-branch',
                    '--branch', branch, '--config', 'core.hooksPath=/dev/null',
                    '--config', 'user.name=Factory', '--config', 'user.email=factory@localhost',
                    str(clean), str(copy))
        copy.chmod(0o700)
        fence.own(copy, 'work', recursive=True)
        return {**{key: previous[key] for key in ('repository', 'branch', 'base', 'default')},
                'repo': str(copy), 'tip': tip}


def verdict(body):
    """Read a slice review's answer. A "fix" is never lost to a format error.

    Extra fields on a pass are dropped. A fix whose tickets do not match the schema
    becomes one ticket that carries the reviewer's whole answer.
    """
    try:
        answer = parse(body)
        if answer.get('verdict') == 'pass':
            answer = {key: answer[key] for key in ('verdict', 'title', 'body') if key in answer}
        validate(answer)
        return answer
    except StateError:
        if not re.search(r'"verdict"\s*:\s*"fix"', body):
            raise
    return {'verdict': 'fix', 'test_files': [], 'tickets': [
        {'title': 'The review asks for a fix', 'files': ['.'], 'change': body.strip(), 'check': ''}]}


REPORTS_HEADING = re.compile(r'\s*(?:#{1,6}\s+reports\s*#*|reports:|\*\*reports:?\*\*:?)\s*', re.I)
ANY_HEADING = re.compile(r'\s*(?:#{1,6}\s|\*\*[^*]+\*\*:?\s*$)')
UNDERLINE = re.compile(r'\s*(?:=+|-+)\s*')
MARKER = re.compile(r'\s*(?:[-*+•]|\d+[.)])\s+')
REPORT_LIMIT, REPORT_LENGTH = 10, 500


def reports(body):
    """Return the lines under a Reports heading that follows the leading JSON."""
    match = re.match(r'\s*```(?:json)?[ \t]*\r?\n.*?\r?\n```', body, re.DOTALL)
    lines = body[match.end() if match else 0:].splitlines()
    items, inside = [], False
    for number, line in enumerate(lines):
        following = lines[number + 1] if number + 1 < len(lines) else ''
        if inside and (ANY_HEADING.match(line) or REPORTS_HEADING.fullmatch(line)):
            break
        if inside and not MARKER.match(line) and UNDERLINE.fullmatch(following) and following.strip():
            break  # a Setext heading
        if REPORTS_HEADING.fullmatch(line):
            inside = True
        elif inside and line.strip() and not UNDERLINE.fullmatch(line):
            items.append(MARKER.sub('', line, count=1).strip()[:REPORT_LENGTH])
    return [item for item in items if item][:REPORT_LIMIT]


def planner_change(args):
    """Keep accounting and the planner review on the same atomic update path."""
    from . import planner, state
    change = planner.change_for(args)

    def apply(item, data, at):
        result = change(item, data, at)
        if state.postgres():
            # Existing free-text reviews remain accepted reviews. The explicit
            # corrected verdict labels work that needed correction.
            verdict = 'corrected' if args.verdict == 'corrected' else 'accepted'
            state.store(None).slice_outcome(item['id'], verdict=verdict)
        return result
    return apply


def parse(body):
    """Read the leading verdict/request block; trailing prose is allowed."""
    match = re.match(r'\s*```(?:json)?[ \t]*\r?\n(.*?)\r?\n```', body, re.DOTALL)
    try:
        answer = json.loads(match[1], strict=False) if match else None
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise StateError('invalid review: expected leading fenced JSON')
    if answer.get('verdict') == 'pass':
        for key in ('tickets', 'test_files'):
            if key in answer and (answer[key] is None or answer[key] == []):
                del answer[key]
    return answer
