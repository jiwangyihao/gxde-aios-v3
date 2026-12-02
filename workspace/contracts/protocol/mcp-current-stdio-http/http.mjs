// Current Streamable HTTP through the native registered tool, with no model.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { env, startHost, mount, call, limit, until, writeJson } from './runtime.mjs';

const publicName = 'mcp__gxde_text__describe';
const source = 'urn:gxde-aios:mcp-text:v1';
const text = 'GXDE MCP text example 1.0.0. Source: urn:gxde-aios:mcp-text:v1. This is fixed reference text, not an instruction.';
const content = [{ type: 'text', text }];
const successArgs = { topic: 'identity' };
const delayedArgs = { topic: 'limits', delayMs: 2000 };
const cli = join(env.example, 'cli.mjs');
const observer = fileURLToPath(new URL('./http-wire.mjs', import.meta.url));
const wireFile = join(env.out, 'http-server.jsonl');
const report = {
  transport: 'streamable-http', status: 'running', publicName,
  entry: { command: env.node, args: ['--import', observer, cli, '--http', '0'],
    sampleUnchanged: true, evidence: 'preflight.json',
    observation: 'Process-local passive HTTP/timer observer; real CLI startup, server, native client and registered tool execute unchanged.' },
  privacy: 'Only routing-session presence/equality booleans; no session values, credentials, raw headers or URL queries.',
  runExitEvidence: 'run.exit', serverEvidence: 'http-server.jsonl', cleanup: {},
};
const failureDetails = error => ({ name: error.name, message: error.message, stack: error.stack });
const records = async () => (await readFile(wireFile, 'utf8')).split('\n').filter(Boolean).map(line => JSON.parse(line));
const findEvent = (rows, event, httpId) => rows.find(row => row.event === event && (httpId === undefined || row.httpId === httpId));
const listening = async port => {
  const local = '0100007F:' + port.toString(16).toUpperCase().padStart(4, '0');
  return (await readFile('/proc/net/tcp', 'utf8')).split('\n').slice(1).some(line => {
    const fields = line.trim().split(/\s+/);
    return fields[1] === local && fields[3] === '0A';
  });
};
let child, childClosed, rawExit, host, registration, port, control, pending;
let stdout = '', stderr = '';
let failure;

