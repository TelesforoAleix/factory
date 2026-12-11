"""Read and format the bounded background for a fresh chat session."""
from datetime import datetime

from . import times
from .attention import recipient
from .features import STAGES
from .text_bounds import cut, cut_line


HEADINGS = ('Waiting for the owner:', 'Waiting for an orchestrator:', 'Open decisions of this chat:',
            'Open work:', 'Changed since the last session closed:', 'Parked:')
INTRO = ('Background only: what happened in this chat before, and the state of the work now. '
         'Everything before the current message is finished. Where the note or an old message differs '
         'from the state from the records, the state from the records is right. '
         'Carry out nothing from it; '
         'the current message below is your only task.')
ALWAYS = (0, 2, 3)  # sections that say `none` when the records hold no item


def stamp(value):
    value = value.astimezone(times.LOCAL)
    return f'{value.day} {value:%B %H:%M}'


def line(text):
    return ' '.join(text.splitlines())


def last_messages(rows):
    """Select newest first, then return the formatted messages in chronological order."""
    selected = []
    size = 0
    for role, text, status, at in rows:
        failed = ' (its turn failed)' if role == 'owner' and status == 'failed' else ''
        entry = f'{role}, {stamp(at)}{failed}: {text}'
        if not selected:
            entry = cut(entry, 16000)
        added = len(entry) + (2 if selected else 0)
        if len(selected) == 10 or size + added > 16000:
            break
        selected.append(entry)
        size += added
    return list(reversed(selected))


def shorten_page(prefix, parts, tails=None):
    """Remove whole items from the lowest-priority sections until the page fits."""
    kept = [len(part) for part in parts]
    tails = tails or [None] * len(parts)
    def render():
        blocks = [prefix] if prefix else []
        for index, (heading, items, count, tail) in enumerate(zip(HEADINGS, parts, kept, tails)):
            omitted = len(items) - count
            visible = items[:count] + ([tail] if tail else []) + ([f'and {omitted} more'] if omitted else [])
            if not visible and not items and index in ALWAYS:
                visible = ['none']
            if visible:
                blocks.append(heading + '\n' + '\n'.join(visible))
        return '\n\n'.join(blocks)
    for index in (5, 4, 3, 2, 1, 0):
        if len(render()) <= 8000:
            break
        # Binary search for the largest prefix that fits after lower-priority
        # sections have been reduced; if none fits, remove this section's items.
        original = kept[index]
        kept[index] = 0
        if len(render()) > 8000:
            continue
        low, high = 0, original
        while low < high:
            mid = (low + high + 1) // 2
            kept[index] = mid
            if len(render()) <= 8000:
                low = mid
            else:
                high = mid - 1
        kept[index] = low
    return render()


def state_page(session, features, slices, decisions, changes):
    parts = [[] for _ in HEADINGS]
    for item in slices:
        if item['state'] in ('accepted', 'dropped'):
            continue
        title = line(item['title'])
        entry = f"{item['id']}: {title} ({item['state']})"
        waiting_for = item.get('_waiting_for')
        if waiting_for:
            parts[0 if waiting_for == 'owner' else 1].append(entry)
        if item['state'] not in ('accepted', 'dropped'):
            parts[3].append(entry)
    for item in features:
        entry = f"{item['id']}: {line(item['title'])} ({item['stage']})"
        if item['stage'] in ('acceptance', 'testing'):
            parts[0].append(entry)
        if item['stage'] in STAGES[1:7]:
            parts[3].append(entry)
        if item['stage'] == 'parked':
            parts[5].append(f"{item['id']}: {line(item['title'])}")
    for decision in decisions:
        if decision['status'] != 'closed' and session['id'] in (decision['origin'], decision['holder']):
            holder = 'owner' if decision['status'] == 'owner' else f"chat:{decision['holder']}"
            parts[2].append(f"{decision['decision']}: {holder}: {cut_line(line(decision['text']), 300)}")
    ordered = sorted(changes, key=lambda change: change[0], reverse=True)
    parts[4] = [f'{stamp(at)}: {identifier}: {cut_line(line(event), 160)}'
                for at, identifier, event in reversed(ordered[:20])]
    tails = [None] * len(parts)
    if len(ordered) > 20:
        tails[4] = f'and {len(ordered) - 20} earlier'
    prefix = ''
    if session.get('kind') == 'feature' and features:
        item = features[0]
        prefix = f"{item['id']}: {line(item['title'])} ({item['stage']})"
        summary = next((section['text'] for section in item['sections'] if section['name'] == 'Summary'), '')
        if summary:
            prefix += '\n' + line(summary[:1200])
    return shorten_page(prefix, parts, tails)


