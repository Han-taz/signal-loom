import assert from 'node:assert/strict';

const deployments = ['https://dev-loom.devshow.me', 'https://loom.devshow.me'];

function parseOrigin(value) {
  const url = new URL(value);
  assert.ok(value === url.origin || value === `${url.origin}/`, 'Expected a plain HTTP(S) origin');
  return url;
}

export function targets(url, apiUrl, suite) {
  const { origin, hostname, protocol } = parseOrigin(url);
  const api = parseOrigin(apiUrl ?? origin);
  if (deployments.includes(origin)) {
    assert.ok(suite === 'visual' && api.origin === origin, 'Deployments require --suite visual and same-origin API');
  } else {
    assert.ok(['127.0.0.1', 'localhost', '[::1]'].includes(hostname) && protocol === 'http:',
      'Only isolated loopback HTTP or a known HTTPS deployment is supported');
    assert.ok(api.hostname === hostname && api.protocol === protocol, 'API must use the same loopback host');
  }
  return { origin, apiOrigin: api.origin, readOnly: suite === 'visual' };
}

export function authorize(permit, method, path, body) {
  if (!permit || method !== 'POST' || !body) return false;
  const { action, workflow, schedule, reason } = permit;
  switch (action) {
    case 'arm':
      return path === '/risk/kill-switch' && body.active === true && body.reason === reason;
    case 'save':
      return path === '/workflows' && body.id === workflow && body.name === workflow
        && body.execution_policy === 'DRY_RUN';
    case 'create':
      return path === '/schedules' && body.schedule_id === schedule && body.name === schedule
        && body.workflow_id === workflow && body.execution_policy === 'DRY_RUN' && body.enabled === false;
    case 'run':
      return path === `/schedules/${schedule}/run-now` && body.force_market_hours === true;
    case 'backtest':
      return path === '/backtests/run' && body.workflow?.id === 'krx-samsung-sma-cross'
        && body.workflow.execution_policy === 'DRY_RUN' && body.config?.fill_timing === 'next_open'
        && body.config.initial_cash_krw === '10000000' && body.config.initial_cash_usd === '10000'
        && body.config.kill_switch_active === false && Array.isArray(body.bars) && body.bars.length === 30;
    default:
      return false;
  }
}

export function apiClient(target, request = fetch) {
  async function api(path, method = 'GET', body) {
    assert.ok(method === 'GET' || !target.readOnly, 'No remote writes');
    const response = await request(`${target.apiOrigin}/api/v1/${path}`, {
      method, redirect: 'error', cache: 'no-store', signal: AbortSignal.timeout(12_000),
      ...(body && { headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }),
    });
    assert.equal(response.status, method === 'DELETE' ? 204 : 200, `${method} ${path}: HTTP ${response.status}`);
    return method === 'DELETE' ? null : response.json();
  }

  async function status() {
    const current = await api('system/status');
    assert.equal(current.trading_mode, 'paper', 'Requires trading_mode=paper');
    assert.equal(typeof current.kill_switch?.active, 'boolean');
    return current.kill_switch;
  }

  async function inventory({ forCleanup = false } = {}) {
    const [workflows, schedules] = await Promise.all(['workflows', 'schedules'].map(async resource => {
      const rows = await api(`${resource}?limit=500`);
      const key = resource === 'workflows' ? 'id' : 'schedule_id';
      assert.ok(Array.isArray(rows) && rows.every(row => typeof row[key] === 'string'), `Invalid ${resource}`);
      if (!forCleanup) assert.ok(rows.length < 500, `Possibly truncated ${resource} inventory`);
      return rows;
    }));
    return { workflows, schedules };
  }

  async function verifyClean({ beforeHalt = false } = {}) {
    const halt = await status();
    assert.equal(halt.active, false, 'Kill Switch already active; never resume an operator halt');
    const { workflows, schedules } = await inventory();
    const leftovers = [...workflows, ...schedules].filter(row =>
      [row.id, row.schedule_id, row.workflow_id, row.name].some(field => field?.startsWith('e2e-')));
    assert.equal(leftovers.length, 0, `Found ${leftovers.length} leftover e2e- workflows/schedules`);
    if (beforeHalt) assert.ok(schedules.every(row => row.enabled === false), 'Requires an idle scheduler');
    return { trading_mode: 'paper', active: halt.active, leftover_count: leftovers.length };
  }

  async function assertRunnable(ids) {
    assert.equal((await status()).active, false);
    const { workflows, schedules } = await inventory();
    const workflow = workflows.find(row => row.id === ids.workflow);
    const schedule = schedules.find(row => row.schedule_id === ids.schedule);
    assert.ok(workflow && workflow.name === ids.workflow && workflow.execution_policy === 'DRY_RUN',
      'Expected the owned DRY_RUN workflow');
    assert.ok(schedule && schedule.name === ids.schedule && schedule.workflow_id === ids.workflow
      && schedule.enabled === false && schedule.execution_policy === 'DRY_RUN', 'Expected a disabled DRY_RUN schedule');
  }

  async function cleanup(ids) {
    assert.ok(!target.readOnly, 'No remote cleanup');
    const token = /^e2e-gui-([a-f0-9]{16})$/.exec(ids.workflow)?.[1];
    assert.ok(token && ids.schedule === `e2e-sched-${token}` && ids.reason === `e2e-halt-${token}`,
      'Invalid cleanup ownership markers');
    const halt = await status();
    const errors = [];
    if (halt.active) {
      try {
        assert.equal(halt.reason, ids.reason, 'Refusing to resume a foreign halt');
        const restored = await api('risk/kill-switch', 'POST', { active: false, reason: `${ids.reason}-cleanup` });
        assert.equal(restored.active, false);
      } catch (error) {
        errors.push(error.message);
      }
    }
    const { workflows, schedules } = await inventory({ forCleanup: true });
    for (const [resource, key, row] of [
      ['schedules', ids.schedule, schedules.find(item => item.schedule_id === ids.schedule)],
      ['workflows', ids.workflow, workflows.find(item => item.id === ids.workflow)],
    ]) {
      if (!row) continue;
      try {
        assert.equal(row.name, key, `Refusing to delete foreign ${resource}`);
        await api(`${resource}/${encodeURIComponent(key)}`, 'DELETE');
      } catch (error) {
        errors.push(error.message);
      }
    }
    assert.equal(errors.length, 0, errors.join('; '));
  }

  return { status, verifyClean, assertRunnable, cleanup };
}
