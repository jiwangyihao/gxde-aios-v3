// The stock TUI is a pinned build input. Only the rebuilt distribution is publishable.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { constants, copyFileSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, readdirSync,
  rmSync, unlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { presentation } from './terminal-presentation.mjs';

export const terminalPackage = '@deepseek-harness-tui/dsh-tui';
const version = '0.20.2';
const scripts = fileURLToPath(new URL('.', import.meta.url));
const generator = join(scripts, 'terminal-art', 'generate.mjs');
const approvedManifest = '6a0ac329d056bb32abae3fc65aaf9a832ea65e32e07aa10e7b3c416c6dbdea89';
const manifestName = 'terminal-art.json';
const notice = `dsh-tui-${version}.THIRD_PARTY_LICENSES`;
const noticeHash = '4cc6f2eb18e6909d2cb6d0e500d3f52752356987f2e7ae7f974f1ab4d2544eb6';
// SHA-256 over sorted (package-relative name, NUL, file SHA-256, LF) records.
// Input: all 3434 files from the locked npm tarball, including bundled dependencies.
const originalHash = '0543d8e151d37e3c83b480032428b2b34c3082ca6cc247672189563d7730e0d1';
// Everything except new artwork and its inventory, including display strings and notices.
const retainedHash = 'c692ad5de9d6b592cc663c163a4e5a1aa180b4c9665cac080eacaa78972ab38d';
// Exact replacement paths: 280 assets, two compiled character sprites and the art license.
const namesHash = 'e9d634042b259ac74677c30d86baa161cf8148b07eabec71b8de2815883e8374';
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const hashFile = path => digest(readFileSync(path));
const json = path => JSON.parse(readFileSync(path, 'utf8'));
function requireValue(condition, detail) {
  if (!condition) throw new Error('Terminal release: ' + detail);
}

function inventory(root) {
  const files = new Map();
  function visit(directory, prefix) {
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      const path = join(directory, entry.name), key = prefix + entry.name;
      if (entry.isDirectory()) visit(path, key + '/');
      else {
        requireValue(entry.isFile(), 'expected a regular file: ' + key);
        files.set(key, hashFile(path));
      }
    }
  }
  visit(root, '');
  return files;
}

function treeHash(files) {
  const hash = createHash('sha256');
  for (const key of [...files.keys()].sort()) hash.update(key + '\0' + files.get(key) + '\n');
  return hash.digest('hex');
}

function generate(directory) {
  mkdirSync(directory);
  execFileSync(process.execPath, [generator, directory], { cwd: directory, env: {}, timeout: 60000 });
  const files = inventory(directory);
  const data = json(join(directory, manifestName));
  requireValue(data.schemaVersion === 1 && Array.isArray(data.files) && data.files.length === 283
    && files.size === 284, 'incomplete artwork inventory');
  const remaining = new Set(files.keys());
  remaining.delete(manifestName);
  requireValue(digest([...remaining].sort().join('\n')) === namesHash, 'unexpected artwork paths');
  const sources = new Set(['generate.mjs']);
  for (const row of data.files) {
    requireValue(remaining.delete(row.path) && row.sha256 === files.get(row.path), 'wrong or duplicate artwork: ' + row.path);
    const source = /^workspace\/gxde-aios-plugins\/scripts\/terminal-art\/([\w.-]+\.mjs)$/.exec(row.source);
    requireValue(row.author === 'GXDE AIOS contributors' && row.license === 'MIT' && source, 'unattributed artwork: ' + row.path);
    sources.add(source[1]);
  }
  const license = readFileSync(join(directory, 'assets/terminal-art/LICENSE'), 'utf8');
  requireValue(license.includes('GXDE AIOS contributors') && license.includes('Permission is hereby granted'), 'missing artwork license');
  const inputs = new Map();
  for (const name of sources) {
    const path = join(dirname(generator), name);
    requireValue(lstatSync(path).isFile(), 'invalid artwork source: ' + name);
    inputs.set(name, hashFile(path));
  }
  return { files, sourcesSha256: treeHash(inputs) };
}

