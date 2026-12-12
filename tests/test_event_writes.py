"""Only cplane.events appends slice log entries."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ('cplane', 'factory_ui')


def event_writes(tree):
    """Yield lines that mutate a log or replace it with a non-empty list."""
    def is_log(node):
        return (isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant)
                and node.slice.value == 'log')

    def assignments(target, value):
        if isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List)):
            for left, right in zip(target.elts, value.elts):
                yield from assignments(left, right)
        elif is_log(target) and isinstance(value, ast.List) and value.elts:
            yield target.lineno

    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if (isinstance(key, ast.Constant) and key.value == 'log'
                        and isinstance(value, ast.List) and value.elts):
                    yield key.lineno
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ('append', 'extend', 'insert') and is_log(node.func.value)):
            yield node.lineno
        if isinstance(node, ast.Assign):
            for target in node.targets:
                yield from assignments(target, node.value)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            yield from assignments(node.target, node.value)


def test_only_events_writes_slice_logs():
    found = []
    for folder in SOURCES:
        for path in sorted((ROOT / folder).rglob('*.py')):
            relative = path.relative_to(ROOT).as_posix()
            if relative == 'cplane/events.py':
                continue
            for line in event_writes(ast.parse(path.read_text(encoding='utf-8'))):
                found.append(f'{relative}:{line} writes log; use events.record')
    assert not found, '\n'.join(found)


def test_the_check_finds_each_form():
    source = ('item["log"].append(entry)\n'
              'item["log"].extend(entries)\n'
              'item["log"].insert(0, entry)\n'
              'item["log"] = [entry]\n'
              'item["log"]: list = [entry]\n'
              'item["log"] += [entry]\n'
              'item["other"], item["log"] = None, [entry]\n'
              'item = {"log": [entry]}\n'
              'item["log"] = []\n'
              'item = {"log": []}\n'
              'item["other"].append(entry)\n')
    assert sorted(event_writes(ast.parse(source))) == list(range(1, 9))
