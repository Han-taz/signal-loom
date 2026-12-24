import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { apiClient, authorize } from './safety.mjs';

const testId = name => `[data-testid="${name}"]`;
const canvas = testId('strategy-flow-canvas');
const nodes = `${canvas} .react-flow__node`;
const timeout = 20_000;

export function instrument(target, mayWrite) {
  if (window.top !== window || window.location.origin !== target.origin) return;
  const proof = window.__slProof = { requests: [], errors: [], permit: null };
  const fault = (type, message) => proof.errors.push({ type, message: String(message).slice(0, 400) });
  const originalError = window.console.error.bind(window.console);
  window.console.error = (...args) => {
    fault('console.error', args.join(' '));
    originalError(...args);
  };
  window.addEventListener('error', event => fault('pageerror', event.message));
  window.addEventListener('unhandledrejection', event => fault('unhandledrejection', event.reason));
  const send = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const url = new URL(input instanceof Request ? input.url : input, window.location.href);
    if (!url.pathname.startsWith('/api/v1/')) return send(input, init);
    const method = (init?.method ?? input.method ?? 'GET').toUpperCase();
    const path = url.pathname.slice('/api/v1'.length);
    const permit = proof.permit;
    if (method !== 'GET') proof.permit = null;
    try {
      if (url.origin !== target.apiOrigin || (method !== 'GET' && (target.readOnly
        || !mayWrite(permit, method, path, JSON.parse(init?.body ?? 'null'))))) {
        throw new Error(`Blocked ${method} ${url.origin}${path}`);
      }
      const response = await send(input, { ...init, redirect: 'error' });
      const record = { method, path, status: response.status };
      if (method === 'POST' && response.ok) {
        const data = await response.clone().json();
        if (permit.action === 'backtest') {
          record.result = { bars: data.bar_count, vertices: data.equity_curve.length,
            fills: data.fills.length, metrics: data.metrics, workflow: data.workflow_id };
        } else if (permit.action === 'run') {
          record.result = { status: data.status, mode: data.mode, submitted: data.orders_submitted,
            policy: data.execution_policy, schedule: data.schedule_id, workflow: data.workflow_id };
        }
      }
      proof.requests.push(record);
      return response;
    } catch (error) {
      if (error.name !== 'AbortError' || method !== 'GET') fault('fetch', `${method} ${path}: ${error.message}`);
      throw error;
    }
  };
}

function checkResponse({ path, method, status }) {
  const expected = method === 'POST' && ['/schedules', '/workflows'].includes(path) ? 201 : 200;
  assert.equal(status, expected, `${method} ${path}: expected ${expected}, got ${status}`);
}

export function checkTrace(trace) {
  assert.equal(trace.navigation, 200, `Navigation HTTP ${trace.navigation}`);
  assert.deepEqual(trace.errors, [], 'Browser errors; see console_errors');
  trace.requests.forEach(checkResponse);
}

export function checkLayout(layout, viewport) {
  assert.equal(layout.width, viewport.width);
  assert.equal(layout.height, viewport.height);
  assert.ok(layout.clientWidth > 0 && layout.scrollWidth <= layout.clientWidth,
    `Horizontal overflow: ${layout.scrollWidth} > ${layout.clientWidth}`);
  assert.ok(layout.boxes.length > 0);
  for (const box of layout.boxes) {
    assert.ok(box.visible && box.width > 0 && box.height > 0, `Missing or hidden: ${box.selector}`);
  }
}

function readColors() {
  const style = getComputedStyle(document.documentElement);
  const swatch = document.createElement('canvas').getContext('2d');
  const colors = {};
  for (const name of ['canvas', 'profit', 'loss']) {
    const token = style.getPropertyValue(`--sl-${name}`).trim();
    if (!CSS.supports('color', token)) throw new Error(`Invalid --sl-${name}`);
    const element = name === 'canvas' ? document.body
      : document.querySelector(`[data-testid="market-palette-toggle"] .bg-${name}`);
    swatch.fillStyle = token;
    const expected = swatch.fillStyle;
    swatch.fillStyle = getComputedStyle(element).backgroundColor;
    colors[name] = { token, expected, actual: swatch.fillStyle };
  }
  return colors;
}

