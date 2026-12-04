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


def test_non_json_fenced_review_is_rejected():
    with pytest.raises(StateError, match='invalid review: expected leading fenced JSON'):
        review.parse('```json\nnot JSON\n```')


def test_review_skill_names_document_and_contract_rules():
    from cplane.skills import instructions

    text = instructions("slice-review")
    assert "docs/contracts.md" in text and "docs/claims.json" in text and "AGENTS.md document map" in text
    assert "contract_changes" in text and "`fix` finding" in text
    assert "contract_changes" in instructions("brief")
