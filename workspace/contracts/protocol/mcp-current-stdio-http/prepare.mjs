// Freeze inputs before any protocol traffic. Stage only selected current bytes and reuse installed dependencies.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {createReadStream} from 'node:fs';
import {copyFile, lstat, readFile, readlink, realpath, writeFile} from 'node:fs/promises';
import {networkInterfaces} from 'node:os';
import {dirname, join, relative} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';

const {F116_ROOT: root, F116_OUT: out, F116_MODULES: modules, F116_REPO: repo, F116_MODE: mode} = process.env;
const base = '7ec9da6f7c79f7486709f0634aa2d4bafc64bf9d';
const suite = dirname(fileURLToPath(import.meta.url));
assert(root && out && modules && repo && process.cwd() === join(root, 'home'), 'use run.sh');
const namespaces = {};
for (const kind of ['net','mnt','pid']) {
  const outer = process.env['F116_PARENT_' + kind.toUpperCase()];
  assert.match(outer ?? '', new RegExp(`^${kind}:\\[[1-9][0-9]*\\]$`), `missing outer ${kind} witness`);
  const current = await readlink('/proc/self/ns/' + kind);
  assert.notEqual(current, outer); assert.equal(current, await readlink('/proc/1/ns/' + kind));
  namespaces[kind] = {outer, current};
}
const status = await readFile('/proc/self/status','utf8');
assert(process.getuid() !== 0 && /^NoNewPrivs:\s*1$/m.test(status));
for (const cap of ['Inh','Prm','Eff','Bnd','Amb']) assert.match(status, new RegExp(`^Cap${cap}:\\s*0+$`,'m'));
assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
const links = (await readFile('/proc/net/dev','utf8')).trimEnd().split('\n').slice(2).map(row => row.split(':')[0].trim());
assert.deepEqual(links, ['lo']); // Includes down interfaces, unlike getifaddrs().
const homeStat = await lstat(process.cwd());
assert(homeStat.isDirectory() && homeStat.uid === process.getuid() && (homeStat.mode & 0o777) === 0o700);
assert.equal(process.env.HOME, process.cwd());
assert.equal(process.version, 'v24.12.0');
assert.equal(await realpath(process.execPath), await realpath(join(modules, 'node/bin/node')));
const digest = buffer => createHash('sha256').update(buffer).digest('hex');
async function hash(file) {
  const h = createHash('sha256');
  for await (const block of createReadStream(file)) h.update(block);
  return h.digest('hex');
}
const gitBlob = data => createHash('sha1').update(`blob ${data.length}\0`).update(data).digest('hex');
const product = 'workspace/gxde-aios-plugins';
// Git object identities at the product baseline. The portable kit needs no Git repository.
const sourceBlobs = {
  'examples/mcp-text/configure.mjs':'0bcf02fd2f1393f47c1afe88bbf24149b5b4f02d',
  'examples/mcp-text/cli.mjs':'91ff7f3f20241bba7f3f95a519a0b1e1d0514cba',
  'examples/mcp-text/server.mjs':'0808a556b1d33278609aa9104f4629ee2e8e54a7',
  'examples/mcp-text/package.json':'0c510b4186b96dc69840176d4423bd94604bd647',
  'examples/mcp-text/cordis.patch.json':'c314d30f0f83e3bd25f1195b223ebe64fa7189cc',
  'examples/mcp-text/legacy-config.mjs':'ebed4f3237f13169a4bcbd2f642d41cc91c193b8',
  'examples/mcp-text/legacy-sse.mjs':'6bdfc196b72cd1a4ab7f9886942972583bf5a36e',
  'test/context-host.mjs':'8f452bdc6c51da9e16f5c632baa576e9c439a2ec',
};
const shared = ['run.sh','prepare.mjs','runtime.mjs'];
const cases = {preflight:[], stdio:['stdio.mjs','stdio-wire.mjs'], 'streamable-http':['http.mjs','http-wire.mjs'],
  'legacy-sse':['legacy.mjs','legacy-peer.mjs']};