export function checkColors(colors) {
  for (const { token, expected, actual } of Object.values(colors)) {
    assert.ok(token && expected && actual !== 'rgba(0, 0, 0, 0)');
    assert.equal(actual, expected, `Computed color does not match ${token}`);
  }
  assert.notEqual(colors.profit.actual, colors.loss.actual);
}

function context(page, job, target, report, screenshotDir) {
  const { id, viewport, ids, route } = job;
  const api = apiClient(target);
  const wait = (predicate, arg) => page.waitForFunction(predicate, arg, { timeout });
  const visible = selector => page.waitForSelector(selector, { state: 'visible', timeout });
  const text = selector => page.evaluate(query => document.querySelector(query).textContent.trim(), selector);
  const expectText = (selector, value) => wait(({ selector, value }) =>
    document.querySelector(selector)?.textContent.trim() === value, { selector, value });
  const expectContains = (selector, value) => wait(({ selector, value }) =>
    Boolean(document.querySelector(selector)?.textContent.includes(value)), { selector, value });
  const value = (selector, expected) => wait(({ selector, expected }) =>
    document.querySelector(selector)?.value === expected, { selector, expected });

  async function audit() {
    const trace = await page.evaluate(() => ({
      navigation: performance.getEntriesByType('navigation')[0]?.responseStatus,
      requests: window.__slProof.requests.splice(0), errors: window.__slProof.errors.splice(0),
      origin: location.origin, route: location.pathname,
    }));
    report.console_errors.push(...trace.errors);
    report.http.push({ navigation: trace.navigation, requests: trace.requests });
    assert.equal(trace.origin, target.origin);
    assert.equal(trace.route, route);
    checkTrace(trace);
  }

  async function load(reload = false) {
    if (reload) {
      await audit();
      await page.reload();
    } else {
      await page.goto(target.origin + route);
    }
    assert.equal(await page.url(), target.origin + route, 'Unexpected redirect');
    await visible('h1');
    const required = route === '/studio' ? ['/workflows', '/workflows/node-types', '/schedules']
      : route === '/' ? ['/system/status', '/orders', '/account/summary', '/schedules', '/workflows'] : [];
    await wait(paths => Boolean(window.__slProof) && paths.every(path =>
      window.__slProof.requests.some(item => item.path === path && item.status === 200)), required);
    await page.evaluate(async () => { await document.fonts.ready; });
    if (route === '/') await expectText(testId('trading-mode-badge'), '모의투자');
    if (route === '/studio') {
      await visible(testId('plain-rules'));
      await layout('easy', [testId('expert-mode'), testId('plain-rules'), testId('run-backtest-btn')]);
      await page.click(testId('expert-mode'));
      await visible('.sl-builder-steps button');
    }
    await page.snapshot({ scope: 'full_page' });
  }

  async function layout(phase, selectors) {
    const result = await page.evaluate(queries => {
      const root = document.documentElement;
      const boxes = queries.flatMap(selector => {
        const matches = [...document.querySelectorAll(selector)];
        if (!matches.length) return [{ selector, visible: false }];
        return matches.map(element => {
          const rect = element.getBoundingClientRect();
          return { selector, width: rect.width, height: rect.height,
            visible: element.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) };
        });
      });
      return { width: innerWidth, height: innerHeight, scrollWidth: root.scrollWidth,
        clientWidth: root.clientWidth, boxes };
    }, ['h1', ...selectors]);
    report.viewport_checks.push({ phase, ...result });
    checkLayout(result, viewport);
    const colors = await page.evaluate(readColors);
    report.colors[phase] = colors;
    checkColors(colors);
    return colors;
  }

  async function capture(phase, selector) {
    if (!screenshotDir) return;
    if (selector) {
      await page.evaluate(query => document.querySelector(query).scrollIntoView({ block: 'center' }), selector);
    }
    const path = join(screenshotDir, `${id}-${viewport.width}x${viewport.height}-${phase}.png`);
    await page.screenshot({ path });
    const bytes = await readFile(path);
    assert.equal(bytes.subarray(0, 8).toString('hex'), '89504e470d0a1a0a', 'Expected PNG screenshot');
    assert.equal(bytes.readUInt32BE(16), viewport.width);
    assert.equal(bytes.readUInt32BE(20), viewport.height);
    report.screenshots.push(path);
  }

  async function submit(action, selector, path) {
    assert.equal(target.readOnly, false);
    assert.equal((await api.status()).active, false, 'Unexpected operator halt');
    await page.evaluate(permit => { window.__slProof.permit = permit; }, { ...ids, action });
    await page.click(selector);
    await wait(expected => window.__slProof.requests.some(item =>
      item.method === 'POST' && item.path === expected), path);
    const receipt = await page.evaluate(expected => window.__slProof.requests.find(item =>
      item.method === 'POST' && item.path === expected), path);
    checkResponse(receipt);
    return receipt.result;
  }

  return { page, api, wait, visible, text, expectText, expectContains, value, audit, load, layout, capture, submit, ids, report };
}

