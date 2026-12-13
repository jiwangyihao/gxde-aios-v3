// The test reads only the pinned, locally installed npm dependency. Every mutation
// is made in a fresh temporary tree, not in the installation or package cache.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { copyFileSync, cpSync, linkSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';
import { prepareTerminal, terminalPackage } from '../scripts/terminal-release.mjs';

const source = fileURLToPath(new URL('..', import.meta.url));
const entry = join(source, 'scripts/terminal-release.mjs');
const moduleDir = join('node_modules', terminalPackage);
const sprite = 'lib/types/components/claudeGirlSprite.js';
const sha = file => createHash('sha256').update(readFileSync(file)).digest('hex');

// Reuse the real return value, not a mock of the generator or the package manager.
test('both renderer copies are rebuilt; a hard-linked source stays intact and post-build drift is refused', t => {
  const work = mkdtempSync(join(tmpdir(), 'gxde-tui-test-'));
  t.after(() => rmSync(work, { recursive: true, force: true }));
  const root = join(work, 'host');
  const primary = join(root, moduleDir), nested = join(root, 'node_modules', 'secondary', moduleDir);
  cpSync(join(source, moduleDir), primary, { recursive: true });
  cpSync(primary, nested, { recursive: true });
  const preserved = join(work, 'unchanged-input');
  linkSync(join(primary, sprite), preserved);
  const prior = sha(preserved);
  const terminal = prepareTerminal(root);
  assert.equal(terminal.copies, 2);
  assert.equal(sha(preserved), prior);
  assert.notEqual(sha(join(primary, sprite)), prior);
  assert.equal(sha(join(primary, sprite)), sha(join(nested, sprite)));
  writeFileSync(join(root, 'gxde-host-runtime.json'), JSON.stringify({
    platform: process.platform, versions: { [terminalPackage]: terminal.version }, terminal,
  }));
  mkdirSync(join(root, 'scripts'));
  copyFileSync(join(source, 'scripts/start-cli.mjs'), join(root, 'scripts/start-cli.mjs'));
  const verify = () => execFileSync(process.execPath, [entry, '--verify', root], { encoding: 'utf8', stdio: 'pipe' });
  assert.deepEqual(JSON.parse(verify()), terminal);
  const stray = join(root, 'displaced.dat');
  copyFileSync(preserved, stray);
  assert.throws(verify, /unreplaced renderer content/);
  rmSync(stray);
  copyFileSync(preserved, join(nested, sprite));
  assert.throws(verify, /incorrect installed artwork/);
});
