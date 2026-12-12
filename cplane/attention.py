"""Shared recipient rules for slice attention."""
from .installation import install_failure


def recipient(item, attention=None):
    """Return the recipient of an attention item, honoring an explicit override."""
    attention = attention if attention is not None else item['attention']
    if attention.get('for') in ('owner', 'planner'):
        return attention['for']
    if attention['kind'] == 'merge' or install_failure(attention):
        return 'owner'
    return 'planner'


def close(item, actor, at, reason):
    """Keep the complete bounded attention before closing it."""
    from . import events
    from .text_bounds import ATTENTION_LIMIT, cut

    current = item['attention']
    if current is None:
        return
    events.record(item, 'attention-closed', actor, at, attention_kind=current['kind'],
                  body=cut(current['body'], ATTENTION_LIMIT), answer=current['answer'],
                  approved=current['approved'], reason=reason)
    item['attention'] = None


def open(item, actor, at, kind, body, **extra):
    """Replace an attention, retaining the old interval if present."""
    from .text_bounds import ATTENTION_LIMIT, cut

    close(item, actor, at, 'replaced')
    item['attention'] = dict(kind=kind, body=cut(body, ATTENTION_LIMIT), since=at,
                             answer=None, approved=False, **extra)
