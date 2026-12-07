// Run through context-proof.ts/testNode, never against an existing HOME or Host.
// argv[2] is the compiled desktop/tests/parity_management_stock.cpp actor.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {mkdir, readFile, realpath, stat, writeFile} from 'node:fs/promises';
import {isAbsolute, join, relative, sep} from 'node:path';
import {contextHome, startContextHost} from './context-host.mjs';

const shared = 'parity-shared-skill', hidden = 'parity-not-user-invocable';
const prefix = 'GXDE_MANAGEMENT_STOCK_PROOF ', qtPrefix = 'GXDE_MANAGEMENT_QT_PROOF ';
let host, child, stage = 'isolation';
for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => {
  child?.kill('SIGKILL'); // Only the fixture child, never another process or discovered PID.
  process.exit(1);
});

async function skill(root, name, description, {modelInvocable = true, userInvocable = true, whenToUse} = {}) {
  const directory = join(root, name), path = join(directory, 'SKILL.md');
  await mkdir(directory, {recursive:true, mode:0o700});
  const fields = ['name: ' + name, 'description: ' + JSON.stringify(description),
    'disable-model-invocation: ' + !modelInvocable, 'user-invocable: ' + userInvocable,
    ...(whenToUse === undefined ? [] : ['whenToUse: ' + JSON.stringify(whenToUse)])];
  await writeFile(path, '---\n' + fields.join('\n') + '\n---\nSynthetic catalog fixture; do not execute a model turn.\n',
    {flag:'wx', mode:0o600});
  return path;
}

function sanitized(value, home) {
  if (typeof value === 'string' && isAbsolute(value)) {
    if (value === home || value.startsWith(home + sep)) return '<private-home>/' + relative(home, value);
    const marker = '/node_modules/', index = value.lastIndexOf(marker);
    assert.ok(index >= 0, 'Unexpected absolute path in catalog evidence');
    return '<native-packages>/' + value.slice(index + marker.length);
  }
  if (Array.isArray(value)) return value.map(entry => sanitized(entry, home));
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([key, entry]) => [key, sanitized(entry, home)]));
  return value;
}

async function qt(binary, home, environment, bootstrap) {
  let timer;
  try {
    return await new Promise((resolve, reject) => {
      let output = '', diagnostics = '', overflow = false;
      child = spawn(binary, [], {cwd:home, env:environment, stdio:['pipe','pipe','pipe']});
      const failed = () => {
        const marker = /^GXDE_CONTEXT_CHECK_FAILED management-qt-([a-z-]{1,32})$/m.exec(diagnostics);
        reject(Object.assign(new Error('Private Qt fixture failed'), {proofStage:'qt-' + (marker?.[1] ?? 'process')}));
      };
      timer = setTimeout(() => { child?.kill('SIGKILL'); }, 12000);
      child.once('error', failed);
      child.stdin.once('error', failed);
      child.stdout.setEncoding('utf8'); child.stderr.setEncoding('utf8');
      child.stdout.on('data', chunk => {
        if (overflow) return;
        if (Buffer.byteLength(output) + Buffer.byteLength(chunk) > 512 * 1024) {
          overflow = true; child?.kill('SIGKILL'); return;
        }
        output += chunk;
      });
      child.stderr.on('data', chunk => { diagnostics = (diagnostics + chunk).slice(-4096); });
      child.once('close', (code, signal) => {
        child = undefined;
        if (code !== 0 || signal || overflow) { failed(); return; }
        const lines = output.trimEnd().split('\n');
        try {
          assert.ok(lines.length === 1 && lines[0].startsWith(qtPrefix));
          resolve(JSON.parse(lines[0].slice(qtPrefix.length)));
        } catch { failed(); }
      });
      // Neither URL/token nor session/workspace IDs are placed in argv, environment or a file.
      child.stdin.end(JSON.stringify(bootstrap));
    });
  } finally {
    clearTimeout(timer);
    child?.kill('SIGKILL');
  }
}

