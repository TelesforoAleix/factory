// @vitest-environment jsdom
import React from 'react';
import {render, screen, fireEvent, cleanup} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {afterEach, test, expect, vi} from 'vitest';
import {App} from './main';
afterEach(() => {cleanup(); vi.unstubAllGlobals();});
test('navigation switches between persistent areas', async () => {
  vi.stubGlobal('fetch', vi.fn(async url => ({ok:true, json:async () => url.startsWith('/api/library') ? {documents:[],projects:[]} : []})));
  render(<MemoryRouter initialEntries={['/home-lab']}><App/></MemoryRouter>);
  expect(screen.getByRole('heading', {name: 'Library'})).toBeTruthy();
  expect(screen.getByRole('link', {name: 'Home'})).toBeTruthy();
  expect(screen.queryByRole('link', {name: 'Factory', exact: true})).toBeNull();
  fireEvent.click(screen.getByRole('link', {name: 'Settings'}));
  expect(screen.getByRole('heading', {name: 'Appearance'})).toBeTruthy();
  fireEvent.click(screen.getByRole('link', {name: 'Library'}));
  expect(screen.getByRole('heading', {name: 'Library'})).toBeTruthy();
});

test('slice detail displays a recorded final as text and handles its absence', async () => {
  const item = {id: 'demo/one', title: 'Example', state: 'ready', paused: false,
    repo: 'demo/repo', feature: 'Example', executor: {tool: 'codex', model: 'test'},
    depends_on: [], slot: null, pr: null, attention: null, log: [], final: null};
  const fetchMock = vi.fn().mockResolvedValue({ok: true, json: async () => item});
  vi.stubGlobal('fetch', fetchMock);
  const page = render(<MemoryRouter initialEntries={['/factory/slices/demo/one']}><App/></MemoryRouter>);
  expect(await screen.findByText('not recorded', {selector: 'p'})).toBeTruthy();
  page.unmount();
  item.final = {kind: 'handover', body: '<script>hello</script>\nfinished', at: '2026-01-01T00:00:00Z'};
  render(<MemoryRouter initialEntries={['/factory/slices/demo/one']}><App/></MemoryRouter>);
  expect(await screen.findByText('<script>hello</script> finished', {normalizer: text => text.replace(/\s+/g, ' ').trim()})).toBeTruthy();
  expect(document.querySelector('script')).toBeNull();
});


test.each([true, false])('read-only label follows UI mode: %s', async readOnly => {
  const fetchMock = vi.fn(async url => ({ok:true, json:async () => url === '/api/ui/mode' ? {read_only:readOnly} : []}));
  vi.stubGlobal('fetch', fetchMock);
  render(<MemoryRouter initialEntries={['/settings']}><App/></MemoryRouter>);
  await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/ui/mode'));
  if (readOnly) expect(await screen.findByText('Read-only copy')).toBeTruthy();
  else await vi.waitFor(() => expect(screen.queryByText('Read-only copy')).toBeNull());
  expect(fetchMock.mock.calls.filter(([url]) => url === '/api/ui/mode')).toHaveLength(1);
});

test('slice detail shows an install check only when recorded', async () => {
  const item = {id: 'demo/one', title: 'Example', state: 'ready', paused: false,
    repo: 'demo/repo', feature: 'Example', depends_on: [], slot: null, pr: null,
    attention: null, log: [], final: null};
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ok: true, json: async () => item}));
  const page = render(<MemoryRouter initialEntries={['/factory/slices/demo/one']}><App/></MemoryRouter>);
  await screen.findByText('Example', {selector: 'h1'});
  expect(screen.queryByRole('heading', {name: 'Install check'})).toBeNull();
  page.unmount();
  item.install_check = {verdict: 'fail', body: 'Check report', at: '2026-01-01T00:00:00Z'};
  render(<MemoryRouter initialEntries={['/factory/slices/demo/one']}><App/></MemoryRouter>);
  expect(await screen.findByRole('heading', {name: 'Install check'})).toBeTruthy();
  expect(screen.getByText('Check report')).toBeTruthy();
});
