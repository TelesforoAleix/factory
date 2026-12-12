"""Slice decisions consume typed fields; sentences are for display only."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Scope plus receiver keeps notice exceptions from admitting slice-log reads in
# the same function. The CLI exception is further limited to the compact branch.
ALLOWED = {
    ('cplane/chat_context.py', 'build'): {
        'notice': 'notice routing', 'entry': 'display slice changes in chat context'},
    ('cplane/stores.py', 'PostgresStore.append_notices'): {'notice': 'notice routing'},
    ('cplane/stores.py', 'PostgresStore.close_chat_session'): {'entry': 'display changes in the session summary'},
    ('cplane/cli.py', 'main'): {'entry': 'compact bounds the stored sentence'},
    ('cplane/runner.py', 'export_bot'): {'notice': 'notice export'},
    ('cplane/runner.py', 'Runner._run_pass'): {'notice': 'notice history', 'n': 'digest notice history'},
    ('cplane/runner.py', 'Runner.log'): {'events.record': 'render notice text from the new record'},
    ('cplane/features.py', 'FeatureStore._pipeline_log'): {'events.record': 'display the slice sentence in feature history'},
    ('factory_ui/__init__.py', 'view'): {'entry': 'display slice history'},
    ('factory_ui/home.py', 'home_data'): {'n': 'notice projection', 'entry': 'display slice history'},
}


def event_reads(tree):
    """Yield the scope, receiver and node of every literal event-key read."""
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for node in ast.walk(tree):
        receiver = None
        if (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load)
                and isinstance(node.slice, ast.Constant) and node.slice.value == 'event'):
            receiver = node.value
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and node.func.attr in ('get', '__getitem__') and node.args
              and isinstance(node.args[0], ast.Constant) and node.args[0].value == 'event'):
            receiver = node.func.value
        if receiver is None:
            continue
        scope = []
        ancestors = []
        parent = parents.get(node)
        while parent is not None:
            ancestors.append(parent)
            if isinstance(parent, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                scope.append(parent.name)
            parent = parents.get(parent)
        name = ast.unparse(receiver.func if isinstance(receiver, ast.Call) else receiver)
        yield '.'.join(reversed(scope)), name, node, ancestors


def test_only_display_compact_and_notices_read_sentences():
    found = []
    seen = set()
    for folder in ('cplane', 'factory_ui'):
        for path in sorted((ROOT / folder).rglob('*.py')):
            relative = path.relative_to(ROOT).as_posix()
            if relative == 'cplane/events.py':
                continue
            for scope, receiver, node, ancestors in event_reads(ast.parse(path.read_text())):
                allowed = receiver in ALLOWED.get((relative, scope), {})
                if relative == 'cplane/cli.py':
                    allowed = allowed and any(
                        isinstance(parent, ast.If) and ast.unparse(parent.test) == "args.command == 'compact'"
                        for parent in ancestors)
                if allowed:
                    seen.add((relative, scope, receiver))
                else:
                    found.append(f'{relative}:{node.lineno} {scope} reads event; use kind and data')
    assert not found, '\n'.join(found)
    assert seen == {(path, scope, receiver) for (path, scope), receivers in ALLOWED.items() for receiver in receivers}


def test_the_check_finds_each_read_form():
    source = '''\
def read(entry):
    a = entry["event"]
    b = entry.get("event")
    c = entry.get("event", "")
    d = entry.__getitem__("event")
    e = item["log"][-1]["event"]
    f = events.entry("started", "runner", at)["event"]
    entry["event"] = "display text"
    entry["kind"]
    entry.get("data")
'''
    assert sorted(node.lineno for _, _, node, _ in event_reads(ast.parse(source))) == list(range(2, 8))