assert(Object.hasOwn(cases, mode));
let sourceCommit = process.env.F116_CHECKOUT_HEAD, manifestSha256 = null;
if (process.env.F116_SOURCE_KIND === 'kit') {
  const raw = await readFile(join(repo, 'f116-kit-manifest.json'));
  const manifest = JSON.parse(raw); assert.equal(manifest.baselineCommit, base);
  const expected = [...Object.keys(sourceBlobs).map(p => `${product}/${p}`),
    ...[...shared, ...Object.values(cases).flat()].map(p => `${relative(repo,suite)}/${p}`)];
  assert.deepEqual(manifest.files.map(f => f.path).sort(), expected.sort());
  for (const record of manifest.files) {
    const path = join(repo,record.path), data = await readFile(path), st = await lstat(path);
    assert(st.isFile() && await realpath(path) === path);
    assert.equal(data.length, record.size); assert.equal(digest(data), record.sha256);
    assert.equal(gitBlob(data), record.gitBlob); assert.equal(st.mode & 0o100 ? '100755' : '100644', String(record.mode));
  }
  sourceCommit = manifest.sourceCommit; manifestSha256 = digest(raw);
} else if (process.env.F116_SOURCE_KIND === 'archive') {
  sourceCommit = null;
} else assert.equal(process.env.F116_SOURCE_KIND, 'checkout');
if (process.env.F116_SOURCE_KIND !== 'archive') assert.match(sourceCommit ?? '', /^[0-9a-f]{40}$/);
const frozen = {};
async function stage(path, dest) {
  const src = join(repo, product, path), blob = sourceBlobs[path];
  await copyFile(src, dest);
  const bytes = await readFile(dest);
  assert.equal(gitBlob(bytes), blob, 'product input differs from baseline: ' + path);
  const measured = digest(bytes);
  frozen[path] = {gitBlob:blob, sourceSha256:measured, executedCopy:relative(root,dest), copySha256:measured};
}
for (const file of Object.keys(sourceBlobs)) {
  await stage(file, join(root, file.startsWith('test/') ? 'host' : 'sample', file.split('/').at(-1)));
}
const readJson = async file => JSON.parse(await readFile(file, 'utf8'));
const sample = await readJson(join(root, 'sample/package.json'));
assert.equal(sample.name, '@local/gxde-mcp-text'); assert.equal(sample.version, '1.0.0');
const rows = await readJson(join(root, 'sample/cordis.patch.json'));
assert.equal(rows[0].insert[0].disabled, true);
const {resolve} = await import(pathToFileURL(join(root, 'resolver.mjs')));
const installRoot = await realpath(dirname(modules));
async function installed(path) {
  const actual = await realpath(path);
  assert(actual.startsWith(installRoot + '/'), 'dependency outside selected installation: '+path);
  return actual;
}
const runtime = {};
for (const [spec, pkg, version] of [
  ['@deepseek-ai/dsh/profile-boot','@deepseek-ai/dsh','0.2.2-rc.1'],
  ...['dsh-app-boot','dsh-mcp-client','dsh-tools','dsh-tool-executor-native','dsh-base','dsh-web-app'].map(n => ['@deepseek-ai/'+n,'@deepseek-ai/'+n,'0.2.2-rc.1']),
  ['@deepseek-ai/cordis','@deepseek-ai/cordis','4.1.0'], ['gxde-plugin-workspace','gxde-plugin-workspace','0.1.0'],
  ...['@modelcontextprotocol/client','@modelcontextprotocol/core'].map(n => [n,n,'2.2.0']),
]) {
  const manifest = await installed(join(modules,pkg,'package.json')), meta = await readJson(manifest);
  assert.equal(meta.version, version); assert.equal(meta.name, pkg);
  const entry = await installed(fileURLToPath(resolve(spec)));
  runtime[spec] = {version,entry,sha256:await hash(entry),manifestSha256:await hash(manifest)};
  if (meta.dsh?.bundle?.patch) {
    const patches = [meta.dsh.bundle.patch].flat();
    runtime[spec].patches = Object.fromEntries(await Promise.all(patches.map(async f => [f,await hash(await installed(join(dirname(manifest),f)))])));
  }
}
const harness = {};
for (const name of [...shared,...cases[mode]]) harness[name] = await hash(join(suite,name));
const data = {productCommit:base, contractHeadAtStart:sourceCommit, sourceKind:process.env.F116_SOURCE_KIND, manifestSha256, mode,
  sourceObjects:frozen,
  runtime, node:{version:process.version, executable:process.execPath, sha256:await hash(process.execPath)},
  example:{name:sample.name,version:sample.version,defaultEnabled:false}, harness,
  isolation:{namespaces,interfaces:links,uid:process.getuid(),noNewPrivileges:true,capabilities:0},
  scope:'Source and dependency verification only. Each transport needs its own runtime receipt and exit.'};
await writeFile(join(out,'preflight.json'), JSON.stringify(data,null,2)+'\n', {flag:'wx',mode:0o600});
console.log('Frozen '+base+' ('+mode+'): '+Object.keys(frozen).length+' product inputs; '+Object.keys(runtime).length+' installed entry points.');