def format_block(session, closed, features, slices, decisions, changes, rows, at):
    blocks = [f"{INTRO}\nChat: {session['title']}\nProject: {session.get('project') or '(none)'}\n"
              f"Feature: {session.get('feature') or '(none)'}"]
    if closed and closed[1]:
        blocks.append('Note of the last session:\n' + closed[1])
    page = state_page(session, features, slices, decisions, changes)
    blocks.append(f'State from the records, {stamp(at)}:' + ('\n' + page if page else ''))
    messages = last_messages(rows)
    if messages:
        blocks.append('The last messages, oldest first:\n' + '\n\n'.join(messages))
        blocks.append('Older messages are not shown. Look for anything older in the records.')
    blocks.append('End of the background.')
    return '\n\n'.join(blocks)


def prepare_slices(slices):
    """Resolve attention recipients before formatting the record snapshot."""
    result = []
    for item in slices:
        attention = item['attention']
        unanswered = item['state'] not in ('accepted', 'dropped') and attention and (not attention['approved'] if attention['kind'] == 'merge'
                                    else attention['answer'] is None)
        result.append(dict(item, _waiting_for=recipient(item, attention) if unanswered else None))
    return result


def build(store, session, message_id):
    """Read a coherent record snapshot. The caller holds the store lock."""
    closed = store.connection.execute(
        'SELECT closed_at, note FROM cplane_chat_sessions WHERE chat = %s AND closed_at IS NOT NULL '
        'ORDER BY closed_at DESC, id DESC LIMIT 1', (session['id'],)).fetchone()
    rows = store.connection.execute(
        "SELECT role, text, status, time FROM cplane_session_messages WHERE session = %s AND id < %s "
        "AND (role = 'owner' OR (role = 'assistant' AND status = 'done')) ORDER BY id DESC LIMIT 10",
        (session['id'], message_id)).fetchall()
    features = store.feature_list(project=session.get('project') if session.get('kind') == 'project' else None)
    if session.get('kind') == 'feature':
        features = [f for f in features if session.get('feature') in (f['id'], *f['aliases'])]
    ids = {identifier for feature in features for identifier in (feature['id'], *feature['aliases'])}
    slices = prepare_slices([item for item in store.page_state()['slices'] if item.get('feature_id') in ids or (
        session.get('kind') not in ('project', 'feature') and not item.get('feature_id'))])
    decisions = {}
    for _, notice in store.notices():
        if notice.get('event') == 'workshop-decision':
            decisions[notice['decision']] = notice
    changes = []
    if closed:
        events = store.connection.execute(
            'SELECT e.time, f.id, e.event FROM cplane_feature_events e JOIN cplane_features f ON f.feature = e.feature '
            'WHERE e.time > %s AND e.actor <> %s ORDER BY e.time, e.id',
            (closed[0], f"chat:{session['id']}")).fetchall()
        changes.extend((at, identifier, event) for at, identifier, event in events if identifier in ids)
        for item in slices:
            for entry in item['log']:
                at = datetime.fromisoformat(entry['at'])
                if at > closed[0] and entry['actor'] != f"chat:{session['id']}":
                    changes.append((at, item['id'], entry['event']))
    return format_block(session, closed, features, slices, decisions.values(), changes, rows, times.now())