try {
  assert.equal(process.platform, 'linux');
  assert.equal(process.argv.length, 3);
  assert.ok(isAbsolute(process.argv[2]), 'Pass the compiled Qt actor as an absolute path');
  const binary = await realpath(process.argv[2]);
  const binaryInfo = await stat(binary);
  assert.ok(binaryInfo.isFile() && (binaryInfo.mode & 0o111) !== 0);
  const root = await contextHome();
  const bin = join(root.home, 'empty-bin');
  process.env.XDG_STATE_HOME = join(root.home, 'state');
  await Promise.all([bin, process.env.XDG_STATE_HOME].map(path => mkdir(path, {mode:0o700})));
  process.env.PATH = bin; // Native optional utility probes observe real ENOENT, not the user's services.
  const environment = Object.fromEntries(['HOME','DSH_HOME','DSH_AGENTS_HOME','XDG_CONFIG_HOME','XDG_DATA_HOME',
    'XDG_CACHE_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR','TMPDIR'].map(key => [key, process.env[key]]));
  Object.assign(environment, {PATH:bin, LANG:'C.UTF-8', OTEL_SDK_DISABLED:'true', DSH_TELEMETRY_DISABLED:'1'});
  const dirs = {A:join(root.workspace, 'A'), B:join(root.workspace, 'B')};
  await Promise.all(Object.values(dirs).map(dir => mkdir(join(dir, '.git'), {recursive:true, mode:0o700})));
  const descriptions = {A:'Synthetic workspace A winner', B:'Synthetic workspace B winner'};
  const paths = {};
  await skill(join(process.env.DSH_HOME, 'skills'), shared, 'Synthetic global shadowed fallback');
  await skill(join(process.env.DSH_HOME, 'skills'), hidden, 'Synthetic installed but not user-invocable', {userInvocable:false});
  for (const label of ['A', 'B']) {
    paths[label] = await skill(join(dirs[label], '.dsh/skills'), shared, descriptions[label],
      {modelInvocable:label !== 'A', whenToUse:'Synthetic ' + label + ' catalog selection'});
    await skill(join(dirs[label], '.agents/skills'), shared, 'Synthetic ' + label + ' lower-priority duplicate');
    await skill(join(dirs[label], '.dsh/skills'), 'parity-' + label.toLowerCase() + '-only',
      'Synthetic workspace ' + label + ' exclusive skill');
  }
  let launches = 0;
  function allowChild(kind, program, args, options) {
    if (!options || options.shell || !Array.isArray(args)) return false;
    // Match the existing project-memory harness's harmless, empty-PATH native capability probe.
    if (kind === 'spawnSync' && program === 'systemd-run' && options.env?.PATH === bin) return true;
    if (kind !== 'spawn' || program !== binary || args.length !== 0 || options.cwd !== root.home
        || options.env !== environment || launches !== 0) return false;
    launches++; return true;
  }
  stage = 'boot';
  host = await startContextHost({...root, allowChild, patches:[{id:'llm-pi-ai', disabled:true}]});
  const {ctx, rpc} = host;
  let modelRequests = 0;
  ctx.on('llm/stream', (_request, next) => { modelRequests++; return next(); }, {prepend:true});
  const scopes = {}, catalogs = {}, projections = {};
  for (const label of ['A', 'B']) {
    stage = 'session-' + label;
    const {workspace} = await rpc('workspace/create', {request:{path:dirs[label]}});
    const {sessionId} = await rpc('session/create', {request:{workspaceId:workspace.workspaceId, agentPreset:'standard'}});
    const {agent} = await ctx.sessionController.resolveAgent(sessionId);
    assert.equal(agent.session.header.cwd, dirs[label]);
    // The endpoint reads the actual cwd/preset projection and native filesystem registry.
    // No skills service, list method, HTTP route or projection is replaced by this fixture.
    catalogs[label] = await rpc('skills/list', {request:{sessionId}});
    projections[label] = await rpc('session/projections', {request:{sessionId}});
    assert.equal(projections[label].kind, 'sequenced');
    assert.equal(projections[label].values.agentPreset, 'standard');
    scopes[label] = {sessionId, workspaceId:workspace.workspaceId, cwd:agent.session.header.cwd,
      preset:projections[label].values.agentPreset};
    const rows = catalogs[label].skills;
    assert.ok(Array.isArray(rows));
    const winners = rows.filter(row => row.name === shared);
    assert.equal(winners.length, 1); // One name winner, not a claim about complete installed inventory.
    assert.deepEqual(winners[0], {name:shared, path:paths[label], description:descriptions[label],
      whenToUse:'Synthetic ' + label + ' catalog selection', modelInvocable:label !== 'A'});
    assert.ok(rows.some(row => row.name === 'parity-' + label.toLowerCase() + '-only'));
    assert.ok(!rows.some(row => row.name === hidden || row.name === 'parity-' + (label === 'A' ? 'b' : 'a') + '-only'));
  }
  assert.notEqual(scopes.A.sessionId, scopes.B.sessionId);
  assert.notEqual(scopes.A.workspaceId, scopes.B.workspaceId);
  stage = 'qt';
  const receipt = await qt(binary, root.home, environment, {
    url:ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()), ...scopes,
  });
  stage = 'native-readback';
  const phases = ['A','B','A-return','A-after-deselect','A-after-login'];
  assert.deepEqual(receipt.reads.map(row => row.phase), phases);
  let revision = -1;
  for (const row of receipt.reads) {
    const label = row.phase === 'B' ? 'B' : 'A';
    assert.equal(row.sessionReady, true);
    assert.equal(row.skillsState, 'ready');
    assert.equal(row.skillsAvailable, true);
    assert.equal(row.busy, false);
    assert.equal(row.memoryAvailable, false);
    assert.equal(row.skillsWritable, false);
    assert.ok(Number.isSafeInteger(row.scopeRevision) && row.scopeRevision > revision);
    revision = row.scopeRevision;
    assert.deepEqual(row.nativeCatalog, catalogs[label]);
    assert.deepEqual(row.visibleRows, catalogs[label].skills.map(skill => ({id:skill.name, ...skill})));
    assert.equal(row.nativeProjection.kind, 'sequenced');
    assert.equal(row.nativeProjection.agentPreset, projections[label].values.agentPreset);
  }
  assert.deepEqual(receipt.clears.map(row => row.phase), [
    'A-select','B-select','A-return-select','no-selected-session','A-after-deselect-select',
    'logout','A-after-login-select','unconnected-transport-switch',
  ]);
  for (const clear of receipt.clears) {
    assert.equal(clear.skillsState, 'unknown');
    assert.equal(clear.skillsAvailable, false);
    assert.equal(clear.busy, false);
    assert.deepEqual(clear.visibleRows, []);
  }
  for (const label of ['A', 'B']) {
    assert.deepEqual(await rpc('skills/list', {request:{sessionId:scopes[label].sessionId}}), catalogs[label]);
    assert.deepEqual(await rpc('session/projections', {request:{sessionId:scopes[label].sessionId}}), projections[label]);
  }
  assert.equal(receipt.scopeRevisionMonotonic, true);
  assert.equal(launches, 1);
  assert.equal(modelRequests, 0);
  assert.equal(host.network.blocked, 0);
  const manifest = JSON.parse(await readFile(new URL('../package.json', import.meta.resolve('@deepseek-ai/dsh/profile-boot')), 'utf8'));
  assert.equal(manifest.version, '0.2.2-rc.1');
  const report = sanitized({runtime:process.version, dshVersion:manifest.version,
    sources:['gxde-aios-desktop/tests/parity_management_stock.cpp',
      'gxde-aios-desktop/src/engine/DshManagement.cpp', 'gxde-aios-desktop/src/engine/ChatEngine.cpp',
      'gxde-aios-desktop/src/net/DshTransport.cpp', 'gxde-aios-plugins/test/parity-management-stock-host.mjs',
      '@deepseek-ai/dsh-api-session-controller/lib/index.js', '@deepseek-ai/dsh-skill/lib/index.js',
      '@deepseek-ai/dsh-skill-filesystem/lib/index.js'],
    catalogScope:'current-session-user-invocable', catalogCompleteness:'not-reported',
    nativeCatalogs:catalogs, qt:receipt, modelRequests, blockedNetwork:host.network.blocked}, root.home);
  const output = JSON.stringify(report);
  for (const privateValue of [root.home, binary, scopes.A.sessionId, scopes.B.sessionId,
    scopes.A.workspaceId, scopes.B.workspaceId]) assert.ok(!output.includes(privateValue));
  assert.ok(!output.includes('token=') && !output.includes('dsh-auth-'));
  stage = 'shutdown';
  await host.close(); host = undefined;
  console.log(prefix + output);
} catch (error) {
  const check = typeof error?.proofStage === 'string' && /^[a-z-]{1,36}$/.test(error.proofStage) ? error.proofStage : stage;
  console.error('GXDE_CONTEXT_CHECK_FAILED management-stock-' + check);
  process.exitCode = 1;
} finally {
  child?.kill('SIGKILL');
  if (host) await host.close();
}
