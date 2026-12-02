// Freeze inputs before any protocol traffic. Stage only selected current bytes and reuse installed dependencies.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {createReadStream} from 'node:fs';
import {copyFile, readFile, readlink, realpath, writeFile} from 'node:fs/promises';
import {networkInterfaces} from 'node:os';
import {dirname, join, relative} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';

const {F116_ROOT: root, F116_OUT: out, F116_MODULES: modules, F116_REPO: repo, F116_MODE: mode} = process.env;
const base = '861402b4c193e01145fe490ae0b76aa7d2476cad';
const suite = dirname(fileURLToPath(import.meta.url));
assert(root && out && modules && repo && process.cwd() === join(root, 'home'), 'use run.sh');
assert.notEqual(await readlink('/proc/self/ns/net'), process.env.F116_PARENT_NET);
assert.notEqual(await readlink('/proc/self/ns/mnt'), process.env.F116_PARENT_MNT);
assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
assert.equal(process.version, 'v24.12.0');
assert.equal(await realpath(process.execPath), await realpath(join(modules, 'node/bin/node')));
const git = (...args) => execFileSync('git', ['-C', repo, ...args], {env:{...process.env, GIT_OPTIONAL_LOCKS:'0'}});
const digest = buffer => createHash('sha256').update(buffer).digest('hex');
async function hash(file) {
  const h = createHash('sha256');
  for await (const block of createReadStream(file)) h.update(block);
  return h.digest('hex');
}
const product = 'workspace/gxde-aios-plugins';
const frozen = {};
async function stage(path, dest) {
  const src = join(repo, product, path), key = `${base}:${product}/${path}`;
  const blob = git('rev-parse', key).toString().trim();
  const expected = digest(git('cat-file', 'blob', blob));
  assert.equal(await hash(src), expected, 'product worktree differs from pinned blob: ' + path);
  await copyFile(src, dest);
  const measured = await hash(dest);
  assert.equal(measured, expected);
  frozen[path] = {gitBlob:blob, sourceSha256:expected, executedCopy:relative(root, dest), copySha256:measured};
}
for (const name of ['configure.mjs','cli.mjs','server.mjs','package.json','cordis.patch.json']) {
  await stage('examples/mcp-text/' + name, join(root, 'sample', name));
}
await stage('test/context-host.mjs', join(root, 'host', 'context-host.mjs'));
const readJson = async file => JSON.parse(await readFile(file, 'utf8'));
const sample = await readJson(join(root, 'sample/package.json'));
assert.equal(sample.name, '@local/gxde-mcp-text'); assert.equal(sample.version, '1.0.0');
const rows = await readJson(join(root, 'sample/cordis.patch.json'));
assert.equal(rows[0].insert[0].disabled, true);
const oldPins = {
  'configure.mjs':'ea7ecf70d2d7081a1b84310ef02a9d437db16b7372f615473f16bbc83d79aeda',
  'cli.mjs':'b9da6675a813556697836978be13f8f1ccac3d64a882b31cc0fbc0e2aa7044ce',
  'server.mjs':'a0aed8f9eb80589d7cd86ca4b8b2ea3ca76f829181d4c0058cc64ddaa6af73e4',
};
const comparison = Object.entries(oldPins).map(([file,oldSha256]) => {
  const currentSha256 = frozen['examples/mcp-text/' + file].sourceSha256;
  assert.notEqual(oldSha256,currentSha256); return {file,oldSha256,currentSha256};
});
const {resolve} = await import(pathToFileURL(join(root, 'resolver.mjs')));
const runtime = {};
for (const [spec, pkg, version] of [
  ['@deepseek-ai/dsh/profile-boot','@deepseek-ai/dsh','0.2.2-rc.1'],
  ...['dsh-app-boot','dsh-mcp-client','dsh-tools','dsh-tool-executor-native','dsh-base','dsh-web-app'].map(n => ['@deepseek-ai/'+n,'@deepseek-ai/'+n,'0.2.2-rc.1']),
  ['@deepseek-ai/cordis','@deepseek-ai/cordis','4.1.0'], ['gxde-plugin-workspace','gxde-plugin-workspace','0.1.0'],
  ...['@modelcontextprotocol/client','@modelcontextprotocol/core'].map(n => [n,n,'2.2.0']),
]) {
  const manifest = join(modules,pkg,'package.json'), meta = await readJson(manifest);
  assert.equal(meta.version, version); assert.equal(meta.name, pkg);
  const entry = await realpath(fileURLToPath(resolve(spec)));
  runtime[spec] = {version,entry,sha256:await hash(entry),manifestSha256:await hash(manifest)};
  if (meta.dsh?.bundle?.patch) {
    const patches = [meta.dsh.bundle.patch].flat();
    runtime[spec].patches = Object.fromEntries(await Promise.all(patches.map(async f => [f,await hash(join(dirname(manifest),f))])));
  }
}
const harness = {};
const caseFiles = {preflight:[], stdio:['runtime.mjs','stdio.mjs','stdio-wire.mjs'], 'streamable-http':['runtime.mjs','http.mjs','http-wire.mjs']}[mode];
assert(caseFiles, 'unknown mode');
for (const name of ['run.sh','prepare.mjs',...caseFiles]) {
  try { harness[name] = await hash(join(suite,name)); }
  catch (err) { if (!(err.code === 'ENOENT' && name.endsWith('-wire.mjs'))) throw err; }
}
const data = {productCommit:base, contractHeadAtStart:git('rev-parse','HEAD').toString().trim(), mode,
  sourceObjects:frozen, priorP4:{indexSha256:'c019db944ca25f118efa661949fd8e58b98df6b1f6b2b68fccc57765cb76cf86',files:comparison,rerun:false},
  runtime, node:{version:process.version, executable:process.execPath, sha256:await hash(process.execPath)},
  example:{name:sample.name,version:sample.version,defaultEnabled:false}, harness,
  isolation:{net:await readlink('/proc/self/ns/net'),mount:await readlink('/proc/self/ns/mnt'),interfaces:Object.keys(networkInterfaces())},
  scope:'Pre-contact hashes. No MCP transport, remote service, model or legacy SSE result is credited by this manifest.'};
await writeFile(join(out,'preflight.json'), JSON.stringify(data,null,2)+'\n', {flag:'wx',mode:0o600});
console.log('Frozen '+base+' ('+mode+'): three changed P4 source hashes; '+Object.keys(runtime).length+' installed entry points.');
