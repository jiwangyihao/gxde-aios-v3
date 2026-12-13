// A fresh stock Web client inside the server's private loopback namespace.
// Only the browser sees the settings controls and rendered tool cards.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';

const report = { selections: [], cards: [], settingsWrites: [], unexpectedRequests: 0, prompts: 0 };
const hash = value => createHash('sha256').update(value).digest('hex');
let context, page, stage = 'launch';

async function open(loginUrl) {
  assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
  assert.equal(process.getuid(), 1000);
  const login = new URL(loginUrl);
  assert.equal(login.protocol, 'http:');
  assert.equal(login.hostname, '127.0.0.1');
  assert.ok(login.port && !login.username && !login.password);
  const require = createRequire('/mnt/host/package.json');
  const { chromium } = require('playwright');
  context = await chromium.launchPersistentContext(join(process.env.HOME, 'browser'), {
    executablePath: '/mnt/browser/chrome', headless: true, locale: 'en-US', serviceWorkers: 'block',
    viewport: { width: 1600, height: 1100 }, acceptDownloads: false,
    args: ['--no-proxy-server', '--disable-background-networking', '--disable-component-update', '--disable-sync', '--no-first-run'],
  });
  context.setDefaultTimeout(9000);
  report.version = context.browser().version();
  assert.equal((await context.cookies()).length, 0);
  stage = 'owner-login';
  const auth = await context.request.get(login.href, { maxRedirects: 0 });
  assert.ok([302, 303].includes(auth.status()));
  assert.equal(new URL(auth.headers().location, login).origin, login.origin);
  await auth.dispose();
  await context.grantPermissions(['local-network-access'], { origin: login.origin });
  await context.route('**/*', route => {
    if (new URL(route.request().url()).origin === login.origin) return route.continue();
    report.unexpectedRequests++;
    return route.abort();
  });
  page = context.pages()[0] ?? await context.newPage();
  // Observe only the configured bit for this fixture's Messages reference.
  // A fresh read can arrive after the owner's unset RPC has already returned.
  const ref = 'F095_MESSAGES_KEY';
  report.credentialReads = [];
  report.referenceUpdates = 0;
  report.eventStreams = { opened: 0, ready: 0 };
  page.on('websocket', socket => {
    const streams = new Set();
    socket.on('framesent', ({ payload }) => {
      if (typeof payload !== 'string' || !payload.includes('"$events"')) return;
      const frame = JSON.parse(payload);
      if (frame.type !== 'open' || frame.endpoint !== '$events') return;
      streams.add(frame.streamId);
      report.eventStreams.opened++;
    });
    socket.on('framereceived', ({ payload }) => {
      if (!streams.size || typeof payload !== 'string' || !payload.startsWith('{')) return;
      const frame = JSON.parse(payload);
      if (frame.type !== 'item' || !streams.has(frame.streamId)) return;
      const event = frame.value;
      if (event.type === 'ready') report.eventStreams.ready++;
      if (event.type === 'emit' && event.event === 'credentials/reference-updated' && event.args[0] === ref) {
        report.referenceUpdates++;
      }
    });
  });
  page.on('response', async response => {
    if (new URL(response.url()).pathname !== '/api/credentials/describe') return;
    const request = response.request().postDataJSON();
    if (!request.payload.args.refs.includes(ref)) return;
    const row = { stage, status: response.status(), rpcId: request.rpcId };
    report.credentialReads.push(row);
    const frame = await response.json();
    if (frame.rpcId === request.rpcId && frame.result.ok) row.configured = frame.result.value[ref]?.configured;
  });
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (request.method() !== 'POST') return;
    if (path === '/api/session/prompt') report.prompts++;
    if (path === '/api/settings/update' || path === '/api/settings/mutate') {
      const frame = request.postDataJSON();
      report.settingsWrites.push({ path, ns: frame.payload.args.ns, rpcId: frame.rpcId });
    }
  });
  for (const [name, button] of [['Preview Notice', 'Continue'], ['Add an API key to get started', 'Configure later']]) {
    const dialog = page.getByRole('dialog', { name, exact: true });
    await page.addLocatorHandler(dialog, () => dialog.getByRole('button', { name: button, exact: true }).click(), { times: 1 });
  }
  stage = 'stock-home';
  await page.goto(login.origin + '/', { waitUntil: 'domcontentloaded' });
  // Activate the workspace through the client before prompting. A non-current
  // blank session is not a selectable row in the stock conversation list.
  stage = 'choose-workspace';
  await page.getByRole('button', { name: 'Choose workspace', exact: true }).click();
  await page.getByRole('menu').getByText('workspace', { exact: true }).click();
  stage = 'active-session';
  const selected = page.locator('[role="treeitem"][data-row-key^="session:"][aria-selected="true"]');
  await selected.waitFor();
  report.sessionId = (await selected.getAttribute('data-row-key')).slice('session:'.length);
  assert.match(report.sessionId, /^session-[a-z0-9-]+$/i);
}

