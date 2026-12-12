"""The catalogue and sole writer of typed slice log events.

Templates retain the sentences shown to people; decisions use kind and data.
"""
from string import Formatter

KINDS = {
    'github-wait': ('GitHub wait: {error}', {'error': str}),
    'github-wait-expired': ('GitHub wait expired: {error}', {'error': str}),
    'platform-restart': ('platform restart attempt {attempt}: {reason}', {'attempt': int, 'reason': str}),
    'pr-merged-recorded': ('PR #{pr} merged: {sha}', {'pr': int, 'sha': str}),
    'started': ('started', {}),
    'resumed': ('resumed', {}),
    'finished': ('finished', {}),
    'checks-rerun': ('checks rerun: {tip}', {'tip': str}),
    'check-repair': ('check repair {repair}: {failing}', {'repair': int, 'failing': str}),
    'checks': ('checks: {status}', {'status': str}),
    'approval-checks': ('approval checks: {status}', {'status': str}),
    'merged': ('merged: {sha}', {'sha': str}),
    'merged-outside': ('PR #{pr} merged outside the runner', {'pr': int}),
    'opened-pr': ('opened PR: {pr}', {'pr': int}),
    'review': ('review: {verdict}', {'verdict': str}),
    'attention': ('{attention_kind}: {first_line}', {'attention_kind': str, 'first_line': str}),
    'attention-closed': ('attention closed: {reason}', {'attention_kind': str, 'body': str, 'answer': (str, type(None)), 'approved': bool, 'reason': str}),
    'installed-sha': ('Installed {sha}', {'sha': str}),
    'deferred': ('deferred: {reason}', {'reason': str}),
    'waiting': ('waiting: {reason} until {until}', {'reason': str, 'until': (str, type(None))}),
    'collected-turn': ('collected turn: {active}:{turn}', {'active': str, 'turn': int}),
    'attempt-collected-turn': ('attempt {attempt}: collected turn: {active}:{turn}', {'attempt': int, 'active': str, 'turn': int}),
    'docs-graph': ('docs-graph: {result} at {sha}', {'result': str, 'sha': str}),
    'install-check': ('install check: {verdict} at {revision}', {'verdict': str, 'revision': str}),
    'state': ('state: {target}', {'target': str}),
    'state-forced': ('state: {target} (forced: {reason})', {'target': str, 'reason': str}),
    'skill-pack-failure': ('skill pack failure', {}),
    'review-cancelled': ('review: cancelled {purpose} before the resume', {'purpose': str}),
    'review-pass-recorded': ('review: pass recorded by {reviewer}', {'reviewer': str}),
    'merge-approved': ('Approved merge for {slice_id} by GitHub review {review_id} from {login} on {tip}', {'slice_id': str, 'review_id': int, 'login': str, 'tip': str}),
    'restart-branch': ('restart: new branch {branch}; the old branch is behind main', {'branch': str}),
    'restart': ('restart: {reason}', {'reason': str}),
    'handover-open-pr': ('handover with open PR: continuing review', {}),
    'docs-graph-error': ('docs-graph: could not run: {error}', {'error': str}),
    'review-kept': ('review: kept {purpose} on {tip} (tests only)', {'purpose': str, 'tip': str}),
    'review-superseded': ('review: superseded {purpose} on {reviewed} by {tip}', {'purpose': str, 'reviewed': str, 'tip': str}),
    'review-retried': ('review: missing, retried', {}),
    'review-repair': ('review: fix, repair {repair} sent', {'repair': int}),
    'tickets-submitted': ('Submitted {count} tickets', {'count': int}),
    'level': ('level: {level}', {'level': str}),
    'restart-requested': ('restart requested: {session}', {'session': str}),
    'install-requested': ('install requested: {request}', {'request': str}),
    'install-proposed': ('install proposed: {request}', {'request': str}),
    'install-finished': ('install finished: {request}', {'request': str}),
    'install-started': ('install started: {request}', {'request': str}),
    'installed': ('Installed {sha}. Node steps are done. End with kind handover.', {'sha': str}),
    'installed-by-hand': ('Installed {sha}. By hand.', {'sha': str}),
    'installed-by-hand-note': ('Installed {sha}. By hand: {note}', {'sha': str, 'note': str}),
    'hand-install-recorded': ('hand install recorded', {}),
    'install-check-not-needed': ('install check: not needed at {revision} (no running code changed)', {'revision': str}),
    'place-before': ('place {slice_id} before {anchor}', {'slice_id': str, 'anchor': str}),
    'place-after': ('place {slice_id} after {anchor}', {'slice_id': str, 'anchor': str}),
    'pipeline-pause': ('pipeline pause: {feature}', {'feature': str}),
    'pipeline-unslot': ('pipeline unslot: {feature}', {'feature': str}),
    'pipeline-stage': ('stage {source} to {target}: {feature}', {'source': str, 'target': str, 'feature': str}),
    'pipeline-resume': ('pipeline resume: {feature}', {'feature': str}),
    'pipeline-start': ('start: {feature}', {'feature': str}),
    'slice-linked': ('slice link: corrects {corrects}', {'corrects': str}),
    'cut-submitted': ('cut-submit: skills {version}', {'version': str}),
    'contract-pr': ('contract PR #{pr} head {head}', {'pr': int, 'head': str}),
    'unknown-field-reported': ('unknown field reported', {}),
    'command': ('{command}', {'command': str}),
}


