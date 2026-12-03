// Test-owned loopback model/page. The final answer is derived from the actual native snapshot result.
import assert from 'node:assert/strict';
import { stat, writeFile, rename, rm } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { browserFixture, TOKEN_REF, PROVIDER, MODEL } from './distribution-browser-fixture.mjs';

assert.equal(process.version, 'v24.12.0');
const root = resolve(process.argv[2]), output = resolve(process.argv[3]);
for (const path of [root, output]) {
  const info = await stat(path);
  assert.ok(info.isDirectory() && info.uid === process.getuid() && !(info.mode & 0o077));
}
process.umask(0o077);
const stopped = Promise.withResolvers();
let completed = false, failure;
const fixture = await browserFixture({complete(readback) {
  const marker = readback.match(/GXDE_LOCAL_PAGE_[0-9a-f-]+/)?.[0];
  assert.ok(marker, 'The installed browser snapshot did not return the owned page marker');
  return 'Installed browser read: ' + marker;
}});
const plan = fixture.plan(true);
const ready = join(root, 'receiver.json');
await writeFile(ready, JSON.stringify({origin: fixture.origin, secret: fixture.secret, marker: fixture.marker,
  prompt: plan.prompt, tokenRef: TOKEN_REF, provider: PROVIDER, model: MODEL, patches: fixture.patches}) + '\n',
  {mode: 0o600, flag: 'wx'});
let saved = 0;
const save = async () => {
  const temporary = join(output, 'receiver-result-' + process.pid + '-' + (++saved) + '.tmp');
  try {
    await writeFile(temporary, JSON.stringify({completed, failure: failure?.message,
      modelRequests: fixture.modelRequests, pageRequests: fixture.pageRequests,
      marker: fixture.marker, readbacks: plan.readbacks}, null, 2) + '\n', {mode: 0o600, flag: 'wx'});
    await rename(temporary, join(output, 'receiver-result.json'));
  } finally { await rm(temporary, {force: true}); }
};
await save();
plan.completed.promise.then(async () => {
  fixture.assertHealthy();
  assert.ok(plan.readbacks[plan.calls.at(-1).id].includes(fixture.marker));
  completed = true;
  await save();
}).catch(async error => { failure = error; await save(); });
process.stdin.on('data', data => { if (data.toString().trim() === 'quit') stopped.resolve(); });
process.stdin.once('end', () => stopped.resolve());
process.stdin.resume();
process.stdout.write('INSTALLED_RECEIVER_READY\n');
try { await stopped.promise; } finally {
  await fixture.close();
  await save();
  await rm(ready, {force: true});
  process.stdin.pause();
}
if (failure) process.exitCode = 1;
