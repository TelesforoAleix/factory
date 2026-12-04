"""Assemble the public Handbook layers for a role."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from . import skills
from .state import StateError

ROOT = Path(__file__).resolve().parent.parent / 'handbook'
BRIEFS = Path('/srv/factory/briefs')
ROLES = frozenset(('director', 'project-orchestrator', 'secretary', 'executor', 'reviewer', 'factory-manager'))


def pack(role, *, chat=False):
    if role not in ROLES:
        raise StateError('Unknown handbook role')
    card = (ROOT / 'roles' / (role + '.md')).read_text()
    try:
        first, body = card.split('\n', 1)
        metadata = json.loads(first[4:]) if first.startswith('--- ') else None
        if (metadata['role'] != role or type(metadata['orchestration']) is not bool
                or not isinstance(metadata['skills'], list)):
            raise ValueError()
        available = {s['name']: s for s in skills.catalog()}
        selected = [available[name] for name in metadata['skills']]
    except (ValueError, KeyError, TypeError):
        raise StateError('Invalid handbook card or unknown skill') from None
    paths = [ROOT / 'operating-system.md']
    if metadata['orchestration']:
        paths.append(ROOT / 'orchestration.md')
    layers = [p.read_text().strip() for p in paths] + [body.strip()]
    revision = os.environ.get('CPLANE_REVISION')
    if not revision:
        try:
            revision = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', '--verify', 'HEAD'],
                                      capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            revision = ' '.join(hashlib.sha256(p.read_bytes()).hexdigest() for p in [*paths, ROOT / 'roles' / (role + '.md')])
    if chat:
        summary = BRIEFS / 'direction-summary.md'
        if summary.exists():
            text = summary.read_text()
            text = re.sub(r'\A---[^\n]*\n.*?\n---[ \t]*(?:\n|\Z)', '', text, count=1, flags=re.DOTALL)
            if text.strip():
                layers.append(text.strip())
    return 'Handbook ' + revision + '\n\n' + '\n\n'.join(layers) + '\n\n', selected
