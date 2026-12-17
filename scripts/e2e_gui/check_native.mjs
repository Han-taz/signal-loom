import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { realpathSync } from 'node:fs';
import { readFile, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export function checkNativeState({ phase, required, absent }, state, previous) {
  assert.equal(typeof state.tree, 'string', `${phase}: missing AX tree`);
  for (const text of required) assert.ok(state.tree.includes(text), `${phase}: missing ${text}`);
  for (const text of absent) assert.ok(!state.tree.includes(text), `${phase}: unexpected ${text}`);
  assert.ok(state.width > 0 && state.height > 0, `${phase}: empty window capture`);
  assert.notEqual(state.hash, previous?.hash, `${phase}: stale screenshot`);
}

async function main(directory) {
  assert.ok(directory, 'Usage: node scripts/e2e_gui/check_native.mjs <capture-directory>');
  const { nativeCheckpoints } = JSON.parse(await readFile(new URL('hydrogen-e2e-spec.json', import.meta.url)));
  const evidence = [];
  for (const checkpoint of nativeCheckpoints) {
    const { phase } = checkpoint;
    const { result } = JSON.parse(await readFile(join(directory, `${phase}.json`), 'utf8'));
    const shot = result.screenshot;
    const bytes = shot?.path ? await readFile(shot.path)
      : Buffer.from(shot?.data?.replace(/^data:image\/[^;]+;base64,/, '') ?? '', 'base64');
    assert.ok(bytes.length, `${phase}: no pixel evidence`);
    const path = resolve(directory, `${phase}.${bytes[0] === 0xff ? 'jpg' : 'png'}`);
    await writeFile(path, bytes, { mode: 0o600 });
    const info = execFileSync('/usr/bin/sips', ['-g', 'pixelWidth', '-g', 'pixelHeight', path], { encoding: 'utf8' });
    const state = { phase, path, hash: createHash('sha256').update(bytes).digest('hex'),
      width: Number(/pixelWidth: (\d+)/.exec(info)?.[1]), height: Number(/pixelHeight: (\d+)/.exec(info)?.[1]) };
    checkNativeState(checkpoint, { ...state, tree: result.snapshot?.treeText }, evidence.at(-1));
    evidence.push(state);
  }
  console.log(JSON.stringify({ passed: evidence.length, evidence }, null, 2));
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv[2]).catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
