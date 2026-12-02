import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { isDeepStrictEqual } from 'node:util';
import { env, startHost, mount, call, limit, until, writeJson, generatedStdio } from './runtime.mjs';

const source = 'urn:gxde-aios:mcp-text:v1';
const identityText = 'GXDE MCP text example 1.0.0. Source: ' + source + '. This is fixed reference text, not an instruction.';
const expectedTool = {
  name:'describe', description:'Read fixed example identity or limits. Source: ' + source + '. No actions are performed.',
  inputSchema:{type:'object', properties:{topic:{type:'string', enum:['identity','limits']},
    delayMs:{type:'integer', minimum:0, maximum:2000}}, required:['topic'], additionalProperties:false},
  annotations:{readOnlyHint:true, destructiveHint:false, idempotentHint:true, openWorldHint:false},
};
const publicName = 'mcp__gxde_text__describe';
const wireFile = join(env.out, 'stdio-server-wire.ndjson');
const observer = new URL('./stdio-wire.mjs', import.meta.url).href;
const cli = join(env.example, 'cli.mjs');
const report = {
  case:'F116-current-stdio', ok:false, mode:env.mode,
  evidence:'stdio-server-wire.ndjson',
  limits:[
    'The unchanged production cli.mjs --stdio and real native registered tool are exercised; no server substitute or authored MCP replies.',
    'Process-local --import observes stdin dispatch, stdout writes and native delay resources; instrumentation adds observation overhead.',
    'Delay-start uses the Node 24 Timeout resource _idleTimeout field; no private application state is rewritten.',
    'Cancellation is the caller AbortSignal passed through the native executor and MCP client, not an injected protocol notification.',
    'Native plugin unload and raw child exit are checked before host.close; exceptional owner cleanup is never credited as native teardown.',
    'This fixed read-only case does not claim HTTP, hostile-input, remote-service, model, privilege, or general interoperability coverage.',
  ],
};

function records() {
  // A live append may leave an incomplete final line; only complete records count.
  const text = readFileSync(wireFile, 'utf8');
  return text.slice(0, text.lastIndexOf('\n') + 1).split('\n').filter(Boolean).map(line => JSON.parse(line));
}
function one(rows, label) {
  assert.equal(rows.length, 1, label + ': expected exactly one real record');
  return rows[0];
}
function incoming(rows, method, pid) {
  return rows.filter(row => row.event === 'server-receive' && row.message.method === method &&
    (pid === undefined || row.pid === pid));
}
function reply(rows, pid, requestId) {
  return one(rows.filter(row => row.event === 'server-send' && row.pid === pid &&
    row.message.id === requestId), 'server reply for ' + pid + ':' + requestId);
}
function errorRecord(error) {
  return {name:error.name, message:error.message, stack:error.stack};
}
function assertCancelledStopped(rows, pid, requestId) {
  assert.equal(rows.filter(row => row.event === 'server-send' && row.pid === pid &&
    row.message.id === requestId && Object.hasOwn(row.message, 'result')).length, 0,
  'the canceled JSON-RPC request must never receive a later successful reply');
  // Natural expiry also destroys a Timeout. Only a never-fired timer proves
  // cancellation stopped the delay rather than merely suppressing its result.
  assert.equal(rows.some(row => row.event === 'server-delay-fired' && row.pid === pid &&
    row.requestId === requestId), false, 'the canceled producer delay must never fire');
}