// A manager may materialize another complete copy below any dependency. Links are
// checked separately by packageHost and are never followed when replacing files.
// Index by byte length so unrelated Host files need no content read. These are
// fingerprints only, including the registry tarball itself, never image data.
function rendererRoots(root) {
  const roots = [];
  const excluded = json(join(scripts, 'terminal-excluded-digests.json'));
  function visit(directory) {
    const entries = readdirSync(directory, { withFileTypes: true });
    const manifest = entries.find(e => e.name === 'package.json' && e.isFile());
    if (manifest && readFileSync(join(directory, manifest.name), 'utf8').includes(terminalPackage)
        && json(join(directory, manifest.name)).name === terminalPackage) {
      roots.push(directory);
      return; // The complete subtree, including nested vendor code, must match the pinned inventory.
    }
    for (const entry of entries) {
      if (entry.isDirectory()) visit(join(directory, entry.name));
      else if (entry.isFile()) {
        const path = join(directory, entry.name);
        const suspect = excluded[lstatSync(path).size];
        requireValue(!suspect || !suspect.includes(hashFile(path)), 'unreplaced renderer content: ' + entry.name);
        requireValue(!/^(?:(?:claude|whale)GirlSprite\.js|(?:codex|claude|whale)-girl(?:-happy|-dark)?\.png|dsh-tui-.*\.(?:tgz|zip))$/i.test(entry.name),
          'loose renderer content outside its package: ' + entry.name);
      }
    }
  }
  visit(root);
  requireValue(roots.includes(join(root, 'node_modules', terminalPackage)), 'missing primary renderer');
  return roots;
}

function replaceArtwork(root, generated, expected) {
  const original = inventory(root);
  requireValue(treeHash(original) === originalHash, `unrecognized ${terminalPackage}@${version} input`);
  const old = new Set([...expected.keys()].map(name => original.get(name)));
  for (const [name, hash] of expected) {
    requireValue(!old.has(hash), 'original artwork retained: ' + name);
    const path = join(root, name);
    // Never write through an existing inode, even if a package manager used hard links.
    if (original.has(name)) unlinkSync(path);
    else mkdirSync(dirname(path), { recursive: true });
    copyFileSync(join(generated, name), path, constants.COPYFILE_EXCL);
  }
  for (const [name, change] of presentation) {
    const path = join(root, name);
    const lines = readFileSync(path, 'utf8').split('\n');
    for (const [line, value] of Object.entries(change.lines)) lines[Number(line) - 1] = value;
    const source = lines.join('\n');
    requireValue(digest(source) === change.sha256, 'display module mismatch: ' + name);
    unlinkSync(path);
    writeFileSync(path, source, { flag: 'wx' });
  }
}

function checkRenderer(root, expected) {
  const files = inventory(root);
  for (const [name, hash] of expected) {
    requireValue(files.get(name) === hash, 'incorrect installed artwork: ' + name);
    files.delete(name);
  }
  requireValue(treeHash(files) === retainedHash, 'unexpected renderer files or changed modules');
}

function terminalRelease(root, install) {
  requireValue(lstatSync(generator, { throwIfNoEntry: false })?.isFile(), 'missing offline artwork generator');
  const temporary = mkdtempSync(join(tmpdir(), 'gxde-terminal-'));
  try {
    const output = join(temporary, 'art');
    const { files, sourcesSha256 } = generate(output);
    if (install) {
      const second = generate(join(temporary, 'rebuild'));
      requireValue(treeHash(files) === treeHash(second.files) && sourcesSha256 === second.sourcesSha256,
        'artwork cannot be reproduced');
      mkdirSync(join(root, 'notices'), { recursive: true });
      copyFileSync(join(scripts, '../vendor', notice), join(root, 'notices', notice), constants.COPYFILE_EXCL);
    }
    requireValue(files.get(manifestName) === approvedManifest, 'artwork differs from the approved release');
    requireValue(hashFile(join(root, 'notices', notice)) === noticeHash, 'wrong third-party notice');
    const copies = rendererRoots(root);
    for (const path of copies) {
      if (install) replaceArtwork(path, output, files);
      checkRenderer(path, files);
    }
    return { version, copies: copies.length, sourcesSha256, manifestSha256: files.get(manifestName) };
  } finally {
    rmSync(temporary, { recursive: true, force: true });
  }
}

export function prepareTerminal(staging) {
  return terminalRelease(staging, true);
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  requireValue(process.argv.length === 4 && process.argv[2] === '--verify', 'expected --verify HOST_DIRECTORY');
  const root = resolve(process.argv[3]);
  const expected = terminalRelease(root, false);
  const runtime = json(join(root, 'gxde-host-runtime.json'));
  if (runtime.platform === 'linux') {
    requireValue(hashFile(join(root, 'scripts/start-cli.mjs')) === hashFile(join(scripts, 'start-cli.mjs')),
      'CLI entry differs from this release');
  }
  requireValue(runtime.versions[terminalPackage] === version && Object.entries(expected).every(([key, value]) =>
    runtime.terminal?.[key] === value), 'runtime binding mismatch');
  console.log(JSON.stringify(expected));
}
