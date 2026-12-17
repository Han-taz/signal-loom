#!/usr/bin/env node
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { realpathSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { apiClient, targets } from './safety.mjs';

const spec = JSON.parse(await readFile(new URL('hydrogen-e2e-spec.json', import.meta.url)));
const suites = ['all', 'dashboard', 'studio', 'visual'];
const usage = `Usage: node ${spec.runner} [--suite ${suites.join('|')}] [--headed]
    [--screenshot-dir <dir>] [--json-report <path>] [--baseline-dir <dir>]
SIGNALLOOM_E2E_URL defaults to ${spec.defaultOrigin}. Deployments require --suite visual.
Set SIGNALLOOM_E2E_API_URL only for a direct, separate loopback backend.
--headed brings Ego Lite to the foreground. --baseline-dir requires a fresh screenshot directory.`;

export function plan(args, env) {
  const { values } = parseArgs({ args, options: {
    suite: { type: 'string', default: 'all' }, headed: { type: 'boolean', default: false },
    'screenshot-dir': { type: 'string' }, 'json-report': { type: 'string' }, 'baseline-dir': { type: 'string' },
  } });
  const { suite, headed } = values;
  assert.ok(suites.includes(suite), `Unknown suite: ${suite}`);
  const target = targets(env.SIGNALLOOM_E2E_URL ?? spec.defaultOrigin, env.SIGNALLOOM_E2E_API_URL, suite);
  const screenshotDir = values['screenshot-dir'] && resolve(values['screenshot-dir']);
  const baselineDir = values['baseline-dir'] && resolve(values['baseline-dir']);
  assert.ok(!baselineDir || (screenshotDir && baselineDir !== screenshotDir), 'Separate screenshot and baseline directories required');
  const selected = spec.scenarios.filter(item => suite === 'all' || item.suites.includes(suite));
  assert.ok(selected.length > 0 && (!target.readOnly || selected.every(item => !item.writes.length)));
  const jobs = spec.viewports.flatMap(viewport => selected.map(({ id, route }) => {
    const token = randomUUID().replaceAll('-', '').slice(0, 16);
    const ids = ['S2', 'S3', 'S5'].includes(id) ? {
      workflow: `e2e-gui-${token}`, schedule: `e2e-sched-${token}`, reason: `e2e-halt-${token}`,
    } : undefined;
    return { id, route, viewport, ids };
  }));
  return { suite, target, headed, jobs, screenshotDir, baselineDir, jsonReport: values['json-report'] };
}

function ego(input) {
  const child = spawnSync('ego-browser', ['nodejs'], { input, encoding: 'utf8', maxBuffer: 4 * 1024 * 1024 });
  if (child.error) throw child.error;
  if (child.status !== 0) throw new Error(`ego-browser exited ${child.status ?? child.signal}: ${
    (child.stderr + child.stdout).trim().slice(-1200)}`);
  if (child.stderr) process.stderr.write(child.stderr);
}

export function browserScript(config, journal) {
  const module = new URL('scenarios.mjs', import.meta.url).href;
  return `
    const { appendFile } = await import('node:fs/promises');
    const { prepare, runCase } = await import(${JSON.stringify(module)});
    const config = ${JSON.stringify(config)};
    const record = entry => appendFile(${JSON.stringify(journal)}, JSON.stringify(entry) + '\\n');
    const task = await taskSpace('SignalLoom GUI ' + ${JSON.stringify(randomUUID())});
    const page = task.page('p1');
    await record({ space: task.spaceId });
    await prepare(page, config);
    for (const [index, job] of config.jobs.entries()) {
      await record({ started: index });
      const result = await runCase(page, job, config);
      await record({ result });
      if (result.cleanup_failed) break;
    }
    console.log({ taskSpaceId: task.spaceId, page: page.label });
  `;
}

async function compareScreenshots(result, baselineDir) {
  for (const path of result.screenshots) {
    const baseline = join(baselineDir, basename(path));
    try {
      const [before, after] = await Promise.all([readFile(baseline), readFile(path)]);
      assert.ok(before.equals(after), `PNG differs from baseline: ${baseline}`);
    } catch (error) {
      result.errors.push(error.message);
    }
  }
}

export async function execute(config, run = ego, api = apiClient(config.target)) {
  const start = Date.now();
  const { jobs, target, suite, headed, screenshotDir, baselineDir } = config;
  const errors = [];
  const results = [];
  const temporary = await mkdtemp(join(tmpdir(), 'signalloom-gui-'));
  const journal = join(temporary, 'progress.jsonl');
  let preflight = false;
  let cleanup = null;
  let active;
  try {
    if (screenshotDir) await mkdir(screenshotDir, { recursive: !baselineDir, mode: 0o700 });
    if (target.readOnly) await api.status();
    else await api.verifyClean({ beforeHalt: jobs.some(job => job.id === 'S2') });
    preflight = true;
    await writeFile(journal, '');
    let space;
    try {
      run(browserScript({ target, jobs, headed, screenshotDir }, journal), journal);
    } finally {
      const lines = (await readFile(journal, 'utf8')).split('\n').filter(Boolean);
      for (const line of lines) {
        const entry = JSON.parse(line);
        if (entry.space !== undefined) space = entry.space;
        if (entry.started !== undefined) active = jobs[entry.started];
        if (entry.result) {
          assert.equal(active, jobs[results.length], 'Unexpected browser checkpoint order');
          assert.equal(entry.result.id, active.id);
          assert.deepEqual(entry.result.viewport, active.viewport);
          results.push(entry.result);
          if (!entry.result.cleanup_failed) active = undefined;
        }
      }
    }
    assert.ok(Number.isSafeInteger(space), 'Missing Ego task space ID');
    run(`const task = await taskSpace(${space}); await task.finish({ keep: [] });`);
    for (const result of results) {
      if (!result.viewport_checks.length || !result.http.length) result.errors.push('Incomplete browser evidence');
      if (screenshotDir && !result.screenshots.length) result.errors.push('Missing screenshot');
      if (baselineDir) await compareScreenshots(result, baselineDir);
    }
  } catch (error) {
    errors.push(error.cause?.code ? `${error.message}: ${error.cause.code}` : error.message);
  } finally {
    if (preflight && !target.readOnly) {
      if (active?.ids) await api.cleanup(active.ids).catch(error => errors.push(error.message));
      try {
        cleanup = await api.verifyClean();
      } catch (error) {
        errors.push(`Final state unverified: ${error.message}`);
      }
    }
    await rm(temporary, { recursive: true, force: true });
  }
  const passed = results.filter(result => !result.errors.length && !result.console_errors.length).length;
  const blocked = jobs.slice(results.length).map(({ id, viewport, ids }) => ({ id, viewport, ids }));
  if (blocked.length && !errors.length) errors.push('Browser matrix incomplete');
  return {
    suite, target, headed, passed, failed: results.length - passed, blocked, duration_ms: Date.now() - start,
    screenshots: results.flatMap(result => result.screenshots),
    console_errors: results.flatMap(result => result.console_errors.map(error => ({ id: result.id, viewport: result.viewport, ...error }))),
    viewport_checks: results.flatMap(result => result.viewport_checks.map(check => ({ id: result.id, ...check }))),
    cleanup, errors, results: results.map(({ viewport_checks, console_errors, ...result }) => result),
  };
}

async function main() {
  if (process.argv.includes('--help')) return console.log(usage);
  const config = plan(process.argv.slice(2), process.env);
  const report = await execute(config);
  const output = JSON.stringify(report, null, 2) + '\n';
  if (config.jsonReport) {
    await mkdir(dirname(config.jsonReport), { recursive: true });
    await writeFile(config.jsonReport, output, { mode: 0o600 });
  }
  process.stdout.write(output);
  if (report.errors.length || report.passed !== config.jobs.length) process.exitCode = 1;
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch(error => {
    console.error(error.message, '\n' + usage);
    process.exitCode = 1;
  });
}
