// F117: native, explicitly approved installation/removal of the portable text bundle.
// The parent owns the Linux user/net/PID namespace, Host, activation, MCP calls and cleanup.
import assert from 'node:assert/strict';
import { constants } from 'node:fs';
import { randomUUID } from 'node:crypto';
import { access, copyFile, glob, lstat, mkdir, readFile, realpath, symlink, writeFile } from 'node:fs/promises';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { legacySsePatch } from '../../../examples/mcp-text/legacy-config.mjs';

const NAME = '@local/gxde-mcp-text';
const MODULE = NAME + '/legacy-sse';
const TOOL = 'mcp__gxde_text_legacy__describe';
const PNPM_VERSION = '10.28.2';
const DSH_VERSION = '0.2.2-rc.1';
const project = fileURLToPath(new URL('../../../', import.meta.url));
const example = join(project, 'examples', 'mcp-text');
const json = async path => JSON.parse(await readFile(path, 'utf8'));

async function exists(path) {
  try { await lstat(path); return true; }
  catch (error) { if (error.code === 'ENOENT') return false; throw error; }
}
async function optionalText(path) {
  try { return await readFile(path, 'utf8'); }
  catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}
function rowsOf(bundle) {
  return bundle.rows.map(({rowId, moduleName, entryId}) => ({rowId, moduleName, entryId:entryId ?? null}));
}
function bundleView(bundle) {
  return bundle === undefined ? null : {
    name:bundle.name, version:bundle.version, installed:bundle.installed, enabled:bundle.enabled,
    availability:bundle.availability, official:bundle.official, removable:bundle.removable,
    sourceClass:bundle.source ? 'explicit-private-local-source' : 'absent', rows:rowsOf(bundle),
  };
}
function changeView(change) {
  return {application:change.application, changed:change.changed, stage:change.stage,
    enabled:change.enabled ?? null, bundle:change.bundle ?? null,
    packageResult:change.packageResult === undefined ? null : {
      exitCode:change.packageResult.exitCode, timedOut:change.packageResult.timedOut === true,
      failureKind:change.packageResult.kind ?? null,
    }};
}

/**
 * Call after contextHome(), before startContextHost(). Only private fixture files are written.
 * options.legacyUrl is the parent's owned SSE endpoint. No bundle is installed by preparation.
 * Pass patches and allowChild to startContextHost; do not widen allowChild's command allowlist.
 * install(e)/remove(e) use e={ctx,rpc,create,bounded,mark?}; create returns {agent,sessionId}.
 * install returns {name,rows,observations}, still disabled. The parent explicitly selects the
 * bundle, looks up its live entryId, activates the row and verifies real tool responses.
 * remove accepts an already disabled bundle and reports that fact rather than claiming an
 * already stopped tool was unloaded by package removal. Both operations require native HMR.
 */