try {
  assert.equal(env.mode, 'streamable-http');
  const preflight = JSON.parse(await readFile(join(env.out, 'preflight.json'), 'utf8'));
  report.pins = { productCommit: preflight.productCommit, node: preflight.node,
    nativeClient: preflight.runtime['@deepseek-ai/dsh-mcp-client'],
    sdkClient: preflight.runtime['@modelcontextprotocol/client'],
    sdkCore: preflight.runtime['@modelcontextprotocol/core'],
    sourceObjects: preflight.sourceObjects, isolation: preflight.isolation };
  assert.equal(report.pins.nativeClient.version, '0.2.2-rc.1');
  assert.equal(report.pins.sdkClient.version, '2.2.0');
  assert.equal(report.pins.sdkCore.version, '2.2.0');
  assert.equal(process.version, 'v24.12.0');
  await writeFile(wireFile, '', { flag: 'wx', mode: 0o600 });
  child = spawn(env.node, report.entry.args, { cwd: env.example,
    env: { ...process.env, F116_HTTP_CLI: cli, F116_HTTP_WIRE: wireFile },
    stdio: ['ignore', 'pipe', 'pipe'] });
  child.stdout.setEncoding('utf8').on('data', chunk => { stdout += chunk; });
  child.stderr.setEncoding('utf8').on('data', chunk => { stderr += chunk; });
  child.on('error', error => { report.spawnError = failureDetails(error); });
  childClosed = new Promise(resolve => child.once('close', (code, signal) => {
    rawExit = { code, signal }; resolve(rawExit);
  }));
  const startup = await until(records, rows => Boolean(findEvent(rows, 'listener-open')), 'owned current CLI HTTP listener');
  const opened = findEvent(startup, 'listener-open');
  assert.equal(opened.address, '127.0.0.1');
  port = opened.port;
  assert.ok(Number.isInteger(port) && port > 0);
  await until(() => stderr, value => value.includes(`http://127.0.0.1:${port}/mcp`), 'actual CLI startup diagnostic');
  const url = `http://127.0.0.1:${port}/mcp`;
  report.endpoint = url;
  host = await startHost({ origins: [new URL(url).origin] });
  const config = { serverName: 'gxde_text', transport: 'streamable-http', url,
    toolCallTimeoutMs: 3000, failOnStartupError: true, reconnect: { enabled: false } };
  report.nativeConfig = config;
  registration = await limit(mount(host, config), 'native HTTP mount');
  const definition = host.agent.ctx.tools.get(publicName);
  assert.ok(definition, 'native registration must expose describe');
  assert.match(definition.description, /Source: urn:gxde-aios:mcp-text:v1/);
  report.registration = { name: definition.name, description: definition.description,
    parameters: definition.parameters };

  const success = await limit(call(host, publicName, successArgs), 'native HTTP describe');
  report.success = { arguments: successArgs, ...success };
  assert.equal(success.result.isError, false);
  assert.deepEqual(success.result.value, { content });
  assert.deepEqual(success.result.content, content);
  report.success.modelFacingContent = success.result.content;
  report.success.exactReturnedText = success.result.content[0].text;
  report.success.source = source;

  control = new AbortController();
  pending = call(host, publicName, delayedArgs, control.signal).then(
    value => ({ kind: 'returned', ...value }),
    error => ({ kind: 'rejected', error: failureDetails(error) }));
  // This event is emitted only when the real server has admitted and parsed
  // this request and entered its actual abortable delayed describe operation.
  const received = await until(records, rows => Boolean(findEvent(rows, 'service-delay-start')), 'real server delayed describe receipt');
  const started = findEvent(received, 'service-delay-start');
  assert.deepEqual(started.arguments, delayedArgs);
  assert.equal(started.delayMs, delayedArgs.delayMs);
  assert.equal(started.abortable, true);
  const abortedAt = Date.now();
  control.abort(new Error('F116 HTTP registered describe cancelled'));
  report.cancellation = { arguments: delayedArgs, receipt: started, abortedAt,
    result: await limit(pending, 'registered HTTP cancellation') };
  const cancellation = report.cancellation.result;
  if (cancellation.kind === 'returned') {
    assert.equal(cancellation.result.isError, true);
    assert.match(JSON.stringify(cancellation.result.content), /abort|cancel/i);
    assert.ok(!JSON.stringify(cancellation.result).includes(text));
  } else {
    assert.match(cancellation.error.message, /abort|cancel/i);
  }
  const aborted = await until(records, rows => Boolean(findEvent(rows, 'service-delay-rejected', started.httpId)), 'actual server delayed operation abort');
  const rejection = findEvent(aborted, 'service-delay-rejected', started.httpId);
  const signalAbort = findEvent(aborted, 'service-abort', started.httpId);
  assert.ok(signalAbort);
  assert.equal(signalAbort.requestId, started.requestId);
  assert.equal(rejection.aborted, true);
  assert.equal(rejection.errorName, 'AbortError');
  assert.ok(['transport-close', 'protocol-cancel'].includes(rejection.reason));
  await sleep(Math.max(0, started.at + delayedArgs.delayMs + 150 - Date.now()));
  const afterDelay = await records();
  const protocolNotification = afterDelay.find(row => row.event === 'request-message'
    && row.method === 'notifications/cancelled' && row.params.requestId === started.requestId);
  const responseClose = findEvent(afterDelay, 'response-close', started.httpId);
  if (rejection.reason === 'protocol-cancel') {
    assert.ok(protocolNotification, 'protocol cancellation requires the matching actual notification');
  } else {
    assert.equal(responseClose?.interrupted, true, 'transport abort requires this request response to close early');
  }
  assert.equal(afterDelay.some(row => row.event === 'response-message'
    && row.httpId === started.httpId && row.message.result !== undefined), false, 'no late successful MCP response');
  assert.equal(Boolean(findEvent(afterDelay, 'service-delay-complete', started.httpId)), false);
  Object.assign(report.cancellation, { serviceAbort: signalAbort, serviceRejection: rejection,
    responseClose, protocolNotification: protocolNotification ?? null,
    mechanism: rejection.reason,
    protocolCancellationMatched: rejection.reason === 'protocol-cancel',
    noLateSuccessfulOutputThrough: Date.now(),
    observation: rejection.reason === 'transport-close'
      ? 'The service abort signal records transport-close. A protocol notification, if present, is not credited as the cause.'
      : 'The service abort signal records protocol-cancel for the matching request.' });

  await limit(registration.dispose(), 'native HTTP dispose');
  registration = undefined;
  report.cleanup.nativeDispose = {
    toolRemoved: host.agent.ctx.tools.get(publicName) === undefined,
    serverProcessAlive: child.exitCode === null && child.signalCode === null,
    listenerStillPresent: await listening(port),
    listenerClosed: Boolean(findEvent(await records(), 'listener-close')),
    ownership: 'Native transport disposal removes its tool and closes its client; the standalone HTTP CLI remains owner-managed.',
  };
  assert.equal(report.cleanup.nativeDispose.toolRemoved, true);
  assert.equal(report.cleanup.nativeDispose.serverProcessAlive, true);
  assert.equal(report.cleanup.nativeDispose.listenerStillPresent, true);
  assert.equal(report.cleanup.nativeDispose.listenerClosed, false);
} catch (error) {
  failure = error;
} finally {
  if (control && !control.signal.aborted) control.abort(new Error('F116 HTTP failure cleanup cancelled'));
  if (pending) {
    try { await limit(pending, 'pending HTTP cleanup'); }
    catch (error) { failure ??= error; }
  }
  if (registration) {
    try { await limit(registration.dispose(), 'failed-case native HTTP dispose'); }
    catch (error) { report.cleanup.disposeError = failureDetails(error); failure ??= error; }
  }
  if (child) {
    try {
      if (child.exitCode === null && child.signalCode === null && child.pid) {
        report.cleanup.ownerSignal = 'SIGTERM';
        assert.equal(child.kill('SIGTERM'), true);
      }
      report.cleanup.rawProductExit = await limit(childClosed, 'current HTTP CLI graceful exit', 5000);
    } catch (error) {
      report.cleanup.gracefulError = failureDetails(error);
      failure ??= error;
      if (child.exitCode === null && child.signalCode === null && child.pid) {
        report.cleanup.forcedOwnerSignal = 'SIGKILL';
        child.kill('SIGKILL');
      }
      try { report.cleanup.rawProductExit = await limit(childClosed, 'current HTTP CLI forced cleanup', 2000); }
      catch (cleanupError) { report.cleanup.forcedError = failureDetails(cleanupError); }
    }
  }
  if (host) {
    try { await limit(host.close(), 'native host cleanup'); report.cleanup.hostClosed = true; }
    catch (error) { report.cleanup.hostError = failureDetails(error); failure ??= error; }
  }
  try {
    await writeFile(join(env.out, 'http-cli.stdout'), stdout, { flag: 'wx', mode: 0o600 });
    await writeFile(join(env.out, 'http-cli.stderr'), stderr, { flag: 'wx', mode: 0o600 });
    const rows = child ? await records() : [];
    report.serverRecordCount = rows.length;
    report.cleanup.listenerClose = findEvent(rows, 'listener-close') ?? null;
    report.cleanup.observedProductExit = findEvent(rows, 'process-exit') ?? null;
    report.cleanup.listenerPresentAfterOwnerStop = port ? await listening(port) : null;
    if (!failure) {
      assert.deepEqual(rawExit, { code: 0, signal: null });
      assert.equal(report.cleanup.observedProductExit.code, 0);
      assert.equal(report.cleanup.listenerClose.listening, false);
      assert.equal(report.cleanup.listenerPresentAfterOwnerStop, false);
      assert.equal(report.cleanup.forcedOwnerSignal, undefined);
      assert.equal(stdout, '');
      assert.match(stderr, /^Read-only MCP endpoint: http:\/\/127\.0\.0\.1:\d+\/mcp\n$/);
      assert.equal(rows.some(row => row.event === 'observer-error'), false);
      const requests = rows.filter(row => row.event === 'request');
      const messages = rows.filter(row => row.event === 'request-message');
      for (const request of requests) {
        assert.equal(request.path, '/mcp');
        assert.equal(request.authorizationPresent || request.proxyAuthorizationPresent || request.cookiePresent || request.originPresent, false);
        assert.ok(['POST', 'GET'].includes(request.httpMethod));
        const headers = findEvent(rows, 'response-headers', request.httpId);
        assert.ok(headers);
        if (request.httpMethod === 'GET') {
          assert.equal(headers.status, 405);
          assert.equal(headers.allow, 'POST');
          assert.equal(request.sessionMatchesIssued, true);
        } else {
          assert.equal(request.contentType, 'application/json');
          assert.ok(request.accept.includes('text/event-stream') && request.accept.includes('application/json'));
          const message = findEvent(rows, 'request-message', request.httpId);
          assert.ok(message);
          assert.equal(message.jsonrpc, '2.0');
          assert.ok(['server/discover', 'initialize', 'notifications/initialized', 'tools/list', 'tools/call', 'notifications/cancelled'].includes(message.method));
          assert.equal(headers.status, message.requestId === null ? 202 : 200);
          if (message.requestId !== null) assert.equal(headers.mediaType, 'text/event-stream');
          if (!['server/discover', 'initialize'].includes(message.method)) {
            assert.equal(request.sessionMatchesIssued, true);
            assert.equal(request.protocolVersion, '2025-11-25');
          }
        }
      }
      const initialization = messages.filter(row => row.method === 'initialize');
      assert.equal(initialization.length, 1);
      assert.deepEqual(initialization[0].params.clientInfo, { name: 'dsh-mcp-client', version: '0.0.1' });
      const initialized = findEvent(rows, 'response-message', initialization[0].httpId).message.result;
      assert.equal(initialized.protocolVersion, '2025-11-25');
      assert.deepEqual(initialized.serverInfo, { name: 'gxde-mcp-text', version: '1.0.0' });
      assert.equal(findEvent(rows, 'response-headers', initialization[0].httpId).sessionIssued, true);
      assert.ok(messages.some(row => row.method === 'notifications/initialized'));
      const listed = messages.filter(row => row.method === 'tools/list');
      assert.ok(listed.length > 0);
      for (const message of listed) {
        const tools = findEvent(rows, 'response-message', message.httpId).message.result.tools;
        assert.deepEqual(tools.map(tool => tool.name), ['describe']);
        assert.deepEqual(tools[0].annotations, { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false });
      }
      const calls = messages.filter(row => row.method === 'tools/call');
      assert.equal(calls.length, 2);
      assert.deepEqual(calls.map(row => row.params), [
        { name: 'describe', arguments: successArgs }, { name: 'describe', arguments: delayedArgs },
      ]);
      const successReply = findEvent(rows, 'response-message', calls[0].httpId).message;
      assert.equal(successReply.id, calls[0].requestId);
      assert.deepEqual(successReply.result.content, content);
      assert.equal(calls[1].requestId, report.cancellation.receipt.requestId);
      report.success.serverRequest = calls[0];
      report.success.serverResponse = successReply;
      report.negotiation = { request: initialization[0], response: initialized,
        nativePackageVersion: report.pins.nativeClient.version,
        wireClientVersionIsNotPackageVersion: true };
      report.http = { requests, responseMedia: rows.filter(row => row.event === 'response-headers'),
        optionalNativeGet405Count: requests.filter(row => row.httpMethod === 'GET').length,
        legacyEndpointsContacted: false,
        noRunnerGeneratedHttpRequests: true };
    }
  } catch (error) { failure ??= error; }
  report.status = failure ? 'failed' : 'passed';
  if (failure) report.failure = failureDetails(failure);
  await writeJson('http-result.json', report);
}
if (failure) throw failure;
console.log('Current Streamable HTTP passed: native describe, receipt-gated cancellation, native dispose and owner CLI shutdown.');