async function preferences(ctx, dashboard) {
  const { page, expectText, layout, capture } = ctx;
  const locale = testId('locale-toggle');
  const theme = testId('theme-toggle');
  const palette = testId('market-palette-toggle');
  const label = dashboard ? testId('trading-mode-badge') : 'h1';
  const base = dashboard ? '모의투자' : 'SignalLoom 디자인 시스템';
  const en = dashboard ? 'PAPER MODE' : 'SignalLoom Design System';
  const controls = [locale, theme, palette, `${palette} .bg-profit`, `${palette} .bg-loss`];
  const measure = async (phase, lang, mode, market) => {
    await ctx.wait(([lang, mode, market]) => {
      const root = document.documentElement;
      return root.lang === lang && root.dataset.theme === mode && root.dataset.marketPalette === market;
    }, [lang, mode, market]);
    return layout(phase, controls);
  };
  const keys = ['signalloom.locale', 'signalloom.theme', 'signalloom.market_palette'];
  const saved = await page.evaluate(names => names.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await expectText(label, base);
    const initial = await measure('default', 'ko', 'dark', 'kr');
    await capture('default');
    await page.click(locale);
    await expectText(label, en);
    await measure('english', 'en', 'dark', 'kr');
    await page.click(theme);
    const light = await measure('light', 'en', 'light', 'kr');
    assert.notEqual(light.canvas.actual, initial.canvas.actual);
    await page.click(palette);
    const global = await measure('global', 'en', 'light', 'global');
    for (const name of ['profit', 'loss']) assert.notEqual(global[name].actual, light[name].actual);
    await capture('en-light-global');
    await page.click(palette);
    await page.click(theme);
    await page.click(locale);
    await expectText(label, base);
    assert.deepEqual(await measure('restored', 'ko', 'dark', 'kr'), initial);
  } finally {
    await page.evaluate(entries => {
      for (const [key, previous] of entries) {
        if (previous === null) localStorage.removeItem(key);
        else localStorage.setItem(key, previous);
      }
    }, saved);
  }
}

async function dashboard(ctx) {
  const krw = testId('krw-equity');
  const usd = testId('usd-equity');
  assert.match(await ctx.text(krw), /^-?\d[\d,]* KRW$/);
  assert.match(await ctx.text(usd), /^\$-?\d[\d,]*\.\d{2}$/);
  await ctx.layout('balances', [testId('trading-mode-badge'), krw, usd]);
  await preferences(ctx, true);
}

