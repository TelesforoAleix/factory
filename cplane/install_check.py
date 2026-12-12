"""Best-effort browser check of each installed Factory revision."""
import json
import os
import re
import sys
from datetime import datetime, timedelta

from . import events
from . import review, run_platform, run_records, state
from .contract_drain import state_dir
from .executors import atomic_json
from .handbook import pack
from .skills import instructions
from .text_bounds import ATTENTION_LIMIT, cut

REPO = 'TelesforoAleix/factory'
ASSIGNMENT = '''Runner assignment: the installed commit is `{sha}`; Factory confirmed it, because the runner that started you was installed with it. Open http://ui-readonly:8300/ with the `browser` tools; read pages with `browser_snapshot`. It is a read-only copy with real data, so do not copy private project content into the report. Check what this page can show of the change. Then open Home, Pipeline, one slice, Library, Evals and Settings, and confirm that each shows its content without an error. List every changed behaviour that no page can show as not checked; that list does not change the verdict. The verdict is "pass" when everything you could see is right, "fail" when a page shows something wrong, and "inconclusive" only when a page did not load or a tool failed. This check's own result and the open install step of these slices are not on the page yet; do not look for them. Use at most 40 browser calls. End with kind "handover". Start the report with a fenced JSON block: {{"verdict": "pass"}}, {{"verdict": "fail"}} or {{"verdict": "inconclusive"}}; the report follows as plain text.'''


def run(runner):
    try:
        _run(runner)
    except Exception as error:  # noqa: BLE001
        print(f'cplane: install check failed: {type(error).__name__}', file=sys.stderr)
        try:
            _start_failure(runner, error)
        except Exception:  # noqa: BLE001, S110
            pass


def _start_failure(runner, error):
    revision = os.environ.get('CPLANE_REVISION')
    path = state_dir({'state_path': runner.path}) / 'install-check.json'
    if not revision or not path.exists():
        return
    saved = json.loads(path.read_text())
    current = saved['current']
    if saved['checked'] == revision or (current and (current['commit'] != revision or current['run_id'])):
        return
    waiting = saved.get('waiting')
    if not waiting or waiting['commit'] != revision:
        saved['waiting'] = {'commit': revision, 'since': runner.instant.isoformat()}
    elif runner.instant - datetime.fromisoformat(waiting['since']) >= timedelta(hours=2):
        if current:
            _record_result(runner, current, revision, 'inconclusive', f'could not start: {type(error).__name__}')
        else:
            with state.locked(runner.path):
                data = state.load(runner.path)
                notice = {'at': runner.at, 'id': 'install-check', 'event': 'install check',
                          'text': f'install check: could not start at {revision[:7]}'}
                state.save(runner.path, data, [notice])
        saved.update(checked=revision, current=None)
        saved.pop('waiting', None)
    atomic_json(path, saved)


def _clear_waiting(path, saved):
    if saved.pop('waiting', None) is not None:
        atomic_json(path, saved)