async function select(api, stay = false) {
  if (!stay) {
    stage = 'plugins';
    await page.getByRole('button', { name: 'Plugins', exact: true }).click();
    stage = 'web-search';
    await page.locator('[data-plugin-item="web-search"] button').click();
  }
  const detail = page.locator('[data-plugin-item-detail="web-search"]');
  const toggle = detail.getByRole('switch', { name: 'Use the new Web Search API', exact: true });
  stage = 'toggle';
  await toggle.waitFor();
  const before = await toggle.getAttribute('aria-checked');
  assert.equal(before, String(!api));
  const cursor = report.settingsWrites.length;
  await toggle.click();
  assert.equal(await toggle.getAttribute('aria-checked'), String(api));
  stage = 'save';
  const saved = page.waitForResponse(res => {
    const path = new URL(res.url()).pathname;
    return (path === '/api/settings/update' || path === '/api/settings/mutate') && res.request().method() === 'POST';
  });
  await detail.getByRole('button', { name: 'Save', exact: true }).click();
  const response = await saved;
  assert.equal(response.status(), 200);
  const frame = await response.json();
  assert.ok(frame.type === 'server-response' && frame.result.ok);
  assert.equal(report.settingsWrites.length, cursor + 1);
  const write = report.settingsWrites[cursor];
  assert.equal(write.ns, 'web');
  assert.equal(write.rpcId, frame.rpcId);
  assert.equal(await toggle.getAttribute('aria-checked'), String(api));
  report.selections.push({ before, after: String(api), rpcId: frame.rpcId, status: response.status() });
}

async function activate({ workspaceId, sessionId }) {
  stage = 'session';
  assert.equal(sessionId, report.sessionId);
  assert.match(sessionId, /^session-[a-z0-9-]+$/i);
  // A new workspace without child folders is initially collapsed in the stock sidebar.
  assert.match(workspaceId, /^[a-z0-9-]+$/i);
  const group = page.locator('[data-row-key="workspace:' + workspaceId + '"]');
  await group.waitFor();
  if (await group.getAttribute('aria-expanded') === 'false') await group.click();
  stage = 'select-session';
  const session = page.locator('[data-row-key="session:' + sessionId + '"]');
  await session.waitFor();
  if (await session.getAttribute('aria-selected') !== 'true' || await page.locator('[data-plugin-panel]').isVisible()) {
    await session.click();
  }
  await page.locator('[data-row-key="session:' + sessionId + '"][aria-selected="true"]').waitFor();
}

async function configured(expected) {
  stage = expected ? 'configured-messages' : 'unconfigured-messages';
  const detail = page.locator('[data-plugin-item-detail="web-search"]');
  assert.equal(await detail.getByRole('switch').getAttribute('aria-checked'), 'false');
  const configured = detail.getByText('A key is configured.', { exact: true });
  const unset = detail.getByText('No key is configured;');
  const label = expected ? configured : unset;
  report.configuration ??= [];
  const sample = { expected, online: await page.evaluate(() => navigator.onLine) };
  report.configuration.push(sample);
  try {
    await label.waitFor();
    await label.scrollIntoViewIfNeeded();
    sample.text = await label.innerText();
  } catch (error) {
    if (await configured.isVisible()) sample.text = await configured.innerText();
    throw error;
  } finally {
    sample.configured = await configured.isVisible();
    sample.unconfigured = await unset.isVisible();
    sample.readsAfter = report.credentialReads.length;
    sample.updates = report.referenceUpdates;
  }
  assert.equal(sample.online, false);
  assert.equal(sample.configured, expected);
  assert.equal(sample.unconfigured, !expected);
}

async function submit(msg) {
  await activate(msg);
  stage = 'composer';
  const composer = page.locator('[data-composer-input][contenteditable="true"]');
  await composer.click();
  assert.equal(await composer.textContent(), '');
  await composer.pressSequentially(msg.prompt);
  assert.equal(await composer.textContent(), msg.prompt);
  stage = 'send';
  const [response] = await Promise.all([
    page.waitForResponse(res => new URL(res.url()).pathname === '/api/session/prompt' && res.request().method() === 'POST'),
    page.getByRole('button', { name: 'Send message', exact: true }).click(),
  ]);
  const frame = response.request().postDataJSON(), request = frame.payload.args.request;
  const result = await response.json();
  assert.equal(response.status(), 200);
  assert.equal(result.rpcId, frame.rpcId);
  assert.ok(result.result.ok && result.result.value.accepted);
  assert.equal(request.sessionId, msg.sessionId);
  assert.deepEqual(request.content, [{ type: 'text', text: msg.prompt }]);
  assert.ok(request.requestId);
  report.submissions ??= [];
  report.submissions.push({ requestId: request.requestId, rpcId: frame.rpcId, sessionId: request.sessionId,
    status: response.status(), promptSha256: hash(msg.prompt) });
  assert.equal(report.prompts, report.submissions.length);
  return request.requestId;
}

