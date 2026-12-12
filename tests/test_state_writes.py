"""Only cplane.planner.set_state assigns a slice's state."""
import ast
from pathlib import Path

import pytest

from cplane.planner import TRANSITIONS, set_state
from cplane.state import StateError

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ('cplane', 'factory_ui')
# (file, function) pairs allowed to write `state`, with the reason. Other records
# (features, sessions, eval attempts) keep their states in SQL, which this check
# does not read.
EXCEPTIONS = {
    ('cplane/features.py', 'feature_add_slice'): 'creates a new slice with its first state, ready',
}


def state_writes(tree):
    """Yield (line, function) for each assignment or update that writes `state`."""
    def walk(node, function):
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else function
            targets = []
            if isinstance(child, ast.Assign):
                targets = child.targets
            elif isinstance(child, (ast.AugAssign, ast.AnnAssign)):
                targets = [child.target]
            for target in targets:
                for part in (target.elts if isinstance(target, ast.Tuple) else [target]):
                    if (isinstance(part, ast.Subscript) and isinstance(part.slice, ast.Constant)
                            and part.slice.value == 'state'):
                        yield child.lineno, name
            if (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                    and child.func.attr in ('update', 'setdefault')):
                keys = [keyword.arg for keyword in child.keywords]
                keys += [key.value for arg in child.args if isinstance(arg, ast.Dict)
                         for key in arg.keys if isinstance(key, ast.Constant)]
                keys += [arg.value for arg in child.args[:1] if isinstance(arg, ast.Constant)]
                if 'state' in keys:
                    yield child.lineno, name
            yield from walk(child, name)
    yield from walk(tree, None)


def test_only_planner_writes_a_slice_state():
    found = []
    for folder in SOURCES:
        for path in sorted((ROOT / folder).rglob('*.py')):
            relative = path.relative_to(ROOT).as_posix()
            if relative == 'cplane/planner.py':
                continue
            for line, function in state_writes(ast.parse(path.read_text(encoding='utf-8'))):
                if (relative, function) not in EXCEPTIONS:
                    found.append(f'{relative}:{line} ({function}) writes state; use planner.set_state')
    assert not found, '\n'.join(found)


def test_the_check_finds_each_form():
    source = ('def f(item, other):\n'
              '    item["state"] = "issued"\n'
              '    item["attention"], item["state"] = None, "issued"\n'
              '    item.update(state="ready")\n'
              '    item.update({"state": "ready"})\n'
              '    item.setdefault("state", "ready")\n'
              '    other["status"] = "x"\n')
    assert [line for line, _ in state_writes(ast.parse(source))] == [2, 3, 4, 5, 6]


STATES = tuple(TRANSITIONS)


@pytest.mark.parametrize('source', STATES)
@pytest.mark.parametrize('target', STATES)
def test_set_state(source, target):
    item = {'id': 'voice/W1', 'state': source}
    if target == source or target in TRANSITIONS[source]:
        set_state(item, target)
        assert item['state'] == target
    else:
        with pytest.raises(StateError, match=f'^cannot move voice/W1 from {source} to {target}: '
                                             'transition is not allowed$'):
            set_state(item, target)
        assert item['state'] == source


def test_a_failed_start_may_escalate():
    item = {'id': 'voice/W1', 'state': 'ready'}
    set_state(item, 'escalated')
    assert item['state'] == 'escalated'


@pytest.mark.parametrize('source', STATES)
def test_forced_return_to_planned(source):
    item = {'id': 'voice/W1', 'state': source}
    set_state(item, 'planned', forced=True)
    assert item['state'] == 'planned'
    with pytest.raises(StateError):
        set_state({'id': 'voice/W1', 'state': 'issued'}, 'ready', forced=True)