def _run(runner):
    revision = os.environ.get('CPLANE_REVISION')
    if not revision or not state.postgres():
        return
    try:
        client = runner.client
    except run_platform.Unavailable:
        return
    path = state_dir({'state_path': runner.path}) / 'install-check.json'
    if not path.exists():
        atomic_json(path, {'checked': revision, 'current': None})
        return
    saved = json.loads(path.read_text())
    current = saved['current']
    if saved.get('waiting', {}).get('commit') != revision:
        _clear_waiting(path, saved)
    if current and current['commit'] != revision:
        identity = current['run_id'] or client.find(current['request']['request_id'])
        if identity is None:
            saved['current'] = current = None
            atomic_json(path, saved)
        else:
            _supersede(runner, client, current, identity)
            saved['current'] = current = None
            atomic_json(path, saved)
    if current:
        if current['run_id'] is None:
            current['run_id'] = client.submit(current['request'])
            _clear_waiting(path, saved)
            atomic_json(path, saved)
        record = client.get(current['run_id'])
        if record['status'] in ('queued', 'running', 'waiting'):
            if runner.instant - datetime.fromisoformat(current['started']) < timedelta(hours=2):
                return
            client.cancel(current['run_id'])
            record = {**record, 'status': 'cancelled', 'status_reason': 'two-hour limit'}
        final = run_records.run_final(record)
        verdict, body = 'inconclusive', f"{record['status']}: {record.get('status_reason') or 'no valid verdict'}"
        if record['status'] == 'done' and final and final.get('kind') == 'handover':
            try:
                answer = review.parse(final['body'])
                if answer.get('verdict') in ('pass', 'fail', 'inconclusive'):
                    verdict, body = answer['verdict'], final['body']
            except (state.StateError, TypeError, KeyError):
                pass
        _record_result(runner, current, revision, verdict, body)
        _record_platform(runner, current, current['run_id'], record)
        if record['status'] == 'question':
            client.cancel(current['run_id'])
        saved.update(checked=revision, current=None)
        atomic_json(path, saved)
        return
    if saved['checked'] == revision:
        return
    comparison = json.loads(runner.github.call(REPO, 'api', f"repos/{REPO}/compare/{saved['checked']}...{revision}"))
    if comparison['status'] != 'ahead':
        saved['checked'] = revision
        saved.pop('waiting', None)
        atomic_json(path, saved)
        return
    commits = {entry['sha'] for entry in comparison['commits']}
    files = comparison['files']
    if len(commits) != comparison['total_commits']:
        raise ValueError('incomplete comparison')
    with state.locked(runner.path):
        data = state.load(runner.path)
        covered = [(item, entry['data']['sha']) for item in data['slices'] for entry in item['log']
                   if item['repo'].casefold() == REPO.casefold() and entry['kind'] == 'merged' and re.fullmatch(r'[0-9a-f]{40}', entry['data']['sha'])
                   and entry['data']['sha'] in commits]
        covered.sort(key=lambda pair: next(e['at'] for e in pair[0]['log'] if e['kind'] == 'merged' and e['data']['sha'] == pair[1]), reverse=True)
        unique = {}
        for item, sha in covered:
            unique.setdefault(item['id'], (item, sha))
        covered = list(unique.values())
        if not covered:
            saved['checked'] = revision
            saved.pop('waiting', None)
            atomic_json(path, saved)
            return
        for item, sha in covered:
            if not any(row['kind'] in ('installed', 'installed-sha', 'installed-by-hand', 'installed-by-hand-note')
                       and row['data']['sha'] == sha for row in item['log']):
                events.record(item, 'installed-sha', 'runner', runner.at, sha=sha)
        state.save(runner.path, data)
        names = list(dict.fromkeys(name for entry in files for name in (entry['filename'], entry.get('previous_filename')) if name))
        def running(name):
            return (name in ('Dockerfile', 'compose.yaml') or name.startswith(('cplane/', 'factory_ui/', 'ui/'))) and not name.startswith('ui/evidence/') and not re.search(r'(^|/)(tests?/|__tests__/|test_[^/]*|[^/]*_test\.py$|[^/]*\.(test|spec)\.)', name)
        if len(files) < 300 and not any(map(running, names)):
            for item, _ in covered:
                if not any(row['kind'] == 'install-check-not-needed' and row['data'] == dict(revision=revision[:7]) for row in item['log']):
                    events.record(item, 'install-check-not-needed', 'runner', runner.at, revision=revision[:7])
            state.save(runner.path, data)
            saved['checked'] = revision
            saved.pop('waiting', None)
            atomic_json(path, saved)
            return
        prefix = pack('reviewer')[0] + instructions('check-after-install') + '\n\n'
        more = '\n(more files changed than GitHub lists)' if len(files) >= 300 else ''
        suffix = '\nChanged files:\n' + '\n'.join(names) + more + '\n\n' + ASSIGNMENT.format(sha=revision)
        headers = [f"\nSlice: {item['title']} ({item['id']})\nMerge commit: {sha}\nBrief:\n" for item, sha in covered]
        budget = 149999 - len(prefix) - len(suffix) - sum(map(len, headers)) - len(headers)
        if budget < 0:
            raise ValueError('install check metadata too large')
        parts = []
        for (item, sha), header in zip(covered, headers):
            try:
                brief = runner.read_brief(item)
            except (OSError, UnicodeError, state.StateError):
                brief = '[brief missing]'
            excerpt = brief[:budget]
            budget -= len(excerpt)
            parts.append(header + excerpt + '\n')
        goal = prefix + ''.join(parts) + suffix
        request = {'request_id': 'install-check-' + revision, 'role': 'inspect', 'mode': 'read', 'branch': None,
                   'level': 'light', 'repository': REPO, 'base_commit': revision,
                   'attribution': {'slice': covered[0][0]['id'][:120]},
                   'work': {'goal': goal, 'history': 'full', 'allowed_files': [], 'pinned_paths': [], 'check_command': None},
                   'assets': [], 'after': [], 'priority': 0}
        saved['current'] = {'commit': revision, 'slices': [item['id'] for item, _ in covered],
                            'request': request, 'run_id': None, 'started': runner.at}
        atomic_json(path, saved)
    saved['current']['run_id'] = client.submit(request)
    _clear_waiting(path, saved)
    atomic_json(path, saved)


def _record_result(runner, current, revision, verdict, body):
    with state.locked(runner.path):
        store = state.store(runner.path)
        data = state.load(runner.path)
        notices = []
        for i, identifier in enumerate(current['slices']):
            item = next((s for s in data['slices'] if s['id'] == identifier), None)
            if item is None:
                continue
            event = f'install check: {verdict} at {revision[:7]}'
            if not any(row['kind'] == 'install-check' and row['data'] == dict(verdict=verdict, revision=revision[:7]) for row in item['log']):
                events.record(item, 'install-check', 'runner', runner.at, verdict=verdict, revision=revision[:7])
                if i == 0 and verdict != 'pass':
                    notices.append({'at': runner.at, 'id': identifier, 'event': 'install check', 'text': event})
            store.install_check_record(identifier, {'verdict': verdict, 'body': cut(body, ATTENTION_LIMIT), 'at': runner.at, 'commit': revision})
        state.save(runner.path, data, notices)


def _record_platform(runner, current, identity, record):
    with state.locked(runner.path):
        store = state.store(runner.path)
        item = next((s for s in state.load(runner.path)['slices'] if s['id'] == current['slices'][0]), None)
        if item:
            entry = {'request': current['request'], 'run_id': identity, 'record': record, 'turn': 0}
            job = {'run': 'install-check', 'requests': {'check': entry}, 'active': 'check'}
            run_records.platform_record(store, item, job, entry)


def _supersede(runner, client, current, identity):
    record = client.get(identity)
    if record['status'] in ('queued', 'running', 'waiting', 'question'):
        try:
            client.cancel(identity)
            record = {**record, 'status': 'cancelled'}
        except Exception as error:  # noqa: BLE001
            print(f'cplane: install check failed: {type(error).__name__}', file=sys.stderr)
    _record_platform(runner, current, identity, record)