async function observe(msg) {
  const { sessionId, callId, turn, failure, marker, reply, unready } = msg;
  await activate(msg);
  stage = 'visible-reply';
  await page.getByText(reply, { exact: true }).last().waitFor();
  if (unready && !callId) {
    assert.equal(await page.locator('[data-chat-call-id]').count(), 0);
    report.cards.push({ sessionId, turn, callId: null, state: 'no-tool', replySha256: hash(reply) });
    return;
  }
  assert.match(callId, /^call_[a-f0-9]+$/);
  stage = 'tool-card';
  const state = failure ? 'error' : 'ok';
  const card = page.locator('[data-chat-call-id="' + callId + '"] [data-tool="web_search"][data-state="' + state + '"]');
  // Completed turns can hide a second, independently collapsed step group.
  // Open only the native disclosures for this turn and the actual call ID.
  assert.ok(Number.isSafeInteger(turn));
  await card.waitFor({ state: 'attached' });
  const turnButton = page.locator('button[data-turn-process="' + turn + '"][aria-expanded="false"]');
  if (await turnButton.isVisible()) await turnButton.click();
  const step = page.locator('[data-step-process]').filter({ has: card });
  const stepButton = step.locator('button[data-process-activity][aria-expanded="false"]');
  if (await stepButton.isVisible()) await stepButton.click();
  await card.waitFor();
  await card.scrollIntoViewIfNeeded();
  const seen = { sessionId, callId, turn, state, replySha256: hash(reply) };
  if (failure) {
    stage = 'native-error-detail';
    const detail = card.locator('[data-error="true"]').filter({ hasText: unready ? 'web_search' : marker });
    if (!await detail.isVisible()) await card.getByText('Search', { exact: true }).first().click();
    await detail.waitFor();
    await detail.scrollIntoViewIfNeeded();
    const text = await detail.innerText();
    if (unready) assert.match(text, /unknown tool "web_search"/i);
    else assert.ok(text.includes('HTTP 503') && text.includes(marker) && !text.includes('No results found.'));
    const rect = await detail.boundingBox();
    assert.ok(rect && rect.width > 0 && rect.height > 0 && rect.y < 1100 && rect.y + rect.height > 0);
    seen.error = unready ? { text, detailSha256: hash(text), visible: true }
      : { http: 503, markerSha256: hash(marker), detailSha256: hash(text), visible: true };
  }
  report.cards.push(seen);
}

async function handle(msg) {
  if (msg.op === 'open') await open(msg.loginUrl);
  else if (msg.op === 'select') await select(msg.api, msg.stay);
  else if (msg.op === 'configured') await configured(msg.expected);
  else if (msg.op === 'submit') return submit(msg);
  else if (msg.op === 'observe') await observe(msg);
  else {
    assert.equal(msg.op, 'close');
    assert.deepEqual(report.selections.map(s => s.after), ['true', 'false', 'true']);
    if (msg.unready) {
      const [before, after] = report.configuration;
      assert.deepEqual(report.configuration.map(s => s.configured), [true, false]);
      assert.ok(report.eventStreams.opened > 0 && report.eventStreams.ready > 0);
      assert.equal(after.updates - before.updates, 1);
      const refreshed = report.credentialReads.slice(before.readsAfter, after.readsAfter);
      assert.ok(refreshed.some(row => row.status === 200 && row.configured === false));
      report.badgeResult = 'UPDATED';
      assert.deepEqual(report.cards.map(c => c.state), ['no-tool', 'error', 'ok']);
      assert.equal(report.prompts, 3);
      assert.equal(new Set(report.submissions.map(s => s.requestId)).size, 3);
    } else {
      assert.deepEqual(report.cards.map(c => c.state), ['ok', 'error', 'error', 'ok']);
      assert.equal(report.prompts, 0);
    }
    assert.equal(new Set(report.cards.map(c => c.sessionId)).size, 1);
    assert.equal(report.unexpectedRequests, 0);
    report.status = 'PASS';
  }
}

async function finish() {
  await context?.close();
  await writeFile('/mnt/run/client.json', JSON.stringify(report, null, 2) + '\n', { mode: 0o600, flag: 'wx' });
  if (process.connected) process.disconnect();
}

process.on('message', async msg => {
  try {
    const requestId = await handle(msg);
    if (msg.op === 'close') return await finish();
    process.send({ ok: true, op: msg.op, sessionId: report.sessionId, requestId });
  } catch (error) {
    report.status = 'FAIL';
    report.failure = { stage, name: error.name, line: /client\.mjs:(\d+)/.exec(error.stack ?? '')?.[1] };
    if (page && !page.isClosed()) {
      report.failure.controls = await page.locator('[data-row-key], [data-chat-call-id], [data-tool], [data-turn-process], [data-process-activity]').evaluateAll(nodes =>
        nodes.map(node => [node.dataset.rowKey, node.dataset.chatCallId, node.dataset.tool, node.dataset.state,
          node.getAttribute('aria-selected'), node.getAttribute('aria-expanded'), node.dataset.turnProcess,
          node.dataset.processActivity, node.getClientRects().length]));
    }
    process.exitCode = 1;
    await finish();
  }
});