async function halt(ctx) {
  const { api, ids, expectContains, page, layout, capture, submit } = ctx;
  const status = testId('kill-switch-status');
  const confirm = `[role="alertdialog"] ${testId('kill-switch-confirm')}`;
  await expectContains(status, '해제됨 — 리스크 엔진 정상 가동');
  await page.click(testId('kill-switch-trigger'));
  await ctx.visible(confirm);
  await page.fill('#kill-switch-reason', ids.reason);
  await ctx.value('#kill-switch-reason', ids.reason);
  await layout('confirm', ['[role="alertdialog"]', confirm]);
  await capture('confirm');
  await api.verifyClean({ beforeHalt: true });
  await submit('arm', confirm, '/risk/kill-switch');
  await expectContains(status, '발동됨 — 모든 신규 주문 차단');
  await page.waitForSelector('[role="alertdialog"]', { state: 'detached', timeout });
  await ctx.load(true);
  await expectContains(status, '발동됨 — 모든 신규 주문 차단');
  const persisted = await api.status();
  assert.equal(persisted.active, true);
  assert.equal(persisted.reason, ids.reason);
  await layout('persisted', [status]);
  await capture('persisted', status);
}

async function save(ctx) {
  const { ids, page, value, submit, wait } = ctx;
  await page.fill('#wf-id', ids.workflow);
  await page.fill('#wf-name', ids.workflow);
  await page.selectOption('#wf-policy', 'DRY_RUN');
  await value('#wf-id', ids.workflow);
  await value('#wf-name', ids.workflow);
  await value('#wf-policy', 'DRY_RUN');
  await submit('save', testId('save-workflow-btn'), '/workflows');
  const option = `#saved option[value="${ids.workflow}"]`;
  await wait(query => Boolean(document.querySelector(query)), option);
  return option;
}

async function studio(ctx) {
  const { ids, page, layout, capture, wait } = ctx;
  await page.click('text=노드 캔버스');
  await ctx.visible(nodes + '[data-id="fast_sma"]');
  const dag = async (phase, preset, count) => {
    await ctx.value('#wf-id', preset);
    await wait(({ nodes, count }) => {
      const rendered = [...document.querySelectorAll(nodes)];
      return rendered.length === count && rendered.every(node => node.checkVisibility({ checkVisibilityCSS: true }));
    }, { nodes, count });
    await layout(phase, [canvas, nodes]);
    await capture(phase, canvas);
  };
  await dag('samsung', 'krx-samsung-sma-cross', 6);
  await page.click('#preset');
  await page.click(testId('preset-us-aapl-momentum'));
  await dag('aapl', 'us-aapl-momentum', 5);
  const option = await save(ctx);
  await ctx.load(true);
  await wait(query => Boolean(document.querySelector(query)), option);
  const label = await page.evaluate(query => document.querySelector(query)?.textContent?.trim(), option);
  assert.equal(label, `${ids.workflow} · ${ids.workflow}`);
  await page.selectOption('#saved', ids.workflow);
  await ctx.value('#wf-id', ids.workflow);
  await layout('saved', ['#saved', '#wf-id']);
  await capture('saved', '#saved');
}

