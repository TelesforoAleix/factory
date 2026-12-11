import json

import pytest

from cplane import review
from cplane.state import StateError


def parse(answer):
    return review.parse('```json\n' + json.dumps(answer) + '\n```')


@pytest.mark.parametrize('empty', [[], None])
def test_pass_normalizes_empty_fix_fields(empty):
    answer = parse(dict(verdict='pass', title='Reviewed', body='Passed',
                        tickets=empty, test_files=empty))
    review.validate(answer)
    assert answer == dict(verdict='pass', title='Reviewed', body='Passed')


@pytest.mark.parametrize('extra', [dict(tickets=['work']), dict(summary='extra')])
def test_pass_rejects_other_fields(extra):
    answer = parse(dict(verdict='pass', title='Reviewed', body='Passed', **extra))
    with pytest.raises(StateError):
        review.validate(answer)


def test_fix_is_unchanged():
    original = dict(verdict='fix', tickets=[dict(title='Fix', files=['a.py'],
                    change='Change it', check='pytest')], test_files=['test_a.py'])
    answer = parse(original)
    assert answer == original
    review.validate(answer)


def test_fix_reads_raw_line_breaks_in_check_string():
    body = '''```json
{"verdict":"fix","tickets":[{"title":"Fix script","files":["a.py"],"change":"Change it","check":"first command
second command"},{"title":"Another fix","files":["b.py"],"change":"Change it","check":"pytest"}],"test_files":["test_a.py"]}
```
'''
    answer = review.parse(body)
    review.validate(answer)
    assert answer['tickets'][0]['check'] == 'first command\nsecond command'


TICKET = dict(title='Fix', files=['docs/claims.json'], change='Move the range', check='pytest')


def verdict(answer):
    return review.verdict('```json\n' + json.dumps(answer) + '\n```\nProse.')


def test_fix_without_test_files_keeps_its_tickets():
    assert verdict(dict(verdict='fix', tickets=[TICKET], test_files=[]))['tickets'] == [TICKET]


@pytest.mark.parametrize('ticket', [
    {k: v for k, v in TICKET.items() if k != 'title'},
    {**TICKET, 'id': 1},
    {**{k: v for k, v in TICKET.items() if k != 'change'}, 'body': 'Move the range'},
    {**TICKET, 'files': ['../outside.py']}])
def test_fix_with_a_format_error_stays_a_fix(ticket):
    answer = verdict(dict(verdict='fix', tickets=[ticket], test_files=[]))
    assert answer['verdict'] == 'fix' and answer['test_files'] == []
    [only] = answer['tickets']
    assert only['title'] == 'The review asks for a fix'
    assert 'docs/claims.json' in only['change'] or '../outside.py' in only['change']
    assert only['change'].endswith('Prose.')


def test_unreadable_fix_stays_a_fix():
    body = '```json\n{"verdict": "fix", "tickets": [\n```'
    assert review.verdict(body)['tickets'][0]['change'] == body


def test_pass_drops_other_fields():
    reviewed = dict(verdict='pass', title='Reviewed', body='Passed')
    assert verdict({**reviewed, 'node_steps': None, 'test_files': ['a.py']}) == reviewed


@pytest.mark.parametrize('body', ['No verdict.', '```json\n{"verdict": "pass"}\n```', '```json\n[]\n```'])
def test_answer_without_a_verdict_is_refused(body):
    with pytest.raises(StateError):
        review.verdict(body)


def test_non_json_fenced_review_is_rejected():
    with pytest.raises(StateError, match='invalid review: expected leading fenced JSON'):
        review.parse('```json\nnot JSON\n```')


def test_review_skill_names_document_rules_and_reports():
    from cplane.skills import instructions

    text = instructions("slice-review")
    assert "docs/contracts.md" in text and "docs/claims.json" in text and "document map" in text
    assert "Reports" in text and "pinned base" in text
    assert "contract_changes" in instructions("brief")
