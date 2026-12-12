"""Only cplane.attention replaces or clears stored slice attention."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def attention_writes(tree):
    def targets(node):
        if isinstance(node, (ast.Tuple, ast.List)):
            for child in node.elts:
                yield from targets(child)
        elif (isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant)
              and node.slice.value == 'attention'):
            yield node.lineno
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                yield from targets(target)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            yield from targets(node.target)


def test_finds_direct_writes():
    assert sorted(attention_writes(ast.parse('item["attention"] = None\nitem["attention"]: dict = {}\nx, item["attention"] = 1, None'))) == [1, 2, 3]


def test_only_attention_writes_stored_attention():
    found = []
    for folder in ('cplane', 'factory_ui'):
        for path in sorted((ROOT / folder).rglob('*.py')):
            relative = path.relative_to(ROOT).as_posix()
            # features builds a transient copy for display, never saves it.
            if relative in ('cplane/attention.py', 'cplane/features.py'):
                continue
            found.extend(f'{relative}:{line}' for line in attention_writes(ast.parse(path.read_text())))
    assert not found, '\n'.join(found)