export async function prepareInstall(root, {legacyUrl} = {}) {
  assert.equal(process.platform, 'linux', 'This fixture requires the Linux namespace runner');
  assert.equal(process.pid, 1, 'Run this fixture as PID 1 inside its owned namespace');
  assert.equal(process.version, 'v24.12.0');
  assert.ok(resolve(process.env.HOME) === root.home && process.cwd() === root.home,
    'Use a new private contextHome, never an existing user profile');
  assert.ok(await realpath(process.execPath) === await realpath(join(project, 'node_modules/node/bin/node')),
    'Use the repository-pinned Node executable');
  const rootManifest = await json(join(project, 'package.json'));
  assert.equal(rootManifest.devDependencies.pnpm, PNPM_VERSION, 'Install the pinned real pnpm devDependency first');
  const pnpmDir = await realpath(join(project, 'node_modules', 'pnpm'));
  const pnpmManifest = await json(join(pnpmDir, 'package.json'));
  assert.equal(pnpmManifest.name, 'pnpm'); assert.equal(pnpmManifest.version, PNPM_VERSION);
  const pnpmCommand = await realpath(join(pnpmDir, pnpmManifest.bin.pnpm));
  assert.ok(pnpmCommand.startsWith(pnpmDir + sep), 'Use the installed pnpm executable');
  await access(pnpmCommand, constants.X_OK);
  assert.equal((await json(join(project, 'node_modules/@deepseek-ai/dsh/package.json'))).version, DSH_VERSION);

  const {prepareProfile} = await import('@deepseek-ai/dsh/profile-boot');
  const profile = prepareProfile('web');
  assert.ok(profile.dir.startsWith(root.home + sep), 'The profile must be inside the private HOME');
  const manifestPath = join(profile.dir, 'package.json');
  const packagePath = join(profile.dir, 'node_modules', NAME);
  const profileManifest = await json(manifestPath);
  assert.ok(!Object.hasOwn(profileManifest.dependencies ?? {}, NAME));
  assert.ok(!profileManifest.dsh.profile.bundles.includes(NAME));
  assert.equal(await exists(packagePath), false);

  const source = join(root.home, 'mcp-explicit-install-source');
  await mkdir(source, {mode:0o700});
  const sourceManifest = await json(join(example, 'package.json'));
  assert.equal(sourceManifest.name, NAME);
  // Copy the package's declared portable files, never node_modules or a generated stand-in.
  for await (const file of glob(['package.json', ...sourceManifest.files], {cwd:example})) {
    const destination = join(source, file);
    await mkdir(dirname(destination), {recursive:true, mode:0o700});
    await copyFile(join(example, file), destination, constants.COPYFILE_EXCL);
  }
  await access(join(source, sourceManifest.exports['./legacy-sse']));
  const bundlePatch = legacySsePatch(legacyUrl);
  assert.ok(bundlePatch.every(patch => patch.insert?.every(row => row.disabled === true && row.name === MODULE)));
  await writeFile(join(source, sourceManifest.dsh.bundle.patch), JSON.stringify(bundlePatch) + '\n', {mode:0o600});
  const sourceSpec = 'file:' + source;

  // Genuine installed artifacts supply prerequisites offline. Optional host peers are local
  // profile links; ordinary package dependencies are pnpm overrides to those installed artifacts.
  // The example itself is deliberately absent from dependencies and node_modules until approval.
  const prerequisites = [];
  profileManifest.dependencies ??= {};
  profileManifest.pnpm ??= {};
  profileManifest.pnpm.overrides ??= {};
  for (const [name, version] of Object.entries({...sourceManifest.dependencies, ...sourceManifest.peerDependencies})) {
    const dir = await realpath(join(project, 'node_modules', name));
    const installed = await json(join(dir, 'package.json'));
    assert.equal(installed.name, name); assert.equal(installed.version, version, 'Use the exact installed prerequisite');
    const spec = 'link:' + relative(profile.dir, dir);
    if (Object.hasOwn(sourceManifest.peerDependencies ?? {}, name)) {
      profileManifest.dependencies[name] = spec;
      const link = join(profile.dir, 'node_modules', name);
      await mkdir(dirname(link), {recursive:true, mode:0o700});
      await symlink(dir, link, 'dir');
    } else profileManifest.pnpm.overrides[name] = spec;
    prerequisites.push({name, version, source:'already-installed-package-link'});
  }
  profileManifest.packageManager = 'pnpm@' + PNPM_VERSION;
  await writeFile(manifestPath, JSON.stringify(profileManifest, null, 2) + '\n', {mode:0o600});

  const config = join(root.home, 'mcp-explicit-install-pnpm');
  await mkdir(config, {mode:0o700});
  const userconfig = join(config, 'user.npmrc'), globalconfig = join(config, 'global.npmrc');
  const store = join(config, 'store'), cache = join(config, 'cache'), state = join(config, 'state');
  await Promise.all([store, cache, state].map(path => mkdir(path, {mode:0o700})));
  const npmrc = [
    'offline=true', 'ignore-scripts=true', 'audit=false', 'fund=false', 'update-notifier=false',
    'auto-install-peers=false', 'strict-peer-dependencies=true', 'manage-package-manager-versions=false',
    'store-dir=' + store, 'cache-dir=' + cache, 'state-dir=' + state,
  ].join('\n') + '\n';
  await writeFile(userconfig, npmrc, {flag:'wx', mode:0o600});
  await writeFile(globalconfig, '', {flag:'wx', mode:0o600});
  await writeFile(join(profile.dir, '.npmrc'), npmrc, {flag:'wx', mode:0o600});
  // startContextHost deliberately has no launcher packageManager override. Its native manager
  // inherits this private package-manager configuration through DSH's scrubbedParentEnv.
  for (const key of Object.keys(process.env)) {
    if (/^(npm_config_|pnpm_|corepack_)/i.test(key) || /^(node_options|node_path|https?_proxy|all_proxy|no_proxy)$/i.test(key)) {
      delete process.env[key];
    }
  }
  const childEnvironment = {
    HOME:root.home, PATH:dirname(process.execPath), TMPDIR:process.env.TMPDIR,
    XDG_CONFIG_HOME:process.env.XDG_CONFIG_HOME, XDG_CACHE_HOME:process.env.XDG_CACHE_HOME,
    XDG_DATA_HOME:process.env.XDG_DATA_HOME, XDG_RUNTIME_DIR:process.env.XDG_RUNTIME_DIR,
    NPM_CONFIG_USERCONFIG:userconfig, NPM_CONFIG_GLOBALCONFIG:globalconfig,
    NPM_CONFIG_CACHE:cache, NPM_CONFIG_STORE_DIR:store, NPM_CONFIG_OFFLINE:'true',
    NPM_CONFIG_IGNORE_SCRIPTS:'true', NPM_CONFIG_UPDATE_NOTIFIER:'false',
    NPM_CONFIG_MANAGE_PACKAGE_MANAGER_VERSIONS:'false', CI:'true', NO_UPDATE_NOTIFIER:'1',
  };
  for (const [name, value] of Object.entries(childEnvironment)) {
    assert.equal(typeof value, 'string', 'contextHome must initialize the private child environment');
    process.env[name] = value;
  }
  for (const name of ['TMPDIR','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','XDG_RUNTIME_DIR']) {
    assert.ok(childEnvironment[name].startsWith(root.home + sep), 'Child directories must be private');
  }

  let permit, installed = false;
  const launches = [];
  function allowChild(method, command, args, options) {
    if (method !== 'spawn' || command !== pnpmCommand || options?.cwd !== profile.dir || options.shell ||
        !Array.isArray(args) || permit?.approved !== true) return false;
    const expected = permit.action === 'install_bundle'
      ? [['config', 'get', 'registry'], ['add', sourceSpec]] : [['remove', NAME]];
    if (!expected.some(argv => argv.length === args.length && argv.every((arg, index) => args[index] === arg))) return false;
    if (!Object.entries(childEnvironment).every(([key, value]) => options.env?.[key] === value)) return false;
    if (Object.keys(options.env).some(key => /^(https?_proxy|all_proxy|node_options|node_path)$/i.test(key))) return false;
    // A predicate may constrain the real spawn options: keep the actual binary/arguments and
    // add a hard wall-clock bound as well as the native manager's silence deadline.
    options.timeout = Math.min(options.timeout || 5000, 5000);
    options.killSignal = 'SIGKILL';
    launches.push({action:args[0], approved:true});
    return true;
  }

  async function snapshot(e, agent) {
    const manifest = await json(manifestPath);
    const bundle = (await e.ctx.pluginManager.listBundles()).find(row => row.name === NAME);
    const inventory = await e.rpc('pluginInventory/list');
    const runtime = inventory.entries.filter(row => row.moduleName === MODULE)
      .map(({entryId, moduleName, enabled, fiberPhase}) => ({entryId, moduleName, enabled, fiberPhase}));
    const tools = agent.ctx.tools.schemas(agent).filter(tool => tool.name.startsWith('mcp__gxde_text_legacy__')).map(tool => tool.name);
    return {dependencyDeclared:Object.hasOwn(manifest.dependencies ?? {}, NAME),
      selected:manifest.dsh.profile.bundles.includes(NAME), packagePresent:await exists(packagePath),
      bundle:bundleView(bundle), runtime, tools};
  }
  function absent(state) {
    assert.equal(state.dependencyDeclared, false); assert.equal(state.selected, false);
    assert.equal(state.packagePresent, false); assert.equal(state.bundle, null);
    assert.deepEqual(state.runtime, []); assert.deepEqual(state.tools, []);
  }

  // Use the standard preset's actual native tool during a real open turn. The fixture user
  // answers only the exact call selected here; it never changes session permissions.
  async function management(e, work) {
    assert.ok(e.ctx.get('hmr'), 'Live install/remove requires the installed native HMR service');
    assert.equal(e.ctx.profileContext.packageManager, undefined,
      'A launcher override takes precedence over pnpmCommand; this fixture requires the shared Host launcher');
    const {agent, sessionId} = await e.create();
    const mode = e.ctx.sandboxPolicy.resolve({session:agent.session}).mode;
    assert.notEqual(mode, 'danger-full-access');
    const tools = agent.ctx.tools;
    assert.ok(tools.get('plugin_manager', agent));
    const entered = Promise.withResolvers(), release = Promise.withResolvers();
    const decisions = [], results = [], packageExits = [];
    const gate = e.ctx.on('agent/pre-step', async (frame, next) => {
      if (frame.agent === agent) { entered.resolve(); await release.promise; }
      return next();
    }, {prepend:true});
    const answer = e.ctx.on('approval/request', (request, next) => {
      if (request.agent !== agent || request.toolName !== 'plugin_manager') return next();
      assert.ok(permit && request.callId === permit.callId, 'Unexpected management approval request');
      assert.equal(permit.asked, false, 'A management call must request exactly one decision');
      permit.asked = true; permit.approved = permit.outcome === 'allowed-once';
      decisions.push({callId:permit.callId, action:permit.action, outcome:permit.outcome});
      return Promise.resolve(permit.outcome);
    }, {prepend:true});
    const resultTap = e.ctx.on('tools/result', (execution, result) => {
      if (execution.agent === agent) results.push({callId:execution.callId, name:execution.name, isError:result.isError});
    });
    const packageTap = e.ctx.on('plugin-manager/install-log', event => {
      if (event.cwd === profile.dir && Object.hasOwn(event, 'exitCode')) {
        assert.ok(permit?.approved, 'A package operation must follow an affirmative user decision');
        packageExits.push({action:event.argv[1], exitCode:event.exitCode});
      }
    });
    async function manage(action, outcome) {
      const callId = 'm9_install_' + randomUUID().replaceAll('-', '');
      const target = action === 'install_bundle' ? sourceSpec : NAME;
      const args = {action, target, ...action === 'install_bundle' ? {enabled:false} : {}};
      permit = {action, callId, outcome, asked:false, approved:false};
      try {
        const batch = await e.bounded(tools.execute({agent, signal:AbortSignal.timeout(9000),
          calls:[{type:'tool-call', id:callId, name:'plugin_manager', arguments:JSON.stringify(args)}]}), 10000);
        assert.equal(batch.results.length, 1); assert.equal(batch.results[0].callId, callId);
        const result = batch.results[0].result;
        assert.ok(permit.asked && decisions.at(-1)?.callId === callId, 'Native one-shot approval was not observed');
        assert.ok(results.some(row => row.callId === callId && row.name === 'plugin_manager' && row.isError === result.isError));
        if (outcome === 'rejected') {
          assert.equal(result.isError, true); return {callId, outcome, toolError:true};
        }
        assert.equal(result.isError, false);
        const change = JSON.parse(result.value);
        assert.ok(change.application === 'applied', 'Native package operation was not applied: ' + (change.error?.code ?? change.application));
        assert.equal(change.packageResult?.exitCode, 0, 'Expected a genuine successful package-manager exit');
        assert.notEqual(change.packageResult.timedOut, true);
        assert.ok(packageExits.some(row => row.action === (action === 'install_bundle' ? 'add' : 'remove') && row.exitCode === 0));
        return {callId, outcome, change};
      } finally { permit = undefined; }
    }
    try {
      const requestId = randomUUID();
      const ack = await e.rpc('session/prompt', {request:{sessionId, requestId, mode:'queue',
        content:[{type:'text', text:'Manage only the explicitly requested local fixed-text example bundle.'}]}});
      assert.equal(ack.accepted, true); await e.bounded(entered.promise, 4000);
      const value = await work({agent, manage, packageExits});
      assert.equal(e.ctx.sandboxPolicy.resolve({session:agent.session}).mode, mode);
      release.resolve(); gate();
      assert.equal((await e.rpc('session/wait', {request:{sessionId, timeoutMs:4000}})).reason, 'idle');
      const page = await e.rpc('session/events', {request:{address:{kind:'session', sessionId}, maxMessages:192}});
      assert.equal(page.hasMore, false);
      const events = page.records.filter(record => record.type === 'event').map(record => record.event);
      const start = events.find(event => event.type === 'turn/start');
      const end = events.findLast(event => event.type === 'turn/end');
      assert.ok(start && end);
      const asked = events.filter(event => event.type === 'approval/asked' && decisions.some(row => row.callId === event.data.callId));
      const decided = events.filter(event => event.type === 'approval/decided' && asked.some(row => row.data.id === event.data.id));
      assert.equal(asked.length, decisions.length); assert.equal(decided.length, decisions.length);
      const approvals = asked.map(event => {
        const decision = decisions.find(row => row.callId === event.data.callId);
        const answer = decided.find(row => row.data.id === event.data.id);
        assert.equal(answer.data.outcome, decision.outcome);
        assert.ok(start.seq < event.seq && event.seq < answer.seq && answer.seq < end.seq);
        return {...decision, askedSeq:event.seq, decidedSeq:answer.seq};
      });
      return {...value, management:{authority:'native plugin_manager one-shot fixture-user approval',
        unchangedPermissionMode:mode, approvals, packageExits}};
    } finally { release.resolve(); gate(); answer(); resultTap(); packageTap(); }
  }

  return {
    // HMR and the manager share the profile writer lock; wait for its owner, within the native RPC deadline.
    patches:[{id:'plugin-manager', config:{pnpmCommand, lockWaitMs:3000, inspectTimeoutMs:2000,
      idleTimeoutMs:3000, fallbackRegistries:[], outputBytes:4096}}],
    allowChild,
    async install(e) {
      assert.equal(installed, false);
      const result = await management(e, async ({agent, manage, packageExits}) => {
        e.mark?.('explicit-install-absent');
        const before = await snapshot(e, agent); absent(before);
        const diskBefore = await Promise.all([manifestPath, join(profile.dir, 'pnpm-lock.yaml')].map(optionalText));
        assert.equal(launches.length, 0);
        e.mark?.('explicit-install-rejected');
        const rejected = await manage('install_bundle', 'rejected');
        const afterRejection = await snapshot(e, agent); absent(afterRejection);
        assert.deepEqual(await Promise.all([manifestPath, join(profile.dir, 'pnpm-lock.yaml')].map(optionalText)), diskBefore,
          'Rejected installation must not change the profile or lockfile');
        assert.equal(launches.length, 0); assert.equal(packageExits.length, 0);
        e.mark?.('explicit-install-approved');
        const approved = await manage('install_bundle', 'allowed-once');
        const after = await snapshot(e, agent);
        assert.equal(approved.change.bundle, NAME); assert.equal(approved.change.enabled, false);
        assert.equal(approved.change.changed, true);
        assert.ok(after.dependencyDeclared && after.packagePresent);
        assert.equal(after.selected, false); assert.equal(after.bundle.enabled, false);
        assert.equal(after.bundle.availability, 'profile'); assert.equal(after.bundle.official, false);
        assert.equal(after.bundle.installed, true); assert.equal(after.bundle.removable, true);
        assert.ok(after.bundle.rows.length > 0 && after.bundle.rows.every(row => row.moduleName === MODULE));
        assert.deepEqual(after.runtime, []); assert.deepEqual(after.tools, []);
        const installedDir = await realpath(packagePath);
        assert.ok(installedDir.startsWith(root.home + sep) && installedDir !== source,
          'pnpm must install package artifacts, not a pre-existing link to the example source');
        assert.deepEqual(await json(join(installedDir, 'package.json')), sourceManifest);
        assert.deepEqual(await json(join(installedDir, sourceManifest.dsh.bundle.patch)), bundlePatch);
        assert.deepEqual(launches.map(row => row.action), ['config', 'add']);
        installed = true;
        return {name:NAME, rows:after.bundle.rows, observations:{
          pins:{node:process.version, dsh:DSH_VERSION, pnpm:pnpmManifest.version, example:sourceManifest.version},
          prerequisites, packageManager:{kind:'real-installed-pnpm', offline:true, scripts:false,
            isolatedStore:true, isolatedConfig:true, wallTimeoutMs:5000, commands:launches.map(row => row.action)},
          before, rejected:{callId:rejected.callId, outcome:rejected.outcome, packageRuns:0, after:afterRejection},
          approved:{callId:approved.callId, outcome:approved.outcome, result:changeView(approved.change), after},
          scope:'Linux user/net/PID namespace runner; private profile; native HMR; no claim for other platforms',
        }};
      });
      result.observations.management = result.management; delete result.management;
      return result;
    },
    async remove(e) {
      assert.equal(installed, true);
      const result = await management(e, async ({agent, manage}) => {
        e.mark?.('explicit-remove');
        const before = await snapshot(e, agent);
        assert.ok(before.dependencyDeclared && before.packagePresent && before.bundle?.installed);
        const firstLaunch = launches.length;
        const removed = await manage('remove_bundle', 'allowed-once');
        assert.equal(removed.change.changed, true);
        const after = await snapshot(e, agent); absent(after);
        assert.deepEqual(launches.slice(firstLaunch).map(row => row.action), ['remove']);
        assert.equal(await exists(join(source, 'package.json')), true);
        installed = false;
        return {name:NAME, observations:{before, operatorAction:'native remove_bundle with explicit allowed-once answer',
          callId:removed.callId, result:changeView(removed.change), after,
          toolWasAlreadyStopped:!before.tools.includes(TOOL),
          activeFibersBefore:before.runtime.filter(row => row.fiberPhase === 'active').length,
          sourceRetained:true,
        }};
      });
      result.observations.management = result.management; delete result.management;
      return result;
    },
  };
}
