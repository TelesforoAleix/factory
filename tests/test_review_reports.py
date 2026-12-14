# ruff: noqa: F811 - shared pytest fixtures
"""A reviewer's Reports reach the inbox once, and never block the gate."""
import os

import psycopg
import pytest
from test_cli_reviews import PASS, events, item
from test_run_api_runner import block, current, pr_reply, setup  # noqa: F401
from test_stores import pg_store  # noqa: F401

from cplane import review

FIX = {'verdict': 'fix', 'test_files': [], 'tickets': [
    {'title': 'T', 'files': ['a.py'], 'change': 'c', 'check': 'k'}]}
JSON = '```json\n{"verdict": "pass", "title": "t", "body": "b"}\n```\n'


@pytest.mark.parametrize('heading', ['## Reports', '# Reports', '###### reports', 'Reports:', '**Reports**', '**Reports:**'])
def test_headings_in_each_form(heading):
    assert review.reports(f'{JSON}\nProse.\n{heading}\n\n- a.py: one\n* b.py: two\n3. c.py: three\n') == [
        'a.py: one', 'b.py: two', 'c.py: three']


def test_section_stops_at_the_next_heading_and_needs_the_heading():
    assert review.reports(f'{JSON}\n## Reports\n- x\n## Notes\n- y\n') == ['x']
    assert review.reports(f'{JSON}\nReports\n- x\n') == []
    assert review.reports(f'{JSON}\nReports are fine.\n- x\n') == []
    assert review.reports(JSON) == []
    assert review.reports('no json\n## Reports\n- x\n') == ['x']


def test_another_heading_ends_the_section_even_a_second_reports():
    assert review.reports(f'{JSON}## Reports\n- one\n## Reports\n- two\n') == ['one']
    assert review.reports(f'{JSON}Reports:\n- one\nReports:\n- two\n') == ['one']
    assert review.reports(f'{JSON}## Reports\n- one\nNotes\n=====\n- two\n') == ['one']
    assert review.reports(f'{JSON}## Reports\n- one\nNotes\n-----\n- two\n') == ['one']
    assert review.reports(f'{JSON}**Reports**\n- one\n**Notes**\n- two\n') == ['one']


def test_at_most_ten_items_each_cut_to_500():
    body = JSON + '## Reports\n' + '\n'.join(f'- line {n}' for n in range(12)) + '\n- ' + 'x' * 600
    items = review.reports(body)
    assert len(items) == 10 and items[0] == 'line 0'
    assert len(review.reports(JSON + '## Reports\n- ' + 'x' * 600)[0]) == 500


def reviewed(setup, pg_store, body):
    r, api, gh = setup
    pg_store.import_file(r.path)
    r.run()
    api.finish(current(r), body=pr_reply())
    r.run()
    api.finish(r.jobs['voice/W1']['requests']['review-1']['run_id'], body=body)
    gh.checks.return_value = ('green', '')
    r.run()
    return r


def filed(pg_store):
    return sorted(pg_store.inbox_list(), key=lambda e: e['id'])


def test_pass_files_each_report(setup, pg_store):
    r = reviewed(setup, pg_store, block(PASS, '## Reports\n- a.py: one\n- b.py: two'))
    tip = r.jobs['voice/W1']['tip'][:7]
    entries = filed(pg_store)
    assert [e['text'] for e in entries] == [f'Review of voice/W1 at {tip}: a.py: one', f'Review of voice/W1 at {tip}: b.py: two']
    assert all(e['source'] == 'review' and e['fields'] == {'kind': 'idea', 'related': ['voice/W1']} for e in entries)
    assert r.jobs['voice/W1']['review_verdict'] == 'pass'


def test_fix_files_reports_too(setup, pg_store):
    r = reviewed(setup, pg_store, block(FIX, '## Reports\n- a.py: one'))
    assert r.jobs['voice/W1']['review_verdict'] == 'fix'
    assert len(filed(pg_store)) == 1


def test_a_second_pass_files_nothing_new(setup, pg_store):
    r = reviewed(setup, pg_store, block(PASS, '## Reports\n- a.py: one'))
    job = r.jobs['voice/W1']
    r.file_review_reports(item(r), job, block(PASS, '## Reports\n- a.py: one'))
    r.run()
    assert len(filed(pg_store)) == 1


def test_inbox_error_leaves_verdict_and_logs(setup, pg_store, monkeypatch):
    def refuse(*args, **kwargs):
        raise psycopg.OperationalError('down')
    monkeypatch.setattr(type(pg_store), 'inbox_add', refuse)
    r = reviewed(setup, pg_store, block(PASS, '## Reports\n- a.py: one'))
    assert r.jobs['voice/W1']['review_verdict'] == 'pass'
    assert 'review reports: OperationalError' in events(r)
    assert filed(pg_store) == []


def test_migration_applies_at_038_and_keeps_typed_rows(pg_store):
    connection = psycopg.connect(os.environ['CPLANE_DATABASE_URL'], autocommit=True)
    connection.execute("DELETE FROM cplane_migrations WHERE name = '039_review_reports.sql'")
    connection.execute('ALTER TABLE cplane_inbox DROP CONSTRAINT cplane_inbox_source_check')
    connection.execute("ALTER TABLE cplane_inbox ADD CONSTRAINT cplane_inbox_source_check CHECK (source IN ('phone','typed'))")
    connection.execute("INSERT INTO cplane_inbox(source,text,fields) VALUES ('typed','old','{}')")
    with pytest.raises(psycopg.errors.CheckViolation):
        connection.execute("INSERT INTO cplane_inbox(source,text,fields) VALUES ('review','x','{}')")
    pg_store.migrate()
    connection.execute("INSERT INTO cplane_inbox(source,text,fields) VALUES ('review','x','{}')")
    sources = [r[0] for r in connection.execute('SELECT source FROM cplane_inbox ORDER BY id')]
    assert sources == ['typed', 'review']


def test_a_missing_verdict_files_nothing(setup, pg_store):
    r, api, gh = setup
    pg_store.import_file(r.path)
    r.run()
    api.finish(current(r), body=pr_reply())
    r.run()
    api.finish(r.jobs['voice/W1']['requests']['review-1']['run_id'], 'done', 'question',
               block({'question': 'which?'}, '## Reports\n- a.py: one'))
    gh.checks.return_value = ('green', '')
    r.run()
    assert item(r)['attention']['kind'] == 'question'
    assert filed(pg_store) == []