async function backtest(ctx) {
  const panel = testId('backtest-result-panel');
  const line = `${panel} svg[role="img"] polyline`;
  const rows = '#panel-fills tbody tr';
  const total = testId('bt-total-return');
  const fills = testId('bt-total-fills');
  await ctx.page.selectOption('#wf-policy', 'DRY_RUN');
  const result = await ctx.submit('backtest', testId('run-backtest-btn'), '/backtests/run');
  assert.equal(result.workflow, 'krx-samsung-sma-cross');
  assert.equal(result.bars, 30);
  assert.equal(result.vertices, result.bars);
  assert.equal(result.fills, 3, 'Unexpected Samsung next-open fill count');
  assert.equal(result.fills, result.metrics.total_fills);
  await ctx.visible(line);
  const percent = await ctx.text(total);
  assert.match(percent, /^[+-]?\d+(\.\d+)?%$/);
  assert.equal(percent.replace(/^\+|%$/g, ''), result.metrics.total_return_krw_pct);
  await ctx.expectText(fills, `${result.fills} / ${result.metrics.win_rate_pct}%`);
  const chart = await ctx.page.evaluate(query => ({
    vertices: document.querySelector(query).points.numberOfItems,
    stroke: getComputedStyle(document.querySelector(query)).stroke,
  }), line);
  assert.equal(chart.vertices, result.vertices);
  assert.notEqual(chart.stroke, 'none');
  await ctx.layout('result', [total, fills, line]);
  await ctx.capture('curve', line);
  await ctx.page.click('#tab-fills');
  await ctx.visible(rows);
  const fillCount = await ctx.page.evaluate(query => document.querySelectorAll(query).length, rows);
  assert.equal(fillCount, result.fills);
  await ctx.layout('fills', [rows]);
}

async function scheduler(ctx) {
  const { ids, page, api, value, submit, wait } = ctx;
  await save(ctx);
  await page.click('#tab-schedules');
  await ctx.visible('#sched-id');
  await page.fill('#sched-id', ids.schedule);
  await page.fill('#sched-name', ids.schedule);
  await page.selectOption('#sched-wf', ids.workflow);
  await page.selectOption('#sched-policy', 'DRY_RUN');
  await value('#sched-wf', ids.workflow);
  await value('#sched-policy', 'DRY_RUN');
  await submit('create', testId('create-schedule-btn'), '/schedules');
  const run = testId(`run-schedule-${ids.schedule}`);
  await ctx.visible(run);
  await ctx.layout('paused', [run]);
  await api.assertRunnable(ids);
  const result = await submit('run', run, `/schedules/${ids.schedule}/run-now`);
  assert.deepEqual(result, { status: 'dry_run', mode: 'paper', submitted: 0,
    policy: 'DRY_RUN', schedule: ids.schedule, workflow: ids.workflow });
  const banner = '#panel-schedules [data-testid="schedule-run-status"][role="status"]';
  await wait(query => /\[dry_run\].*submitted:0,/.test(document.querySelector(query)?.textContent), banner);
  await ctx.layout('dry-run', [banner, run]);
  await ctx.capture('dry-run', banner);
}

async function showcase(ctx) {
  await ctx.layout('showcase', ['table', '.sl-workspace .bg-profit', '.sl-workspace .bg-loss']);
  await preferences(ctx, false);
}

const scenarios = { S1: dashboard, S2: halt, S3: studio, S4: backtest, S5: scheduler, S6: showcase };

export async function runCase(page, job, config) {
  const start = Date.now();
  const { id, viewport, ids } = job;
  const report = { id, viewport, ids, errors: [], http: [], colors: {}, console_errors: [], viewport_checks: [], screenshots: [] };
  const ctx = context(page, job, config.target, report, config.screenshotDir);
  const record = error => report.errors.push(error.message ?? String(error));
  try {
    await page.cdp('Emulation.setDeviceMetricsOverride', { ...viewport, deviceScaleFactor: 1, mobile: viewport.width === 390 });
    await ctx.load();
    await scenarios[id](ctx);
  } catch (error) {
    record(error);
    if (await page.url().catch(() => '') === config.target.origin + job.route) {
      await ctx.capture('failure').catch(record);
    }
  } finally {
    if (ids) {
      try {
        await ctx.api.cleanup(ids);
        report.cleanup = await ctx.api.verifyClean();
      } catch (error) {
        record(error);
        report.cleanup_failed = true;
      }
    }
    await ctx.audit().catch(record);
  }
  report.duration_ms = Date.now() - start;
  return report;
}

export async function prepare(page, config) {
  if (config.headed) await page.cdp('Page.bringToFront');
  const source = `(${instrument})(${JSON.stringify(config.target)}, ${authorize})`;
  await page.cdp('Page.addScriptToEvaluateOnNewDocument', { source });
}
