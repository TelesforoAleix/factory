"""New catch-alls and calls without a time limit are refused.

Two rules over every .py file under cplane/ and factory_ui/:

* catch-all: an ``except`` handler with no type, or catching ``Exception`` or
  ``BaseException`` (alone or in a tuple), unless its body re-raises with a bare ``raise``;
* no time limit: ``subprocess.run/check_output/check_call/call``, ``urlopen``, or
  ``communicate``/``wait`` on a ``Popen`` without a ``timeout`` keyword.

tests/code_rules_baseline.json holds today's cases as counts per rule, file and
enclosing function. The counts may only shrink. No inline marker exempts a case.
"""
import ast
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ('cplane', 'factory_ui')
BASELINE = ROOT / 'tests' / 'code_rules_baseline.json'
CATCH_ALL = 'catch-all'
NO_TIMEOUT = 'no-time-limit'
BROAD = {'Exception', 'BaseException'}
SUBPROCESS_CALLS = {'run', 'check_output', 'check_call', 'call'}


def _is_broad(handler):
    kind = handler.type
    if kind is None:
        return True
    members = kind.elts if isinstance(kind, ast.Tuple) else [kind]
    for member in members:
        name = member.id if isinstance(member, ast.Name) else (
            member.attr if isinstance(member, ast.Attribute) else None)
        if name in BROAD:
            return True
    return False


def _reraises(handler):
    stack = list(handler.body)
    while stack:
        node = stack.pop()
        if isinstance(node, ast.Raise) and node.exc is None:
            return True
        stack.extend(ast.iter_child_nodes(node))
    return False


def _dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f'{base}.{node.attr}' if base else None
    return None


def _is_popen(node):
    return isinstance(node, ast.Call) and (_dotted(node.func) or '').split('.')[-1] == 'Popen'


def _has_timeout(call):
    return any(keyword.arg == 'timeout' for keyword in call.keywords)


def _unlimited(node, popens):
    """True when a call has no time limit although the rule applies to it."""
    if not isinstance(node, ast.Call) or _has_timeout(node):
        return False
    name = _dotted(node.func)
    if name is not None:
        parts = name.split('.')
        if parts[0] == 'subprocess' and len(parts) == 2 and parts[1] in SUBPROCESS_CALLS:
            return True
        if parts[-1] == 'urlopen' and (len(parts) == 1 or parts[-2] == 'request'):
            return True
        if len(parts) >= 2 and parts[-1] in ('communicate', 'wait') and '.'.join(parts[:-1]) in popens:
            return True
    func = node.func
    return (isinstance(func, ast.Attribute) and func.attr in ('communicate', 'wait')
            and _is_popen(func.value))