# Stored legacy kinds remain readable; installed-sha is also an active writer.
LEGACY_KINDS = {
    'truncated': ('{prefix} … [{omitted} characters omitted]', {'prefix': str, 'omitted': int}),
    'collect-running': ('collect: still running', {}),
    'collected-turn-run': ('collected turn: {run}', {'run': str}),
    'usage-cut': ("cut by Codex's usage limit; resumes after {resumes_after}", {'resumes_after': str}),
    'installed-sha': ('Installed {sha}', {'sha': str}),
    'tickets-submitted-list': ('Submitted {count} tickets: {ids}', {'count': int, 'ids': str}),
}

COMMANDS = frozenset({
    'add', 'start', 'attention', 'answer', 'edit', 'review', 'install',
    'pause', 'approve', 'resume', 'slot', 'unslot',
    'add_slice', 'install_slice', 'accept_slice', 'return_slice', 'answer_slice',
})
_CATALOGUE = KINDS | LEGACY_KINDS


def entry(kind, actor, at, **data) -> dict:
    """Validate fields and render one event without changing its sentence."""
    if kind in LEGACY_KINDS and kind not in KINDS:
        raise ValueError(f'legacy event kind: {kind}')
    if kind not in KINDS:
        raise ValueError(f'unknown event kind: {kind}')
    return dict(at=at, actor=actor, event=_render(kind, data), kind=kind, data=data)


def _render(kind, data):
    template, fields = _CATALOGUE[kind]
    if data.keys() != fields.keys():
        raise ValueError(f'wrong fields for event kind: {kind}')
    for name, expected in fields.items():
        allowed = expected if isinstance(expected, tuple) else (expected,)
        if type(data[name]) not in allowed:
            raise ValueError(f'wrong type for {kind}.{name}')
    return template.format(**data)


def record(item, kind, actor, at, **data) -> dict:
    """Append and return one validated event."""
    result = entry(kind, actor, at, **data)
    item['log'].append(result)
    return result


def bounded_data(kind, data, limit):
    """Keep the kind and exact bounded sentence by cutting its final text field."""
    from .text_bounds import cut_line

    sentence = _render(kind, data)
    bounded = cut_line(sentence, limit)
    if bounded == sentence:
        return data
    _literal, name, _, _ = list(Formatter().parse(KINDS[kind][0]))[-1]
    assert name is not None and type(data[name]) is str, kind
    prefix = sentence[:len(sentence) - len(data[name])]
    assert bounded.startswith(prefix), kind
    result = dict(data, **{name: bounded[len(prefix):]})
    assert _render(kind, result) == bounded, kind
    return result