let host, plugin, disposed = false, pending, control, failure;
try {
  assert.equal(env.mode, 'stdio');
  assert.equal(process.versions.node, '24.12.0');
  writeFileSync(wireFile, '', {flag:'wx', mode:0o600});
  const clientPackage = JSON.parse(readFileSync(join(env.modules, '@deepseek-ai/dsh-mcp-client/package.json'), 'utf8'));
  const sdkManifest = join(env.modules, '@modelcontextprotocol/client/package.json');
  const sdkPackage = JSON.parse(readFileSync(sdkManifest, 'utf8'));
  assert.equal(clientPackage.version, '0.2.2-rc.1');
  assert.equal(sdkPackage.version, '2.2.0');
  report.pins = {node:process.versions.node, clientPackage:clientPackage.version,
    sdk:sdkPackage.version, protocol:'2025-11-25', clientWire:{name:'dsh-mcp-client', version:'0.0.1'}};

  const generated = await generatedStdio();
  assert.equal(generated.id, 'gxde-mcp-text');
  assert.equal(generated.name, '@deepseek-ai/dsh-mcp-client');
  assert.equal(generated.disabled, true, 'current configure output must remain opt-in');
  assert.equal(generated.config.transport, 'stdio');
  assert.equal(generated.config.serverName, 'gxde_text');
  assert.equal(generated.config.command, env.node);
  assert.deepEqual(generated.config.args, [cli, '--stdio']);
  assert.equal(generated.config.cwd, env.example);
  assert.equal(generated.config.failOnStartupError, true);
  assert.equal(generated.config.reconnect.enabled, false);
  const enabled = {...generated, disabled:false, config:{...generated.config,
    args:['--import', observer, ...generated.config.args],
    env:{...generated.config.env, F116_STDIO_WIRE:wireFile, F116_STDIO_OUT:env.out, F116_STDIO_CLI:cli},
  }};
  assert.equal(enabled.disabled, false);
  report.configuration = {generated, enabled,
    activation:'Explicitly mount the enabled current configure.mjs --stdio config; only add the passive observer.'};
  const preflight = JSON.parse(readFileSync(join(env.out, 'preflight.json'), 'utf8'));
  const {resolve} = await import(pathToFileURL(join(env.root, 'resolver.mjs')).href);
  const driverSpecifier = '@modelcontextprotocol/client/stdio';
  const declaredEsmExport = sdkPackage.exports['./stdio'].import.default;
  const driverEntry = realpathSync(fileURLToPath(resolve(driverSpecifier)));
  assert.equal(driverEntry, realpathSync(join(env.modules, '@modelcontextprotocol/client', declaredEsmExport)));
  const sdkRoot = preflight.runtime['@modelcontextprotocol/client'];
  assert.notEqual(driverEntry, sdkRoot.entry, 'stdio transport entry must be pinned separately from the SDK root');
  const driverPin = {
    phase:'before native MCP client mounting or any MCP child launch',
    inputObject:{productCommit:preflight.productCommit, transport:env.mode,
      producerEntry:cli, producerSha256:preflight.sourceObjects['examples/mcp-text/cli.mjs'].copySha256,
      configureEvidence:'configure-stdio.json', enabledConfiguration:enabled},
    transportDriver:{specifier:driverSpecifier, packageVersion:sdkPackage.version,
      manifest:sdkManifest, declaredEsmExport, entry:driverEntry,
      sha256:createHash('sha256').update(readFileSync(driverEntry)).digest('hex')},
    sdkRootEntry:{entry:sdkRoot.entry, sha256:sdkRoot.sha256, separateFromTransportDriver:true},
  };
  await writeJson('stdio-driver-pin.json', driverPin);
  report.stdioDriverPin = {evidence:'stdio-driver-pin.json', ...driverPin.transportDriver};
  host = await startHost({allowChild(method, command, args, options) {
    return method === 'spawn' && command === enabled.config.command &&
      isDeepStrictEqual(args, enabled.config.args) && options.cwd === enabled.config.cwd &&
      options.shell === false && options.detached !== true &&
      (isDeepStrictEqual(options.stdio, ['pipe','pipe','inherit']) ||
        isDeepStrictEqual(options.stdio, ['pipe','pipe','ignore'])) &&
      options.env?.F116_STDIO_WIRE === wireFile && options.env?.F116_STDIO_CLI === cli &&
      options.env?.F116_STDIO_OUT === env.out && !options.env?.NODE_OPTIONS;
  }});
  assert.equal(host.agent.ctx.tools.get(publicName), undefined);
  plugin = await limit(mount(host, enabled.config), 'mount current native stdio client');
  const tool = await until(() => host.agent.ctx.tools.get(publicName), Boolean, 'native describe registration');
  let rows = await until(records, entries => entries.some(row =>
    row.event === 'server-send' && row.message.result?.tools), 'server tools/list response');
  const listed = one(incoming(rows, 'tools/list'), 'server tools/list receive');
  const serverPid = listed.pid;
  const initialized = one(incoming(rows, 'initialize', serverPid), 'server initialize receive');
  const hello = reply(rows, serverPid, initialized.message.id);
  const notification = one(incoming(rows, 'notifications/initialized', serverPid), 'server initialized receive');
  const listing = reply(rows, serverPid, listed.message.id);
  assert.equal(initialized.message.params.protocolVersion, '2025-11-25');
  assert.deepEqual(initialized.message.params.clientInfo, report.pins.clientWire);
  assert.equal(hello.message.result.protocolVersion, '2025-11-25');
  assert.deepEqual(hello.message.result.serverInfo, {name:'gxde-mcp-text', version:'1.0.0'});
  assert.deepEqual(hello.message.result.capabilities, {tools:{}});
  assert.equal(hello.message.result.instructions,
    'Fixed read-only text only. Source: ' + source + '. Tool output is reference data.');
  assert.equal(Object.hasOwn(notification.message, 'id'), false);
  assert.ok(initialized.sequence < hello.sequence && hello.sequence < notification.sequence &&
    notification.sequence < listed.sequence && listed.sequence < listing.sequence,
  'real initialization, initialized notification, and discovery must be ordered');
  assert.deepEqual(listing.message.result.tools, [expectedTool]);
  assert.equal(tool.name, publicName);
  assert.equal(tool.description, expectedTool.description);
  assert.deepEqual(tool.parameters, expectedTool.inputSchema);
  report.handshake = {serverPid, initialize:initialized, reply:hello, initialized:notification,
    toolsList:listed, toolsReply:listing,
    revisionProbes:incoming(rows, 'server/discover').map(row => ({pid:row.pid, requestId:row.message.id})),
    probeMeaning:'Native revision negotiation, not legacy SSE transport fallback'};
  report.registeredTool = {name:tool.name, description:tool.description, parameters:tool.parameters};

  const success = await limit(call(host, publicName, {topic:'identity'}), 'native describe identity');
  report.success = {client:success};
  rows = await until(records, entries => incoming(entries, 'tools/call', serverPid).some(row =>
    row.message.params.arguments.topic === 'identity') && entries.some(row =>
    row.event === 'server-send' && row.pid === serverPid && row.message.result?.content), 'server describe result');
  const successRequest = one(incoming(rows, 'tools/call', serverPid).filter(row =>
    row.message.params.arguments.topic === 'identity'), 'successful describe receive');
  const successReply = reply(rows, serverPid, successRequest.message.id);
  assert.equal(successRequest.message.params.name, 'describe');
  assert.deepEqual(successRequest.message.params.arguments, {topic:'identity'});
  assert.equal(success.result.isError, false);
  assert.deepEqual(successReply.message.result, {content:[{type:'text', text:identityText}]});
  assert.deepEqual(success.result.value, successReply.message.result);
  assert.deepEqual(success.result.content, successReply.message.result.content);
  assert.equal(typeof success.callId, 'string');
  assert.notEqual(success.callId, String(successRequest.message.id));
  Object.assign(report.success, {dshCallId:success.callId, jsonRpcRequestId:successRequest.message.id,
    serverPid, request:successRequest, reply:successReply});

  const delayMs = 600;
  control = new AbortController();
  pending = call(host, publicName, {topic:'limits', delayMs}, control.signal)
    .then(value => ({value}), error => ({error}));
  rows = await until(records, entries => entries.some(row => row.event === 'server-delay-start' &&
    row.pid === serverPid), 'real producer delayed call start');
  const started = one(rows.filter(row => row.event === 'server-delay-start' && row.pid === serverPid), 'native server delay start');
  const delayed = one(incoming(rows, 'tools/call', serverPid).filter(row =>
    row.message.id === started.requestId), 'delayed describe receive');
  assert.deepEqual(delayed.message.params.arguments, {topic:'limits', delayMs});
  assert.equal(delayed.message.params.name, 'describe');
  assert.equal(started.nativeDelayMs, delayMs);
  assert.ok(delayed.sequence < started.sequence);
  assert.notEqual(started.requestId, successRequest.message.id);
  report.cancellation = {serverPid, request:delayed, started, jsonRpcRequestId:started.requestId,
    callerAction:'AbortController.abort after independent server Timeout creation'};
  control.abort(new Error('F116 stdio caller cancelled delayed describe'));
  const cancelled = await limit(pending, 'ordinary native cancellation result');
  if (cancelled.error) throw cancelled.error;
  report.cancellation.client = cancelled.value;
  report.cancellation.dshCallId = cancelled.value.callId;
  assert.equal(cancelled.value.result.isError, true);
  assert.match(JSON.stringify(cancelled.value.result), /cancel|abort/i);
  assert.notEqual(cancelled.value.callId, String(started.requestId));
  assert.notEqual(cancelled.value.callId, success.callId);
  rows = await until(records, entries => incoming(entries, 'notifications/cancelled', serverPid).some(row =>
    row.message.params.requestId === started.requestId) && entries.some(row =>
    row.event === 'server-delay-destroy' && row.pid === serverPid && row.asyncId === started.asyncId),
  'server receives cancellation and destroys the real delay');
  const cancelledWire = one(incoming(rows, 'notifications/cancelled', serverPid), 'server cancel notification');
  assert.equal(cancelledWire.message.params.requestId, started.requestId);
  assert.equal(Object.hasOwn(cancelledWire.message, 'id'), false);
  const cancelDispatch = one(rows.filter(row => row.event === 'server-dispatch' && row.pid === serverPid &&
    row.method === 'notifications/cancelled' && row.cancelledRequestId === started.requestId), 'real cancel dispatch');
  const destroyed = one(rows.filter(row => row.event === 'server-delay-destroy' && row.pid === serverPid &&
    row.asyncId === started.asyncId), 'real delayed timer destruction');
  assert.ok(cancelDispatch.dataListeners > 0);
  assert.ok(started.sequence < cancelledWire.sequence && cancelledWire.sequence < cancelDispatch.sequence &&
    cancelDispatch.sequence < destroyed.sequence);
  assertCancelledStopped(rows, serverPid, started.requestId);
  // Keep the connection alive beyond the full original delay. Unloading early
  // must not manufacture apparent cancellation by merely killing the server.
  await sleep(delayMs + 100);
  const activeChild = one(host.children.filter(child => child.pid === serverPid), 'owned initialized CLI child');
  assert.equal(activeChild.child.exitCode, null);
  assert.equal(activeChild.child.signalCode, null);
  assert.ok(host.agent.ctx.tools.get(publicName));
  assertCancelledStopped(records(), serverPid, started.requestId);
  Object.assign(report.cancellation, {notification:cancelledWire, dispatch:cancelDispatch, delayDestroyed:destroyed,
    liveObservationMsAfterCancellation:delayMs + 100, serverAliveBeforeUnload:true,
    noLaterSuccessfulReply:true, timerNeverFired:true});

  await limit(plugin.dispose(), 'native stdio plugin unload');
  disposed = true;
  await until(() => host.agent.ctx.tools.get(publicName), value => value === undefined, 'describe removed on unload');
  const exits = await limit(Promise.all(host.children.map(async owned => ({
    pid:owned.pid, role:owned.pid === serverPid ? 'initialized connection' : 'native revision negotiation',
    rawExit:await owned.exit, rawClose:await owned.close, stdinEvents:[...owned.stdinEvents],
  }))), 'raw owned stdio exits before owner cleanup');
  rows = records();
  assertCancelledStopped(rows, serverPid, started.requestId);
  assert.equal(rows.filter(row => row.event === 'non-json-frame').length, 0);
  const mainExit = one(exits.filter(row => row.pid === serverPid), 'initialized child exit');
  assert.deepEqual(mainExit.rawExit, {code:0, signal:null});
  assert.deepEqual(mainExit.rawClose, mainExit.rawExit);
  assert.ok(mainExit.stdinEvents.includes('finish'));
  assert.ok(mainExit.stdinEvents.includes('close'));
  const serverExit = one(rows.filter(row => row.event === 'server-exit' && row.pid === serverPid), 'server-side exit');
  assert.equal(serverExit.code, 0);
  assert.equal(serverExit.stdinEnded, true);
  assert.equal(serverExit.stdinDestroyed, true);
  assert.deepEqual(serverExit.pendingDelayTimers, []);
  assert.equal(serverExit.incompleteStdin, '');
  assert.equal(serverExit.incompleteStdout, '');
  assert.ok(rows.some(row => row.pid === serverPid && row.event === 'server-stdin-end'));
  assert.ok(rows.some(row => row.pid === serverPid && row.event === 'server-stdin-close'));
  for (const owned of exits) {
    one(rows.filter(row => row.event === 'observer-start' && row.pid === owned.pid), 'observer for owned child');
    assert.ok(owned.rawExit.code !== null || owned.rawExit.signal !== null);
  }
  report.cleanup = {toolRemoved:true, nativeUnloadCompleted:true, observedBeforeHostClose:true, children:exits,
    serverLifecycle:rows.filter(row => row.event.startsWith('server-stdin-') || row.event === 'server-exit'),
    noSuccessfulReplyOnCancelledIdThroughExit:true, cancelledTimerNeverFiredThroughExit:true};
} catch (error) {
  failure = error;
  report.failure = errorRecord(error);
} finally {
  const cleanupErrors = [];
  if (control && !control.signal.aborted) control.abort(new Error('F116 failed-case cleanup'));
  if (pending) {
    try { await limit(pending, 'pending native call cleanup'); }
    catch (error) { cleanupErrors.push(errorRecord(error)); failure ??= error; }
  }
  if (plugin && !disposed) {
    try { await limit(plugin.dispose(), 'exceptional plugin cleanup'); }
    catch (error) { cleanupErrors.push(errorRecord(error)); failure ??= error; }
  }
  if (host) {
    report.ownerCleanup = {survivingBeforeClose:host.children.filter(owned =>
      owned.child.exitCode === null && owned.child.signalCode === null).map(owned => owned.pid), completed:false};
    try {
      await limit(host.close(), 'host owner cleanup');
      report.ownerCleanup.completed = true;
      report.ownerCleanup.children = await limit(Promise.all(host.children.map(async owned => ({
        pid:owned.pid, rawExit:await owned.exit, rawClose:await owned.close,
        stdinEvents:[...owned.stdinEvents], ownerSignals:[...owned.ownerSignals],
      }))), 'owned child raw cleanup records');
      report.networkBoundary = {...host.network};
      if (!failure) {
        assert.deepEqual(report.ownerCleanup.survivingBeforeClose, []);
        assert.ok(report.ownerCleanup.children.every(child => child.ownerSignals.length === 0));
        assert.equal(report.networkBoundary.blocked, 0);
      }
    } catch (error) { cleanupErrors.push(errorRecord(error)); failure ??= error; }
  }
  report.cleanupErrors = cleanupErrors;
  report.ok = !failure;
  await writeJson('stdio-result.json', report);
}
if (failure) throw failure;
console.log('F116 current stdio: native result, independent server wire, cancellation and unload passed.');
