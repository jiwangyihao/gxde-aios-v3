import { createHash } from 'node:crypto';
import { readFile, rename, writeFile } from 'node:fs/promises';
import { runtimeFile, runtimeModule } from './runtime-manifest.mjs';

// Only the materialized release is patched. The lock and the original MIT notices stay intact.
const inputs = [
  {
    name: '@deepseek-ai/dsh-acp', entry: 'lib/index.js',
    patch: 'dsh-acp-0.2.2-rc.1-load.patch',
    license: 'ebb4f09972aee8608be255debaf78451a68e95c290f55c240dec2ecfa16ea6be',
    original: '5893cc3ae1972b5b5826d5847b72d67ed71b105af25ab9b2c50549af5ca0f214',
    patched: '9471a08c55f651c5bb41de2370adbbbd7902393f0d9274bbd6dd467cfe08bb59',
  },
  {
    name: 'ds-harness-remote', entry: 'dist/index.js',
    patch: 'ds-harness-remote-0.6.9-load.patch',
    license: '6e41a78bbbe0c3ed54d085b661eb5af5a7836f4d40460d54f1469f43b386285d',
    original: '6937de3343b17991847dc4a7950ce2b7bf31e7d495564569f39c097a6093c92e',
    patched: '2c54fac422d608d73672b07851a5cfe8c5003d9e9eb1fe2a30f205f0705b39b9',
  },
];

const digest = bytes => createHash('sha256').update(bytes).digest('hex');

export async function prepareAcp(payload) {
  const { applyPatch } = payload.require(runtimeModule(payload, 'diff'));
  for (const { name, entry, patch, license, original, patched } of inputs) {
    const file = runtimeModule(payload, name);
    const member = path => runtimeFile(payload, `node_modules/${name}/${path}`, name);
    const source = await readFile(file, 'utf8');
    if (file !== member(entry) || digest(source) !== original || digest(await readFile(member('LICENSE'))) !== license) {
      throw new Error(`Unexpected ${name} release input or license`);
    }
    const delta = await readFile(new URL(`../patches/${patch}`, import.meta.url), 'utf8');
    const result = applyPatch(source, delta, { fuzzFactor: 0 });
    if (result === false || digest(result) !== patched) throw new Error(`Cannot reproduce ${patch}`);
    // Never write through a link to an install source or package cache.
    await writeFile(file + '.gxde', result, { flag: 'wx' });
    await rename(file + '.gxde', file);
  }
}
