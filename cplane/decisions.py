"""Append-only Workshop decision snapshots on the store mutation path."""
from .features import bounded
from .state import StateError
from .times import now


def decision_list(store, *, all=False):
    with store.locked():
        rows = store.connection.execute(
            "SELECT DISTINCT ON (n.document->>'decision') n.document, "
            "(SELECT initial_notice.document->>'at' FROM cplane_notices initial_notice "
            "WHERE initial_notice.document->>'event' = 'workshop-decision' "
            "AND initial_notice.document->>'decision' = n.document->>'decision' ORDER BY initial_notice.id LIMIT 1) "
            "FROM cplane_notices n WHERE n.document->>'event' = 'workshop-decision' "
            "ORDER BY n.document->>'decision', n.id DESC").fetchall()
        records = [dict(row[0], raised_at=row[1]) for row in rows]
        return sorted((r for r in records if all or r['status'] != 'closed'), key=lambda r: r['at'])


def get_decision(store, identifier):
    bounded(identifier, 'Decision id', 200)
    row = store.connection.execute(
        "SELECT document FROM cplane_notices WHERE document->>'event' = 'workshop-decision' "
        "AND document->>'decision' = %s ORDER BY id DESC LIMIT 1", (identifier,)).fetchone()
    if row is None:
        raise StateError('Decision not found')
    record = dict(row[0])
    if record['status'] == 'closed':
        raise StateError('Decision is closed')
    return record


def close_record(store, record, actor, *, answer=None, reason=None, sender=None):
    if answer is not None:
        bounded(answer, 'Answer', 8000)
        origin = store.chat_show(record['origin'])
        if not origin['archived']:
            store.system_message(record['origin'],
                f"Decision: {record['decision']}\nAnswer from {sender}: {answer}")
    else:
        bounded(reason, 'Reason', 8000)
    record = dict(record, at=now().isoformat(), actor=actor, status='closed')
    record.pop('raised_at', None)
    record['answer' if answer is not None else 'reason'] = answer if answer is not None else reason
    store.append_notices([record])
    return record


def decision_answer(store, identifier, answer, *, actor='owner'):
    with store.mutation():
        return close_record(store, get_decision(store, identifier), actor, answer=answer, sender=actor)


def decision_close(store, identifier, reason, *, actor='owner'):
    with store.mutation():
        return close_record(store, get_decision(store, identifier), actor, reason=reason)