class _Finder(ast.NodeVisitor):
    def __init__(self):
        self.scope = []
        self.popens = [set()]
        self.found = []

    def _enter(self, node, name):
        self.scope.append(name)
        self.popens.append(set())
        self.generic_visit(node)
        self.popens.pop()
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = lambda self, node: self._enter(node, node.name)

    def visit_ClassDef(self, node):
        self._enter(node, node.name)

    def _where(self):
        return '.'.join(self.scope) or '<module>'

    def _bind(self, target, value):
        name = _dotted(target)
        if name and _is_popen(value):
            self.popens[-1].add(name)

    def visit_Assign(self, node):
        for target in node.targets:
            self._bind(target, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self._bind(node.target, node.value)
        self.generic_visit(node)

    def visit_With(self, node):
        for item in node.items:
            if item.optional_vars is not None:
                self._bind(item.optional_vars, item.context_expr)
        self.generic_visit(node)

    def visit_ExceptHandler(self, node):
        if _is_broad(node) and not _reraises(node):
            self.found.append((CATCH_ALL, self._where(), node.lineno))
        self.generic_visit(node)

    def visit_Call(self, node):
        if _unlimited(node, self.popens[-1]):
            self.found.append((NO_TIMEOUT, self._where(), node.lineno))
        self.generic_visit(node)


def find_cases(source):
    """Return (rule, function, line) for every case in the source."""
    finder = _Finder()
    finder.visit(ast.parse(source))
    return finder.found


def scan():
    cases = {}
    for folder in SOURCES:
        for path in sorted((ROOT / folder).rglob('*.py')):
            relative = path.relative_to(ROOT).as_posix()
            cases[relative] = find_cases(path.read_text(encoding='utf-8'))
    return cases


def baseline_from(cases):
    result = {CATCH_ALL: {}, NO_TIMEOUT: {}}
    for relative, found in cases.items():
        counts = Counter((rule, where) for rule, where, _ in found)
        for (rule, where), count in sorted(counts.items()):
            result[rule].setdefault(relative, {})[where] = count
    return result


def compare(cases, baseline):
    """Return the problems between the cases found and the baseline."""
    problems = []
    seen = set()
    for relative, found in sorted(cases.items()):
        by_key = {}
        for rule, where, line in found:
            by_key.setdefault((rule, where), []).append(line)
        for (rule, where), lines in sorted(by_key.items()):
            seen.add((rule, relative, where))
            allowed = baseline.get(rule, {}).get(relative, {}).get(where, 0)
            if len(lines) > allowed:
                problems.append(
                    f'{relative}: {where}: new {rule} case at line {lines[allowed]} '
                    f'({len(lines)} found, baseline {allowed}); fix it, do not add a baseline entry '
                    f'unless the case is deliberate')
    for rule, files in baseline.items():
        for relative, functions in files.items():
            for where, allowed in functions.items():
                if (rule, relative, where) in seen:
                    count = sum(1 for r, w, _ in cases.get(relative, []) if (r, w) == (rule, where))
                else:
                    count = 0
                if count < allowed:
                    problems.append(
                        f'{relative}: {where}: {rule} has {count} cases, baseline {allowed}; '
                        f'lower the entry in tests/code_rules_baseline.json to {count}')
    return problems


def test_no_new_catch_alls_or_calls_without_time_limit():
    baseline = json.loads(BASELINE.read_text(encoding='utf-8'))
    problems = compare(scan(), baseline)
    assert not problems, '\n'.join(problems)


def _rules(source):
    return sorted((rule, where) for rule, where, _ in find_cases(source))


def test_a_new_catch_all_fails():
    source = 'def f():\n    try:\n        pass\n    except Exception:\n        pass\n'
    assert _rules(source) == [(CATCH_ALL, 'f')]
    assert compare({'m.py': find_cases(source)}, {})
    for form in ('except:', 'except BaseException:', 'except (OSError, Exception):'):
        assert _rules(f'try:\n    pass\n{form}\n    pass\n') == [(CATCH_ALL, '<module>')]
    assert _rules('try:\n    pass\nexcept (OSError, ValueError):\n    pass\n') == []


def test_a_handler_that_reraises_passes():
    source = 'try:\n    pass\nexcept Exception:\n    cleanup()\n    raise\n'
    assert _rules(source) == []


def test_calls_without_time_limit_fail():
    assert _rules('import subprocess\nclass C:\n    def m(self):\n        subprocess.run(["x"])\n'
                  ) == [(NO_TIMEOUT, 'C.m')]
    for call in ('subprocess.check_output(["x"])', 'subprocess.check_call(["x"])',
                 'subprocess.call(["x"])', 'urlopen(url)', 'urllib.request.urlopen(url)',
                 'subprocess.Popen(["x"]).communicate()'):
        assert _rules(f'{call}\n') == [(NO_TIMEOUT, '<module>')], call
    popen = 'def f():\n    p = subprocess.Popen(["x"])\n    p.{}()\n'
    assert _rules(popen.format('wait')) == [(NO_TIMEOUT, 'f')]
    assert _rules(popen.format('communicate')) == [(NO_TIMEOUT, 'f')]
    assert _rules('def f():\n    with subprocess.Popen(["x"]) as p:\n        p.wait()\n'
                  ) == [(NO_TIMEOUT, 'f')]


def test_calls_with_time_limit_pass():
    for call in ('subprocess.run(["x"], timeout=5)', 'urlopen(url, timeout=5)',
                 'subprocess.Popen(["x"]).communicate(timeout=5)', 'event.wait()'):
        assert _rules(f'{call}\n') == [], call
    assert _rules('def f():\n    p = subprocess.Popen(["x"])\n    p.wait(timeout=5)\n') == []


def test_a_baseline_entry_higher_than_the_code_fails():
    source = 'def f():\n    try:\n        pass\n    except Exception:\n        pass\n'
    cases = {'m.py': find_cases(source)}
    assert compare(cases, {CATCH_ALL: {'m.py': {'f': 1}}}) == []
    problems = compare(cases, {CATCH_ALL: {'m.py': {'f': 2}}})
    assert len(problems) == 1 and 'lower the entry' in problems[0]
    problems = compare({'m.py': []}, {CATCH_ALL: {'m.py': {'f': 1}}})
    assert len(problems) == 1 and 'lower the entry' in problems[0]
    problems = compare(cases, {})
    assert len(problems) == 1 and 'm.py' in problems[0] and 'f' in problems[0] \
        and CATCH_ALL in problems[0] and 'line 4' in problems[0]
