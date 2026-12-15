import assert from 'node:assert/strict';
import { appendFileSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { runInNewContext } from 'node:vm';
import { apiClient, authorize, targets } from './safety.mjs';
import { checkColors, checkLayout, checkTrace, instrument } from './scenarios.mjs';
import { execute, plan } from './run_gui_e2e.mjs';
import { checkNativeState } from './check_native.mjs';

const local = targets('http://127.0.0.1:3001', undefined, 'all');
const remote = 'https://loom.devshow.me';
const ids = { workflow: 'e2e-gui-0123456789abcdef', schedule: 'e2e-sched-0123456789abcdef', reason: 'e2e-halt-0123456789abcdef' };
const workflow = { id: ids.workflow, name: ids.workflow, execution_policy: 'DRY_RUN' };
const schedule = {
  schedule_id: ids.schedule, name: ids.schedule, workflow_id: ids.workflow,
  execution_policy: 'DRY_RUN', enabled: false,
};

test('native proofs reject stale AX text, missing pixels and unchanged captures', () => {
  const checkpoint = { phase: 'en', required: ['PAPER MODE'], absent: ['모의투자'] };
  const current = { tree: 'PAPER MODE', width: 800, height: 600, hash: 'new' };
  checkNativeState(checkpoint, current, { hash: 'previous' });
  for (const change of [{ tree: '모의투자' }, { tree: '모의투자 PAPER MODE' },
    { hash: 'previous' }, { width: 0 }, { height: 0 }]) {
    assert.throws(() => checkNativeState(checkpoint, { ...current, ...change }, { hash: 'previous' }));
  }
});

test('local writes cannot be redirected to a remote target', () => {
  assert.equal(targets(remote, undefined, 'visual').readOnly, true);
  assert.throws(() => targets(remote, undefined, 'all'));
  assert.throws(() => targets(local.origin, remote, 'studio'));
  for (const bad of ['http://127.0.0.1.example.org', 'https://loom.devshow.me/path',
    'http://user@localhost', 'file:///tmp', 'http://localhost.evil.test']) {
    assert.throws(() => targets(bad, undefined, 'visual'));
  }
});

test('write permits bind method, exact IDs, ownership, policy and disabled state', () => {
  const permit = { ...ids, action: 'create' };
  const allowed = (body) => authorize(permit, 'POST', '/schedules', body);
  assert.equal(allowed(schedule), true);
  for (const change of [{ execution_policy: 'AUTO' }, { enabled: true },
    { workflow_id: 'another' }, { schedule_id: 'existing' }, { name: 'foreign' }]) {
    assert.equal(allowed({ ...schedule, ...change }), false);
  }
  assert.equal(authorize(permit, 'POST', '/orders/intents', {}), false);
  assert.equal(authorize(permit, 'POST', '/schedules/other/run-now', {}), false);
  assert.equal(authorize({ ...ids, action: 'save' }, 'POST', '/workflows', workflow), true);
  assert.equal(authorize({ ...ids, action: 'save' }, 'POST', '/workflows',
    { ...workflow, execution_policy: 'AUTO' }), false);
  assert.equal(authorize({ ...ids, action: 'arm' }, 'POST', '/risk/kill-switch',
    { active: false, reason: ids.reason }), false);
  const backtest = { workflow: { id: 'krx-samsung-sma-cross', execution_policy: 'DRY_RUN' },
    config: { initial_cash_krw: '10000000', initial_cash_usd: '10000', fill_timing: 'next_open', kill_switch_active: false },
    bars: Array(30).fill({}) };
  const backtestAllowed = () => authorize({ action: 'backtest' }, 'POST', '/backtests/run', backtest);
  assert.equal(backtestAllowed(), true);
  backtest.config.initial_cash_krw = '1000000';
  assert.equal(backtestAllowed(), false);
});

function store({ mode = 'paper', reason = ids.reason, active = true } = {}) {
  const writes = [];
  const rows = { workflows: [workflow, { id: 'keep' }], schedules: [schedule] };
  const state = { trading_mode: mode, kill_switch: { active, reason } };
  async function request(url, init) {
    assert.equal(init.redirect, 'error');
    const [, , , resource, key] = new URL(url).pathname.split('/');
    if (init.method === 'GET') return Response.json(resource === 'system' ? state : rows[resource]);
    writes.push(`${init.method} ${resource}/${key}`);
    if (resource === 'risk') {
      state.kill_switch = JSON.parse(init.body);
      return Response.json(state.kill_switch);
    }
    rows[resource] = rows[resource].filter(row => (row.schedule_id ?? row.id) !== key);
    return new Response(null, { status: 204 });
  }
  return { client: apiClient(local, request), writes, rows, state };
}

test('cleanup disarms only its own halt and removes schedule before workflow, once', async () => {
  const { client, state, rows, writes } = store();
  await client.cleanup(ids);
  await client.cleanup(ids);
  assert.deepEqual(writes, ['POST risk/kill-switch', `DELETE schedules/${ids.schedule}`, `DELETE workflows/${ids.workflow}`]);
  assert.equal(state.kill_switch.active, false);
  assert.deepEqual(rows.workflows, [{ id: 'keep' }]);
  await client.verifyClean();
});

test('live, foreign halt, enabled schedule, residue and truncated inventories fail closed', async () => {
  const live = store({ mode: 'live' });
  await assert.rejects(live.client.cleanup(ids), /paper/);
  assert.deepEqual(live.writes, []);
  const unowned = store();
  await assert.rejects(unowned.client.cleanup({ ...ids, workflow: 'keep' }), /ownership/);
  assert.deepEqual(unowned.writes, []);
  const foreign = store({ reason: 'operator' });
  await assert.rejects(foreign.client.cleanup(ids), /halt/);
  assert.equal(foreign.state.kill_switch.active, true);
  assert.ok(!foreign.writes.some(write => write.startsWith('POST')));
  const dirty = store({ active: false });
  await assert.rejects(dirty.client.verifyClean(), /e2e-/);
  await dirty.client.assertRunnable(ids);
  dirty.rows.schedules = [{ ...schedule, execution_policy: 'AUTO' }];
  await assert.rejects(dirty.client.assertRunnable(ids), /DRY_RUN/);
  dirty.rows.schedules = [{ ...schedule, enabled: true }];
  await assert.rejects(dirty.client.assertRunnable(ids), /disabled/);
  dirty.rows.workflows = Array(500).fill({ id: 'known' });
  await assert.rejects(dirty.client.verifyClean(), /truncated/);
});

test('a foreign schedule is not deleted during workflow cleanup', async () => {
  const { client, rows } = store({ active: false });
  rows.schedules = [{ ...schedule, name: 'operator' }];
  await assert.rejects(client.cleanup(ids), /foreign schedules/);
  assert.equal(rows.schedules.length, 1);
  assert.deepEqual(rows.workflows, [{ id: 'keep' }]);
});

test('the actual pre-navigation probe records faults and blocks non-permitted app fetches', async () => {
  const listeners = {};
  const calls = [];
  const window = {
    location: new URL(local.origin), console: { error() {} },
    addEventListener(type, listener) { listeners[type] = listener; },
    async fetch(url) { calls.push(url); return Response.json(workflow, { status: 201 }); },
  };
  window.top = window;
  runInNewContext(`(${instrument})(${JSON.stringify(local)}, ${authorize})`, { window, URL, Request });
  window.console.error('broken');
  listeners.error({ message: 'uncaught' });
  listeners.unhandledrejection({ reason: 'rejected' });
  const post = { method: 'POST', body: JSON.stringify(workflow) };
  await assert.rejects(window.fetch('/api/v1/orders/intents', post));
  window.__slProof.permit = { ...ids, action: 'save' };
  await window.fetch('/api/v1/workflows', post);
  await assert.rejects(window.fetch('/api/v1/workflows', post));
  assert.equal(calls.length, 1);
  assert.deepEqual(Array.from(window.__slProof.errors, error => error.type).slice(0, 3),
    ['console.error', 'pageerror', 'unhandledrejection']);
});

test('overflow, hidden content, API failures and uncaught errors reject proof', () => {
  const color = token => ({ token, expected: token, actual: token });
  const colors = { canvas: color('black'), profit: color('red'), loss: color('blue') };
  checkColors(colors);
  assert.throws(() => checkColors({ ...colors, canvas: { ...colors.canvas, actual: 'white' } }));
  assert.throws(() => checkColors({ ...colors, profit: colors.loss }));
  const good = { width: 390, height: 844, scrollWidth: 390, clientWidth: 390,
    boxes: [{ width: 20, height: 15, visible: true }] };
  checkLayout(good, good);
  for (const bad of [{ scrollWidth: 391 }, { width: 1440 }, { boxes: [] },
    { boxes: [{ width: 0, height: 3, visible: true }] }, { boxes: [{ width: 5, height: 6, visible: false }] }]) {
    assert.throws(() => checkLayout({ ...good, ...bad }, good));
  }
  const trace = { navigation: 200, errors: [], requests: [{ method: 'GET', path: '/system/status', status: 200 }] };
  checkTrace(trace);
  assert.throws(() => checkTrace({ ...trace, navigation: 404 }));
  assert.throws(() => checkTrace({ ...trace, errors: [{ type: 'pageerror' }] }));
  assert.throws(() => checkTrace({ ...trace, requests: [{ method: 'GET', status: 503 }] }));
});

test('the Hydrogen catalog covers both viewport matrices without remote mutations', async () => {
  const spec = JSON.parse(await readFile(new URL('hydrogen-e2e-spec.json', import.meta.url)));
  assert.deepEqual(spec.scenarios.map(item => item.id), ['S1', 'S2', 'S3', 'S4', 'S5', 'S6']);
  assert.deepEqual(spec.viewports, [{ width: 1440, height: 900 }, { width: 390, height: 844 }]);
  assert.deepEqual(spec.scenarios.filter(item => item.suites.includes('visual')).map(item => item.id), ['S1', 'S6']);
  for (const [suite, count] of Object.entries({ all: 12, dashboard: 4, studio: 6, visual: 4 })) {
    const config = plan(['--suite', suite, '--headed'], {});
    assert.equal(config.jobs.length, count);
    assert.equal(config.headed, true);
    assert.ok(config.jobs.filter(job => job.ids).every(job => /^e2e-gui-[a-f0-9]{16}$/.test(job.ids.workflow)));
  }
  assert.throws(() => plan(['--suite', 'skip'], {}));
  assert.throws(() => plan(['--baseline-dir', 'same', '--screenshot-dir', 'same'], {}));
});

test('preflight prevents launch on a live system, with no accidental passes', async () => {
  const { client, writes } = store({ mode: 'live' });
  const report = await execute(plan([], {}), () => assert.fail('must not launch'), client);
  assert.equal(report.passed, 0);
  assert.equal(report.blocked.length, 12);
  assert.match(report.errors.join(), /paper/);
  assert.deepEqual(writes, []);
});

test('an interrupted browser round still triggers the outer cleanup and blocks completion', async () => {
  const config = plan(['--suite', 'dashboard'], {});
  const recovered = [];
  const report = await execute(config, (input, journal) => {
    const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;
    new AsyncFunction(input);
    appendFileSync(journal, '{"space":15}\n{"started":1}\n');
    throw new Error('browser disconnected');
  }, {
    async verifyClean() { return { active: false, leftover_count: 0 }; },
    async cleanup(owner) { recovered.push(owner); },
  });
  assert.deepEqual(recovered, [config.jobs[1].ids]);
  assert.match(report.errors.join(), /disconnected/);
  assert.equal(report.blocked.length, 4);
});

test('empty browser output cannot certify a visual run', async () => {
  const report = await execute(plan(['--suite', 'visual'], { SIGNALLOOM_E2E_URL: remote }),
    () => {}, { async status() {} });
  assert.equal(report.passed, 0);
  assert.equal(report.blocked.length, 4);
  assert.match(report.errors.join(), /space/);
});

test('remote write permits are rejected before the browser sends a request', async () => {
  const target = targets(remote, undefined, 'visual');
  const window = { location: new URL(remote), console: { error() {} }, addEventListener() {},
    fetch() { assert.fail('unexpected network call'); } };
  window.top = window;
  runInNewContext(`(${instrument})(${JSON.stringify(target)}, ${authorize})`, { window, URL, Request });
  window.__slProof.permit = { ...ids, action: 'save' };
  await assert.rejects(window.fetch('/api/v1/workflows', { method: 'POST', body: JSON.stringify(workflow) }), /Blocked/);
  await assert.rejects(apiClient(target).cleanup(ids), /remote/);
});
